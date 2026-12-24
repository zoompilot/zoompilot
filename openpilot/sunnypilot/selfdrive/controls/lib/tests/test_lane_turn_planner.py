"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math

import pytest

from openpilot.cereal import custom, log
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.controls.lib.desire_helper import DesireHelper
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot.selfdrive.controls.lib.lane_turn_planner import LaneTurnPlanner, DONE_HEADING, FORECAST_FRAMES, \
                                                                          FORECAST_MIN, QUEUE_DIST

TurnDirection = custom.ModelDataV2SP.TurnDirection
State = custom.ModelDataV2ZP.LaneTurnPlan.State
Trigger = custom.ModelDataV2ZP.LaneTurnPlan.Trigger

SPEED_MAX = 8.9  # 20 mph
DESIRES = ModelConstants.DESIRE_PRED_WIDTH
LEFT, RIGHT = TurnDirection.turnLeft, TurnDirection.turnRight


def forecast(turn_left=0., turn_right=0., lane_change_left=0., lane_change_right=0.):
  near = [0.] * DESIRES
  near[log.Desire.turnLeft], near[log.Desire.turnRight] = turn_left, turn_right
  near[log.Desire.laneChangeLeft], near[log.Desire.laneChangeRight] = lane_change_left, lane_change_right
  near[log.Desire.none] = 1. - sum(near)
  return near + [0.] * DESIRES * 3


def step(planner, frames=1, left=False, right=False, v=6., curvature=0., blindspot_left=False, blindspot_right=False,
         lane_changing=False, prediction=None, lead_prob=0., lead_dist=0., speed_max=SPEED_MAX):
  states = []
  for _ in range(frames):
    planner.update(left, right, blindspot_left, blindspot_right, v, curvature, speed_max, lane_changing,
                   forecast() if prediction is None else prediction, lead_prob, lead_dist)
    states.append(planner.state)
  return states


def turn_frames(v, curvature, degrees):
  return math.ceil(degrees / math.degrees(abs(curvature) * v * DT_MDL))


class TestArming:
  def test_off_without_a_blinker(self):
    p = LaneTurnPlanner()
    assert step(p, 5, prediction=forecast(turn_left=0.9, turn_right=0.9)) == [State.off] * 5
    assert p.direction == TurnDirection.none and p.turn_prob == 0.

  def test_blinker_under_the_speed_arms_and_sends_nothing(self):
    p = LaneTurnPlanner()
    assert step(p, 40, left=True) == [State.armed] * 40
    assert p.direction == LEFT and p.trigger == Trigger.none

  @pytest.mark.parametrize("kw", [{"v": SPEED_MAX}, {"blindspot_left": True}])
  def test_not_armed(self, kw):
    p = LaneTurnPlanner()
    assert step(p, 10, left=True, prediction=forecast(turn_left=0.9), **kw) == [State.off] * 10
    assert p.direction == TurnDirection.none

  def test_other_side_blindspot_does_not_block(self):
    p = LaneTurnPlanner()
    assert step(p, left=True, blindspot_right=True) == [State.armed]

  def test_hazards_are_no_blinker(self):
    p = LaneTurnPlanner()
    assert step(p, 5, left=True, right=True, v=0.) == [State.off] * 5


class TestForecast:
  def test_fires_after_the_frames(self):
    p = LaneTurnPlanner()
    states = step(p, FORECAST_FRAMES, right=True, prediction=forecast(turn_right=0.3))
    assert states == [State.armed] * (FORECAST_FRAMES - 1) + [State.fired]
    assert p.trigger == Trigger.forecast and p.direction == RIGHT and p.turn_prob == pytest.approx(0.3)

  def test_a_dip_restarts_the_count(self):
    p = LaneTurnPlanner()
    step(p, FORECAST_FRAMES - 1, right=True, prediction=forecast(turn_right=0.6))
    step(p, right=True, prediction=forecast(turn_right=FORECAST_MIN))
    assert step(p, FORECAST_FRAMES - 1, right=True, prediction=forecast(turn_right=0.6))[-1] == State.armed
    assert step(p, right=True, prediction=forecast(turn_right=0.6)) == [State.fired]

  def test_the_other_sides_turn_does_not_fire(self):
    p = LaneTurnPlanner()
    assert step(p, 20, left=True, prediction=forecast(turn_right=0.9)) == [State.armed] * 20

  def test_a_lane_change_forecast_does_not_fire(self):
    p = LaneTurnPlanner()
    assert step(p, 60, left=True, prediction=forecast(lane_change_left=0.9)) == [State.armed] * 60
    assert p.lane_change_prob == pytest.approx(0.9)

  def test_forecast_seen_above_the_speed_fires_on_arming(self):
    p = LaneTurnPlanner()
    assert step(p, 10, left=True, v=SPEED_MAX + 2., prediction=forecast(turn_left=0.8)) == [State.off] * 10
    assert step(p, left=True, v=SPEED_MAX - 0.1, prediction=forecast(turn_left=0.8)) == [State.fired]

  def test_stays_fired_when_the_forecast_falls(self):
    p = LaneTurnPlanner()
    step(p, FORECAST_FRAMES, left=True, prediction=forecast(turn_left=0.8))
    assert step(p, 50, left=True) == [State.fired] * 50
    assert p.trigger == Trigger.forecast

  def test_a_model_with_no_forecast_never_fires_on_it(self):
    p = LaneTurnPlanner()
    assert step(p, 20, left=True, prediction=[]) == [State.armed] * 20
    assert p.turn_prob == 0.


class TestWaiting:
  def test_fires_stopped_with_nothing_ahead(self):
    p = LaneTurnPlanner()
    assert step(p, left=True, v=0.) == [State.fired]
    assert p.trigger == Trigger.waiting

  def test_a_queue_holds_it(self):
    p = LaneTurnPlanner()
    assert step(p, 30, left=True, v=1., lead_prob=0.9, lead_dist=QUEUE_DIST - 1.) == [State.armed] * 30
    assert step(p, left=True, v=1., lead_prob=0.9, lead_dist=QUEUE_DIST + 1.) == [State.fired]

  def test_an_unlikely_lead_is_no_queue(self):
    p = LaneTurnPlanner()
    assert step(p, left=True, v=1., lead_prob=0.2, lead_dist=5.) == [State.fired]

  def test_a_lane_change_under_way_holds_it(self):
    p = LaneTurnPlanner()
    assert step(p, 30, left=True, v=0., lane_changing=True) == [State.armed] * 30
    assert step(p, left=True, v=0.) == [State.fired]

  def test_the_forecast_fires_in_a_lane_change(self):
    p = LaneTurnPlanner()
    states = step(p, FORECAST_FRAMES, left=True, lane_changing=True, prediction=forecast(turn_left=0.5))
    assert states[-1] == State.fired and p.trigger == Trigger.forecast

  def test_the_forecast_fires_in_a_queue(self):
    p = LaneTurnPlanner()
    states = step(p, FORECAST_FRAMES, left=True, v=1., lead_prob=0.9, lead_dist=5., prediction=forecast(turn_left=0.5))
    assert states[-1] == State.fired and p.trigger == Trigger.forecast


class TestDone:
  @pytest.mark.parametrize("kw, sign", [({"left": True}, -1.), ({"right": True}, 1.)])
  def test_done_once_the_car_has_turned(self, kw, sign):
    p = LaneTurnPlanner()
    step(p, v=0., **kw)
    n = turn_frames(5., 0.1, DONE_HEADING)
    states = step(p, n + 5, v=5., curvature=sign * 0.1, **kw)
    assert states[n - 2] == State.fired and states[n] == State.done
    assert p.heading.gain >= DONE_HEADING

  def test_done_holds_until_the_blinker_goes_off(self):
    p = LaneTurnPlanner()
    step(p, right=True, v=0.)
    step(p, turn_frames(5., 0.1, DONE_HEADING) + 1, right=True, v=5., curvature=0.1)
    # blinker left on down the next road: slow, a forecast, a stop, a second bend
    assert set(step(p, 100, right=True, v=4., prediction=forecast(turn_right=0.9))) == {State.done}
    assert set(step(p, 20, right=True, v=0.)) == {State.done}
    assert set(step(p, 20, right=True, v=SPEED_MAX + 5.)) == {State.done}
    assert step(p, right=False) == [State.off]
    assert step(p, right=True, v=0.) == [State.fired]
    assert p.heading.gain == 0.

  def test_a_turn_the_other_way_is_not_done(self):
    p = LaneTurnPlanner()
    step(p, left=True, v=0.)
    assert set(step(p, 200, left=True, v=5., curvature=0.1)) == {State.fired}

  def test_heading_counts_from_the_lowest_point(self):
    """A swing away before the turn (a wide entry) does not put the latch off."""
    p = LaneTurnPlanner()
    step(p, right=True, v=0.)
    step(p, turn_frames(5., 0.05, 20.), right=True, v=5., curvature=-0.05)
    n = turn_frames(5., 0.1, DONE_HEADING)
    states = step(p, n + 1, right=True, v=5., curvature=0.1)
    assert states[n - 2] == State.fired and states[-1] == State.done

  def test_heading_before_arming_does_not_count(self):
    """A bend toward the blinker's side above the speed is not part of the turn."""
    p = LaneTurnPlanner()
    step(p, turn_frames(15., 0.01, 60.), right=True, v=15., curvature=0.01)
    assert p.heading.gain == 0.
    assert step(p, right=True, v=5.) == [State.armed]

  def test_heading_keeps_counting_while_not_armed(self):
    p = LaneTurnPlanner()
    step(p, right=True, v=0.)
    half = turn_frames(5., 0.1, DONE_HEADING / 2)
    step(p, half, right=True, v=5., curvature=0.1)
    assert step(p, half + 2, right=True, v=5., curvature=0.1, blindspot_right=True)[-1] == State.done

  def test_changing_blinker_starts_over(self):
    p = LaneTurnPlanner()
    step(p, right=True, v=0.)
    step(p, turn_frames(5., 0.1, DONE_HEADING) + 1, right=True, v=5., curvature=0.1)
    assert step(p, left=True, v=5.) == [State.armed]
    assert p.direction == LEFT and p.heading.gain == 0.


class TestDisarm:
  def test_disarming_drops_a_fired_turn(self):
    p = LaneTurnPlanner()
    step(p, FORECAST_FRAMES, left=True, prediction=forecast(turn_left=0.8))
    assert step(p, left=True, blindspot_left=True, prediction=forecast(turn_left=0.8)) == [State.off]
    assert p.trigger == Trigger.none
    assert step(p, left=True, prediction=forecast(turn_left=0.8)) == [State.fired]


class TestLog:
  """The planner is filled in from the messages modeld holds and changes nothing DesireHelper sends."""
  @staticmethod
  def messages(v=5., left=False, prediction=None, lead=(0., 0.)):
    cs = messaging.new_message('carState').carState
    cs.vEgo, cs.leftBlinker = v, left
    model = messaging.new_message('modelV2').modelV2
    model.meta.desirePrediction = forecast() if prediction is None else prediction
    model.init('leadsV3', 1)
    model.leadsV3[0].prob, model.leadsV3[0].x = lead[0], [lead[1]]
    return cs, model, messaging.new_message('modelDataV2SP').modelDataV2SP

  def test_filled_from_messages(self):
    dh = DesireHelper()
    for _ in range(FORECAST_FRAMES):
      cs, model, sp = self.messages(left=True, prediction=forecast(turn_left=0.7, lane_change_left=0.1))
      dh.lane_turn_controller.update_plan(cs, 0., model, sp)
    plan = sp.zoompilot.laneTurn
    assert plan.state == State.fired and plan.trigger == Trigger.forecast and plan.direction == LEFT
    assert plan.turnProb == pytest.approx(0.7) and plan.laneChangeProb == pytest.approx(0.1)

  def test_model_lead_is_the_queue(self):
    dh = DesireHelper()
    cs, model, sp = self.messages(v=0.5, left=True, lead=(0.9, 6.))
    dh.lane_turn_controller.update_plan(cs, 0., model, sp)
    assert sp.zoompilot.laneTurn.state == State.armed

  def test_no_leads_or_forecast_in_the_message(self):
    dh = DesireHelper()
    cs = messaging.new_message('carState').carState
    cs.vEgo, cs.leftBlinker = 0., True
    sp = messaging.new_message('modelDataV2SP').modelDataV2SP
    dh.lane_turn_controller.update_plan(cs, 0., messaging.new_message('modelV2').modelV2, sp)
    assert sp.zoompilot.laneTurn.state == State.fired and sp.zoompilot.laneTurn.trigger == Trigger.waiting

  @pytest.mark.parametrize("state", [log.LaneChangeState.laneChangeStarting, log.LaneChangeState.laneChangeFinishing])
  def test_lane_change_under_way_is_no_wait(self, state):
    dh = DesireHelper()
    dh.lane_change_state = state
    cs, model, sp = self.messages(v=0., left=True)
    dh.lane_turn_controller.update_plan(cs, 0., model, sp)
    assert sp.zoompilot.laneTurn.state == State.armed

  def test_the_drivers_override_is_logged(self):
    Params().put_bool("LaneTurnDesire", True)
    dh = DesireHelper()
    cs, model, sp = self.messages(left=True)
    dh.lane_turn_controller.guard.rejected = LEFT
    dh.lane_turn_controller.update_plan(cs, 0., model, sp)
    assert sp.zoompilot.laneTurn.overridden
    dh.lane_turn_controller.enabled = False
    dh.lane_turn_controller.update_plan(cs, 0., model, sp)
    assert not sp.zoompilot.laneTurn.overridden

  def test_the_desire_sent_is_unchanged(self):
    """Log only: with the desire off nothing is sent, whatever the planner decides."""
    Params().put_bool("LaneTurnDesire", False)
    dh = DesireHelper()
    for _ in range(10):
      cs, model, sp = self.messages(left=True, prediction=forecast(turn_left=0.9))
      dh.lane_turn_controller.update_plan(cs, 0., model, sp)
      dh.update(cs, True, 0.)
    assert sp.zoompilot.laneTurn.state == State.fired
    assert dh.desire == log.Desire.none and dh.lane_turn_direction == TurnDirection.none
