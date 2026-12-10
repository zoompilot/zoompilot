"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Stop Sign Assist: turn the driving model's "rolling stop" into a full stop.

The supercombo model has no explicit stop-sign or stop-line output. What it does
have is a planned trajectory (modelV2.position / modelV2.velocity) learned from
human driving, and at stop signs humans roll through at ~2-4 mph, so the plan
shows a sharp speed *dip* at the point where people slow the most: the stop
line / crosswalk edge. This module:

  1. DETECTS a stop-like dip in the plan (low minimum speed, well below current
     speed, not explained by a stopped lead car or by a tight turn), confirmed
     over several frames.
  2. LATCHES the stop point as an odometer position ("stop at s = 1234.5 m"),
     using the *first* point where the plan reaches its slowest speed, i.e. the
     first line the model wants to slow for, minus a small margin.
  3. REMEMBERS it: while the dip stays visible the estimate is refined; once the
     sign leaves the camera's view (or the model stops caring) the target is
     kept and tracked by dead reckoning with vEgo.
  4. BRAKES to zero at that point with a constant-decel profile, holds a full
     stop, then releases and ignores the same intersection for a short distance.

It only ever adds a braking candidate; the planner still takes the minimum of
all candidates, so leads, cruise and the e2e plan keep working as before.

The core logic is pure python on duck-typed inputs so it can be unit tested
without cereal / acados.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

import numpy as np

PARAM = "StopSignAssist"
PARAMS_PERIOD = 1.0  # s between toggle re-reads

# --- detection ---------------------------------------------------------------
V_EGO_MIN = 2.5            # m/s (~5.6 mph)  below this we're already basically stopped
V_EGO_MAX = 22.0           # m/s (~49 mph)   never trigger at highway speeds
DIP_SPEED_MAX = 3.0        # m/s (~6.7 mph)  plan must slow below this...
DIP_RATIO_MAX = 0.6        # ...and below this fraction of current speed
DIP_T_MIN, DIP_T_MAX = 0.5, 10.0  # s, where in the plan the dip may be (whole horizon)
DIP_X_MIN, DIP_X_MAX = 3.0, 120.0  # m, plausible stop distances
DIP_SLOW_BAND = 0.25       # m/s, "slowest section" = within this of the minimum
TURN_YAW_RATE_MAX = 0.12   # rad/s at the dip; larger means it's a turn, not a stop
LEAD_STOPPED_V = 4.0       # m/s, a lead slower than this near the dip explains it
LEAD_X_MARGIN = 8.0        # m
CONFIRM_FRAMES = 6         # 0.3 s at 20 Hz
CONFIRM_MAX = 12

# --- target tracking ---------------------------------------------------------
STOP_MARGIN_DEFAULT = 1.0  # m, stop this far before the estimated line
REFINE_ALPHA_FAR, REFINE_ALPHA_NEAR = 0.1, 0.5  # low-pass when refining; closer estimates are trusted more
REFINE_NEAR_X, REFINE_FAR_X = 15.0, 70.0
REFINE_MAX_JUMP = 12.0     # m, ignore refinements that disagree more than this
OVERSHOOT_ABORT = 3.0      # m past the target while still moving -> give up
TARGET_MAX_AGE = 30.0      # s, latch expires if we never get there
COOLDOWN_DIST = 20.0       # m after a completed stop with no re-trigger

# --- braking -----------------------------------------------------------------
A_START = 0.5              # m/s^2, begin our own braking once this decel is needed
A_MIN = -2.5               # m/s^2, firmest decel this feature will ask for
STOP_ZONE = 4.0            # m, "at the line"
STOPPED_V = 0.3            # m/s
HOLD_TIME = 2.0            # s full stop before releasing
FINAL_ACCEL = -0.6         # m/s^2 commanded while creeping into the line / holding


class State(IntEnum):
  IDLE = 0
  TRACKING = 1    # latched, approaching
  HOLDING = 2     # stopped at the line
  COOLDOWN = 3    # done, ignore this intersection


@dataclass
class Dip:
  x: float        # m ahead, first point of slowest section
  v: float        # m/s planned speed there


def find_stop_dip(model, v_ego: float, lead=None) -> Dip | None:
  """Return the stop-like dip in the model's plan, or None."""
  if not (V_EGO_MIN <= v_ego <= V_EGO_MAX):
    return None

  t = np.asarray(model.position.t, dtype=float)
  x = np.asarray(model.position.x, dtype=float)
  v = np.asarray(model.velocity.x, dtype=float)
  yaw = np.asarray(model.orientationRate.z, dtype=float)
  n = min(len(t), len(x), len(v), len(yaw))
  if n < 3:
    return None
  t, x, v, yaw = t[:n], x[:n], v[:n], yaw[:n]

  window = (t >= DIP_T_MIN) & (t <= DIP_T_MAX)
  if not window.any():
    return None
  idxs = np.nonzero(window)[0]
  i_min = int(idxs[np.argmin(v[idxs])])
  v_min = float(v[i_min])

  if v_min > DIP_SPEED_MAX or v_min > DIP_RATIO_MAX * v_ego:
    return None

  # first point of the slowest section: the first line the model wants to stop for
  slow = idxs[(v[idxs] <= v_min + DIP_SLOW_BAND) & (idxs <= i_min)]
  i_first = int(slow[0]) if len(slow) else i_min
  # interpolate back to where speed first crosses the band, finer than the 33-pt grid
  if i_first > 0 and v[i_first - 1] > v[i_first]:
    band = v_min + DIP_SLOW_BAND
    frac = np.clip((v[i_first - 1] - band) / (v[i_first - 1] - v[i_first]), 0.0, 1.0)
    x_stop = float(x[i_first - 1] + frac * (x[i_first] - x[i_first - 1]))
  else:
    x_stop = float(x[i_first])

  if not (DIP_X_MIN <= x_stop <= DIP_X_MAX):
    return None

  # a sharp turn at the slowest point is a corner, not a stop
  if abs(float(yaw[i_first])) > TURN_YAW_RATE_MAX:
    return None

  # a stopped/slow lead near the dip explains it; the lead MPC already handles that
  if lead is not None and getattr(lead, 'status', False):
    if lead.dRel < x_stop + LEAD_X_MARGIN and lead.vLead < LEAD_STOPPED_V:
      return None

  return Dip(x=x_stop, v=v_min)


class StopSignAssist:
  def __init__(self, dt: float, stop_margin: float = STOP_MARGIN_DEFAULT, params=None):
    self.dt = dt
    self.stop_margin = stop_margin
    self.params = params
    self.params_frames = max(int(round(PARAMS_PERIOD / dt)), 1)
    self.frame = 0
    self.toggle = params.get_bool(PARAM) if params is not None else False
    self.enabled = False
    self.reset()

  def refresh(self) -> None:
    """Re-read the toggle on its period (one planner frame per call)."""
    self.frame += 1
    if self.params is not None and self.frame % self.params_frames == 0:
      self.toggle = self.params.get_bool(PARAM)

  def fill(self, msg) -> None:
    """Report into LongitudinalPlanZP.stopSign."""
    msg.enabled = bool(self.enabled)
    msg.state = int(self.state)
    msg.active = bool(self.active)
    msg.dipVisible = bool(self.dip_visible)
    msg.distance = float(self.remaining) if self.active else 0.
    msg.aTarget = float(self.a_target)
    msg.shouldStop = bool(self.should_stop)

  def reset(self):
    self.state = State.IDLE
    self.odom = 0.0              # m driven since start (only differences matter)
    self.target_s = 0.0          # odometer position of the stop point
    self.target_age = 0.0
    self.hold_t = 0.0
    self.cooldown_until = 0.0
    self.confirm = 0
    self.dip_visible = False
    self.a_target = 0.0
    self.should_stop = False

  @property
  def active(self) -> bool:
    return self.state in (State.TRACKING, State.HOLDING)

  @property
  def remaining(self) -> float:
    return self.target_s - self.odom

  def _clear(self, cooldown: bool):
    self.state = State.COOLDOWN if cooldown else State.IDLE
    self.cooldown_until = self.odom + COOLDOWN_DIST if cooldown else self.odom
    self.confirm = 0
    self.hold_t = 0.0

  def update(self, enabled: bool, long_active: bool, v_ego: float, standstill: bool,
             gas_pressed: bool, model, lead=None, dt: float | None = None):
    """Run one model frame. Returns (a_target, should_stop) or None when not braking."""
    dt = self.dt if dt is None else dt
    self.enabled = enabled
    self.a_target, self.should_stop = 0.0, False

    if not enabled or not long_active or gas_pressed:
      # driver override / disengaged: forget the stop, they've taken over
      odom = self.odom
      self.reset()
      self.odom = odom
      return None

    self.odom += max(v_ego, 0.0) * dt

    dip = find_stop_dip(model, v_ego, lead)
    self.dip_visible = dip is not None

    # --- detection / latching ---
    if self.state == State.COOLDOWN and self.odom >= self.cooldown_until:
      self.state = State.IDLE

    if self.state == State.IDLE:
      self.confirm = min(self.confirm + 1, CONFIRM_MAX) if dip else max(self.confirm - 2, 0)
      if dip and self.confirm >= CONFIRM_FRAMES:
        self.state = State.TRACKING
        self.target_s = self.odom + dip.x - self.stop_margin
        self.target_age = 0.0

    elif self.state == State.TRACKING:
      self.target_age += dt
      if dip is not None:
        new_s = self.odom + dip.x - self.stop_margin
        if abs(new_s - self.target_s) < REFINE_MAX_JUMP:
          alpha = float(np.interp(dip.x, [REFINE_NEAR_X, REFINE_FAR_X], [REFINE_ALPHA_NEAR, REFINE_ALPHA_FAR]))
          self.target_s += alpha * (new_s - self.target_s)
      # else: sign out of view -> keep the remembered target (dead reckoning)

      if self.remaining < -OVERSHOOT_ABORT and v_ego > STOPPED_V:
        self._clear(cooldown=True)      # missed it; don't slam on in the intersection
        return None
      if self.target_age > TARGET_MAX_AGE:
        self._clear(cooldown=False)
        return None

    # --- braking ---
    if self.state == State.TRACKING:
      d = self.remaining
      stopped = v_ego < STOPPED_V or standstill
      if stopped and d < STOP_ZONE:
        self.state = State.HOLDING
        self.hold_t = 0.0
      else:
        d_eff = max(d, 0.2)
        a_req = v_ego ** 2 / (2.0 * d_eff)
        if d < STOP_ZONE and v_ego < 1.5:
          # creeping up to the line: keep it slow and finish the stop
          self.a_target = min(-a_req, FINAL_ACCEL)
          self.should_stop = v_ego < STOPPED_V or d < 0.3
          return self.a_target, self.should_stop
        if a_req >= A_START:
          self.a_target = float(max(-a_req, A_MIN))
          return self.a_target, False
        return None  # far enough away: let the normal planner slow down first

    if self.state == State.HOLDING:
      self.hold_t += dt
      if self.hold_t >= HOLD_TIME:
        self._clear(cooldown=True)      # full stop done; normal planning resumes
        return None
      self.a_target, self.should_stop = FINAL_ACCEL, True
      return self.a_target, True

    return None
