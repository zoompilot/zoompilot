from unittest import mock

import pytest

from openpilot.cereal import custom
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import STOP_DISTANCE
from openpilot.selfdrive.test.longitudinal_maneuvers.maneuver import Maneuver
from openpilot.sunnypilot.selfdrive.controls.lib import radar_stop, stock_follow, stock_gap
import openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner as planner_sp
from openpilot.sunnypilot.selfdrive.controls.lib.radar_stop import RadarStopBonus


class TestStockFollowTable:
  def test_unknown_brand_or_no_bars_keeps_personality(self):
    assert stock_follow.stock_t_follow('honda', 2, 20.) is None
    assert stock_follow.stock_t_follow('mazda', 0, 20.) is None
    assert stock_follow.stock_t_follow('mazda', 5, 20.) is None

  def test_mazda_gaps_grow_with_bars(self):
    gaps = [stock_follow.stock_t_follow('mazda', bars, 25.) for bars in (1, 2, 3, 4)]
    assert gaps == sorted(gaps)
    assert gaps[-1] == pytest.approx(2.25)

  def test_every_table_is_bounded(self):
    for gaps in stock_follow.STOCK_FOLLOW_GAPS.values():
      for bars in range(1, len(gaps) + 1):
        for v in (0., 5., 15., 25., 40.):
          for brand in stock_follow.STOCK_FOLLOW_GAPS:
            t = stock_follow.stock_t_follow(brand, bars, v)
            assert t is None or stock_follow.MIN_T_FOLLOW <= t <= stock_follow.MAX_T_FOLLOW


def run_maneuver(gap_bars=0, radar=True, camera_shift=0.0, brand='mazda', room=True, **kwargs):
  """A maneuver on the planner with a brand's stock tables. radar is the radar match, or a function of
  time; camera_shift moves the camera's lead distance against the radar's; room=False follows on the
  solver's STOP_DISTANCE, the way the stock gap did before stock_gap."""
  make_messages = Maneuver._make_messages

  def messages(self, i):
    msgs = make_messages(self, i)
    matched = bool(radar(self.t[i])) if callable(radar) else radar
    msgs['radarState'].leadOne.radar = matched
    msgs['radarState'].leadTwo.radar = matched
    if camera_shift:
      for model_lead in msgs['modelV2'].leadsV3:
        model_lead.x = [x + camera_shift for x in model_lead.x]
    cs_sp = custom.CarStateSP.new_message()
    cs_sp.zoompilot.stockGapBars = gap_bars
    msgs['carStateSP'] = cs_sp
    return msgs

  def brand_stock_gap(_):
    gap = stock_gap.StockGap(brand)
    if not room:
      gap.max_room = 0.0
    return gap

  def brand_stop_bonus(_):
    return radar_stop.stock_stop_bonus(brand)

  with (mock.patch.object(Maneuver, '_make_messages', messages), mock.patch.object(planner_sp, 'StockGap', brand_stock_gap),
        mock.patch.object(planner_sp, 'stock_stop_bonus', brand_stop_bonus)):
    valid, logs = Maneuver('stock follow', lead_relevancy=True, **kwargs).evaluate()
  assert valid
  return logs


# stop-and-go: creeping at 2 m/s behind a lead that then stops
CREEP_TO_STOP = {'duration': 40., 'initial_speed': 2., 'initial_distance_lead': 8., 'breakpoints': [0., 20., 24.],
                 'speed_lead_values': [2., 2., 0.], 'cruise_values': [15.] * 3}
# a lead slowing from 10 m/s to a stop, the car following it down
STOP_BEHIND_LEAD = {'duration': 40., 'initial_speed': 10., 'initial_distance_lead': 30., 'breakpoints': [0., 4., 8.],
                    'speed_lead_values': [10., 10., 0.], 'cruise_values': [15.] * 3}
# route 000001a8 t=410: 15.5 m/s toward a stopped car
STOPPED_CAR = {'duration': 30., 'initial_speed': 15.5, 'initial_distance_lead': 100., 'breakpoints': [0., 30.],
               'speed_lead_values': [0., 0.], 'cruise_values': [15.5] * 2}


def steady_follow(bars, speed, **kwargs):
  return run_maneuver(bars, duration=60., initial_speed=speed, initial_distance_lead=40., breakpoints=[0., 60.],
                      speed_lead_values=[speed, speed], cruise_values=[speed + 5.] * 2, **kwargs)


class TestStockFollowPlanner:
  @pytest.mark.parametrize('bars', (1, 2, 3, 4))
  @pytest.mark.parametrize('speed', (10., 25.))
  def test_steady_follow_matches_stock_gap(self, bars, speed):
    # the stock cruise's gap, on its own stop distance, behind a lead both sensors agree on
    expected = stock_follow.STOCK_STOP_DISTANCE['mazda'] + stock_follow.stock_t_follow('mazda', bars, speed) * speed
    assert steady_follow(bars, speed)[-1, 6] == pytest.approx(expected, abs=0.25)

  @pytest.mark.parametrize('kwargs', [
    {'radar': False},
    {'camera_shift': -6.},  # the radar 6 m farther than the camera, past max(AGREE_TOL, 10% of ~38 m)
  ], ids=['camera only', 'radar farther than the camera'])
  def test_solver_stop_distance_otherwise(self, kwargs):
    # without agreement the gap keeps the solver's STOP_DISTANCE, the buffer against a wrong radar match
    expected = STOP_DISTANCE + stock_follow.stock_t_follow('mazda', 2, 25.) * 25.
    assert steady_follow(2, 25., **kwargs)[-1, 6] == pytest.approx(expected, abs=0.25)

  def test_unmeasured_brand_keeps_its_personality(self):
    assert steady_follow(2, 25., brand='honda')[-1, 6] == pytest.approx(steady_follow(0, 25., brand='honda')[-1, 6], abs=0.01)

  def test_never_closer_than_the_stock_cruises_closest_gap(self):
    for speed in (5., 10., 20., 30., 40.):
      logs = steady_follow(1, speed)
      assert logs[-1, 6] >= stock_follow.STOCK_STOP_DISTANCE['mazda'] + stock_follow.MIN_T_FOLLOW * speed - 0.25

  @pytest.mark.parametrize('bars', (1, 2, 4))
  def test_a_stopped_car_is_approached_and_stopped_for_as_before(self, bars):
    # a stopped lead never earns the room, so the whole approach is the solver's own
    logs = run_maneuver(bars, **STOPPED_CAR)
    before = run_maneuver(bars, room=False, **STOPPED_CAR)
    assert logs[:, 6] == pytest.approx(before[:, 6], abs=0.01)
    assert logs[:, 5] == pytest.approx(before[:, 5], abs=0.01)

  @pytest.mark.parametrize('bars', (1, 2, 4))
  def test_a_lead_braking_to_a_stop_ends_where_it_did(self, bars):
    logs = run_maneuver(bars, **STOP_BEHIND_LEAD)
    before = run_maneuver(bars, room=False, **STOP_BEHIND_LEAD)
    # the same stop point, never braking much harder for the room it gives back
    assert logs[-1, 6] == pytest.approx(before[-1, 6], abs=0.05)
    assert logs[:, 5].min() >= before[:, 5].min() - 0.3
    assert (logs[:, 6] >= before[:, 6] - 2.0 - 0.05).all()


class TestRadarStop:
  def test_agreed_lead_stops_at_the_stock_distance_from_creep(self):
    assert run_maneuver(**CREEP_TO_STOP)[-1, 6] == pytest.approx(stock_follow.STOCK_STOP_DISTANCE['mazda'], abs=0.1)
    assert run_maneuver(radar=False, **CREEP_TO_STOP)[-1, 6] == pytest.approx(STOP_DISTANCE, abs=0.1)

  @pytest.mark.parametrize('radar', [True, lambda t: t > 5.], ids=['matched', 'matched late'])
  @pytest.mark.parametrize('scenario', [STOP_BEHIND_LEAD, STOPPED_CAR], ids=['lead brakes to a stop', 'stopped car'])
  def test_a_stop_from_speed_rolls_in_at_a_walk(self, scenario, radar):
    upstream = run_maneuver(brand='honda', **scenario)
    logs = run_maneuver(radar=radar, **scenario)
    # upstream's stop until the car is down to a walk: the stop point never moves in while it brakes from speed
    above = logs[:, 3] >= radar_stop.ROLL_IN_SPEED
    assert logs[above, 6] == pytest.approx(upstream[above, 6], abs=0.01)
    # then it rolls in to the closer stop, never off a standstill
    assert stock_follow.STOCK_STOP_DISTANCE['mazda'] <= logs[-1, 6] < upstream[-1, 6] - 0.4
    assert not ((logs[1:, 3] > 0.05) & (logs[:-1, 3] < 0.01)).any()

  @pytest.mark.parametrize('kwargs', [
    {'radar': False},
    {'only_radar': True},  # radard's low speed override: a radar track the camera never confirmed
    {'brand': 'honda'},
    {'camera_shift': -(radar_stop.AGREE_TOL + 0.5)},
  ], ids=['camera only', 'radar only', 'unmeasured brand', 'radar farther than the camera'])
  def test_upstream_stop_distance_otherwise(self, kwargs):
    upstream = run_maneuver(**{**kwargs, 'brand': 'honda'}, **CREEP_TO_STOP)[-1, 6]
    assert run_maneuver(**kwargs, **CREEP_TO_STOP)[-1, 6] == pytest.approx(upstream, abs=0.01)

  def test_late_match_never_creeps_after_the_stop(self):
    logs = run_maneuver(radar=lambda t: t > 32., **CREEP_TO_STOP)
    t, v_ego, gap = logs[:, 0], logs[:, 3], logs[:, 6]
    stopped = (t > 28.) & (t <= 32.)
    assert v_ego[stopped].max() < 0.01
    assert gap[-1] == pytest.approx(gap[stopped][-1], abs=0.01)
    assert v_ego[t > 32.].max() < 0.01

  @pytest.mark.parametrize('d0', (2., 3.))
  @pytest.mark.parametrize('model_a', (None, 4.))
  def test_stopped_too_close_never_pulls_in(self, d0, model_a):
    # the worst case: the whole room already earned on the track the car is stopped behind
    class Earned(RadarStopBonus):
      def __init__(self, *args):
        super().__init__(*args)
        self.bonus[:] = self.max_bonus
        self.owners = [0, 0]  # Maneuver's radar track

    kwargs = {'duration': 20., 'initial_speed': 0., 'initial_distance_lead': d0, 'breakpoints': [0., 20.],
              'speed_lead_values': [0., 0.]}
    if model_a is not None:
      # the camera wrongly has the lead pulling away
      kwargs |= {'model_speed_lead_values': [0., model_a * 35.], 'model_breakpoints': [0., 35.]}
    with mock.patch.object(planner_sp, 'RadarStopBonus', Earned):
      logs = run_maneuver(**kwargs)
    assert logs[:, 3].max() == 0.0
