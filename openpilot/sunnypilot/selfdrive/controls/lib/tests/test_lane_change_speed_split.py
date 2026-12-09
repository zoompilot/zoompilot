"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.common.test import OpenpilotTestCase
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper, LaneChangeState
from openpilot.sunnypilot.selfdrive.controls.lib.auto_lane_change import AutoLaneChangeController, AutoLaneChangeMode
from openpilot.sunnypilot.selfdrive.controls.lib.lane_change_speed_split import NUDGE_UNDER_PARAM, NUDGE_UNDER_SPEED_PARAM
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_lane_turn_desire import DummyCarState

SPEED_MPH = 50
ABOVE = (SPEED_MPH + 10) * CV.MPH_TO_MS
BELOW = (SPEED_MPH - 10) * CV.MPH_TO_MS


class TestEffectiveTimer:
  def _timer(self, timer, nudge_under, below):
    alc = AutoLaneChangeController(DesireHelper())
    alc.lane_change_set_timer = timer
    alc.speed_split.nudge_under = nudge_under
    alc.speed_split.below_speed = below
    return alc.effective_timer

  def test_off_never_changes_the_timer(self):
    for timer in range(-1, 6):
      assert self._timer(timer, False, True) == timer

  def test_above_speed_keeps_timer(self):
    assert self._timer(AutoLaneChangeMode.ONE_SECOND, True, False) == AutoLaneChangeMode.ONE_SECOND

  def test_below_speed_nudges(self):
    for timer in range(AutoLaneChangeMode.NUDGELESS, AutoLaneChangeMode.THREE_SECONDS + 1):
      assert self._timer(timer, True, True) == AutoLaneChangeMode.NUDGE

  def test_off_and_nudge_are_left_alone(self):
    for timer in (AutoLaneChangeMode.OFF, AutoLaneChangeMode.NUDGE):
      assert self._timer(timer, True, True) == timer


class TestNudgeUnderDesireHelper(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    self.params.put_bool("IsMetric", False, block=True)
    self.params.put("AutoLaneChangeTimer", AutoLaneChangeMode.HALF_SECOND, block=True)
    self.params.put_bool(NUDGE_UNDER_PARAM, True, block=True)
    self.params.put(NUDGE_UNDER_SPEED_PARAM, SPEED_MPH, block=True)
    self.params.put_bool("AutoLaneChangeBsmDelay", False, block=True)
    self.DH = DesireHelper()
    self.DH.alc.read_params()

  def _drive(self, speeds, blinker=True, torque=False):
    for v in speeds:
      cs = DummyCarState()
      cs.vEgo = v
      cs.leftBlinker = blinker
      cs.steeringPressed = torque
      cs.steeringTorque = 1.0 if torque else 0.0
      self.DH.update(cs, True, 1.0)

  def _frames(self, v, seconds=2.0):
    return [v] * int(seconds / DT_MDL)

  def test_auto_above_speed(self):
    self._drive(self._frames(ABOVE))
    assert self.DH.lane_change_state == LaneChangeState.laneChangeStarting

  def test_nudge_below_speed(self):
    self._drive(self._frames(BELOW))
    assert self.DH.lane_change_state == LaneChangeState.preLaneChange
    self._drive(self._frames(BELOW, 0.1), torque=True)
    assert self.DH.lane_change_state == LaneChangeState.laneChangeStarting

  def test_mode_latched_for_activation(self):
    # blinker on below the speed, then accelerate past it with the blinker held: still a nudge change
    self._drive(self._frames(BELOW, 0.5))
    self._drive(self._frames(ABOVE))
    assert self.DH.lane_change_state == LaneChangeState.preLaneChange

    # a fresh activation above the speed is auto
    self._drive(self._frames(ABOVE, 0.2), blinker=False)
    self._drive(self._frames(ABOVE))
    assert self.DH.lane_change_state == LaneChangeState.laneChangeStarting

  def test_switched_off_is_auto_everywhere(self):
    self.params.put_bool(NUDGE_UNDER_PARAM, False, block=True)
    self.DH.alc.read_params()
    self._drive(self._frames(BELOW))
    assert self.DH.lane_change_state == LaneChangeState.laneChangeStarting

  def test_metric_speed(self):
    self.params.put_bool("IsMetric", True, block=True)
    self.params.put(NUDGE_UNDER_SPEED_PARAM, 80, block=True)
    self.DH.alc.read_params()
    self._drive(self._frames(70 * CV.KPH_TO_MS))
    assert self.DH.lane_change_state == LaneChangeState.preLaneChange
