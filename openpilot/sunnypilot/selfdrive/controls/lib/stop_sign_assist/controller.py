"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Stop Sign Assist: turn the driving model's rolling stop at a stop sign into a full stop at the line.

The driving model has no stop-sign or stop-line output. What it has is a planned trajectory (modelV2.position /
modelV2.velocity, 33 points over 10 s) learned from human driving, and at stop signs people roll through at
2-4 mph, so the plan shows a speed *dip* where they slow the most: about the stop line. Everything here is
inferred from that plan, the radar's lead car and the car's own speed. Nothing is added to the model.

  1. DETECT  find_stop_dip(): a dip in the plan well under the current speed, not explained by a car ahead
             (that's the lead planner's job) or a tight turn. Its shape says what it is: the plan pulls away
             afterwards (a rolling stop: a SIGN) or stays stopped (a full stop: a LIGHT).
  2. LATCH   after CONFIRM_FRAMES, the stop point is stored as an odometer position: the first point of the
             plan's slowest section, less the driver's Stop Position setting (-3..+5 ft).
  3. TRACK   while the dip is in view the point is refined; once the sign leaves view a SIGN is kept by dead
             reckoning (odometer from vEgo). A LIGHT is only honored while the model still plans to stop for
             it, so a light that turns green is let go. Behind a car at a sign, the point is moved up to the
             line once that car leaves (lead_tainted / lead_line_s / find_line_after_lead).
  4. BRAKE   the model drives the approach. This takes over only once the car is faster than a
             speed-for-distance curve allows (stop_profile: A_MAIN to V_FADE, then a tapered tail that ends
             firm, at A_END, and carries straight into the hold), steering onto it from where the car will be
             once the command lands (the actuator lag). A stop joined late picks a firmer curve. Braking firms
             and eases at limited jerk.
  5. HOLD    a full stop for HOLD_TIME, then normal planning resumes, and this intersection is ignored for
             COOLDOWN_DIST.

The driver decides. The gas pressed before braking starts is a catch-up (the stop is kept). Pressed while
braking or holding, it skips the stop. Under 5 mph after slowing for the stop it's a creep (kept) unless it
takes the car back over 5 mph. A brake or cancel disengages, and the stop is forgotten.

It adds a braking candidate. The planner still takes the minimum of all of them, so cruise and the e2e plan keep
working as before and a car ahead always wins. Two narrow exceptions: at a stop's end with nothing ahead, it may
ease the model's own braking toward its own by at most SOFTEN_MAX (soften_model), so the model's firm last-feet
braking doesn't set the end of every stop; and in a slow queue it shortens the lead planner's standstill gap by up
to QUEUE_GAP_SHORTEN (gap_shorten, read by LongitudinalMpc).

The logic is pure python on duck-typed inputs, so it's unit tested without cereal or acados. See README.md for
how it got here: what was tried, and why it was kept or dropped.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from enum import IntEnum
from typing import Any, TypeGuard

import numpy as np

PARAM = "StopSignAssist"
QUEUE_PARAM = "StopSignQueueGap"  # the queue gap (QUEUE_GAP_SHORTEN); a change applies only at a standstill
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
# --- queues: a closer gap behind a stopped car --------------------------------
# openpilot's lead planner stops ~4 m (13 ft) behind a stopped car (STOP_DISTANCE in the MPC, measured by radar).
# In a queue that leaves a gap people find unnaturally large. Under QUEUE_CLOSE_V, behind a car that's stopped or
# creeping, the lead planner is shown that car QUEUE_GAP_SHORTEN further on, for about 8 ft (2.5 m) to it.
# It only closes while moving (never creeps forward from a stop to close it) and eases in and out at QUEUE_GAP_RATE.
# openpilot's forward-collision check keeps the true distance. Where radar_stop has already earned a closer stop behind
# that car (Mazda), the MPC takes the larger of the two, never both.
QUEUE_CLOSE_V = 4.0        # m/s (9 mph): the top of a stop-sign queue's stop-and-go (drive 0000001b: 8.3 mph)
QUEUE_LEAD_V = 2.0         # m/s: the car ahead is stopped or creeping
QUEUE_LEAD_D = 15.0        # m: ...and this close
QUEUE_GAP_SHORTEN = 2.0    # m (the MPC settles ~80% of it in: ~4 m becomes ~2.5 m, about 8 ft)
QUEUE_GAP_RATE = 0.5       # m/s

SIGN_FORWARD = 1.83        # m (6 ft): a sign's stop ends this far past the plan's slowest point, which sits about
                           # that far before the line (2026-12-11: at -3 ft the car was barely up to the line with no
                           # offset, and still with 3 ft, drive 0000001c). Not for lights: the model's own stop there
                           # is its own.
# A line marked by the car ahead (its front bumper where it stopped), when the plan doesn't show the line itself, gets
# SIGN_FORWARD too: cars run longer than LEAD_LENGTH (minivans, SUVs ~5 m) and people stop short of the line (drive
# 0000001b, 1391 s: ~5 ft short at 0 ft).
LINE_FORWARD_MAX = 12.0    # m: ...and the farthest past the remembered point (two car lengths): a crawl planned for
                           # somewhere further on (a turn across the intersection) mustn't drag the stop into it
LIGHT_LOST_FRAMES = 6      # 0.3 s without the full stop in the plan: the light changed, let go
CONFIRM_FRAMES = 6         # 0.3 s at 20 Hz
CONFIRM_MAX = 12

# --- target tracking ---------------------------------------------------------
STOP_MARGIN_DEFAULT = 0.0  # m before the line (the model's slowest point); the Stop Position setting sets it
REFINE_ALPHA_FAR, REFINE_ALPHA_NEAR = 0.1, 0.1  # per-frame low-pass when refining (~0.5 s). Near estimates were trusted
                           # at 0.5, which passed the estimate's frame-to-frame jitter straight into the braking ask
                           # (pulses at the end of most stops, drives 00000044/45); replayed, 0.1 halves them to thirds
                           # and lands as close
REFINE_NEAR_X, REFINE_FAR_X = 15.0, 70.0
REFINE_MAX_JUMP = 12.0     # m, ignore refinements that disagree more than this
# Once a sign's stop is being braked for, the point may still move on freely, but closer only as far as a curve of
# A_REFINE still reaches from where the car will be. The model's estimate typically pulls back 1-3 m in the last
# 20 m (drives 0000001c/1d); followed all the way it picked curves to A_JOIN_MAX (-2.5 m/s^2 asked), a grab. Held to
# the gentle A_MAIN curve instead (drive 00000044) only the moves on stuck: the point ratcheted 5-15 m on with the
# estimate's noise and stops ran over the line.
A_REFINE = 1.6             # m/s^2
OVERSHOOT_ABORT = 3.0      # m past the target while still moving -> give up
TARGET_MAX_AGE = 30.0      # s of driving (not waiting stopped), latch expires if we never get there
COOLDOWN_DIST = 20.0       # m after a completed stop with no re-trigger
SKIP_PAST = 5.0            # m past a skipped stop's point before stops are looked for again
V_CREEP_GAS = 2.235        # m/s (5 mph): once a stop has slowed the car below this, gas only skips it above it;
                           # under it the driver is creeping up (behind a lead, to see past something)

# --- braking -----------------------------------------------------------------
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
LEAD_YIELD_V = 2.0         # m/s: ...when it's stopped or creeping (a queue). A car driving on through the
                           # intersection isn't waited for: the lead planner only follows it (drive 0000001a,
                           # 210 s: a car turning ahead at a red light, waited for, and the car rolled toward the red)
STOPPED_V = 0.3            # m/s
SETTLED_V = 0.1            # m/s, at the stop point: roll on down to this before handing over to the hold
HOLD_TIME = 2.0            # s full stop before releasing
# A sign's full stop ends after HOLD_MIN once the plan pulls away (LIGHT_LOST_FRAMES in a row), not HOLD_TIME. A light
# about to change can plan a rolling stop and be taken for a sign: held 2 s after it turned green (drive 0000001d,
# 388 s and 511 s). A real sign's stop is still a full stop; a plan that keeps the car stopped holds the full 2 s.
HOLD_MIN = 0.5             # s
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
REQ_CREEP = (0.1, 0.25)    # m/s^2: needing less braking than this to stop at the point, a slow car is crept in instead
ROLLING_V = 0.05           # m/s: moving at all
TAIL_EARLY = 0.15           # m short of the point the slowest rolling arrival may stop (under STOP_DONE)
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
SOFTEN_LEAD_CLEAR = 5.0    # m past the stop point a lead (leadOne or leadTwo) must be beyond
# Easing the model's braking checks for cars ahead, but the model also brakes for people, bikes and things no lead
# track shows. At a stop sign it plans a rolling stop: slow, then pull away. Braking for someone in the way, it plans
# to stay stopped, or to stop earlier than the stop being tracked. Either, for even one frame, ends easing for the
# rest of this stop, and the model's braking applies in full.
SOFTEN_EARLY = 1.5         # m the model's slowest point may come before where this stop expects it
SOFTEN_X_MIN = 1.0         # m: a slowdown that close is the car's own, not one ahead (a plan that forgot the sign)
SOFTEN_NEAR = 2.0          # m before the tail: easing is for the stop's ending, not a hazard further out
A_JOIN_MAX = 2.3           # m/s^2, the firmest main curve a late join may pick
JOIN_MIN_D = 2.0           # m before the tail a late join may still be picked: closer, the room left is a few feet
                           # and ~1 mph of speed noise would read as needing A_JOIN_MAX (the tail handles it)
# A stop first braked for already over the curve, inside LATE_SPOT_AGE of being seen (drive 00000045, 167 s: spotted
# 75 ft out at 19 mph): the main phase asks what reaching V_FADE at FADE_D needs from here, a steady ask, instead of
# the picked curve plus feedback, which swung -1.9, -1.3, -1.9, -0.8 as the point and the car's late answer moved.
# NEED_ROOM: m before the tail it hands back to the curve over. Not for a late pull-back of a stop seen in time:
# replayed, it landed those 4 ft past the pulled-back point instead of 2.
LATE_SPOT_AGE = 1.0        # s
NEED_ROOM = (0.5, 2.0)     # m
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


def profile_distance(v: float, a_main: float = A_MAIN) -> float:
  """Inverse of stop_profile: the distance before the stop point at which the curve has speed v."""
  v = max(v, 0.0)
  if v <= V_FADE:
    return float(np.interp(v, _TAIL_V, _TAIL_D))
  return FADE_D + (v ** 2 - V_FADE ** 2) / (2.0 * a_main)


def format_stop_distance(ft: int, metric: bool) -> str:
  """The Stop Position setting (whole feet) as the settings show it: feet, or meters on metric."""
  if metric:
    return f"{ft * FT_TO_M:+.1f} m" if ft else "0 m"
  return f"{ft:+d} ft" if ft else "0 ft"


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


def lead_present(lead: Any) -> TypeGuard[Any]:
  """A radarState lead (leadOne / leadTwo) is there: present, ahead of the car, and finite. Reads `present` (develop
  renamed `status` to it: a missing field read through getattr comes back False, which hid every lead from this
  feature, drive 00000011). A vision-only phantom at dRel <= 0 would otherwise read as a car before the stop point
  and drop the braking mid-stop."""
  return (lead is not None and bool(lead.present) and math.isfinite(lead.dRel) and math.isfinite(lead.vLead)
          and lead.dRel > 0.0)


def _finite(*arrays) -> bool:
  return all(np.isfinite(a).all() for a in arrays)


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
  if not _finite(t, x, v, yaw):
    return None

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
  if not _finite(x, v):
    return None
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


def plan_slowest(model) -> tuple[float | None, bool] | None:
  """At any speed: metres ahead of a slowdown in the plan to under DIP_SPEED_MAX (None if it has none ahead: a plan
  slowest where the car already is), and whether the plan pulls away from its slowest point (speeds back up by
  ROLL_ON_DV and ends moving). None for a plan that can't be read."""
  x = np.asarray(model.position.x, dtype=float)
  v = np.asarray(model.velocity.x, dtype=float)
  n = min(len(x), len(v))
  if n < 3 or not _finite(x[:n], v[:n]):
    return None
  x, v = x[:n], v[:n]
  i_min = int(np.argmin(v))
  v_min = float(v[i_min])
  slow = np.nonzero(v[:i_min + 1] <= v_min + DIP_SLOW_BAND)[0]
  x_slow = float(x[int(slow[0]) if len(slow) else i_min])
  slows_ahead = v_min <= DIP_SPEED_MAX and x_slow >= SOFTEN_X_MIN and v[0] - v_min >= ROLL_IN_DV
  pulls_away = bool(i_min < n - 2 and v[i_min:].max() > v_min + ROLL_ON_DV and v[-1] > LIGHT_STOP_V + ROLL_ON_DV)
  return (x_slow if slows_ahead else None), pulls_away


def plan_holds_stop(model) -> bool:
  """The plan brings the car to a stop and keeps it there, at any speed including standstill: a red
  light (or anything else the model is stopping for). False once it plans to go."""
  v = np.asarray(model.velocity.x, dtype=float)
  if len(v) < 2 or not _finite(v):
    return False
  return bool(v.min() < LIGHT_STOP_V and v[-1] < LIGHT_STOP_V + ROLL_ON_DV)


class StopSignAssist:
  """One per planner. update() each model frame (20 Hz); fill() reports into LongitudinalPlanZP.stopSign."""

  def __init__(self, dt: float, stop_margin: float = STOP_MARGIN_DEFAULT, params=None, lag: float = 0.35):
    self.dt = dt
    self.lag = lag                 # s the car's accel trails the command (CP.longitudinalActuatorDelay)
    self.stop_margin = stop_margin
    self.params = params
    self.params_frames = max(int(round(PARAMS_PERIOD / dt)), 1)
    self.frame = 0
    self.toggle = False
    self.queue_gap_wanted = True   # the setting
    self.queue_gap_on = True       # in use: follows the setting only at a standstill
    self.go_frames = 0             # held: frames in a row the plan has pulled away
    self._read_params()
    self.enabled = False
    self.clock = 0.0               # s, this feature's own time (update calls x dt)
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
    self.queue_gap_wanted = self.params.get_bool(QUEUE_PARAM)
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
    msg.softenLocked = bool(self.soften_locked)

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
    self.spotted_late = False      # first braked for already over the curve: a stop seen too late for it
    self.lead_tainted = False      # a car ahead near the stop point: the remembered point may be its bumper
    self.tainted_s = 0.0           # the remembered point when a lead was first seen near it
    self.lead_line_s = None        # where the line looked to be from a car stopped at it (its front bumper)
    self.gap_shorten = 0.0         # m the lead planner's gap behind a queued car is shortened by (QUEUE_GAP_SHORTEN)
    self.kind = Kind.SIGN
    self.light_lost = 0            # frames a light's full stop has been missing from the plan
    self.proven = False            # seen as a sign's rolling stop or a full stop: only then does it brake
    self.soften_locked = False     # the model braked for something other than this stop: never ease it (SOFTEN_EARLY)
    self.cooldown_until = 0.0
    self.overriding = False        # the driver's foot is on the gas (zoompilot long paused, still engaged)
    self.soften_ok = False         # this frame, the model's braking may be eased toward this feature's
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
    """m to where this stop ends: the stop point, and for a sign SIGN_FORWARD past it."""
    return self.target_s - self.odom + (SIGN_FORWARD if self.kind == Kind.SIGN else 0.0)

  def _clear(self, cooldown: bool):
    self.state = State.COOLDOWN if cooldown else State.IDLE
    self.cooldown_until = self.odom + COOLDOWN_DIST if cooldown else self.odom
    self.confirm = 0
    self.hold_t = 0.0
    self.soften_locked = False
    self.go_frames = 0
    self.a_prev = None  # the next stop's jerk limit starts from the car, not this stop's last braking

  def _skip(self):
    """The driver decided this stop: ignore it until the car is past it, then look for the next one."""
    until = max(self.target_s + SKIP_PAST, self.odom + COOLDOWN_DIST)
    self._clear(cooldown=True)
    self.cooldown_until = until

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
             engaged: bool = True, lead_two=None, force_decel: bool = False):
    """Run one model frame. Returns (a_target, should_stop) or None when not braking.
    enabled: the toggle is on and the car has openpilot longitudinal. engaged: zoompilot is on. long_active: its
    longitudinal control is acting (not while the driver's foot is on the gas). lead / lead_two: radarState's
    leadOne / leadTwo. force_decel: controlsState.forceDecel (the driver's attention lost, etc.)."""
    dt = self.dt if dt is None else dt
    self.enabled = enabled
    self.a_target, self.should_stop = 0.0, False
    self.soften_ok = False
    if not (math.isfinite(v_ego) and math.isfinite(a_ego) and math.isfinite(dt) and dt > 0.0):
      # a bad frame: ask for nothing, and keep it out of the odometer (a NaN there would poison every distance
      # for the rest of the drive)
      self.a_prev = None
      return None
    self.clock += dt
    if standstill or v_ego < ROLLING_V or not engaged:
      self.queue_gap_on = self.queue_gap_wanted  # never switched while moving: no gap jumping in or out mid-queue
    self._update_queue_gap(enabled and engaged and long_active and self.queue_gap_on, v_ego, lead, dt)
    out = self._update(enabled, long_active, v_ego, standstill, gas_pressed, model, lead, dt, a_ego, engaged)
    self._guard_soften(model)
    self.soften_ok = out is not None and self._may_soften(v_ego, standstill, lead, lead_two, force_decel)
    return out

  def _guard_soften(self, model) -> None:
    """Lock easing for the rest of this stop once the model brakes for something else (see SOFTEN_EARLY)."""
    if not self.active or self.soften_locked:
      return
    slowest = plan_slowest(model)
    if slowest is None:
      self.soften_locked = True  # can't read the plan: can't tell what it's braking for
      return
    x_slow, pulls_away = slowest
    if self.kind == Kind.SIGN:
      expected = self.remaining - SIGN_FORWARD + self.stop_margin  # where this stop's slowest point sits in the plan
      if not pulls_away or (x_slow is not None and x_slow < expected - SOFTEN_EARLY):
        self.soften_locked = True
    elif x_slow is not None and x_slow < self.remaining - SOFTEN_EARLY:
      self.soften_locked = True  # a light's stop, planned earlier than this stop's point

  def _update_queue_gap(self, active: bool, v_ego: float, lead, dt: float) -> None:
    """How much shorter the lead planner's gap behind a queued car is (see QUEUE_GAP_SHORTEN)."""
    queued = (active and v_ego < QUEUE_CLOSE_V and lead_present(lead) and lead.vLead < QUEUE_LEAD_V
              and lead.dRel < QUEUE_LEAD_D)
    if not queued:
      self.gap_shorten = max(self.gap_shorten - QUEUE_GAP_RATE * dt, 0.0)
    elif v_ego > STOPPED_V:  # closes only while moving: never creeps forward from a stop to close it
      self.gap_shorten = min(self.gap_shorten + QUEUE_GAP_RATE * dt, QUEUE_GAP_SHORTEN)

  def _may_soften(self, v_ego: float, standstill: bool, lead, lead_two, force_decel: bool) -> bool:
    """Whether the model's braking may be eased toward this stop's this frame: only for the stop's ending, while
    this feature is braking (never creeping forward), nothing is ahead before the stop, and not under forceDecel."""
    if force_decel or self.a_target >= 0.0 or not self.active:
      return False
    ending = self.state == State.HOLDING or (self.braking and self.remaining <= FADE_D + SOFTEN_NEAR
                                             and v_ego >= STOPPED_V and not standstill)
    lead_before = any(lead_present(ld) and ld.dRel < self.remaining + SOFTEN_LEAD_CLEAR for ld in (lead, lead_two))
    at_or_before_model = self.kind == Kind.SIGN or self.stop_margin >= 0.0
    return ending and not lead_before and at_or_before_model and not self.soften_locked

  def soften_model(self, a_model: float, should_stop_model: bool) -> tuple[float, bool]:
    """The model's (e2e) request, eased toward this stop's own while soften_ok (see SOFTEN_MAX). Only ever braking
    eased toward braking: a model that's accelerating, braking hard (under SOFTEN_FLOOR) or braking less than this
    stop is left exactly as it is, its shouldStop included."""
    if not self.soften_ok or a_model < SOFTEN_FLOOR or a_model >= 0.0 or self.a_target >= 0.0:
      return a_model, should_stop_model
    if self.a_target <= a_model:
      return a_model, should_stop_model
    return min(self.a_target, a_model + SOFTEN_MAX, 0.0), self.should_stop

  def _detect(self, v_ego, model, lead):
    """The plan's stop and, while nothing is tracked, latching onto one. Returns the dip (or None)."""
    dip = find_stop_dip(model, v_ego, lead)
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
        self.a_prev = None
        self.a_main = A_MAIN
        self.spotted_late = False
        self.lead_tainted = lead_present(lead) and lead.dRel < dip.x + LEAD_YIELD_D
        self.tainted_s = self.target_s
        self.lead_line_s = None
        self.kind = Kind.SIGN if dip.kind == Kind.SIGN else Kind.LIGHT
        self.light_lost = 0
        self.proven = dip.kind is not None  # a sign's rolling stop or a full stop: only then does it brake
        self.slowed = False

    return dip

  def _update(self, enabled, long_active, v_ego, standstill, gas_pressed, model, lead, dt, a_ego, engaged):

    if not enabled or not engaged:
      # disengaged (brake, cancel) or the feature off: forget the stop
      odom = self.odom if math.isfinite(self.odom) else 0.0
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
          refined = self.target_s + alpha * (new_s - self.target_s)
          if refined < self.target_s and self.braking and self.kind == Kind.SIGN:
            v_pred = max(v_ego + a_ego * self.lag, 0.0)
            reach = self.odom + v_ego * self.lag + profile_distance(v_pred, max(self.a_main, A_REFINE)) - SIGN_FORWARD
            refined = max(refined, min(self.target_s, reach))
          self.target_s = refined
        if dip.kind == Kind.SIGN:
          self.kind = Kind.SIGN  # once a rolling stop shows, it's a sign for good
        self.proven = self.proven or dip.kind is not None
      # else: sign out of view -> keep the remembered target (dead reckoning)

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

      if self.kind == Kind.LIGHT:
        # a light is only honored while the model still plans to stop for it: never remembered
        holds = plan_holds_stop(model)
        self.proven = self.proven or holds
        still_stopping = dip is not None or holds
        self.light_lost = 0 if still_stopping else self.light_lost + 1
        if self.light_lost >= LIGHT_LOST_FRAMES:
          self._clear(cooldown=False)
          return None

      if self.remaining < -OVERSHOOT_ABORT and v_ego > STOPPED_V:
        self._clear(cooldown=True)      # missed it; don't slam on in the intersection
        return None
      if self.target_age > TARGET_MAX_AGE:
        self._clear(cooldown=False)
        return None

    if overriding:
      # The driver is on the gas. This comes after detection and tracking, so a stop the model is slowing for
      # when the driver presses is still found and remembered once the sign leaves view (drive 00000013, 402 s:
      # pressed as the model slowed early, nothing latched, the sign left the plan, and the car rolled through).
      #  - Once the stop has slowed the car under 5 mph, pressing is creeping up (behind a lead, to see past
      #    something) unless it takes the car back over 5 mph: that's going, and the stop is skipped.
      #  - Before that, a press while this stop is being braked for (or held) is a decision about it: skip it.
      #  - Earlier still it's a catch-up (a gap the model left, a slow model): keep the stop and do nothing
      #    until the foot comes off (then see the release check above).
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
      if not self.proven:
        # a slowdown not yet shown to be a stop: watch it, never brake or hold for it
        self.a_prev = None
        return None
      if (settled and d < STOP_DONE) or (stopped and self.stall_t >= STALL_TIME):
        self.state = State.HOLDING
        self.hold_t = 0.0
        self.go_frames = 0
        if self.a_prev is not None:
          self.a_prev = min(self.a_prev, 0.0)  # the hold never starts from a forward ask
      else:
        # steer onto the stop curve from where the car will be once this command lands
        v_pred = max(v_ego + a_ego * self.lag, 0.0)
        d_pred = d - v_ego * self.lag
        v_ref, slope = stop_profile(d_pred)
        # Waited for: a stopped or creeping car before the stop (or, queued at it, just past the remembered point,
        # which may be its bumper). Not a car driving on through the intersection, nor one first seen once the stop
        # is close (crossing traffic, one that pulled out past the line). The lead planner keeps its distance from
        # any car either way: the planner takes the firmer of the two.
        lead_first = (lead_present(lead) and lead.vLead < LEAD_YIELD_V
                      and lead.dRel < d + (LEAD_YIELD_D if self.lead_tainted else 0.0))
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
        if d_pred > FADE_D + JOIN_MIN_D and v_pred > stop_profile(d_pred, self.a_main)[0] + (0.0 if self.a_main == A_MAIN else JOIN_BEHIND):
          # over the curve (joined late, or the car well behind it): pick the curve that makes the stop from here
          # and follow that. Feedback chasing the gentle curve from 3 m/s over it (drive 0000000c, 109 ft out at
          # 26 mph) asked the 2.5 limit for 3 s, then eased off as the car fell under it.
          need = (v_pred ** 2 - V_FADE ** 2) / (2.0 * max(d_pred - FADE_D, 0.5))
          self.a_main = float(np.clip(need, self.a_main, A_JOIN_MAX))
          self.spotted_late = self.spotted_late or self.target_age < LATE_SPOT_AGE
        v_ref, slope = stop_profile(d_pred, self.a_main)
        # Along the curve, plus feedback. Slower than the curve, feedback alone eased off toward nothing and the car,
        # answering ~0.35 s late, fell back onto the curve and got grabbed again: a pulse every second over the last
        # few feet (drive 00000044, 225 s: -1.7, -0.8, -0.1, -0.7, -0.1, -0.65). There it brakes just enough to stop
        # at the point from here instead, a steady ask; only a car so slow that hardly any braking is needed is
        # left to the feedback, which creeps it in.
        a_fb = -slope * v_pred + TRACK_GAIN * (v_ref - v_pred)
        a_req = v_pred ** 2 / (2.0 * max(d_pred + TAIL_SETTLE, 0.05))
        w_req = float(np.clip((a_req - REQ_CREEP[0]) / (REQ_CREEP[1] - REQ_CREEP[0]), 0.0, 1.0))
        a = w_req * min(a_fb, -a_req) + (1.0 - w_req) * a_fb
        if self.spotted_late and v_pred > V_FADE and d_pred > FADE_D + NEED_ROOM[0]:
          need = (v_pred ** 2 - V_FADE ** 2) / (2.0 * (d_pred - FADE_D))
          w_need = float(np.clip((d_pred - FADE_D - NEED_ROOM[0]) / (NEED_ROOM[1] - NEED_ROOM[0]), 0.0, 1.0))
          a = w_need * -min(need, A_JOIN_MAX) + (1.0 - w_need) * a
        if d <= FADE_D:
          # on the tail: its braking for this speed, firmer in proportion if short of room (from where the car
          # will be once this lands), never softer. Speed feedback here chases a curve that drops steeply in the
          # last inches into a jab; letting go would roll the last inches and get grabbed again by the hold.
          # Under the tail it blends into the steady ask above over TAIL_UNDER, not at a step.
          short = tail_distance(v_pred) / max(d_pred + TAIL_SETTLE, 0.05)
          firm_max = float(np.interp(v_ego, [0.0, V_FADE], TAIL_FIRM_MAX))
          a_tail = -tail_accel(v_ego) * float(np.clip(short, 1.0, firm_max))
          w_tail = float(np.clip((v_ego - stop_profile(d)[0] + 2.0 * TAIL_UNDER) / TAIL_UNDER, 0.0, 1.0))
          a = w_tail * a_tail + (1.0 - w_tail) * a
          if v_ego > ROLLING_V:
            # still rolling in the last feet, slower than the tail: never let go to creep it in. Arriving at ~2 mph a
            # metre out, the creep blend eased to nothing, rolled a foot and was grabbed by the hold (drive 00000046,
            # 404 s: -0.4, -0.1, 0.0, then -0.56). Keep at least what stops it TAIL_EARLY short of the point; a stop
            # that close counts (STOP_DONE), and the hold takes it from there without a step the car can feel. Never firmer
            # than the hold's own A_END: this only replaces a let-go, it doesn't add a stop.
            a = min(a, -min(v_pred ** 2 / (2.0 * max(d_pred - TAIL_EARLY, 0.05)), A_END))
        if self.a_prev is None:
          self.a_prev = min(a_ego, 0.0)  # take over from what the car is doing, then build at J_BUILD
        # Never throttle into the stop: on the tail or at the point while still moving it coasts at most. (With a
        # long actuator delay, 0.5 s on Mazda / Hyundai / Honda / GM, the predicted speed reaches 0 a few inches out
        # while the curve's is still above it, and feedback asked +0.2 m/s^2.) Only a car stopped short creeps in.
        a_max = 0.0 if d <= STOP_DONE or (d <= FADE_D and v_ego >= STOPPED_V) else CREEP_A_MAX
        self.a_target = self._limit_jerk(float(np.clip(a, A_MIN, a_max)), dt)
        return self.a_target, False

    if self.state == State.HOLDING:
      if self.kind == Kind.LIGHT and not tracking:
        # held at a light that turns green: let go now, not after HOLD_TIME (the TRACKING check above doesn't run
        # here, and on the frame the hold starts it already has)
        self.light_lost = 0 if dip is not None or plan_holds_stop(model) else self.light_lost + 1
        if self.light_lost >= LIGHT_LOST_FRAMES:
          self._clear(cooldown=False)
          return None
      self.hold_t += dt
      if self.kind == Kind.SIGN:
        pulls = plan_slowest(model)
        self.go_frames = self.go_frames + 1 if pulls is not None and pulls[1] else 0
        if self.hold_t >= HOLD_MIN and self.go_frames >= LIGHT_LOST_FRAMES:
          self._clear(cooldown=True)    # full stop made and the plan pulls away (a green light read as a sign, too)
          return None
      if self.hold_t >= HOLD_TIME:
        self._clear(cooldown=True)      # full stop done; normal planning resumes
        return None
      self.a_target, self.should_stop = self._limit_jerk(FINAL_ACCEL, dt), True  # ease into the hold
      return self.a_target, True

    return None
