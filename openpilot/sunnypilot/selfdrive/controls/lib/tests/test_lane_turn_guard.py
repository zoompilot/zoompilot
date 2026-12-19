"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Lane Turn Desire guard, through DesireHelper as modeld drives it: the driver turning a desire
down on the approach, and the pulse renewed only while stopped. Edges are counted the way modeld
feeds the model: a desire reaches it only on its rising edge.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_guard import OVERRIDE_TIME, RENEW_SPEED, STOP_SPEED, TURNING_ANGLE

TurnDirection = custom.ModelDataV2SP.TurnDirection

ROLL = 6.  # m/s, 13 mph: armed, rolling toward the turn
OVERRIDE_FRAMES = round(OVERRIDE_TIME / DT_MDL)
LEFT_TORQUE = 20.  # steering torque and angle are left positive


def car_state(v=ROLL, left=True, right=False, pressed=False, torque=0., angle=0.):
  return SimpleNamespace(vEgo=v, leftBlinker=left, rightBlinker=right, leftBlindspot=False, rightBlindspot=False,
                         steeringPressed=pressed, steeringTorque=torque, steeringAngleDeg=angle, brakePressed=False)


class TestLaneTurnGuard:
  def setup_method(self):
    params = Params()
    params.put_bool("LaneTurnDesire", True)
    params.put("LaneTurnValue", 20.0)
    self.dh = DesireHelper()
    self.edges = 0
    self.prev_desire = log.Desire.none

  def run(self, n=1, lateral_active=True, **cs):
    for _ in range(n):
      self.dh.update(car_state(**cs), lateral_active, 0.)
      if self.dh.desire != self.prev_desire and self.dh.desire != log.Desire.none:
        self.edges += 1
      self.prev_desire = self.dh.desire
    return self.dh.desire

  # driver override

  def test_arms_on_the_blinker(self):
    assert self.run() == log.Desire.turnLeft
    assert self.edges == 1

  def test_torque_against_the_turn_turns_it_down(self):
    self.run(10)
    assert self.run(OVERRIDE_FRAMES, pressed=True, torque=-LEFT_TORQUE) == log.Desire.none
    assert self.dh.lane_turn_direction == TurnDirection.none
    # it stays down while rolling with the blinker on, wheel released
    assert self.run(200) == log.Desire.none

  def test_brief_correction_keeps_the_turn(self):
    self.run(10)
    self.run(OVERRIDE_FRAMES - 1, pressed=True, torque=-LEFT_TORQUE)
    assert self.run(20) == log.Desire.turnLeft
    assert self.edges == 1

  def test_torque_toward_the_turn_keeps_it(self):
    assert self.run(40, pressed=True, torque=LEFT_TORQUE) == log.Desire.turnLeft

  def test_right_turn_uses_the_mirrored_sign(self):
    assert self.run(10, left=False, right=True) == log.Desire.turnRight
    assert self.run(OVERRIDE_FRAMES, left=False, right=True, pressed=True, torque=LEFT_TORQUE) == log.Desire.none

  def test_unwinding_in_the_turn_does_not_cancel(self):
    self.run(10)
    self.run(10, angle=TURNING_ANGLE + 60.)
    # the driver unwinds against the turn on the way out
    assert self.run(40, pressed=True, torque=-LEFT_TORQUE, angle=30.) == log.Desire.turnLeft

  def test_no_override_without_lateral_control(self):
    self.run(10)
    assert self.run(40, lateral_active=False, pressed=True, torque=-LEFT_TORQUE) == log.Desire.turnLeft

  def test_no_override_at_a_standstill(self):
    self.run(10)
    assert self.run(40, v=0., pressed=True, torque=-LEFT_TORQUE) == log.Desire.turnLeft

  def test_stop_rearms_with_a_new_edge(self):
    # route 00000171 at 402 s: pulled toward an early opening, fought, then the turn after the light
    self.run(10)
    self.run(OVERRIDE_FRAMES, pressed=True, torque=-LEFT_TORQUE)
    self.run(40)
    assert self.run(v=STOP_SPEED) == log.Desire.turnLeft
    assert self.edges == 2

  def test_starting_the_turn_rearms(self):
    self.run(10)
    self.run(OVERRIDE_FRAMES, pressed=True, torque=-LEFT_TORQUE)
    assert self.run(angle=TURNING_ANGLE) == log.Desire.turnLeft
    assert self.edges == 2

  def test_blinker_cycle_rearms(self):
    self.run(10)
    self.run(OVERRIDE_FRAMES, pressed=True, torque=-LEFT_TORQUE)
    self.run(left=False)
    assert self.run() == log.Desire.turnLeft
    assert self.edges == 2

  def test_other_side_is_not_turned_down(self):
    self.run(10)
    self.run(OVERRIDE_FRAMES, pressed=True, torque=-LEFT_TORQUE)
    assert self.run(left=False, right=True) == log.Desire.turnRight

  # renewal

  def test_no_renewal_while_rolling(self):
    self.run(600)
    assert self.edges == 1

  def test_renews_while_creeping_in_a_queue(self):
    self.run(self.dh.turn_repulse + 1, v=RENEW_SPEED)
    assert self.edges == 2

  def test_creeping_does_not_clear_an_override(self):
    self.run(10)
    self.run(OVERRIDE_FRAMES, pressed=True, torque=-LEFT_TORQUE)
    assert self.run(40, v=RENEW_SPEED) == log.Desire.none

  @pytest.mark.parametrize("periods", [1, 3])
  def test_renews_each_period_while_stopped(self, periods):
    period = self.dh.turn_repulse
    self.run(v=0.)
    self.run(period * periods, v=0.)
    assert self.edges == 1 + periods

  def test_renewal_follows_the_model_queue_length(self):
    self.dh.turn_repulse = 40  # modeld sets it from the model's desire queue
    self.run(v=0.)
    self.run(80, v=0.)
    assert self.edges == 3

  def test_stopping_renews_an_aged_pulse_at_once(self):
    self.run(self.dh.turn_repulse + 20)
    assert self.edges == 1
    assert self.run(v=0.) == log.Desire.none  # the gap
    assert self.run(v=0.) == log.Desire.turnLeft
    assert self.edges == 2

  def test_stopping_keeps_a_fresh_pulse(self):
    self.run(20)
    self.run(20, v=0.)
    assert self.edges == 1

  def test_switching_sides_is_its_own_edge(self):
    self.run(50, v=0.)
    self.run(left=False, right=True, v=0.)
    assert self.edges == 2
    self.run(self.dh.turn_repulse - 2, left=False, right=True, v=0.)
    assert self.edges == 2
