"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.cereal import custom, log

from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_guard import LaneTurnGuard
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_planner import LaneTurnPlanner, State

TurnDirection = custom.ModelDataV2SP.TurnDirection

LANE_CHANGE_SPEED_MIN = 20 * CV.MPH_TO_MS


class LaneTurnController:
  def __init__(self, desire_helper):
    self.DH = desire_helper
    self.turn_direction = TurnDirection.none
    self.params = Params()
    self.lane_turn_value = float(self.params.get("LaneTurnValue", return_default=True)) * CV.MPH_TO_MS
    self.param_read_counter = 0
    self.enabled = self.params.get_bool("LaneTurnDesire")
    self.guard = LaneTurnGuard()
    self.planner = LaneTurnPlanner()
    self.live = False  # the big model is running: the planner times the desire from its forecast

  def read_params(self):
    self.enabled = self.params.get_bool("LaneTurnDesire")
    value = float(self.params.get("LaneTurnValue", return_default=True)) * CV.MPH_TO_MS
    self.lane_turn_value = min(float(LANE_CHANGE_SPEED_MIN), value)

  def update_params(self) -> None:
    if self.param_read_counter % 50 == 0:
      self.read_params()
    self.param_read_counter += 1

  def update_lane_turn(self, blindspot_left: bool, blindspot_right: bool, left_blinker: bool, right_blinker: bool, v_ego: float,
                       steering_pressed: bool = False, steering_torque: float = 0., steering_angle_deg: float = 0.) -> None:
    if left_blinker and not right_blinker and v_ego < self.lane_turn_value and not blindspot_left:
      self.turn_direction = TurnDirection.turnLeft
    elif right_blinker and not left_blinker and v_ego < self.lane_turn_value and not blindspot_right:
      self.turn_direction = TurnDirection.turnRight
    else:
      self.turn_direction = TurnDirection.none
    if self.live and not self.planner.sending(self.guard.prev_out != TurnDirection.none):
      self.turn_direction = TurnDirection.none
    self.turn_direction = self.guard.update(self.turn_direction, left_blinker, right_blinker, v_ego,
                                            steering_pressed, steering_torque, steering_angle_deg)

  def renew(self, period: int) -> bool:
    if self.live and self.planner.state == State.done:
      return False  # no new pulse once the car has turned: it would ask for a second turn
    return self.guard.renew(period)

  def update_plan(self, carstate, curvature: float, model, model_sp) -> None:
    self.live = model.big
    lead = model.leadsV3[0] if len(model.leadsV3) else None
    lane_changing = self.DH.lane_change_state in (log.LaneChangeState.laneChangeStarting, log.LaneChangeState.laneChangeFinishing)
    self.planner.update(carstate.leftBlinker, carstate.rightBlinker, carstate.leftBlindspot, carstate.rightBlindspot, carstate.vEgo,
                        curvature, self.lane_turn_value, lane_changing, model.meta.desirePrediction,
                        lead.prob if lead is not None else 0., lead.x[0] if lead is not None and len(lead.x) else 0.)
    plan = model_sp.zoompilot.laneTurn
    self.planner.fill(plan)
    plan.overridden = self.enabled and self.planner.side != TurnDirection.none and self.guard.rejected == self.planner.side

  def get_turn_direction(self):
    if not self.enabled:
      return TurnDirection.none
    return self.turn_direction
