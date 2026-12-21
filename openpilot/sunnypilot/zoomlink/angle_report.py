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
"""
from collections import Counter

from openpilot.cereal import custom
from openpilot.sunnypilot.zoomlink.feature import Feature

# upstream's steering faults, the silent self-clearing one, and the angle EPS's own (EventNameZP.angleEps*)
STEER_EVENTS = ("steerTempUnavailable", "steerTempUnavailableSilent", "steerUnavailable")
REPORT_KEYS = ("m", "lat_m", "angle_faults", "eps_firmware", "trim_deg", "trim_max_deg", "trim_converge_s", "meas",
               "git_commit", "git_branch", "start")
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
  VERSION = 3                 # 2: the THETA trim; 3: item M's measurements (meas)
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
            "trim_converge_s": round(converge, 1) if converge is not None else None, "meas": self.meas()}
