"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Open-loop steering torque excitation: the runs and the state machine of one run. No messaging here.

A run commands a fraction of the EPS's torque ceiling at the current speed, open loop, hands off, and
ends by itself. Three shapes:
  doublet  +level, then -level once the car's projected path says turn back, until it points along its line
           again. At the higher levels the turn comes before the EPS's slew has reached the level: the
           command step is what the run is for (dead time, slew), not the plateau
  burst    a few periods of a sine under a Hann window: no net lateral speed or offset, and a peak offset
           of about a / w^2, so the whole ceiling fits in a lane from 0.25 Hz up. The EPS's slew turns the
           high levels into triangles; what it delivered is on the bus (LKAS_EFFECTIVE)
  chirp    a linear frequency sweep under tapered ends
The guards keep every run inside ISO 11270's lane keeping limits (3 m/s^2, 5 m/s^3 over 0.5 s) with margin,
and inside about a metre of the line the car was on.
"""
import math
from dataclasses import dataclass, field

# ISO 11270: lateral acceleration <= 3 m/s^2, lateral jerk <= 5 m/s^3 (0.5 s moving average)
ISO_LAT_ACCEL = 3.0
ISO_LAT_JERK = 5.0
ABORT_LAT_ACCEL = 2.8     # m/s^2: the run ends here, whatever the shape
ABORT_LAT_JERK = 4.5      # m/s^3 over JERK_WINDOW_S
JERK_WINDOW_S = 0.5
TURN_LAT_ACCEL = 2.4      # m/s^2: a doublet turns back here
TURN_OFFSET = 0.8         # m from the starting line: a doublet turns back when its projected path reaches this
ABORT_OFFSET = 1.3        # m: the run ends here
DOUBLET_HOLD_S = 1.5      # s at most in the first half
DOUBLET_MIN_S = 0.25      # s at least
REVERSAL_LAG_S = 0.3      # s the car takes to answer, on top of the EPS's slew
SETTLE_S = 0.3            # s of zero torque that still belong to the run (the EPS slews back)
MAX_RUN_S = 16.

SPEEDS_KPH = (30, 50, 70, 90, 110)
LEVELS = (0.25, 0.5, 0.75, 1.0)
BURST_FREQS = (0.25, 0.5, 1.0)  # Hz, plus the highest one at which the EPS's slew still reaches the level
REACH_MIN_FREQ = 0.2      # Hz: the slowest sine run, 15 s for its three periods
CHIRP_F0 = 0.4            # Hz
SLEW_MARGIN = 0.9         # a sine is asked for at most this much of the EPS's slew, so the EPS follows it
DEFAULT_SLEW = 1.5        # fractions of the ceiling per second: 933 counts/s on a 622 count ceiling
DOUBLET_REPEAT = 2
MAX_ATTEMPTS = 3


@dataclass(frozen=True)
class Run:
  speed_kph: int
  shape: str            # doublet, burst, chirp
  level: float          # fraction of the EPS ceiling, signed: the first direction
  amp: float = 0.       # burst, chirp: the level the EPS's slew lets a sine of this frequency reach
  freq: float = 0.      # burst: Hz
  periods: int = 0      # burst
  f0: float = 0.        # chirp: Hz
  f1: float = 0.
  duration: float = 0.  # chirp: s

  @property
  def name(self) -> str:
    pct = f"{abs(self.level) * 100:.0f}%"
    if self.shape == "doublet":
      return f"step {pct} {'L' if self.level > 0 else 'R'}"
    if self.shape == "burst":
      return f"sine {abs(self.amp) * 100:.0f}% {self.freq:.2f}Hz"
    return f"sweep {pct} {self.f0:.1f}-{self.f1:.1f}Hz"


def sine_amp(level: float, freq: float, slew: float) -> float:
  """The largest sine amplitude of this frequency the EPS can follow, up to level."""
  return min(level, SLEW_MARGIN * slew / (2 * math.pi * freq))


def runs_for(speed_kph: int, slew: float = DEFAULT_SLEW) -> list[Run]:
  """Lowest level first, so the driver meets the strong ones last and can stop before them. slew: the EPS's torque
  slew at this speed, in fractions of its ceiling per second."""
  out: list[Run] = []
  seen: set[tuple[float, float]] = set()
  for lv in LEVELS:
    out += [Run(speed_kph, "doublet", sign * lv) for sign in (1, -1) for _ in range(DOUBLET_REPEAT)]
    reach = SLEW_MARGIN * slew / (2 * math.pi * lv)     # the highest frequency that still gets to the level
    # below REACH_MIN_FREQ the sine would need more than a lane (offset about a / w^2): the level is then left to
    # the doublets, which is the case under 40 km/h where the ceiling is highest
    fits = reach >= REACH_MIN_FREQ
    reach = round(min(reach, BURST_FREQS[-1]), 2)
    freqs = list(BURST_FREQS) + ([reach] if fits and all(abs(reach - f) > 0.1 * f for f in BURST_FREQS) else [])
    for f in sorted(freqs):
      amp = sine_amp(lv, f, slew)
      key = (f, round(amp, 1))
      if key not in seen:                               # a level the slew cannot reach repeats a lower one
        seen.add(key)
        out.append(Run(speed_kph, "burst", lv, amp=amp, freq=f, periods=3 if f < 0.7 else 5))
    key = (-1., round(sine_amp(lv, CHIRP_F0, slew), 1))
    if key not in seen:
      seen.add(key)
      out.append(Run(speed_kph, "chirp", lv, amp=lv, f0=CHIRP_F0, f1=3., duration=8.))
  return out


def all_runs(slew_for=lambda speed_kph: DEFAULT_SLEW) -> dict[int, list[Run]]:
  return {s: runs_for(s, slew_for(s)) for s in SPEEDS_KPH}


@dataclass
class RunState:
  """One run in progress. step() gives the torque fraction for this sample, or None when the run is over;
  result says how it ended: done, or the guard that ended it."""
  run: Run
  dt: float
  slew: float = DEFAULT_SLEW  # fractions of the ceiling per second the EPS moves its torque (933 counts/s)
  u_eps: float = 0.         # the torque fraction the EPS has slewed to, estimated
  t: float = 0.
  phase: int = 0            # doublet: 0 first half, 1 second half, 2 settle
  t_turn: float = 0.
  t_settle: float = 0.
  vy: float = 0.            # m/s across the starting line
  y: float = 0.             # m from it
  peak_accel: float = 0.
  peak_jerk: float = 0.
  peak_offset: float = 0.
  result: str = ""
  _accels: list[float] = field(default_factory=list)

  def step(self, lat_accel: float, abs_lat_accel: float = 0.) -> float | None:
    """lat_accel: lateral acceleration relative to the start of the run, m/s^2, left positive. abs_lat_accel: the
    car's whole lateral acceleration, unsigned, m/s^2 (ISO 11270's limit is on this, not on the change)."""
    self.vy += lat_accel * self.dt
    self.y += self.vy * self.dt
    self._accels.append(lat_accel)
    n = round(JERK_WINDOW_S / self.dt)
    jerk = abs(lat_accel - self._accels[-n - 1]) / JERK_WINDOW_S if len(self._accels) > n else 0.
    self.peak_accel = max(self.peak_accel, abs(lat_accel), abs_lat_accel)
    self.peak_jerk = max(self.peak_jerk, jerk)
    self.peak_offset = max(self.peak_offset, abs(self.y))

    if max(abs(lat_accel), abs_lat_accel) > ABORT_LAT_ACCEL:
      self.result = "lat accel limit"
    elif jerk > ABORT_LAT_JERK:
      self.result = "lat jerk limit"
    elif abs(self.y) > ABORT_OFFSET:
      self.result = "lane offset limit"
    elif self.t > MAX_RUN_S:
      self.result = "too long"
    if self.result:
      return None

    u = self._shape(lat_accel)
    self.t += self.dt
    if u is None:
      self.result = "done"
    else:
      self.u_eps += max(min(u - self.u_eps, self.slew * self.dt), -self.slew * self.dt)
    return u

  def _projected_offset(self, sign: float, lat_accel: float) -> float:
    """Where a doublet's first half ends up if it turns back now: the reversal takes the EPS's slew through zero
    and the car's lag, during which the lateral speed keeps building, then the car brakes that speed at the
    acceleration the level gives (scaled from what it gives now)."""
    a, vy, y = sign * lat_accel, sign * self.vy, sign * self.y
    t_rev = 2 * abs(self.u_eps) / self.slew + REVERSAL_LAG_S
    vy_end = vy + max(a, 0.) * t_rev / 4
    a_full = max(a, 0.) * abs(self.run.level) / max(abs(self.u_eps), 0.05) if a > 0.1 else 0.
    return y + vy * t_rev + max(a, 0.) * t_rev ** 2 / 6 + vy_end ** 2 / (2 * max(a_full, 0.3))

  def _shape(self, lat_accel: float) -> float | None:
    r = self.run
    if r.shape == "doublet":
      sign = 1. if r.level > 0 else -1.
      if self.phase == 0:
        turn = (self.t >= DOUBLET_HOLD_S or sign * lat_accel >= TURN_LAT_ACCEL or
                self._projected_offset(sign, lat_accel) >= TURN_OFFSET)
        if turn and self.t >= DOUBLET_MIN_S:
          self.phase, self.t_turn = 1, self.t
        else:
          return r.level
      if self.phase == 1:
        # back until the car points along its line again
        if sign * self.vy <= 0. or self.t - self.t_turn >= 2 * self.t_turn + 1.:
          self.phase, self.t_settle = 2, self.t
        else:
          return -r.level
      return 0. if self.t - self.t_settle < SETTLE_S else None
    if r.shape == "burst":
      d = r.periods / r.freq
      if self.t >= d:
        return 0. if self.t < d + SETTLE_S else None
      return r.amp * math.sin(math.pi * self.t / d) ** 2 * math.sin(2 * math.pi * r.freq * self.t)
    if r.shape == "chirp":
      if self.t >= r.duration:
        return 0. if self.t < r.duration + SETTLE_S else None
      k = (r.f1 - r.f0) / r.duration
      taper = 0.15 * r.duration
      env = min(1., math.sin(0.5 * math.pi * min(self.t / taper, 1.)) ** 2, (r.duration - self.t) / taper)
      amp = sine_amp(r.level, r.f0 + k * self.t, self.slew)
      return env * amp * math.cos(2 * math.pi * (r.f0 * self.t + 0.5 * k * self.t * self.t))
    raise ValueError(r.shape)
