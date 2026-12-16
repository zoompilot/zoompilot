"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.cereal import log

from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.selfdrive.controls.lib.lane_change_smoothing import LEVEL_TIME_EXTRA, read_level
from openpilot.sunnypilot.selfdrive.controls.lib.lane_change_speed_split import LaneChangeSpeedSplit




class AutoLaneChangeMode:
  OFF = -1
  NUDGE = 0  # default
  NUDGELESS = 1
  HALF_SECOND = 2
  ONE_SECOND = 3
  TWO_SECONDS = 4
  THREE_SECONDS = 5


AUTO_LANE_CHANGE_TIMER = {
  AutoLaneChangeMode.OFF: 0.0,            # Off
  AutoLaneChangeMode.NUDGE: 0.0,          # Nudge
  AutoLaneChangeMode.NUDGELESS: 0.05,     # Nudgeless
  AutoLaneChangeMode.HALF_SECOND: 0.5,    # 0.5-second delay
  AutoLaneChangeMode.ONE_SECOND: 1.0,     # 1-second delay
  AutoLaneChangeMode.TWO_SECONDS: 2.0,    # 2-second delay
  AutoLaneChangeMode.THREE_SECONDS: 3.0,  # 3-second delay
}

def is_auto_mode(timer: int) -> bool:
  """Nudgeless or a delay: the modes that change lanes without a nudge."""
  return timer > AutoLaneChangeMode.NUDGE


ONE_SECOND_DELAY = -1
EDGE_DELAY = -2


class AutoLaneChangeController:
  def __init__(self, desire_helper):
    self.DH = desire_helper
    self.params = Params()

    self.lane_change_wait_timer = 0.0
    self.param_read_counter = 0
    self.lane_change_delay = 0.0

    self.lane_change_set_timer = self.params.get("AutoLaneChangeTimer", return_default=True)
    self.lane_change_bsm_delay = False
    self.lane_change_time_extra = 0.0

    self.prev_brake_pressed = False
    self.auto_lane_change_allowed = False
    self.prev_lane_change = False
    self.lane_change_blocked = False
    self.speed_split = LaneChangeSpeedSplit(self.params)

    self.read_params()

  @property
  def effective_timer(self) -> int:
    # zoompilot: AutoLaneChangeTimer, or nudge when this activation started below the nudge-under speed
    if is_auto_mode(self.lane_change_set_timer) and self.speed_split.drops_to_nudge:
      return AutoLaneChangeMode.NUDGE
    return self.lane_change_set_timer

  @property
  def auto_mode(self) -> bool:
    return is_auto_mode(self.effective_timer)

  def reset(self) -> None:
    # Auto reset if parent state indicates we should
    if self.DH.lane_change_state == log.LaneChangeState.off and \
       self.DH.lane_change_direction == log.LaneChangeDirection.none:
      self.lane_change_wait_timer = 0.0
      self.prev_brake_pressed = False
      self.prev_lane_change = False
      self.speed_split.reset()

  def read_params(self) -> None:
    self.lane_change_bsm_delay = self.params.get_bool("AutoLaneChangeBsmDelay")
    self.lane_change_set_timer = self.params.get("AutoLaneChangeTimer", return_default=True)
    # a smoothed (slower) lane change must not be aborted mid-maneuver by the stock cap
    self.lane_change_time_extra = LEVEL_TIME_EXTRA[read_level(self.params)]
    self.speed_split.read_params()

  def update_params(self) -> None:
    if self.param_read_counter % 50 == 0:
      self.read_params()
    self.param_read_counter += 1

  def update_lane_change_timers(self, blindspot_detected: bool, edge_detected: bool) -> None:
    self.lane_change_delay = AUTO_LANE_CHANGE_TIMER.get(self.effective_timer,
                                                        AUTO_LANE_CHANGE_TIMER[AutoLaneChangeMode.NUDGE])

    self.lane_change_wait_timer += DT_MDL

    if self.lane_change_bsm_delay and blindspot_detected and self.lane_change_delay > 0:
      if self.lane_change_delay == AUTO_LANE_CHANGE_TIMER[AutoLaneChangeMode.NUDGELESS]:
        self.lane_change_wait_timer = ONE_SECOND_DELAY
      else:
        self.lane_change_wait_timer = self.lane_change_delay + ONE_SECOND_DELAY

    if edge_detected and self.lane_change_delay > 0:
      if self.lane_change_delay == AUTO_LANE_CHANGE_TIMER[AutoLaneChangeMode.NUDGELESS]:
        self.lane_change_wait_timer = min(self.lane_change_wait_timer, EDGE_DELAY)
      else:
        self.lane_change_wait_timer = min(self.lane_change_wait_timer, self.lane_change_delay + EDGE_DELAY)

  def update_allowed(self) -> bool:
    # Auto lane change allowed if:
    # 1. A valid delay is set (non-zero)
    # 2. Brake wasn't previously pressed
    # 3. We've waited long enough

    if not self.auto_mode:
      return False

    if self.prev_brake_pressed:
      return False

    if self.prev_lane_change:
      return False

    return bool(self.lane_change_wait_timer > self.lane_change_delay)

  def update_lane_change(self, blindspot_detected: bool, edge_detected: bool, brake_pressed: bool,
                         torque_applied: bool = False, v_ego: float | None = None) -> None:
    if v_ego is not None:
      self.speed_split.latch(v_ego)

    if brake_pressed and not self.prev_brake_pressed:
      self.prev_brake_pressed = brake_pressed

    self.update_lane_change_timers(blindspot_detected, edge_detected)

    self.auto_lane_change_allowed = self.update_allowed()

    # BSM always blocks. Edge blocks auto mode but nudge can override.
    # In the auto modes one blinker activation is one lane: once a change has run, wheel torque with the
    # blinker still on (resting hands, reaching for the stalk) must not start another.
    if blindspot_detected:
      self.lane_change_blocked = True
    elif self.auto_mode and self.prev_lane_change:
      self.lane_change_blocked = True
    elif edge_detected:
      self.lane_change_blocked = not torque_applied
    else:
      self.lane_change_blocked = False

  def update_state(self):
    if self.DH.lane_change_state == log.LaneChangeState.laneChangeStarting:
      self.prev_lane_change = True
    elif self.auto_mode and self.prev_lane_change and self.DH.lane_change_state == log.LaneChangeState.preLaneChange:
      # one blinker activation is one lane: a finished auto change with the blinker still on ends
      # here, rather than prompting for a nudge that would be ignored. Off only re-arms on a fresh
      # blinker; prev_lane_change clears with the next frame's reset
      self.DH.lane_change_state = log.LaneChangeState.off
      self.DH.lane_change_direction = log.LaneChangeDirection.none
      self.DH.lane_change_timer = 0.0
      return

    self.reset()
