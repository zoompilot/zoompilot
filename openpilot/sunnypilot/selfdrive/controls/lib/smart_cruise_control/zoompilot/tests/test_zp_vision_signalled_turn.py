"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Vision controller and signalled turns: a model turn state on the side of a recent blinker
takes the curve read out, so the planner does not brake for a turn the driver is pacing or
has already made. A turn state with no blinker behind it is the road and is planned as before.
"""
import pytest

from openpilot.cereal import log
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.zoompilot import vision_controller
from openpilot.sunnypilot.selfdrive.controls.lib.smart_cruise_control.zoompilot.tests.vision_harness import (
  V_EGO, VisionCase, car_state, curve_at)

# A turn the model draws 30 m ahead: inside braking distance at V_EGO, so it commits.
TURN = curve_at(30.)
SIGNAL_FRAMES = round(vision_controller._TURN_SIGNAL_T / DT_MDL)


class TestSignalledTurn(VisionCase):

  def step(self, turn_left=0., turn_right=0., left_blinker=False, right_blinker=False, kappa_fn=TURN, n=1, scc=None):
    scc = scc or self.scc_v
    sm = self.make_sm(V_EGO, kappa_fn)
    desire_state = [0.] * 8
    desire_state[log.Desire.turnLeft] = turn_left
    desire_state[log.Desire.turnRight] = turn_right
    sm['modelV2'].meta.desireState = desire_state
    sm['carState'] = car_state(left_blinker, right_blinker)
    for _ in range(n):
      scc.update(sm, True, False, V_EGO, 0., V_EGO)
    return scc

  def test_unsignalled_turn_state_plans_the_curve(self):
    self.step(turn_right=1., n=3)
    assert not self.scc_v.signalled_turn
    assert self.scc_v.is_active

  def test_signal_without_turn_state_plans_the_curve(self):
    self.step(right_blinker=True, n=3)
    assert not self.scc_v.signalled_turn
    assert self.scc_v.is_active

  @pytest.mark.parametrize("scc_factory", ["op_long", "stock"])
  def test_signalled_turn_does_not_brake(self, scc_factory):
    scc = self.scc_v if scc_factory == "op_long" else self.stock()
    self.step(turn_right=1., right_blinker=True, n=3, scc=scc)
    assert scc.signalled_turn
    assert not scc.is_active
    assert scc.output_a_target == 0.

  def test_other_side_blinker_does_not_take_the_read_out(self):
    self.step(turn_right=1., left_blinker=True, n=3)
    assert not self.scc_v.signalled_turn
    assert self.scc_v.is_active

  def test_lingering_turn_state_after_the_blinker_is_ignored(self):
    # support report 2026-12-19: blinker off, the model held turnRight for 4 s and drew the turn on the straight
    self.step(turn_right=1., right_blinker=True, kappa_fn=lambda s: 0., n=20)
    self.step(turn_right=1., n=round(4. / DT_MDL))
    assert self.scc_v.signalled_turn
    assert not self.scc_v.is_active

  def test_linger_window_expires(self):
    self.step(turn_right=1., right_blinker=True, kappa_fn=lambda s: 0.)
    self.step(turn_right=1., kappa_fn=lambda s: 0., n=SIGNAL_FRAMES)
    self.step(turn_right=1., n=3)
    assert not self.scc_v.signalled_turn
    assert self.scc_v.is_active

  def test_committed_curve_releases_when_the_turn_is_signalled(self):
    self.step(n=3)
    assert self.scc_v.is_active
    self.step(turn_right=1., right_blinker=True, n=3)
    assert not self.scc_v.is_active
    assert self.scc_v.output_a_target == 0.
