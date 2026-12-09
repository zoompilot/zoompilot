"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The CX-5 2022 EPS's camera torque path stepped at its own 4 ms tick: eps_model.py's map, limit and
slew plus the dynamics the carcontroller does not need (both low-passes, the friction term, the
fade). Matches 0x241 LKAS_EFFECTIVE to 4.0 counts rms over 507k frames (zoompilot-research's
tools/mazda_long/eps_model_replay.py). The steering and golden tests drive the carcontroller
against it in closed loop.
"""
from opendbc.car import rate_limit
from opendbc.car.mazda.eps_model import (EPS_TICK, FADE_DECAY, FADE_TICKS, FRICTION, HW_SCALE, MAP_OUT_GAIN, REQ_GAIN, SLEW_UNITS,
                                         UNITS_TO_COUNTS, _at, _clip, _map_value, MAP_GAIN)

# The dynamics, for EpsModel (ROM addresses in KSD5-3210X-C-00)
K_IN = 2380 / 32768        # 0x5662C, 55 ms input low-pass
K_OUT = 7282 / 32768       # 0x565D6, 18 ms output low-pass
K_FRICTION = 206 / 32768   # 0x565CC, 0.64 s friction low-pass
FRICTION_MIN_U = 6         # 0x56658, |filtered request| at or below this holds no friction sign
MAP_CLAMP = 0x199C         # on map output plus friction
OUT_CLAMP_UNITS = 1724.    # 0x56654


class EpsModel:
  """Dynamic model of the EPS's camera torque, stepped at the EPS's own 4 ms tick."""

  def __init__(self):
    self.u_filt = 0.
    self.fric_sign = 0.
    self.fric = 0.
    self.s_filt = 0.
    self.fade = 0.
    self.out = 0.
    self.time_debt = 0.

  def _tick(self, request: float, row, lim: float, torque_on: bool):
    d = request * REQ_GAIN - self.u_filt
    self.u_filt += K_IN * d
    if abs(self.u_filt) <= FRICTION_MIN_U:
      self.fric_sign = 0.
    elif d:
      self.fric_sign = 1. if d > 0 else -1.
    self.fric += K_FRICTION * (self.fric_sign * FRICTION - self.fric)

    s = _clip(_map_value(self.u_filt * MAP_GAIN, row) * MAP_OUT_GAIN + self.fric, MAP_CLAMP)
    self.s_filt += K_OUT * (s - self.s_filt)

    if torque_on:
      self.fade = min(1., self.fade + 1. / FADE_TICKS)
    else:
      self.fade -= FADE_DECAY * self.fade

    target = _clip(self.fade * self.s_filt * HW_SCALE, OUT_CLAMP_UNITS)
    self.out = _clip(rate_limit(target, self.out, -SLEW_UNITS, SLEW_UNITS), lim)

  def step(self, request: float, speed_kph: float, torque_on: bool, dt: float) -> float:
    """Advance by dt seconds of a held request and speed; returns delivered counts."""
    self.time_debt += dt
    at = _at(speed_kph)
    while self.time_debt >= EPS_TICK - 1e-9:
      self._tick(request, at.row, at.limit / UNITS_TO_COUNTS, torque_on)
      self.time_debt -= EPS_TICK
    return self.delivered

  @property
  def delivered(self) -> float:
    return self.out * UNITS_TO_COUNTS
