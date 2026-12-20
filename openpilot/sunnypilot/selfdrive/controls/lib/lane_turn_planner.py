"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Lane Turn Desire planner: when the turn the blinker asks for should be handed to the model.

The model takes a turn desire as a pulse and turns at the next opening it sees, so a pulse sent
the moment the blinker is on under the speed limit can take an opening before the one meant. The
blinker only arms the turn here. The pulse is timed by the model's own forecast of that turn
(modelV2.meta.desirePrediction, 2 s ahead), which rises on the approach with no desire sent, or
by the car waiting at the head of a queue. Once the car has turned, the turn is done: the desire
is held for the rest of it, so nothing else steers the turn, and no pulse is sent again until
the blinker goes off.

The forecast is one distribution over the desires, so a lane change or a pull to the side reads
as a lane change there and holds the turn forecast down: no separate lane change test is needed.

A lane change still under way when the car slows under the limit does not hold the forecast
back: DesireHelper keeps its lane change state up through the turn that follows, and waiting for
it left 46% of those turns with no pulse by their start, against 15% without the wait. Only the
waiting trigger stands down for it.

Over the owner's drives with the desire off (big models, 336 turns, 51 blinkers under the limit
that were no turn), against a pulse sent on arming: first pulse more than 15 m before the turn
17% against 34%, pulses on a blinker that was no turn 21 against 51, no pulse by the start of
the turn 5% against 1% (half of those within 0.4 s of it). Some small models forecast late or
not at all, so the planner sends the desire only with the big model running
(LaneTurnController.live); on a small model it is a log and the pulse is sent on arming.
"""
import math

from openpilot.cereal import custom, log
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_guard import RENEW_SPEED

TurnDirection = custom.ModelDataV2SP.TurnDirection
State = custom.ModelDataV2ZP.LaneTurnPlan.State
Trigger = custom.ModelDataV2ZP.LaneTurnPlan.Trigger

FORECAST_MIN = 0.25  # the model's probability of the turn 2 s ahead
FORECAST_FRAMES = 3  # consecutive frames above it
QUEUE_PROB = 0.5  # a model lead this likely and
QUEUE_DIST = 12.  # m; this close is a queue: the car ahead moves first
DONE_HEADING = 45.  # deg gained toward the turn since arming: the turn is made

_TURN = {TurnDirection.turnLeft: log.Desire.turnLeft, TurnDirection.turnRight: log.Desire.turnRight}
_LANE_CHANGE = {TurnDirection.turnLeft: log.Desire.laneChangeLeft, TurnDirection.turnRight: log.Desire.laneChangeRight}
_CURVATURE_SIGN = {TurnDirection.turnLeft: -1., TurnDirection.turnRight: 1.}  # controlsState.curvature is right positive


class TurnHeading:
  """The heading gained toward a turn, deg, from the lowest point: a swing away first (a wide
  entry) does not put the turn off."""
  def __init__(self):
    self.heading = 0.
    self.low = 0.

  @property
  def gain(self) -> float:
    return self.heading - self.low

  def update(self, curvature_toward: float, v_ego: float, dt: float) -> float:
    self.heading += math.degrees(curvature_toward * v_ego * dt)
    self.low = min(self.low, self.heading)
    return self.gain


class LaneTurnPlanner:
  def __init__(self):
    self.turn_prob = 0.
    self.lane_change_prob = 0.
    self._new_blinker(TurnDirection.none)

  @property
  def direction(self):
    return TurnDirection.none if self.state == State.off else self.side

  def sending(self, sent: bool) -> bool:
    """Whether the desire is sent, given that it was the frame before: from the fire, and past a
    turn that is done it may go on but never start again, as nothing is left to turn into but
    the next opening."""
    return self.state == State.fired or (self.state == State.done and sent)

  def _new_blinker(self, side) -> None:
    self.side = side  # the one blinker that is on
    self.state = State.off
    self.trigger = Trigger.none
    self.forecast_frames = 0
    self.armed_once = False  # armed at some point under this blinker
    self.heading = TurnHeading()  # since first arming

  def update(self, left_blinker: bool, right_blinker: bool, blindspot_left: bool, blindspot_right: bool, v_ego: float,
             curvature: float, speed_max: float, lane_changing: bool, desire_prediction, lead_prob: float, lead_dist: float) -> None:
    """desire_prediction is modelV2.meta.desirePrediction, the nearest horizon first; lead_prob and
    lead_dist are the model's first lead. speed_max is the Lane Turn Desire speed setting, m/s.
    lane_changing is a lane change DesireHelper has under way."""
    side = TurnDirection.none
    if left_blinker != right_blinker:
      side = TurnDirection.turnLeft if left_blinker else TurnDirection.turnRight
    if side != self.side:
      self._new_blinker(side)

    forecast = side != TurnDirection.none and len(desire_prediction) >= ModelConstants.DESIRE_PRED_WIDTH
    self.turn_prob = float(desire_prediction[_TURN[side]]) if forecast else 0.
    self.lane_change_prob = float(desire_prediction[_LANE_CHANGE[side]]) if forecast else 0.
    self.forecast_frames = self.forecast_frames + 1 if self.turn_prob > FORECAST_MIN else 0
    if side == TurnDirection.none:
      return

    blindspot = blindspot_left if side == TurnDirection.turnLeft else blindspot_right
    armed = v_ego < speed_max and not blindspot
    if self.armed_once and self.state != State.done and self.heading.update(_CURVATURE_SIGN[side] * curvature, v_ego, DT_MDL) >= DONE_HEADING:
      self.state = State.done
    self.armed_once = self.armed_once or armed

    if self.state == State.done:
      return
    if not armed:
      self.state = State.off
      self.trigger = Trigger.none
    elif self.state != State.fired:
      queue = lead_prob > QUEUE_PROB and lead_dist < QUEUE_DIST
      if self.forecast_frames >= FORECAST_FRAMES:
        self.state, self.trigger = State.fired, Trigger.forecast
      elif v_ego <= RENEW_SPEED and not queue and not lane_changing:
        self.state, self.trigger = State.fired, Trigger.waiting
      else:
        self.state = State.armed

  def fill(self, plan) -> None:
    plan.state = self.state
    plan.direction = self.direction
    plan.trigger = self.trigger
    plan.turnProb = self.turn_prob
    plan.laneChangeProb = self.lane_change_prob
    plan.headingDeg = self.heading.gain
