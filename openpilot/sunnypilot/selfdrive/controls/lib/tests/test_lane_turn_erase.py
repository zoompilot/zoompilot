"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_erase import LaneTurnErase, TurnDirection

NONE, LEFT, RIGHT = TurnDirection.none, TurnDirection.turnLeft, TurnDirection.turnRight


class TestLaneTurnErase(OpenpilotTestCase):
  def test_nothing_sent_nothing_erased(self):
    erase = LaneTurnErase()
    for prob in (0.0, 0.9):
      erase.update(NONE, NONE, prob)
      assert not erase.take()

  def test_waits_for_the_model_to_finish_the_turn(self):
    erase = LaneTurnErase()
    erase.update(LEFT, NONE, 0.8)
    assert not erase.take()
    for _ in range(20):  # blinker off mid-turn
      erase.update(NONE, NONE, 0.8)
      assert not erase.take()
    erase.update(NONE, NONE, 0.05)
    assert erase.take()
    erase.update(NONE, NONE, 0.05)
    assert not erase.take()  # once

  def test_override_erases_at_once(self):
    erase = LaneTurnErase()
    erase.update(RIGHT, NONE, 0.9)
    erase.update(NONE, RIGHT, 0.9)
    assert erase.take()

  def test_low_probability_while_sending_does_not_erase(self):
    erase = LaneTurnErase()
    for _ in range(20):
      erase.update(LEFT, NONE, 0.0)
      assert not erase.take()

  def test_a_new_desire_cancels_a_due_erase(self):
    erase = LaneTurnErase()
    erase.update(LEFT, NONE, 0.0)
    erase.update(NONE, NONE, 0.0)
    erase.update(LEFT, NONE, 0.0)
    assert not erase.take()
