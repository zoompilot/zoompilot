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
"""
from openpilot.cereal import custom
from openpilot.sunnypilot.zoomlink import outbox

# upstream's steering faults, the silent self-clearing one, and the angle EPS's own (EventNameZP.angleEps*)
STEER_EVENTS = ("steerTempUnavailable", "steerTempUnavailableSilent", "steerUnavailable")
REPORT_KEYS = ("m", "lat_m", "angle_faults", "eps_firmware", "git_commit", "git_branch", "start")
CAUSE_HOLD_NS = 1_000_000_000   # an alert takes the EPS cause shown up to this long before it: lateral drops the cause
CAUSES = {v: k for k, v in custom.CarStateZP.AngleEps.Cause.schema.enumerants.items()}
NO_STATE = (0, 0, 0, False)


def is_angle(cp) -> bool:
  from openpilot.sunnypilot.selfdrive.car.mazda_torque_seed import keeps_torque_settings
  return keeps_torque_settings(cp)   # a Mazda on the angle EPS firmware


def is_angle_event(name: str) -> bool:
  return name in STEER_EVENTS or name.startswith("angleEps")


class Angle:
  NAME = "angle"
  VERSION = 1
  SERVICES = ("carStateSP",)
  detect = staticmethod(is_angle)

  def __init__(self):
    self.faults: list[list] = []
    self.state = NO_STATE            # carStateSP's angleEps as raw values: cause, feedbackCause, epsReason, atLimit
    self.held = (0, NO_STATE)        # the last state that had a cause, and when
    self.firmware = ""

  def on_msg(self, e) -> None:
    eps = e.carStateSP.zoompilot.angleEps
    self.state = (eps.cause.raw, eps.feedbackCause.raw, eps.epsReason, eps.atLimit)
    if self.state[0]:
      self.held = (e.logMonoTime, self.state)
    if not self.firmware and eps.firmwareBuild:
      self.firmware = f"{eps.firmwareBuild}/{eps.firmwareCalId}"

  def on_alert(self, name: str, fault: bool, at: float, mono: int, qlog: str) -> None:
    if not is_angle_event(name):
      return
    cause, feedback, reason, at_limit = self.held[1] if not self.state[0] and mono - self.held[0] <= CAUSE_HOLD_NS else self.state
    self.faults.append([name, at, "fault" if fault else "warning", CAUSES.get(cause, "other"), CAUSES.get(feedback, "other"),
                        reason, at_limit])

  def summary(self) -> dict:
    return {"angle_faults": self.faults, "eps_firmware": self.firmware}

  def on_drive(self, route: str, s: dict, onroad=lambda: False) -> None:
    outbox.report("angle", {"route": route, **{k: s[k] for k in REPORT_KEYS if k in s}})
