"""Conservative, passive recovery for a wedged Panda/CAN communication stack.

This daemon never opens the Panda or transmits CAN. It samples already-published
health at 1 Hz and asks the managed pandad wrapper to run its normal reset/recover
path only after the vehicle is confirmed stopped and openpilot is disengaged.
"""
from __future__ import annotations

import math
import os
import time
from dataclasses import dataclass
from typing import Any

from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.pandad.signals import PANDA_RECOVERY_SIGNAL


SAMPLE_PERIOD = 1.0
FRESH_SECONDS = 2.0
BAD_SAMPLES_REQUIRED = 3
RECOVERY_COOLDOWN_SECONDS = 60.0
STOPPED_CAR_SPEED = 0.3
STOPPED_GPS_SPEED = 1.0


@dataclass(frozen=True)
class HealthSample:
  ignition_on: bool
  panda_fresh: bool
  can_fresh: bool
  bus_fault: bool
  stopped: bool
  controls_active: bool


class RecoveryPolicy:
  def __init__(self, bad_samples_required: int = BAD_SAMPLES_REQUIRED,
               cooldown: float = RECOVERY_COOLDOWN_SECONDS):
    self.bad_samples_required = bad_samples_required
    self.cooldown = cooldown
    self.bad_samples = 0
    self.last_recovery = -math.inf
    self.recoveries = 0

  def update(self, now: float, sample: HealthSample) -> tuple[bool, str]:
    if not sample.ignition_on:
      self.bad_samples = 0
      return False, "waiting for ignition"

    unhealthy = not sample.panda_fresh or not sample.can_fresh or sample.bus_fault
    if not unhealthy:
      self.bad_samples = 0
      return False, "healthy"

    self.bad_samples += 1
    reason = "Panda stream missing" if not sample.panda_fresh else "CAN stream missing" if not sample.can_fresh else "CAN controller fault"
    if self.bad_samples < self.bad_samples_required:
      return False, f"checking {reason} ({self.bad_samples}/{self.bad_samples_required})"
    if sample.controls_active:
      return False, f"{reason}; waiting for openpilot to disengage"
    if not sample.stopped:
      return False, f"{reason}; waiting for confirmed stop"
    remaining = self.cooldown - (now - self.last_recovery)
    if remaining > 0:
      return False, f"{reason}; retry available in {math.ceil(remaining)}s"

    self.bad_samples = 0
    self.last_recovery = now
    self.recoveries += 1
    return True, reason


def _fresh(sm: messaging.SubMaster, service: str, now: float) -> bool:
  return sm.seen[service] and sm.valid[service] and now - sm.recv_time[service] <= FRESH_SECONDS


def _bus_fault(panda_states: Any) -> bool:
  for state in panda_states:
    if state.heartbeatLost:
      return True
    for name in ("canState0", "canState2"):
      can_state = getattr(state, name)
      if can_state.busOff or can_state.errorPassive:
        return True
  return False


def _stopped(sm: messaging.SubMaster, now: float) -> bool:
  observations: list[bool] = []
  if _fresh(sm, "carState", now):
    observations.append(abs(float(sm["carState"].vEgo)) <= STOPPED_CAR_SPEED)
  for service in ("gpsLocation", "gpsLocationExternal"):
    if _fresh(sm, service, now):
      observations.append(abs(float(sm[service].speed)) <= STOPPED_GPS_SPEED)
  return bool(observations) and all(observations)


def _pandad_pid(manager_state: Any) -> int | None:
  for process in manager_state.processes:
    if process.name == "pandad" and process.running and process.pid > 1:
      return int(process.pid)
  return None


def _put_status(params: Params, state: str, detail: str, recoveries: int) -> None:
  params.put("PandaAutoRecoveryStatus", f"{state}: {detail}; {recoveries} recoveries this daemon run")


def main() -> None:
  params = Params()
  services = ["pandaStates", "can", "carState", "selfdriveState", "managerState", "gpsLocation", "gpsLocationExternal"]
  sm = messaging.SubMaster(services)
  policy = RecoveryPolicy()
  next_sample = time.monotonic()
  last_status = ""

  while True:
    sm.update(100)
    now = time.monotonic()
    if now < next_sample:
      continue
    next_sample = now + SAMPLE_PERIOD

    panda_fresh = _fresh(sm, "pandaStates", now) and len(sm["pandaStates"]) > 0
    ignition = any(state.ignitionLine or state.ignitionCan for state in sm["pandaStates"]) if panda_fresh else not params.get_bool("IsOffroad")
    controls_active = bool(sm["selfdriveState"].active) if _fresh(sm, "selfdriveState", now) else True
    sample = HealthSample(
      ignition_on=ignition,
      panda_fresh=panda_fresh,
      can_fresh=_fresh(sm, "can", now),
      bus_fault=_bus_fault(sm["pandaStates"]) if panda_fresh else False,
      stopped=_stopped(sm, now),
      controls_active=controls_active,
    )
    recover, detail = policy.update(now, sample)
    state = "recovering" if recover else "monitoring"
    status_key = f"{state}:{detail}:{policy.recoveries}"
    if status_key != last_status:
      _put_status(params, state, detail, policy.recoveries)
      cloudlog.event("panda_auto_recovery.status", state=state, detail=detail,
                     recoveries=policy.recoveries, sample=sample.__dict__)
      last_status = status_key

    if not recover:
      continue
    pid = _pandad_pid(sm["managerState"]) if _fresh(sm, "managerState", now) else None
    if pid is None:
      _put_status(params, "blocked", "pandad process unavailable", policy.recoveries)
      cloudlog.error("Panda auto-recovery could not locate the managed pandad process")
      continue
    try:
      os.kill(pid, PANDA_RECOVERY_SIGNAL)
      cloudlog.warning(f"Panda auto-recovery signaled pandad pid {pid}; openpilot remains disengaged")
    except (ProcessLookupError, PermissionError):
      cloudlog.exception("Panda auto-recovery could not signal pandad")


if __name__ == "__main__":
  main()
