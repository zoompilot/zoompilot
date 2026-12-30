"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Mazda's angle EPS (the custom KSD5 firmware, MazdaFlags.ANGLE_EPS) in zoomlink: drive_summary's feature for an angle
drive, whose "angle" report is queued on its own like the race's. Everything is from the qlog, so no rlog is read.

- m / lat_m (drive_summary): distance driven and with openpilot steering (carControl.latActive)
- angle_faults: [event, s into the drive, "fault" | "warning", cause, feedbackCause, epsReason, atLimit] per steering
  alert as it came on: the disengaging ones, and the warnings (the silent self-clearing steerTempUnavailableSilent,
  the EPS's not-steering and state warnings)
- eps_firmware: "BUILD/CAL_ID" the EPS's IDENT page named, "" if it never did
- trim_deg, trim_max_deg: the THETA trim the EPS learned (carStateSP angleEps.thetaTrim, page TRIM from build 0x14 on), its
  last value of the drive and its largest |value|; None on a build without it
- trim_converge_s: seconds of learning (samples with thetaTrimLearn, which the EPS sets only at >= 55 km/h, each counting
  the time since the sample before, at most MAX_DT_S) from the first LEARN until the trim last came within
  TRIM_CONVERGE_DEG of trim_deg and stayed there; 0 if it was there from the first LEARN, None if it never learned
- meas: item M's measurement pages (EPS build 0x15 with EN_M; carStateSP angleEps.hasMeasurement and the fields after it),
  None on a drive without them. Over the qlog's carStateSP samples that had one (10 Hz: each EPS value, sent every 384 or
  768 ms, is counted for as long as it is the latest, so a statistic weighs a value by how long it stood):
  - coarse_fine_deg: [min, max, last] of coarse minus fine angle, deg: minus the lag sample (SAS minus the coarse angle on
    the page's own tick; at rest the coarse latch's error, while turning also the SAS's lag), samples with a valid SAS
  - coarse_offset_deg: [min, max, last] of the coarse latch's offset (M_OFFSET), deg; a change is a re-latch
  - conf_min: the least coarse confidence word (ABS_OK_W)
  - abs_ok_share, fine_bad_share: share of samples with the flag byte ABS_OK_B / FINE_BAD non-zero
  - lag16: [min, median, max] of the valid lag samples, 1/16 deg as sent; sas_invalid_share: share with the SAS invalid
  - pass_timer_max_us, pass_timer_p99_us: the largest and the 99th percentile pass timer (TCNT_1 counts of 0.8 us from the
    EPS's main tick start to the page's build; a 4 ms tick is 5000 counts), us; None without a pass-timer page (passTimer 0:
    before the first, or an EPS before rc4)
- pass_timer_peak_us: the largest pass timer the EPS read this ignition (angleEps.passTimerMax, every MEAS_PASS page, not
  only the 10 Hz samples above), us; None without a pass-timer page
- eps_limit: V6's LIMIT page (EPS build 0x16, angleEps.hasLimit and the fields after it), None on a drive without one. Counts are
  the carstate's own over the ignition (every page, not the samples); shares are over the samples that had a page:
  - pages, zone_pages, twin_pages, rate_pages: LIMIT pages, and those with ZONE / TWIN / RATE; flag_pages_hands_off: those
    with any of the three while no hand was on the wheel
  - set_ids: the assist sets the EPS decoded; env_k: [min, max] of its envelope gain; rel_x_max: the largest REL_X
  - raised_share, c6_ok_share: share of samples with RAISED / C6_OK
  - applied_limit_u, applied_slew: [min, max] of the ceiling (u) and slew (0x241 counts/s) the image applies at the EPS's
    speed (angle_v6.applied_limit / applied_slew, from the CAL_ID's D03 rows), None if never known
  - ceiling_over: {frames, max_steps}: 0x241 frames beyond the applied ceiling as the EPS quantizes it, while the EPS steered
    and in its release tail, and the largest excess in raw steps (angleEps.ceilingOverFrames / ceilingOverMax, D11 H2)
- speed_check: the EPS's speed (SPEED page SPD_USED) minus carState vEgoRaw, any build: diff_kph [min, max, last] over the
  samples, abs_max_kph the carstate's largest |value| over every page; None before a SPEED page
- wheel_rate: the wheel rate (0x082 over 50 ms) while the EPS steered, against 1.5 x rate_row(v) + 5 deg/s, any build:
  excursions above it, hands_off those with no hand on the wheel, ratio_max the largest rate as a share of the line;
  stop_hands_off the hands-off excursions above D02 section 10's stop line, 1.5 x rate_row(v) with no offset (D11 H3); None
  on a drive the EPS never steered with fresh feedback
"""
from collections import Counter

from openpilot.cereal import custom
from openpilot.sunnypilot.zoomlink.feature import Feature

# upstream's steering faults, the silent self-clearing one, and the angle EPS's own (EventNameZP.angleEps*)
STEER_EVENTS = ("steerTempUnavailable", "steerTempUnavailableSilent", "steerUnavailable")
REPORT_KEYS = ("m", "lat_m", "angle_faults", "eps_firmware", "trim_deg", "trim_max_deg", "trim_converge_s", "meas",
               "pass_timer_peak_us", "eps_limit", "speed_check", "wheel_rate", "git_commit", "git_branch", "start")
CAUSE_HOLD_NS = 1_000_000_000   # an alert takes the EPS cause shown up to this long before it: lateral drops the cause
CAUSES = {v: k for k, v in custom.CarStateZP.AngleEps.Cause.schema.enumerants.items()}
NO_STATE = (0, 0, 0, False)
TRIM_BUILD = 0x14             # the first EPS build with the THETA trim
TRIM_CONVERGE_DEG = 0.1
MAX_DT_S = 0.2                # carStateSP gaps longer than this (a missing segment) add no learning time
LAG_INVALID = -128            # the lag sample while the SAS was invalid
DEG16 = 1 / 16                # the EPS's angle unit
PASS_TIMER_US = 0.8           # us per pass-timer count (TCNT_1, 80 MHz / 64)


def is_angle(cp) -> bool:
  from openpilot.sunnypilot.selfdrive.car.mazda_torque_seed import keeps_torque_settings
  return keeps_torque_settings(cp)   # a Mazda on the angle EPS firmware


def is_angle_event(name: str) -> bool:
  return name in STEER_EVENTS or name.startswith("angleEps")


class Angle(Feature):
  NAME = "angle"
  VERSION = 4                 # 2: the THETA trim; 3: item M's measurements (meas); 4: V6's limit, speed and rate checks
  SERVICES = ("carStateSP",)
  REPORT_KEYS = REPORT_KEYS
  detect = staticmethod(is_angle)

  def __init__(self, drive):
    super().__init__(drive)
    self.faults: list[list] = []
    self.state = NO_STATE            # carStateSP's angleEps as raw values: cause, feedbackCause, epsReason, atLimit
    self.held = (0, NO_STATE)        # the last state that had a cause, and when
    self.firmware = ""
    self.trim: float | None = None   # the latest thetaTrim on a build with it
    self.trim_max = 0.
    self.learn_s: float | None = None  # learning seconds since the first LEARN, None before it
    self.trim_path: list[tuple[float, float]] = []   # (learn_s, trim) at each change of the trim from the first LEARN
    self.meas_n = 0                  # carStateSP samples with a measurement page seen
    self.lag_hist = [0] * 256        # lag samples by value + 128 (index 0: SAS invalid)
    self.offset: list[int] | None = None    # coarse offset, raw: [min, max, last]
    self.conf_min: int | None = None
    self.abs_ok_n = 0
    self.fine_bad_n = 0
    self.pass_timers: Counter = Counter()   # pass-timer samples by value (counts), passTimer 0 left out
    self.last_lag = 0
    self.pass_peak = 0               # passTimerMax, counts
    self.limit_n = 0                 # carStateSP samples with a LIMIT page seen
    self.limit_counts = [0] * 5      # pages, zone, twin, rate, flag hands-off (the carstate's counts: the largest)
    self.set_ids: set[int] = set()
    self.env_k: list[int] | None = None
    self.rel_x_max = 0
    self.raised_n = 0
    self.c6_ok_n = 0
    self.applied: list[list[int] | None] = [None, None]   # [min, max] of appliedLimit, appliedSlew
    self.speed_diff: list[float] | None = None
    self.speed_abs_max = 0.
    self.rate = [0, 0, 0., 0]        # wheelRateExcursions, ...HandsOff, wheelRateRatioMax, ...StopExcursionsHandsOff
    self.ceiling = [0, 0]            # ceilingOverFrames, ceilingOverMax: the largest

  def on_msg(self, e, at: float) -> None:
    eps = e.carStateSP.zoompilot.angleEps
    self.state = (eps.cause.raw, eps.feedbackCause.raw, eps.epsReason, eps.atLimit)
    if self.state[0]:
      self.held = (e.logMonoTime, self.state)
    if not self.firmware and eps.firmwareBuild:
      self.firmware = f"{eps.firmwareBuild}/{eps.firmwareCalId}"
    dt = self.dt(at, MAX_DT_S)
    if eps.firmwareBuild >= TRIM_BUILD:
      self._trim(eps.thetaTrim, eps.thetaTrimLearn, dt)
    if eps.hasMeasurement:
      self._meas(eps.coarseOffset, eps.coarseConf, eps.lagSample, eps.absOkB, eps.fineBad, eps.passTimer)
    self.pass_peak = max(self.pass_peak, eps.passTimerMax)
    if eps.hasLimit:
      self._limit(eps.limitSetId, eps.limitEnvK, eps.limitFlags, (eps.limitPages, eps.zonePages, eps.twinPages, eps.ratePages,
                                                                 eps.flagPagesHandsOff), eps.appliedLimit, eps.appliedSlew)
    if eps.hasSpeedCheck:
      self._speed(eps.epsSpeedDiff, eps.epsSpeedDiffMax)
    self.rate = [max(self.rate[0], eps.wheelRateExcursions), max(self.rate[1], eps.wheelRateExcursionsHandsOff),
                 max(self.rate[2], eps.wheelRateRatioMax), max(self.rate[3], eps.wheelRateStopExcursionsHandsOff)]
    self.ceiling = [max(self.ceiling[0], eps.ceilingOverFrames), max(self.ceiling[1], eps.ceilingOverMax)]

  def _limit(self, set_id: int, env_k: int, flags: int, counts: tuple, applied_limit: int, applied_slew: int) -> None:
    self.limit_n += 1
    self.limit_counts = [max(a, b) for a, b in zip(self.limit_counts, counts, strict=True)]
    self.set_ids.add(set_id)
    self.env_k = [env_k, env_k] if self.env_k is None else [min(self.env_k[0], env_k), max(self.env_k[1], env_k)]
    self.rel_x_max = max(self.rel_x_max, (flags >> 4) & 3)
    self.raised_n += bool(flags & 0x01)
    self.c6_ok_n += bool(flags & 0x02)
    for i, v in enumerate((applied_limit, applied_slew)):
      if v:
        self.applied[i] = [v, v] if self.applied[i] is None else [min(self.applied[i][0], v), max(self.applied[i][1], v)]

  def _speed(self, diff: float, abs_max: float) -> None:
    self.speed_diff = [diff] * 3 if self.speed_diff is None else [min(self.speed_diff[0], diff), max(self.speed_diff[1], diff), diff]
    self.speed_abs_max = max(self.speed_abs_max, abs_max)

  def limit(self) -> dict | None:
    if not self.limit_n:
      return None
    pages, zone, twin, rate, hands_off = self.limit_counts
    return {"pages": pages, "zone_pages": zone, "twin_pages": twin, "rate_pages": rate, "flag_pages_hands_off": hands_off,
            "set_ids": sorted(self.set_ids), "env_k": self.env_k, "rel_x_max": self.rel_x_max,
            "raised_share": round(self.raised_n / self.limit_n, 4), "c6_ok_share": round(self.c6_ok_n / self.limit_n, 4),
            "applied_limit_u": self.applied[0], "applied_slew": self.applied[1],
            "ceiling_over": {"frames": self.ceiling[0], "max_steps": self.ceiling[1]}}

  def speed_check(self) -> dict | None:
    if self.speed_diff is None:
      return None
    return {"diff_kph": [round(v, 2) for v in self.speed_diff], "abs_max_kph": round(self.speed_abs_max, 2)}

  def wheel_rate(self) -> dict | None:
    if not self.rate[2]:
      return None
    return {"excursions": self.rate[0], "hands_off": self.rate[1], "ratio_max": round(self.rate[2], 3),
            "stop_hands_off": self.rate[3]}

  def _meas(self, offset: int, conf: int, lag: int, abs_ok_b: int, fine_bad: int, pass_timer: int = 0) -> None:
    self.meas_n += 1
    self.lag_hist[lag + 128] += 1
    self.offset = [offset] * 3 if self.offset is None else [min(self.offset[0], offset), max(self.offset[1], offset), offset]
    self.conf_min = conf if self.conf_min is None else min(self.conf_min, conf)
    self.abs_ok_n += abs_ok_b != 0
    self.fine_bad_n += fine_bad != 0
    if lag != LAG_INVALID:
      self.last_lag = lag
    if pass_timer:
      self.pass_timers[pass_timer] += 1

  def pass_timer_us(self) -> tuple[float | None, float | None]:
    """The largest and the 99th percentile (nearest rank) pass timer, us."""
    if not self.pass_timers:
      return None, None
    values = sorted(self.pass_timers)
    rank, run = -(-99 * self.pass_timers.total() // 100), 0
    p99 = values[-1]
    for v in values:
      run += self.pass_timers[v]
      if run >= rank:
        p99 = v
        break
    return round(values[-1] * PASS_TIMER_US, 1), round(p99 * PASS_TIMER_US, 1)

  def meas(self) -> dict | None:
    if not self.meas_n:
      return None
    valid = [(v - 128, n) for v, n in enumerate(self.lag_hist) if n and v]
    n_valid = sum(n for _, n in valid)
    lag = None
    if valid:
      median, run = None, 0
      for v, n in valid:
        run += n
        if 2 * run >= n_valid:
          median = v
          break
      lag = [valid[0][0], median, valid[-1][0]]
    deg = lambda raw: round(raw * DEG16, 4)   # noqa: E731
    pass_max, pass_p99 = self.pass_timer_us()
    return {"coarse_fine_deg": [deg(-lag[2]), deg(-lag[0]), deg(-self.last_lag)] if lag else None,
            "coarse_offset_deg": [deg(v) for v in self.offset], "conf_min": self.conf_min,
            "abs_ok_share": round(self.abs_ok_n / self.meas_n, 4), "fine_bad_share": round(self.fine_bad_n / self.meas_n, 4),
            "lag16": lag, "sas_invalid_share": round(self.lag_hist[0] / self.meas_n, 4), "pass_timer_max_us": pass_max,
            "pass_timer_p99_us": pass_p99}

  def _trim(self, trim: float, learn: bool, dt: float) -> None:
    self.trim = trim
    self.trim_max = max(self.trim_max, abs(trim))
    if learn:
      self.learn_s = 0. if self.learn_s is None else self.learn_s + dt
    if self.learn_s is not None and (not self.trim_path or self.trim_path[-1][1] != trim):
      self.trim_path.append((self.learn_s, trim))

  def converge_s(self) -> float | None:
    if self.learn_s is None or self.trim is None:
      return None
    out = [i for i, (_, trim) in enumerate(self.trim_path) if abs(trim - self.trim) > TRIM_CONVERGE_DEG]
    return self.trim_path[out[-1] + 1][0] if out else 0.

  def on_alert(self, name: str, fault: bool, at: float, mono: int, qlog: str) -> None:
    if not is_angle_event(name):
      return
    cause, feedback, reason, at_limit = self.held[1] if not self.state[0] and mono - self.held[0] <= CAUSE_HOLD_NS else self.state
    self.faults.append([name, at, "fault" if fault else "warning", CAUSES.get(cause, "other"), CAUSES.get(feedback, "other"),
                        reason, at_limit])

  def summary(self) -> dict:
    converge = self.converge_s()
    seen = self.trim is not None
    return {"angle_faults": self.faults, "eps_firmware": self.firmware, "trim_deg": round(self.trim, 4) if seen else None,
            "trim_max_deg": round(self.trim_max, 4) if seen else None,
            "trim_converge_s": round(converge, 1) if converge is not None else None, "meas": self.meas(),
            "pass_timer_peak_us": round(self.pass_peak * PASS_TIMER_US, 1) if self.pass_peak else None, "eps_limit": self.limit(),
            "speed_check": self.speed_check(), "wheel_rate": self.wheel_rate()}
