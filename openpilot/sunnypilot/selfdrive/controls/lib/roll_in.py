"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The last metres of a stop behind a lead, handed from the driving model to the lead MPC.

The planner takes the lowest of the lead MPC, the cruise law and the model's own acceleration, and stops
when any of them says so. Below a walk the model is the lowest: over 39 stops behind a stopped radar
lead (routes 00000185 to 00000204) it ended the stop a median 5.8 m back (p90 8.1 m) while radar_stop
had earned the stock cruise's 4 m on the MPC, which never got to use it.

While leadOne is stopped, has room earned from radar_stop and both sensors still agree on it, the model
may not ask for less than the MPC does and its stop request is not counted, so the car rolls in to the
MPC's stop point. It rolls no faster than ROLL_IN_V, and never off a standstill: once the car is down
to EARN_MIN_SPEED the model has the stop back.

The model keeps the stop whenever it reacts to something new, since it may be braking for what the
radar does not see in the gap:

- its acceleration falls by BRAKE_STEP within BRAKE_STEP_T. Over 74 roll-ins behind a stopped lead (39
  driven by openpilot, 35 by the stock cruise or the driver, which roll in closer than the model would)
  the largest fall in 0.5 s was 0.13 m/s2.
- the point its plan stops at pulls back from the lead by STOP_POINT_STEP. On the same roll-ins it never
  moved 2.5 m (1.5 m once).

Either one releases the roll-in until the car has been back above ROLL_IN_SPEED or the room is gone.

Not engaged yet (ENGAGED): it runs and logs what it would do, and the model keeps every stop. Route
00000207 (2026-12-18, 276 s): after a gas tap at a standstill 5.2 m behind a stopped lead the car held
0.9 m/s for 3 s against a request falling from -0.3 to -1.2 m/s2, until the driver braked 3.1 m out.
Under the radar race the car answers a request about 0.5 m/s2 short for some seconds after it leaves a
standstill (11 race drives: -0.3 gives +0.4, -0.85 gives -0.5; slowing to a stop it tracks), and a roll-in
can start inside that window in stop-and-go traffic. It stays off until that is understood.
"""
import math
from collections import deque

import numpy as np

from opendbc.car import rate_limit
from openpilot.cereal import custom
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.selfdrive.controls.lib.radar_stop import EARN_MIN_SPEED, ROLL_IN_SPEED

ENGAGED = False  # False: log only, the model's request passes through
ROLL_IN_V = 1.0  # m/s the car rolls in at, at most
ROLL_IN_ACCEL = 0.5  # m/s2: the most the speed cap asks either way
RAMP_T = 0.5  # s for the model's request to give way to the MPC's
BRAKE_STEP = 0.3  # m/s2 the model's acceleration may fall within BRAKE_STEP_T
BRAKE_STEP_T = 0.5  # s
STOP_POINT_STEP = 2.5  # m the model's planned stop may pull back from the lead
PLAN_STOP_SPEED = 0.3  # m/s: the model's plan has stopped where its speed is under this


Release = custom.LongitudinalPlanZP.RollIn.Release


def plan_stop_distance(model) -> float | None:
  """How far ahead the model's plan comes to a stop, None if it does not within its horizon."""
  x = model.position.x
  stopped = np.flatnonzero(np.asarray(model.velocity.x) < PLAN_STOP_SPEED)
  if len(stopped) == 0 or stopped[0] >= len(x):
    return None
  return float(x[int(stopped[0])])


class RollIn:
  def __init__(self, dt: float = DT_MDL):
    self.dt = dt
    self.authority = 0.0
    self.release = Release.none
    self.plan_gap = 0.0  # m between the lead and where the model's plan stops, while rolling in
    self.plan_gap_min = math.inf
    self.model_accels: deque[float] = deque(maxlen=round(BRAKE_STEP_T / dt) + 1)

  def update(self, v_ego: float, lead, agreed: bool, room: float, model, a_e2e: float, should_stop_e2e: bool,
             a_mpc: float) -> tuple[float, bool]:
    """The e2e candidate and its stop request, with the lead MPC as their floor while rolling in.
    agreed and room are radar_stop's for leadOne, a_e2e is the candidate built from the model's acceleration."""
    a_model = model.action.desiredAcceleration
    self.model_accels.append(a_model)

    rolling_in = room > 0.0 and v_ego < ROLL_IN_SPEED
    if not rolling_in:
      self.release, self.plan_gap_min = Release.none, math.inf
    if not (rolling_in and agreed and lead.vLead <= EARN_MIN_SPEED and self.release == Release.none):
      # the model has its request back at once
      self.authority, self.plan_gap = 0.0, 0.0
      return a_e2e, should_stop_e2e

    plan_stop = plan_stop_distance(model)
    self.plan_gap = lead.dRel - plan_stop if plan_stop is not None else 0.0
    if plan_stop is not None:
      self.plan_gap_min = min(self.plan_gap_min, self.plan_gap)
    if a_model - max(self.model_accels) < -BRAKE_STEP:
      self.release = Release.modelBrake
    elif plan_stop is not None and self.plan_gap - self.plan_gap_min > STOP_POINT_STEP:
      self.release = Release.stopPoint
    elif v_ego <= EARN_MIN_SPEED:
      self.release = Release.standstill
    if self.release != Release.none:
      self.authority = 0.0
      return a_e2e, should_stop_e2e

    self.authority = rate_limit(1.0, self.authority, 0.0, self.dt / RAMP_T)
    if not ENGAGED:
      return a_e2e, should_stop_e2e
    floor = min(a_mpc, float(np.clip(ROLL_IN_V - v_ego, -ROLL_IN_ACCEL, ROLL_IN_ACCEL)))
    return a_e2e + self.authority * max(0.0, floor - a_e2e), False

  def fill(self, msg) -> None:
    msg.authority = float(self.authority)
    msg.release = self.release
    msg.planGap = float(self.plan_gap)
