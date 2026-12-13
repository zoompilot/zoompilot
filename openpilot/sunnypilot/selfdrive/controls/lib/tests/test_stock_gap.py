from types import SimpleNamespace

import numpy as np
import pytest

from openpilot.cereal import log, messaging
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import STOP_DISTANCE
from openpilot.selfdrive.controls.radard import RADAR_TO_CAMERA
from openpilot.sunnypilot.selfdrive.controls.lib.radar_stop import stock_stop_bonus
from openpilot.sunnypilot.selfdrive.controls.lib.stock_follow import MIN_T_FOLLOW, STOCK_STOP_DISTANCE, stock_t_follow
from openpilot.sunnypilot.selfdrive.controls.lib.stock_gap import EARN_RATE, HOLD_S, LOSE_RATE, StockGap
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_experimental_gate import build_planner, build_sm

NO_BONUS = np.zeros(2)
ROOM = stock_stop_bonus('mazda')


def lead(d_rel=30., v_lead=20., radar=True, track=7, camera_shift=0., present=True):
  """A radarState lead and the camera's lead behind it; camera_shift moves the camera's distance."""
  radar_lead = log.RadarState.LeadData(present=present, radar=radar, radarTrackId=track if radar else -1, dRel=float(d_rel),
                                      vLead=float(v_lead), modelProb=0.9)
  return radar_lead, SimpleNamespace(x=[d_rel + RADAR_TO_CAMERA + camera_shift])


def step(gap, seconds, v_ego=20., bars=2, bonus=NO_BONUS, lead_two=None, **lead_kwargs):
  one, model_one = lead(**lead_kwargs)
  two, model_two = lead_two or lead(present=False)
  t = None
  for _ in range(round(seconds / DT_MDL)):
    t = gap.update(bars, v_ego, log.RadarState(leadOne=one, leadTwo=two), [model_one, model_two], bonus)
  return t


def steady_gap(t_follow, v_ego, bonus=0.):
  return STOP_DISTANCE - bonus + t_follow * v_ego


def stock_gap(bars=2, v_ego=20.):
  """The stock cruise's steady gap on its own stop distance."""
  return STOCK_STOP_DISTANCE['mazda'] + stock_t_follow('mazda', bars, v_ego) * v_ego


class TestStockGap:
  def test_earns_the_stock_gap_behind_an_agreed_lead(self):
    gap = StockGap('mazda')
    step(gap, ROOM / EARN_RATE / 2)
    assert gap.room == pytest.approx(ROOM / 2, abs=0.05)
    t = step(gap, ROOM / EARN_RATE)
    assert gap.room == pytest.approx(ROOM)
    assert steady_gap(t, 20.) == pytest.approx(stock_gap())

  def test_none_without_a_setting_or_a_table(self):
    assert step(StockGap('mazda'), 5., bars=0) is None
    honda = StockGap('honda')
    assert step(honda, 5.) is None and honda.room == 0.

  @pytest.mark.parametrize('kwargs', [
    {'radar': False},
    {'camera_shift': -4.},  # the radar 4 m farther than the camera at 30 m: past max(2 m, 3 m)
    {'present': False},
  ], ids=['camera only', 'radar farther than the camera', 'no lead'])
  def test_never_earned_without_agreement(self, kwargs):
    gap = StockGap('mazda')
    t = step(gap, 10., **kwargs)
    assert gap.room == 0. and t == pytest.approx(stock_t_follow('mazda', 2, 20.))

  def test_tolerance_grows_with_distance(self):
    # the camera reads 3.5 m short at 50 m (within 10%), not at 20 m (past 2 m)
    far, near = StockGap('mazda'), StockGap('mazda')
    step(far, 5., d_rel=50., camera_shift=-3.5)
    step(near, 5., d_rel=20., camera_shift=-3.5)
    assert far.room == pytest.approx(ROOM) and near.room == 0.

  def test_a_dropout_holds_then_drains(self):
    gap = StockGap('mazda')
    step(gap, 5.)
    step(gap, HOLD_S - 2 * DT_MDL, radar=False)
    assert gap.room == pytest.approx(ROOM)
    step(gap, 2 * DT_MDL + 1., radar=False)
    assert gap.room == pytest.approx(ROOM - LOSE_RATE * 1., abs=0.06)
    step(gap, 5., radar=False)
    assert gap.room == 0.

  def test_another_track_that_disagrees_drains_at_once(self):
    gap = StockGap('mazda')
    step(gap, 5.)
    step(gap, 0.5, track=8, camera_shift=-6.)
    assert gap.room == pytest.approx(ROOM - LOSE_RATE * 0.5, abs=0.06)

  def test_the_same_track_disagreeing_holds(self):
    gap = StockGap('mazda')
    step(gap, 5.)
    step(gap, 0.5, camera_shift=-6.)
    assert gap.room == pytest.approx(ROOM)

  def test_a_second_lead_that_disagrees_blocks_it(self):
    gap = StockGap('mazda')
    step(gap, 5., lead_two=lead(d_rel=60., radar=False))
    assert gap.room == 0.

  @pytest.mark.parametrize('v_ego,v_lead,share', [(20., 20., 1.), (20., 4.5, .5), (20., 2., 0.), (4.5, 20., .5), (2., 2., 0.)])
  def test_fades_out_behind_a_slow_lead_or_at_a_crawl(self, v_ego, v_lead, share):
    gap = StockGap('mazda')
    step(gap, 10., v_ego=v_ego, v_lead=v_lead)
    assert gap.room == pytest.approx(ROOM * share, abs=0.01)

  def test_radar_stops_room_counts_against_it(self):
    gap = StockGap('mazda')
    step(gap, 10.)
    for bonus in (0., 1., 2.):
      t = step(gap, DT_MDL, bonus=np.array([bonus, 0.]))
      assert steady_gap(t, 20., bonus) == pytest.approx(stock_gap())

  @pytest.mark.parametrize('bars', (1, 2, 3, 4))
  def test_never_closer_than_the_stock_cruises_closest_gap(self, bars):
    for v_ego in np.arange(0., 45., 0.5):
      for bonus in (0., 1., 2.):
        gap = StockGap('mazda')
        gap.room = ROOM
        t = step(gap, DT_MDL, v_ego=v_ego, v_lead=v_ego, bars=bars, bonus=np.array([bonus, bonus]))
        assert t > 0.
        assert steady_gap(t, v_ego, bonus) >= STOCK_STOP_DISTANCE['mazda'] + MIN_T_FOLLOW * v_ego - 1e-6

  def test_moves_no_faster_than_its_rates(self):
    gap = StockGap('mazda')
    rooms = []
    rng = np.random.default_rng(0)
    for _ in range(2000):
      step(gap, DT_MDL, radar=bool(rng.random() < 0.7), track=int(rng.integers(5, 8)), camera_shift=float(rng.uniform(-6., 1.)))
      rooms.append(gap.room)
    rate = np.diff(rooms) / DT_MDL
    assert rate.max() <= EARN_RATE + 1e-6 and rate.min() >= -LOSE_RATE - 1e-6
    assert 0. <= min(rooms) and max(rooms) <= ROOM


def test_logged_in_the_plan():
  planner = build_planner()
  planner.update(build_sm())
  planner.stock_gap.room, planner.stock_gap.t_follow = 1.5, 1.2
  pm = messaging.PubMaster(['longitudinalPlanSP'])
  sent = {}
  pm.send = lambda service, msg: sent.update({service: msg})
  planner.publish_longitudinal_plan_sp(build_sm(), pm)
  report = sent['longitudinalPlanSP'].longitudinalPlanSP.zoompilot
  assert (report.stockGapRoom, report.stockGapTFollow) == (pytest.approx(1.5), pytest.approx(1.2))
