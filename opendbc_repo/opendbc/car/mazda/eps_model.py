"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
# The camera-torque path of the 2022 CX-5 EPS (application KSD5-3210X-C-00), read from its flash.
# ROM addresses are given so every constant can be checked against the image; the full write-up is
# docs/zoompilot/mazda-lateral.md, "The EPS firmware model".
#
# Path, one 4 ms EPS tick at a time:
#   u = (request) x 1.4297                          LkIn+6
#   first-order low-pass, 55 ms                     k 0x5662C
#   x = u x 3103/1024, 17 x 10 speed map, x4        axis 0x56D00, rows 0x56D22 (+0x200 variant 2)
#   + friction 128 x sign(change), low-pass 0.64 s  0x5677E, k 0x565CC
#   first-order low-pass, 18 ms                     k 0x565D6
#   x fade (0 -> 1 over 2 s on each entry to torque)
#   x hardware scale 344/1024, clamp +-1724         0x55104, 0x56654
#   slew 169490/32768 units per tick                0x56620
#   clamp +-limit(speed)                            axis 0x5665A, values 0x5666C
# 0x241 LKAS_EFFECTIVE = units x 0x1718/32768 raw10, x4 in the DBC: units x 0.7217 counts.
#
# The carcontroller needs the settled map, the limit, the slew and the fade. The whole path, both
# low-passes and the friction term included, is tests/eps_sim.py, which the closed-loop tests drive
# and zoompilot-research's tools/mazda_long/eps_model_replay.py validates against LKAS_EFFECTIVE
# (4.0 counts rms over 507k active frames). The friction term (31 counts the way the request last
# moved) stays out of the inverse on purpose: its sign follows our own request, so correcting for
# it would flip it and chase itself. The torque learner's friction absorbs it.

import math
from bisect import bisect_right
from functools import cache, lru_cache
from typing import NamedTuple

import numpy as np

from opendbc.car.common.conversions import Conversions as CV

EPS_TICK = 0.004  # s

REQ_GAIN = 0x5B8 / 1024  # request counts -> internal units
MAP_GAIN = 3103 / 1024   # internal units -> map axis
MAP_OUT_GAIN = 4
HW_SCALE = 344 / 1024    # computed at init from 0x55104; 344 in the RAM snapshot
FRICTION = 128
OUT_SCALE = MAP_OUT_GAIN * HW_SCALE  # map value -> output units
UNITS_TO_COUNTS = 0x1718 / 32768 * 4

MAP_X = np.array([0, 715, 1430, 2145, 2860, 4289, 5719, 7149, 8579], dtype=float)
# km/h; the EPS stores 0.5 km/h units [10, 20, 40, 60, 80, 100, 120, 280, 320, 360]
MAP_SPEED = np.array([5., 10., 20., 30., 40., 50., 60., 140., 160., 180.])
_LOW = [0, 240, 480, 720, 960, 1056, 1152, 1152, 1152]
_MID = [0, 160, 320, 480, 640, 704, 768, 768, 768]
MAP_ROWS = np.array([_LOW] * 5 + [_MID] * 3 +
                    [[0, 141, 282, 422, 563, 640, 717, 717, 717],
                     [0, 96, 192, 288, 384, 512, 640, 730, 819]], dtype=float)
_ROW_INDEX = np.arange(len(MAP_SPEED), dtype=float)
_KNEE = 4  # MAP_X index where the low-speed rows' slope falls from 1.41 to 0.28

LIMIT_SPEED = np.array([10., 20., 30., 40., 50., 60., 80., 100., 120.])  # km/h
LIMIT_UNITS = np.array([1724., 1724., 1552., 1379., 862., 862., 862., 862., 862.])

# The map's bends, in requested counts: its slope falls at the first (to 0.28 below 40 km/h, 0.19
# from 50) and the stock rows are flat past the second.
KNEE_REQUEST = 660
PLATEAU_REQUEST = 1320

SLEW_UNITS = 169490 / 32768  # per tick, 0x56620: 933 counts/s
FADE_TICKS = 500             # 0x5661C: 0 to 1 in 2 s
FADE_DECAY = 65 / 32768      # 0x5661A, per tick: 2 s time constant

SLEW_COUNTS_PER_S = SLEW_UNITS * UNITS_TO_COUNTS / EPS_TICK


def _clip(x: float, lim: float) -> float:
  return min(lim, max(-lim, x))


def _interp(x: float, xp, fp) -> float:
  """np.interp for one scalar on a short table, without numpy's per-call overhead."""
  if x <= xp[0]:
    return fp[0]
  if x >= xp[-1]:
    return fp[-1]
  i = bisect_right(xp, x) - 1
  return fp[i] + (fp[i + 1] - fp[i]) * (x - xp[i]) / (xp[i + 1] - xp[i])


_MAP_X = tuple(float(x) for x in MAP_X)
_REQ_TO_X = REQ_GAIN * MAP_GAIN  # request counts -> map axis


class _AtSpeed(NamedTuple):
  row: tuple[float, ...]    # the map's positive half, blended between rows like the EPS's
  curve: tuple[float, ...]  # settled delivery, in counts, at each map point
  limit: float              # the speed limit, counts
  ceiling: float            # the map's plateau or the limit, counts
  first_top: int            # the first map point at the ceiling: the map is flat past it


@lru_cache(maxsize=8)
def _at(speed_kph: float) -> _AtSpeed:
  """Everything that depends on speed alone, once per speed: a frame's calls share one."""
  f = float(_interp(speed_kph, MAP_SPEED, _ROW_INDEX))
  i = min(int(f), len(MAP_SPEED) - 2)
  w = f - i
  row = tuple(float(v) for v in MAP_ROWS[i] * (1. - w) + MAP_ROWS[i + 1] * w)
  curve = tuple(v * OUT_SCALE * UNITS_TO_COUNTS for v in row)
  limit = float(_interp(speed_kph, LIMIT_SPEED, LIMIT_UNITS)) * UNITS_TO_COUNTS
  top = min(curve[-1], limit)
  first_top = next(k for k, v in enumerate(curve) if v >= top - 1e-9)
  return _AtSpeed(row, curve, limit, top, first_top)


def _map_value(x: float, row) -> float:
  """The odd-symmetric map at one speed's row."""
  return math.copysign(_interp(abs(x), _MAP_X, row), x)


def limit_units(speed_kph: float) -> float:
  return _at(speed_kph).limit / UNITS_TO_COUNTS


def steady_delivered(request: float, speed_kph: float) -> float:
  """Settled LKAS_EFFECTIVE, in counts, for a held request with the fade complete and the friction
  term at zero."""
  at = _at(speed_kph)
  return _clip(_map_value(request * _REQ_TO_X, at.row) * OUT_SCALE * UNITS_TO_COUNTS, at.limit)


def ceiling(speed_kph: float) -> float:
  """Most torque, in counts, a held request gets at this speed: the map's plateau or the limit."""
  return _at(speed_kph).ceiling


def linear_limit(speed_kph: float) -> float:
  """Most torque, in counts, on the map's linear part (to its knee at 660 requested), or the
  ceiling where that is lower."""
  at = _at(speed_kph)
  return min(at.curve[_KNEE], at.ceiling)


def small_signal_gain(speed_kph: float) -> float:
  """Delivered counts per requested count on the map's first segment."""
  return _at(speed_kph).curve[1] / (_MAP_X[1] / _REQ_TO_X)


def request_for(delivered: float, speed_kph: float) -> float:
  """Smallest request whose settled delivery is `delivered` counts. Past the ceiling it returns the
  request that first reaches it, never more."""
  at = _at(speed_kph)
  n = at.first_top + 1
  x = _interp(min(abs(delivered), at.ceiling), at.curve[:n], _MAP_X[:n])
  return math.copysign(x / _REQ_TO_X, delivered)


def _speed_lookup(fn) -> tuple[tuple[float, ...], tuple[float, ...]]:
  """fn over 0-180 km/h as (m/s, value), 0.5 km/h steps with the collinear points dropped. The map
  rows and the limit are piecewise linear in speed, so the lookup is exact."""
  kph = np.arange(0., 180.5, 0.5)
  vals = np.array([fn(k) for k in kph])
  slopes = np.diff(vals) / np.diff(kph)
  keep = [0] + [i for i in range(1, len(kph) - 1) if abs(slopes[i] - slopes[i - 1]) > 1e-6] + [len(kph) - 1]
  return tuple(float(kph[i] * CV.KPH_TO_MS) for i in keep), tuple(float(vals[i]) for i in keep)


@cache
def ceiling_lookup() -> tuple[tuple[float, ...], tuple[float, ...]]:
  """(m/s, counts): the delivered ceiling by speed."""
  return _speed_lookup(ceiling)


def flat_span(a: int, b: int) -> int:
  """How many of the request counts between a and b lie between the map's knee and its plateau,
  on either side of zero: the part of a step that moves the delivered torque least."""
  lo, hi = min(a, b), max(a, b)
  return (max(0, min(hi, PLATEAU_REQUEST) - max(lo, KNEE_REQUEST)) +
          max(0, min(hi, -KNEE_REQUEST) - max(lo, -PLATEAU_REQUEST)))


# LKAS_BLOCK reaches us up to one 12 ms 0x241 period plus receive delay after the EPS's state
# changes; starting the ramp this far ahead keeps the estimate at or above the EPS's own fade.
FADE_LEAD_S = 0.03


class FadeEstimate:
  """The EPS's torque fade, tracked from LKAS_BLOCK (0 only in the torque state) at the control rate:
  a 2 s ramp to 1 after the block falls, a 2 s time constant decay after it rises."""

  def __init__(self, dt: float):
    ticks = dt / EPS_TICK
    self.fade = 0.
    self._ramp = ticks / FADE_TICKS
    self._lead = FADE_LEAD_S / EPS_TICK / FADE_TICKS
    self._decay = (1. - FADE_DECAY) ** ticks
    self._torque_on = False

  def update(self, torque_on: bool) -> float:
    if torque_on:
      self.fade = min(1., self.fade + self._ramp + (0. if self._torque_on else self._lead))
    else:
      self.fade *= self._decay
    self._torque_on = torque_on
    return self.fade
