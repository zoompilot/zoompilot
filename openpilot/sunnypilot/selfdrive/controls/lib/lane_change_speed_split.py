"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.common.constants import CV
from openpilot.common.params import Params

# AutoLaneChangeTimer keeps its upstream meaning. Nudge under drops an auto (nudgeless) setting back to
# nudge below a speed. Off by default, which is exactly the upstream behaviour.
NUDGE_UNDER_PARAM = "AutoLaneChangeNudgeUnder"
NUDGE_UNDER_SPEED_PARAM = "AutoLaneChangeNudgeUnderSpeed"  # mph or km/h, as BlinkerMinLateralControlSpeed

NUDGE_UNDER_SPEED_MIN = 20
NUDGE_UNDER_SPEED_MAX = 130
NUDGE_UNDER_SPEED_STEP = 5


class LaneChangeSpeedSplit:
  """Decides once per blinker activation, from the speed when the blinker came on, whether it is a nudge change.

  Latching keeps the answer fixed for the whole activation, so speeding up or slowing down across the
  speed with the blinker held never turns a nudge change into an auto one or back.
  """

  def __init__(self, params: Params | None = None):
    self.params = params or Params()
    self.nudge_under = False
    self.speed_ms = 0.0
    self.below_speed: bool | None = None  # latched; None until the blinker activation starts

  def read_params(self) -> None:
    self.nudge_under = self.params.get_bool(NUDGE_UNDER_PARAM)
    unit = CV.KPH_TO_MS if self.params.get_bool("IsMetric") else CV.MPH_TO_MS
    self.speed_ms = self.params.get(NUDGE_UNDER_SPEED_PARAM, return_default=True) * unit

  def latch(self, v_ego: float) -> None:
    if self.below_speed is None:
      self.below_speed = v_ego < self.speed_ms

  def reset(self) -> None:
    self.below_speed = None

  @property
  def drops_to_nudge(self) -> bool:
    """An auto mode becomes nudge for this activation."""
    return self.nudge_under and bool(self.below_speed)
