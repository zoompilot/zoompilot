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

import math
from dataclasses import dataclass
from enum import IntEnum

import numpy as np

PARAM = "StopSignAssist"
CAMERA_PARAM = "StopSignCamera"     # confirm stop signs with the road cameras (stopsignd) before braking for one
CAMERA_MEMORY = 6.0                  # s a camera sighting confirms a sign stop for (it often sees the sign before the
                                     # model slows for it, and the sign leaves its view near the line)
CAMERA_ARM_D = 30.0                  # m: ...and, driving slowly or waiting, for this much driving since (about 100 ft):
CAMERA_ARM_T = 90.0                  # s at most. A queue for a sign can take a minute, the sign seen on the way in.
QUEUE_LEAD_D = 30.0                  # m: a car stopped this close ahead, the sign just seen: a queue for it
DISTANCE_PARAM = "StopSignDistance"  # whole feet before the line: -3 (creep 3 ft past) to 5
DISTANCE_MIN_FT, DISTANCE_MAX_FT = -3, 5
FT_TO_M = 0.3048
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
LEAD_PULLING_AWAY = 1.0    # m/s faster than us: a car ahead pulling away doesn't explain a slowdown
LEAD_X_MARGIN = 8.0        # m
ROLL_ON_DV = 1.0           # m/s the plan speeds back up after its slowest point: a rolling stop (sign)
LIGHT_STOP_V = 0.5         # m/s, a plan that gets below this and stays there plans a full stop (light)
LINE_X_MIN = 1.0           # m: re-finding the line after a lead leaves, the nearest it may be
ROLL_IN_DV = 0.5           # m/s: ...and the plan must slow into it by at least this (speed up, crawl, pull away)
LEAD_LENGTH = 4.5          # m: a car stopped at the sign has its front bumper about here past its rear (dRel):
                           # roughly the line. Radar's dRel runs from our front bumper, the stop point from the camera,
                           # and a stop at the line puts our front bumper there: the camera-to-bumper offset cancels.
LEAD_STOPPED_V = 1.0       # m/s: a car ahead this slow is stopped at (or queued for) the line
LATE_LEAD_D = 12.0         # m: a car first near the stop once it's closer than this isn't a queue for it (drive
                           # 00000014, 926 s: a crossing car 34 ft ahead, 14 ft from the line, moved the point 36 ft
                           # into the intersection)
LEAD_AT_LINE_V = 0.5       # m/s: ...and marks the line while this slow (not once it's pulling away: ~2 ft more)
LINE_FORWARD_MAX = 12.0    # m: ...and the farthest past the remembered point (two car lengths): a crawl planned for
                           # somewhere further on (a turn across the intersection) mustn't drag the stop into it
LIGHT_LOST_FRAMES = 6      # 0.3 s without the full stop in the plan: the light changed, let go
CONFIRM_FRAMES = 6         # 0.3 s at 20 Hz
CONFIRM_MAX = 12

# --- target tracking ---------------------------------------------------------
STOP_MARGIN_DEFAULT = 0.0  # m before the line (the model's slowest point); the Stop Position setting sets it
REFINE_ALPHA_FAR, REFINE_ALPHA_NEAR = 0.1, 0.5  # low-pass when refining; closer estimates are trusted more
REFINE_NEAR_X, REFINE_FAR_X = 15.0, 70.0
REFINE_MAX_JUMP = 12.0     # m, ignore refinements that disagree more than this
OVERSHOOT_ABORT = 3.0      # m past the target while still moving -> give up
TARGET_MAX_AGE = 30.0      # s of driving (not waiting stopped), latch expires if we never get there
COOLDOWN_DIST = 20.0       # m after a completed stop with no re-trigger
SKIP_PAST = 5.0            # m past a skipped stop's point before stops are looked for again
V_CREEP_GAS = 2.235        # m/s (5 mph): once a stop has slowed the car below this, gas only skips it above it;
                           # under it the driver is creeping up (behind a lead, to see past something)

# --- braking -----------------------------------------------------------------
# Take over from the model's own slowdown this far from the stop point, by the speed it was spotted at:
# 50 ft under 30 mph, 75 ft to 45 mph, 100 ft above. Until then the approach follows the model's curve.
TAKEOVER_BP = [13.41, 20.12]          # m/s (30, 45 mph)
TAKEOVER_D = [15.24, 22.86, 30.48]    # m (50, 75, 100 ft)
A_MIN = -2.5               # m/s^2, firmest decel this feature will ask for
A_LATCH_MAX = 3.0          # m/s^2, a stop first seen too close to make with less than this isn't one to brake for
A_RESUME_MAX = 1.8         # m/s^2, ...and right after the driver's own gas press, this: firm braking they
                           # didn't ask for, the moment they lift off, is the surprise to avoid
STOP_ZONE = 4.0            # m, inside this a car stopped short by something else still counts (STALL_TIME)
STOP_DONE = 0.5            # m, close enough to the stop point to count as stopped at it
STALL_TIME = 3.0           # s stopped short inside the zone (something else holds us) -> count it...
STALL_LEAD_D = 10.0        # m ...unless a car this close ahead is what holds us: then the stop is still at the line
LEAD_YIELD_D = 8.0         # m: a car ahead closer than the stop point plus this is what the car stops for first:
                           # the lead planner's job, this feature waits (2026-12-10 drive 0000000c, 214 s: it held a
                           # car 2 s behind another at a green light)
STOPPED_V = 0.3            # m/s
SETTLED_V = 0.1            # m/s, at the stop point: roll on down to this before handing over to the hold
HOLD_TIME = 2.0            # s full stop before releasing
FINAL_ACCEL = -0.65        # m/s^2 commanded while holding: the tail's own end, so it carries straight in
CREEP_A_MAX = 0.5          # m/s^2, never pull forward harder than this (a slow arrival creeps in)

# The stop is a speed-for-distance curve the car is steered onto, not a decel recomputed from the distance
# left: when the car brakes late or light (the ID.4 answers ~0.35 s late with ~86% of the ask), the error
# builds gradually instead of the needed decel running away to the limit as the distance shrinks.
#   main:  constant A_MAIN down to V_FADE, FADE_D before the stop point
#   tail:  the braking tapers with speed, A_FADE at V_FADE down to A_END at standstill, and carries straight
#          into the hold. It never fades to nothing: a brake eased to zero a few inches out and then grabbed
#          again by the hold is a dip-and-rebound at the stop (seen in replays of the 2026-12-10 drives; the
#          same shape eyezenheim2's stop-line assist settled on: ~1.6 to 0.7 m/s^2 over the last 7 mph)
A_MAIN = 1.2               # m/s^2
V_FADE = 2.7               # m/s (6 mph)
A_FADE = 1.0               # m/s^2 as the tail starts
A_END = 0.65               # m/s^2 at standstill: enough to settle, not creep
_TAIL_K = (A_FADE - A_END) / V_FADE
TRACK_GAIN = 1.0           # 1/s, speed error (at the predicted speed) to accel
V_BEHIND = 0.0             # m/s over the curve: take over as soon as the car reaches it (the model's own
                           # slowdown isn't enough); waiting any longer makes the catch-up firm
TAIL_UNDER = 0.3           # m/s: on the tail and no slower than this under the curve, never brake softer than it
TAIL_SETTLE = 0.3          # m the tail aims past the point: it never brakes softer than itself, so it settles
                           # about this much early, landing on the point
TAIL_FIRM_MAX = (1.25, 1.6)  # x the tail's braking at most when short of room, at standstill / at V_FADE: a few
                             # inches past the point beats a jab at walking pace
# Easing the model's own braking at the stop: the planner takes the firmest of every request, so a model asking
# ~1.2 m/s^2 for the last feet (the 2026-12-10 logs) would otherwise set the end of every stop. While this stop is
# being braked for or held, with no lead at or before it, and it stops at or before the model's own stop point, the
# model's request may be eased toward this feature's, by at most SOFTEN_MAX. A model braking harder than
# SOFTEN_FLOOR is left alone: that's not a stop's ending. Leads (the lead planner) are never touched.
SOFTEN_MAX = 1.0           # m/s^2
SOFTEN_FLOOR = -2.0        # m/s^2
SOFTEN_LEAD_CLEAR = 5.0    # m past the stop point a lead must be beyond
A_JOIN_MAX = 2.3           # m/s^2, the firmest main curve a late join may pick
JOIN_BEHIND = 0.6          # m/s over the picked curve before it's picked again (only ever firmer)
J_BUILD = 1.5              # m/s^3, how fast this feature's braking may firm up...
J_BUILD_LATE = 3.0         # m/s^3 ...on a late join (a firmer curve picked): at 1.5 it takes a second to reach the
                           # braking a late stop needs, a second that ends the stop ~10 ft past the point
J_RELEASE = 3.0            # m/s^3, ...and ease off: never hang on to braking it no longer needs


def tail_accel(v: float) -> float:
  """Braking (positive m/s^2) on the tail at speed v."""
  return A_END + _TAIL_K * min(max(v, 0.0), V_FADE)


def tail_distance(v: float) -> float:
  """Distance to standstill from speed v (<= V_FADE) on the tail: the integral of u / a(u) du."""
  v = min(max(v, 0.0), V_FADE)
  return v / _TAIL_K - A_END / _TAIL_K ** 2 * math.log1p(_TAIL_K * v / A_END)


FADE_D = tail_distance(V_FADE)  # m (~14 ft)
_TAIL_V = np.linspace(0.0, V_FADE, 200)
_TAIL_D = np.array([tail_distance(v) for v in _TAIL_V])


def stop_profile(d: float, a_main: float = A_MAIN) -> tuple[float, float]:
  """Speed to have d meters before the stop point, and the curve's slope dv/dd there. a_main: the main phase's
  decel (A_MAIN, or firmer for a stop joined late)."""
  d = max(d, 0.0)
  if d > FADE_D:
    v = math.sqrt(V_FADE ** 2 + 2.0 * a_main * (d - FADE_D))
    return v, a_main / v
  v = float(np.interp(d, _TAIL_D, _TAIL_V))
  return v, tail_accel(v) / max(v, 0.05)


def margin_from_feet(ft) -> float:
  """Stop Position setting (whole feet before the line) to meters; unset or bad values mean 0."""
  try:
    ft = int(ft)
  except (TypeError, ValueError):
    ft = 0
  return min(max(ft, DISTANCE_MIN_FT), DISTANCE_MAX_FT) * FT_TO_M


class State(IntEnum):
  IDLE = 0
  TRACKING = 1    # latched, approaching
  HOLDING = 2     # stopped at the line
  COOLDOWN = 3    # done, ignore this intersection


class Kind(IntEnum):
  SIGN = 0        # rolling stop in the plan: remembered after the sign leaves view
  LIGHT = 1       # full stop in the plan, or not yet known to be a sign: honored only while the model
                  # still plans the stop, let go the moment it plans to go (the light went green).
                  # Forgetting a sign only costs the model's rolling stop; remembering a green light
                  # would stop the car at it, so anything unproven is a light.


@dataclass
class Dip:
  x: float        # m ahead, first point of slowest section
  v: float        # m/s planned speed there
  kind: int | None  # Kind.SIGN: a rolling stop the plan pulls away from; Kind.LIGHT: a full stop;
                    # None: can't tell yet (the slowest point is at the end of the plan's 10 s)


def lead_present(lead) -> bool:
  """radarState.leadOne is there. Read `present` (develop renamed `status` to it): a missing field read through
  getattr comes back False, which hid every lead from this feature (drive 00000011)."""
  return lead is not None and bool(lead.present)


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

  # a car ahead near the slowdown, not pulling away, explains it: the lead planner's job. (Drive 0000000f: ~20
  # slowdowns in freeway stop-and-go, leads at 5-15 mph, taken for signs; only stopped leads were ruled out.)
  if lead_present(lead):
    if lead.dRel < x_stop + LEAD_X_MARGIN and lead.vLead < v_ego + LEAD_PULLING_AWAY:
      return None

  if v_min < LIGHT_STOP_V:
    kind = Kind.LIGHT
  elif i_min < n - 2 and v[i_min:].max() > v_min + ROLL_ON_DV:
    kind = Kind.SIGN
  else:
    kind = None
  return Dip(x=x_stop, v=v_min, kind=kind)


def find_line_after_lead(model) -> float | None:
  """At any speed, a stop sign's crawl in the plan once the car ahead has gone: the plan's slowest point under
  DIP_SPEED_MAX that it then pulls away from. Returns metres ahead, or None. (find_stop_dip needs the car moving
  above V_EGO_MIN and slowing relative to it; behind a car that just left a stop sign it's crawling or stopped.)"""
  x = np.asarray(model.position.x, dtype=float)
  v = np.asarray(model.velocity.x, dtype=float)
  n = min(len(x), len(v))
  if n < 3:
    return None
  x, v = x[:n], v[:n]
  ahead = np.nonzero(x >= LINE_X_MIN)[0]
  if not len(ahead):
    return None
  i_min = int(ahead[np.argmin(v[ahead])])
  v_min = float(v[i_min])
  if v_min > DIP_SPEED_MAX or i_min >= n - 2 or v[i_min:].max() < v_min + ROLL_ON_DV:
    return None
  if v[:i_min + 1].max() < v_min + ROLL_IN_DV:
    return None  # it has to slow into it: a plan that only pulls away from here has no line in it
  slow = ahead[(v[ahead] <= v_min + DIP_SLOW_BAND) & (ahead <= i_min)]
  return float(x[int(slow[0]) if len(slow) else i_min])


def plan_holds_stop(model) -> bool:
  """The plan brings the car to a stop and keeps it there, at any speed including standstill: a red
  light (or anything else the model is stopping for). False once it plans to go."""
  v = np.asarray(model.velocity.x, dtype=float)
  if len(v) < 2:
    return False
  return bool(v.min() < LIGHT_STOP_V and v[-1] < LIGHT_STOP_V + ROLL_ON_DV)


def takeover_distance(v_spotted: float) -> float:
  """How far from the stop point braking takes over, by the speed the stop was spotted at."""
  if v_spotted < TAKEOVER_BP[0]:
    return TAKEOVER_D[0]
  if v_spotted < TAKEOVER_BP[1]:
    return TAKEOVER_D[1]
  return TAKEOVER_D[2]


class StopSignAssist:
  def __init__(self, dt: float, stop_margin: float = STOP_MARGIN_DEFAULT, params=None, lag: float = 0.35):
    self.dt = dt
    self.lag = lag                 # s the car's accel trails the command (CP.longitudinalActuatorDelay)
    self.stop_margin = stop_margin
    self.params = params
    self.params_frames = max(int(round(PARAMS_PERIOD / dt)), 1)
    self.frame = 0
    self.toggle = False
    self.camera_required = False   # Confirm Stop Signs (StopSignCamera)
    self._read_params()
    self.enabled = False
    self.clock = 0.0               # s, this feature's own time (update calls x dt)
    self.camera_seen_t = -1e9      # when stopsignd last confirmed a stop sign
    self.camera_seen_odom = -1e9   # ...and where
    self.queue_frames = 0          # frames a queue for a seen sign has been ahead
    self.reset()

  def refresh(self) -> None:
    """Re-read the toggle on its period (one planner frame per call)."""
    self.frame += 1
    if self.frame % self.params_frames == 0:
      self._read_params()

  def _read_params(self) -> None:
    if self.params is None:
      return
    self.toggle = self.params.get_bool(PARAM)
    self.camera_required = self.params.get_bool(CAMERA_PARAM)
    self.stop_margin = margin_from_feet(self.params.get(DISTANCE_PARAM, return_default=True))

  def fill(self, msg) -> None:
    """Report into LongitudinalPlanZP.stopSign."""
    msg.enabled = bool(self.enabled)
    msg.state = int(self.state)
    msg.active = bool(self.active)
    msg.dipVisible = bool(self.dip_visible)
    msg.distance = float(self.remaining) if self.active else 0.
    msg.aTarget = float(self.a_target)
    msg.shouldStop = bool(self.should_stop)
    msg.kind = int(self.kind)
    msg.softening = bool(self.soften_ok)
    msg.cameraConfirmed = bool(self.camera_confirmed)
    msg.cameraSeen = bool(self.camera_recent())

  def reset(self):
    self.state = State.IDLE
    self.odom = 0.0              # m driven since start (only differences matter)
    self.target_s = 0.0          # odometer position of the stop point
    self.target_age = 0.0
    self.hold_t = 0.0
    self.stall_t = 0.0
    self.a_prev = None             # last frame's accel when this feature was braking, for the jerk limit
    self.braking = False           # main braking engaged for this stop
    self.a_main = A_MAIN           # this stop's main-curve decel: A_MAIN, or firmer when joined late
    self.lead_tainted = False      # a car ahead near the stop point: the remembered point may be its bumper
    self.sign_crawl = False        # the plan showed a sign's crawl for this stop (awaiting the cameras, maybe)
    self.tainted_s = 0.0           # the remembered point when a lead was first seen near it
    self.lead_line_s = None        # where the line looked to be from a car stopped at it (its front bumper)
    self.kind = Kind.SIGN
    self.v_spotted = 0.0           # m/s when the stop was latched: picks the takeover distance
    self.light_lost = 0            # frames a light's full stop has been missing from the plan
    self.proven = False            # seen as a sign's rolling stop or a full stop: only then does it brake
    self.cooldown_until = 0.0
    self.overriding = False        # the driver's foot is on the gas (zoompilot long paused, still engaged)
    self.soften_ok = False         # this frame, the model's braking may be eased toward this feature's
    self.camera_ok = False         # this stop's sign has been confirmed by the cameras
    self.slowed = False            # this stop has had the car under V_CREEP_GAS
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

  def _skip(self):
    """The driver decided this stop: ignore it until the car is past it, then look for the next one."""
    until = max(self.target_s + SKIP_PAST, self.odom + COOLDOWN_DIST)
    self._clear(cooldown=True)
    self.cooldown_until = until
    self.a_prev = None

  def _queue_ahead(self, v_ego: float, lead) -> bool:
    return (self.camera_required and self.camera_recent() and v_ego <= V_EGO_MAX and lead_present(lead)
            and lead.dRel < QUEUE_LEAD_D and lead.vLead < LEAD_STOPPED_V)

  def _latch_queue(self, lead) -> None:
    self.state = State.TRACKING
    self.lead_line_s = self.odom + lead.dRel + LEAD_LENGTH
    self.target_s = self.lead_line_s - self.stop_margin
    self.tainted_s = self.target_s
    self.lead_tainted = True
    self.kind, self.proven, self.sign_crawl, self.camera_ok = Kind.SIGN, True, True, True
    self.target_age = self.stall_t = 0.0
    self.braking, self.slowed = False, False
    self.a_main = A_MAIN
    self.v_spotted = 0.0
    self.light_lost = 0
    self.queue_frames = 0

  def _required_decel(self, v_ego: float) -> float:
    return v_ego ** 2 / (2.0 * max(self.remaining - v_ego * self.lag, 0.1))

  def _limit_jerk(self, a: float, dt: float) -> float:
    """Ease into and out of this feature's braking. The first frame it brakes takes the value as is:
    the planner's minimum already holds the car at whatever the other candidates ask."""
    if self.a_prev is not None:
      j_build = J_BUILD_LATE if self.a_main > A_MAIN else J_BUILD
      a = float(np.clip(a, self.a_prev - j_build * dt, self.a_prev + J_RELEASE * dt))
    self.a_prev = a
    return a

  def update(self, enabled: bool, long_active: bool, v_ego: float, standstill: bool,
             gas_pressed: bool, model, lead=None, dt: float | None = None, a_ego: float = 0.0,
             engaged: bool = True):
    """Run one model frame. Returns (a_target, should_stop) or None when not braking.
    engaged: zoompilot is on. long_active: its longitudinal control is acting (not while the driver's
    foot is on the gas)."""
    dt = self.dt if dt is None else dt
    self.enabled = enabled
    self.a_target, self.should_stop = 0.0, False
    self.soften_ok = False
    self.clock += dt
    out = self._update(enabled, long_active, v_ego, standstill, gas_pressed, model, lead, dt, a_ego, engaged)
    if out is not None and self.state in (State.TRACKING, State.HOLDING) and (self.braking or self.state == State.HOLDING):
      lead_before = lead_present(lead) and lead.dRel < self.remaining + SOFTEN_LEAD_CLEAR
      at_or_before_model = self.kind == Kind.SIGN or self.stop_margin >= 0.0
      self.soften_ok = not lead_before and at_or_before_model
    return out

  def camera_recent(self) -> bool:
    """stopsignd saw a stop sign just now, or within the last CAMERA_ARM_D of driving (waiting in a queue for it
    doesn't use it up)."""
    since = self.clock - self.camera_seen_t
    return since <= CAMERA_MEMORY or (since <= CAMERA_ARM_T and self.odom - self.camera_seen_odom <= CAMERA_ARM_D)

  def camera_confirmed_now(self) -> bool:
    return self.camera_ok or self.camera_recent()

  def camera_saw_sign(self) -> None:
    """stopsignd confirmed a stop sign in view. Not while holding at a stop or just past one: that's the sign this
    stop was for, still in view, and must not arm a queue at the next car ahead."""
    if self.state in (State.HOLDING, State.COOLDOWN):
      return
    self.camera_seen_t, self.camera_seen_odom = self.clock, self.odom

  @property
  def camera_confirmed(self) -> bool:
    """A sign stop may be braked for: Confirm Stop Signs is off, or the cameras saw the sign (for this stop)."""
    return not self.camera_required or self.camera_ok

  def soften_model(self, a_model: float, should_stop_model: bool) -> tuple[float, bool]:
    """The model's (e2e) request, eased toward this stop's own while soften_ok (see SOFTEN_MAX)."""
    if not self.soften_ok or a_model < SOFTEN_FLOOR:
      return a_model, should_stop_model
    return max(a_model, min(self.a_target, a_model + SOFTEN_MAX)), self.should_stop

  def _detect(self, v_ego, model, lead):
    """The plan's stop and, while nothing is tracked, latching onto one. Returns the dip (or None)."""
    dip = find_stop_dip(model, v_ego, lead)
    if dip is None and self.state == State.IDLE and self.camera_required and self.camera_recent():
      # the cameras saw a stop sign: a slowdown a car ahead explains may be a queue for it. Remember it (its point
      # marked as maybe that car's bumper); it waits behind the car and finds the line once it's gone.
      dip = find_stop_dip(model, v_ego, None)
    self.dip_visible = dip is not None

    if self.state == State.COOLDOWN and self.odom >= self.cooldown_until:
      self.state = State.IDLE

    if self.state == State.IDLE:
      self.confirm = min(self.confirm + 1, CONFIRM_MAX) if dip else max(self.confirm - 2, 0)
      d_stop = dip.x - self.stop_margin - v_ego * self.lag if dip else 0.0
      if dip and v_ego ** 2 / (2.0 * max(d_stop, 0.1)) > A_LATCH_MAX:
        self.confirm = 0  # first seen too close to stop for comfortably: leave it to the model
      elif dip and self.confirm >= CONFIRM_FRAMES:
        self.state = State.TRACKING
        self.target_s = self.odom + dip.x - self.stop_margin
        self.target_age = 0.0
        self.stall_t = 0.0
        self.braking = False
        self.a_main = A_MAIN
        self.lead_tainted = lead_present(lead) and lead.dRel < dip.x + LEAD_YIELD_D
        self.tainted_s = self.target_s
        self.lead_line_s = None
        sign_ok = not self.camera_required or self.camera_confirmed_now()
        self.sign_crawl = dip.kind == Kind.SIGN
        self.kind = Kind.SIGN if dip.kind == Kind.SIGN and sign_ok else Kind.LIGHT
        self.v_spotted = v_ego
        self.light_lost = 0
        # proven: a full stop planned (a light), or a sign's crawl (with Confirm Stop Signs, once the cameras saw it).
        # An unconfirmed crawl (a driveway) is watched, never braked for.
        self.proven = dip.kind == Kind.LIGHT or (dip.kind == Kind.SIGN and sign_ok)
        self.slowed = False
        self.camera_ok = self.camera_recent()  # seen just before it latched counts

      # Behind a stopped car, the sign just seen: a queue for it. The car is too slow for the plan's dip (or that
      # car explains it), and waiting outlasts the sighting, so the stop is remembered now: at that car's front
      # bumper, about the line. It waits behind it and pulls up to the line once it's gone.
      # (2026-12-10: behind a lead, a stop sign skipped entirely.)
      self.queue_frames = self.queue_frames + 1 if self._queue_ahead(v_ego, lead) else 0
      if self.state == State.IDLE and self.queue_frames >= CONFIRM_FRAMES:
        self._latch_queue(lead)

    return dip

  def _update(self, enabled, long_active, v_ego, standstill, gas_pressed, model, lead, dt, a_ego, engaged):

    if not enabled or not engaged:
      # disengaged (brake, cancel) or the feature off: forget the stop
      odom = self.odom
      self.reset()
      self.odom = odom
      return None

    self.odom += max(v_ego, 0.0) * dt

    if self.state in (State.TRACKING, State.HOLDING) and v_ego < V_CREEP_GAS:
      self.slowed = True

    overriding = gas_pressed or not long_active
    if self.overriding and not overriding:  # the foot just came off
      self.overriding = False
      if self.state == State.HOLDING:
        # crept on from the hold: bring it to a stop again (at the line, or here if past it), then hold
        self.state, self.braking, self.hold_t = State.TRACKING, True, 0.0
      # after a catch-up (not a creep): a stop now too close to make gently is the driver's, not a hard
      # brake to spring
      if self.state == State.TRACKING and not self.slowed and self._required_decel(v_ego) > A_RESUME_MAX:
        self._skip()
        return None

    # --- detection / latching ---
    tracking = self.state == State.TRACKING
    dip = self._detect(v_ego, model, lead)
    if tracking:  # (a stop latched this frame is tracked from the next)
      if v_ego > STOPPED_V:
        self.target_age += dt  # waiting in a queue for the stop doesn't age it
      if dip is not None:
        new_s = self.odom + dip.x - self.stop_margin
        if abs(new_s - self.target_s) < REFINE_MAX_JUMP:
          alpha = float(np.interp(dip.x, [REFINE_NEAR_X, REFINE_FAR_X], [REFINE_ALPHA_NEAR, REFINE_ALPHA_FAR]))
          self.target_s += alpha * (new_s - self.target_s)
        if dip.kind == Kind.SIGN and (not self.camera_required or self.camera_confirmed_now()):
          # once a rolling stop shows, it's a sign for good. With Confirm Stop Signs, only once the cameras have seen
          # the sign: a light the model first plans a full stop for, then a crawl (drive 0000000f, 607 s), stays a
          # light and keeps its tail, rather than becoming a sign the cameras never confirm.
          self.kind = Kind.SIGN
        self.sign_crawl = self.sign_crawl or dip.kind == Kind.SIGN
        self.proven = self.proven or dip.kind == Kind.LIGHT
      # else: sign out of view -> keep the remembered target (dead reckoning)
      self.camera_ok = self.camera_ok or self.camera_recent()
      if self.sign_crawl and (not self.camera_required or self.camera_ok):
        # a sign's crawl, confirmed: often the cameras' sighting comes after the crawl has left the plan
        self.kind, self.proven = Kind.SIGN, True
      if self.kind == Kind.LIGHT and self._queue_ahead(v_ego, lead):
        # a full stop planned behind a stopped car, the sign just seen: a queue for that sign, not a light. Kept
        # when the car ahead goes (a light would be let go: the model plans to go).
        self.kind, self.proven, self.sign_crawl, self.camera_ok = Kind.SIGN, True, True, True

      # A car ahead near the stop: the model slows for it, so the point may be its rear bumper, not the line
      # (drive 0000000c, 371 s: stopped a car length back once the car at the sign had gone). Once it's gone,
      # the line the model shows moves the point forward (never back).
      lead_near = lead_present(lead) and lead.dRel < self.remaining + LEAD_YIELD_D
      if lead_near and not self.lead_tainted and self.remaining > LATE_LEAD_D:
        self.lead_tainted, self.tainted_s = True, self.target_s
      if lead_near and self.lead_tainted:
        if -LEAD_AT_LINE_V < lead.vLead < LEAD_AT_LINE_V:  # stopped at (or queued for) the line: its front bumper is about the line
          self.lead_line_s = max(self.lead_line_s or -1e9, self.odom + lead.dRel + LEAD_LENGTH)
          if self.kind == Kind.SIGN:
            # the line is at least there: a point behind it is that car's bumper, and stopping at it isn't the stop
            # (it would count as done, then follow the car through the sign)
            self.target_s = max(self.target_s, self.lead_line_s - self.stop_margin)
      elif self.lead_tainted and self.kind == Kind.SIGN:
        # a car that stopped there is evidence of where the line is (a longer queue moves it on, car by car);
        # the plan's crawl is a guess, held to two car lengths past the remembered point
        found = []
        if self.lead_line_s is not None:
          found.append(self.lead_line_s - self.stop_margin)
        line_x = find_line_after_lead(model)
        if line_x is not None:
          found.append(min(self.odom + line_x - self.stop_margin, self.tainted_s + LINE_FORWARD_MAX))
        if found:
          self.target_s = max(self.target_s, *found)

      if self.kind == Kind.LIGHT and (self.proven or not self.sign_crawl):
        # a light is only honored while the model still plans to stop for it: never remembered. (A sign's crawl
        # awaiting the cameras is kept: it's never braked for until they confirm it, and they often do after the
        # crawl has left the plan.)
        holds = plan_holds_stop(model)
        self.proven = self.proven or holds
        still_stopping = dip is not None or holds
        self.light_lost = 0 if still_stopping else self.light_lost + 1
        if self.light_lost >= LIGHT_LOST_FRAMES:
          self._clear(cooldown=False)
          self.a_prev = None
          return None

      if self.remaining < -OVERSHOOT_ABORT and v_ego > STOPPED_V:
        self._clear(cooldown=True)      # missed it; don't slam on in the intersection
        return None
      if self.target_age > TARGET_MAX_AGE:
        self._clear(cooldown=False)
        return None

    if overriding:
      # (after detection and tracking: a stop the model is slowing for when the driver presses, a catch-up as the
      # model slows early, is still found and remembered once the sign leaves its view. Nothing's braked till the
      # foot's off, then not if it's too close to make gently. Drive 00000013, 402 s: pressed while the model
      # slowed, nothing latched, the sign left the plan, rolled through it.)
      # The driver is on the gas. Once the stop has slowed the car under 5 mph, pressing is creeping up
      # (behind a lead, to see past something) unless it takes the car back over 5 mph: that's going.
      # Before then, a press while this stop is being braked for is a decision about the stop: skip it
      # until past it. Earlier still it's a catch-up (a gap the model left, a slow model): keep the stop
      # remembered and do nothing until the foot comes off.
      if self.state in (State.TRACKING, State.HOLDING):
        if self.slowed:
          if v_ego > V_CREEP_GAS:
            self._skip()
        elif self.state == State.HOLDING or self.braking:
          self._skip()
      self.overriding = True
      self.a_prev = None
      return None

    # --- braking ---
    if self.state == State.TRACKING:
      d = self.remaining
      stopped = v_ego < STOPPED_V or standstill
      settled = v_ego < SETTLED_V or standstill
      lead_close = lead_present(lead) and lead.dRel < STALL_LEAD_D
      self.stall_t = self.stall_t + dt if stopped and d < STOP_ZONE and not lead_close else 0.0
      if not self.proven or (self.kind == Kind.SIGN and not self.camera_confirmed):
        # a slowdown not yet shown to be a stop, or (Confirm Stop Signs on) a sign the cameras haven't seen:
        # watch it, never brake or hold for it. The model's own rolling stop stands.
        self.a_prev = None
        return None
      if (settled and d < STOP_DONE) or (stopped and self.stall_t >= STALL_TIME):
        self.state = State.HOLDING
        self.hold_t = 0.0
      else:
        # steer onto the stop curve from where the car will be once this command lands
        v_pred = max(v_ego + a_ego * self.lag, 0.0)
        d_pred = d - v_ego * self.lag
        v_ref, slope = stop_profile(d_pred)
        # (a car first seen once the stop is close isn't queued at it: crossing traffic, or one that pulled out past
        # the line. Only one before the point itself is stopped for first; the lead planner has the rest.)
        lead_first = lead_present(lead) and lead.dRel < d + (LEAD_YIELD_D if self.lead_tainted else 0.0)
        if lead_first:
          self.a_prev = None
          return None  # a car ahead before the stop: the lead planner stops for it; this waits until it's gone
        if self.kind == Kind.LIGHT:
          # the model stops for lights itself (drive 0000000c: adding this curve on top at 28 mph surged its
          # braking 1.3-1.8 m/s^2 and back). Here only the tail: where the car ends up and how it settles.
          self.braking = self.braking or d <= FADE_D
        else:
          # The model drives the approach; this takes over only once the car is faster than the stop curve allows,
          # allowing for the braking still building up (A_MAIN / J_BUILD) once it starts. With the model slowing
          # normally that's the last few feet, where it would roll through at ~4 mph; when it stops slowing (the
          # sign out of view) the car meets the curve sooner. (Fixed 50/75/100 ft takeovers braked on this curve
          # while the model's own was still fine: slowing a touch early.)
          v_meet, _ = stop_profile(d_pred - 0.5 * v_ego * A_MAIN / J_BUILD)
          self.braking = self.braking or v_pred > v_meet + V_BEHIND
        if not self.braking:
          self.a_prev = None
          return None  # the model's own slowdown is doing it: follow its curve
        if d_pred > FADE_D and v_pred > stop_profile(d_pred, self.a_main)[0] + (0.0 if self.a_main == A_MAIN else JOIN_BEHIND):
          # over the curve (joined late, or the car well behind it): pick the curve that makes the stop from here
          # and follow that. Feedback chasing the gentle curve from 3 m/s over it (drive 0000000c, 109 ft out at
          # 26 mph) asked the 2.5 limit for 3 s, then eased off as the car fell under it.
          need = (v_pred ** 2 - V_FADE ** 2) / (2.0 * max(d_pred - FADE_D, 0.5))
          self.a_main = float(np.clip(need, self.a_main, A_JOIN_MAX))
        v_ref, slope = stop_profile(d_pred, self.a_main)
        if d <= FADE_D and v_ego >= stop_profile(d)[0] - TAIL_UNDER:
          # on the tail: its braking for this speed, firmer in proportion if short of room (from where the car
          # will be once this lands), never softer. Speed feedback here chases a curve that drops steeply in the
          # last inches into a jab; letting go would roll the last inches and get grabbed again by the hold.
          short = tail_distance(v_pred) / max(d_pred + TAIL_SETTLE, 0.05)
          firm_max = float(np.interp(v_ego, [0.0, V_FADE], TAIL_FIRM_MAX))
          a = -tail_accel(v_ego) * float(np.clip(short, 1.0, firm_max))
        else:
          a = -slope * v_pred + TRACK_GAIN * (v_ref - v_pred)  # along the curve, plus feedback
        if self.a_prev is None:
          self.a_prev = min(a_ego, 0.0)  # take over from what the car is doing, then build at J_BUILD
        self.a_target = self._limit_jerk(float(np.clip(a, A_MIN, CREEP_A_MAX)), dt)
        self.should_stop = d < STOP_DONE and settled
        return self.a_target, self.should_stop

    if self.state == State.HOLDING:
      self.hold_t += dt
      if self.hold_t >= HOLD_TIME:
        self._clear(cooldown=True)      # full stop done; normal planning resumes
        self.a_prev = None
        return None
      self.a_target, self.should_stop = self._limit_jerk(FINAL_ACCEL, dt), True  # ease into the hold
      return self.a_target, True

    return None
