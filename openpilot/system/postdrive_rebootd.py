#!/usr/bin/env python3
"""Reboot the device once after each drive, after it has sat offroad for a while.

Stopgap for the TSS3 Corolla signer. After a long offroad stretch the EPS
signer can stay silent until the panda/device restarts: in Dec 2026 logs, two
drives started at 16 h and 19 h of panda uptime never received a single signer
response, while the next drive after a fresh boot had responses immediately.

The signer is installed when pandad catches the EPS at vehicle wake, with
tss3oracled armed and waiting while the car is off. Rebooting a few minutes
after the car is switched off resets the panda and re-arms that path well
before the next ignition. If the car is started again while the device is
rebooting (~1 min), that one wake can be missed.

Disable with the Tss3PostDriveReboot param:
  echo -n 0 > /data/params/d/Tss3PostDriveReboot
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Protocol

OFFROAD_DELAY_S = 5 * 60   # reboot after this long offroad following a drive
MIN_DRIVE_S = 30           # onroad stints shorter than this don't count as a drive
ORACLE_STATUS_PATH = Path("/data/tss3-oracle-auto-status.json")
ORACLE_BUSY_STATES = {"triggered", "running"}
ORACLE_BUSY_MAX_AGE_S = 10 * 60  # a "running" status older than this is stale


class ParamsLike(Protocol):
  def get_bool(self, key: str) -> bool: ...
  def get(self, key: str): ...


class PostDriveReboot:
  """Tracks onroad/offroad transitions; update() returns True once a reboot is due."""

  def __init__(self, offroad_delay_s: float = OFFROAD_DELAY_S, min_drive_s: float = MIN_DRIVE_S):
    self.offroad_delay_s = offroad_delay_s
    self.min_drive_s = min_drive_s
    self.onroad_since: float | None = None
    self.offroad_since: float | None = None
    self.drove = False

  def update(self, started: bool, now: float) -> bool:
    if started:
      if self.onroad_since is None:
        self.onroad_since = now
      if now - self.onroad_since >= self.min_drive_s:
        self.drove = True
      self.offroad_since = None
      return False

    self.onroad_since = None
    if not self.drove:
      return False
    if self.offroad_since is None:
      self.offroad_since = now
    return now - self.offroad_since >= self.offroad_delay_s


def oracle_busy(status_path: Path = ORACLE_STATUS_PATH, now_ns: int | None = None) -> bool:
  """True while tss3oracled reports a signer bringup in progress."""
  try:
    status = json.loads(status_path.read_text(encoding="utf-8"))
  except (OSError, ValueError):
    return False
  if not isinstance(status, dict) or status.get("state") not in ORACLE_BUSY_STATES:
    return False
  stamp = status.get("monotonic_ns")
  if not isinstance(stamp, int):
    return True
  now_ns = time.monotonic_ns() if now_ns is None else now_ns
  return 0 <= now_ns - stamp <= ORACLE_BUSY_MAX_AGE_S * 1_000_000_000


def blocked_reason(params: ParamsLike, status_path: Path = ORACLE_STATUS_PATH, now_ns: int | None = None) -> str | None:
  """Why a due reboot should wait, or None if it can go ahead."""
  for key in ("DoReboot", "DoShutdown", "DoUninstall"):
    if params.get_bool(key):
      return f"{key} already set"
  updater_state = params.get("UpdaterState")
  if isinstance(updater_state, bytes):
    updater_state = updater_state.decode(errors="replace")
  if isinstance(updater_state, str) and "finaliz" in updater_state.lower():
    return "update is being finalized"
  if oracle_busy(status_path, now_ns):
    return "TSS3 signer bringup in progress"
  return None


def main() -> None:
  from openpilot.cereal import messaging
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog

  params = Params()
  sm = messaging.SubMaster(["deviceState"])
  tracker = PostDriveReboot()
  last_block = None

  while True:
    sm.update(1000)
    started = sm.seen["deviceState"] and sm["deviceState"].started
    if not tracker.update(bool(started), time.monotonic()):
      last_block = None
      continue

    reason = blocked_reason(params)
    if reason is not None:
      if reason != last_block:
        cloudlog.warning(f"postdrive_rebootd: reboot due but waiting: {reason}")
        last_block = reason
      continue

    cloudlog.warning(f"postdrive_rebootd: offroad {OFFROAD_DELAY_S} s after a drive, rebooting")
    params.put_bool("DoReboot", True)
    return  # manager exits its loop and reboots


if __name__ == "__main__":
  main()
