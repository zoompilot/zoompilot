"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

When to take a turn desire back out of the model's desire input. The model keeps a pulse for about
5 s, so one sent late in a turn, or one the driver turned down, still asks for a turn after the
desire has ended. modeld erases it (sunnypilot's clear_turn_desire):

- after the desire ended and the model's own turn probability is under TURN_DONE_PROB. The desire
  also ends when the blinker goes off mid-turn, and the model still needs the history then.
- at once when the driver turned the desire down (lane_turn_guard).
"""
from openpilot.cereal import custom

TurnDirection = custom.ModelDataV2SP.TurnDirection

TURN_DONE_PROB = 0.1


class LaneTurnErase:
  def __init__(self):
    self.sent = False  # a turn desire was sent and is not erased yet
    self.due = False

  def update(self, direction, rejected, turn_prob: float) -> None:
    """direction is the turn desire sent this frame, rejected the side the driver turned down."""
    if direction != TurnDirection.none:
      self.sent = True
      self.due = False
    elif self.sent and (rejected != TurnDirection.none or turn_prob < TURN_DONE_PROB):
      self.sent = False
      self.due = True

  def take(self) -> bool:
    """True once for each erase that is due."""
    due, self.due = self.due, False
    return due
