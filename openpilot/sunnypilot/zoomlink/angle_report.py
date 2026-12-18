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
"""
from openpilot.cereal import custom
from openpilot.sunnypilot.zoomlink.feature import Feature

# upstream's steering faults, the silent self-clearing one, and the angle EPS's own (EventNameZP.angleEps*)
STEER_EVENTS = ("steerTempUnavailable", "steerTempUnavailableSilent", "steerUnavailable")
REPORT_KEYS = ("m", "lat_m", "angle_faults", "eps_firmware", "trim_deg", "trim_max_deg", "trim_converge_s", "git_commit",
               "git_branch", "start")
CAUSE_HOLD_NS = 1_000_000_000   # an alert takes the EPS cause shown up to this long before it: lateral drops the cause
CAUSES = {v: k for k, v in custom.CarStateZP.AngleEps.Cause.schema.enumerants.items()}
NO_STATE = (0, 0, 0, False)
TRIM_BUILD = 0x14             # the first EPS build with the THETA trim
TRIM_CONVERGE_DEG = 0.1
MAX_DT_S = 0.2                # carStateSP gaps longer than this (a missing segment) add no learning time


def is_angle(cp) -> bool:
  from openpilot.sunnypilot.selfdrive.car.mazda_torque_seed import keeps_torque_settings
  return keeps_torque_settings(cp)   # a Mazda on the angle EPS firmware


def is_angle_event(name: str) -> bool:
  return name in STEER_EVENTS or name.startswith("angleEps")


class Angle(Feature):
  NAME = "angle"
  VERSION = 2                 # 2: the THETA trim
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
    self.last_at: float | None = None

  def on_msg(self, e, at: float) -> None:
    eps = e.carStateSP.zoompilot.angleEps
    self.state = (eps.cause.raw, eps.feedbackCause.raw, eps.epsReason, eps.atLimit)
    if self.state[0]:
      self.held = (e.logMonoTime, self.state)
    if not self.firmware and eps.firmwareBuild:
      self.firmware = f"{eps.firmwareBuild}/{eps.firmwareCalId}"
    dt = 0. if self.last_at is None else at - self.last_at
    self.last_at = at
    if eps.firmwareBuild >= TRIM_BUILD:
      self._trim(eps.thetaTrim, eps.thetaTrimLearn, dt)

  def _trim(self, trim: float, learn: bool, dt: float) -> None:
    self.trim = trim
    self.trim_max = max(self.trim_max, abs(trim))
    if learn:
      self.learn_s = 0. if self.learn_s is None else self.learn_s + (dt if 0 < dt <= MAX_DT_S else 0.)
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
            "trim_converge_s": round(converge, 1) if converge is not None else None}
