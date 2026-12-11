from unittest import mock

import pytest

from openpilot.cereal import custom, log
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib import long_mpc
from openpilot.selfdrive.test.longitudinal_maneuvers.maneuver import Maneuver
from openpilot.sunnypilot.selfdrive.controls.lib import stock_follow
import openpilot.sunnypilot.selfdrive.controls.lib.longitudinal_planner as planner_sp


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


def lead(present=True, radar=True):
  return log.RadarState.LeadData(present=present, radar=radar)


class TestVisionStopOffset:
  def test_radar_lead_eases_to_stop_distance(self):
    mpc = long_mpc.LongitudinalMpc()
    assert list(mpc.vision_stop_offset) == [long_mpc.VISION_STOP_OFFSET] * 2
    for _ in range(int(1.0 / mpc.dt)):
      mpc.update_vision_stop_offset((lead(), lead(present=False)))
    # half a metre a second: one second in, the radar lead has moved the stop half a metre in
    assert mpc.vision_stop_offset[0] == pytest.approx(long_mpc.VISION_STOP_OFFSET - 0.5)
    assert mpc.vision_stop_offset[1] == long_mpc.VISION_STOP_OFFSET
    for _ in range(int(5.0 / mpc.dt)):
      mpc.update_vision_stop_offset((lead(), lead()))
    assert list(mpc.vision_stop_offset) == [0.0, 0.0]

  def test_losing_radar_gives_the_room_back_fast(self):
    mpc = long_mpc.LongitudinalMpc()
    mpc.vision_stop_offset[:] = 0.0
    for _ in range(int(0.6 / mpc.dt)):
      mpc.update_vision_stop_offset((lead(radar=False), lead(radar=False)))
    assert list(mpc.vision_stop_offset) == [long_mpc.VISION_STOP_OFFSET] * 2


def run_maneuver(gap_bars, radar=True, **kwargs):
  make_messages = Maneuver._make_messages

  def messages(self, i):
    msgs = make_messages(self, i)
    msgs['radarState'].leadOne.radar = radar
    msgs['radarState'].leadTwo.radar = radar
    cs_sp = custom.CarStateSP.new_message()
    cs_sp.zoompilot.stockGapBars = gap_bars
    msgs['carStateSP'] = cs_sp
    return msgs

  def mazda_t_follow(brand, bars, v_ego):
    return stock_follow.stock_t_follow('mazda', bars, v_ego)

  with mock.patch.object(Maneuver, '_make_messages', messages), mock.patch.object(planner_sp, 'stock_t_follow', mazda_t_follow):
    valid, logs = Maneuver('stock follow', lead_relevancy=True, **kwargs).evaluate()
  assert valid
  return logs


class TestStockFollowPlanner:
  @pytest.mark.parametrize('bars', (1, 2, 3, 4))
  @pytest.mark.parametrize('speed', (10., 25.))
  def test_steady_follow_matches_stock_gap(self, bars, speed):
    logs = run_maneuver(bars, duration=60., initial_speed=speed, initial_distance_lead=40., breakpoints=[0., 60.],
                        speed_lead_values=[speed, speed], cruise_values=[speed + 5.] * 2)
    expected = long_mpc.STOP_DISTANCE + stock_follow.stock_t_follow('mazda', bars, speed) * speed
    assert logs[-1, 6] == pytest.approx(expected, rel=0.02)

  def test_camera_only_lead_keeps_upstream_stop_distance(self):
    kwargs = {'duration': 40., 'initial_speed': 10., 'initial_distance_lead': 30., 'breakpoints': [0., 4., 8.],
              'speed_lead_values': [10., 10., 0.], 'cruise_values': [15.] * 3}
    radar_stop = run_maneuver(4, radar=True, **kwargs)[-1, 6]
    vision_stop = run_maneuver(4, radar=False, **kwargs)[-1, 6]
    assert vision_stop - radar_stop == pytest.approx(long_mpc.VISION_STOP_OFFSET, abs=0.3)
