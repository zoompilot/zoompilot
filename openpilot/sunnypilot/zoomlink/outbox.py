"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What zoomlinkd still has to send, as one JSON file each under outbox/: any process can drop one in, and it stays
there across reboots until the server has it.

- report-*.json: {"kind", "t", "body"}, a result the device made on its own (race probe, ...)
- drive-<route>.json: {"route", "t", "done": [segments sent]}, a drive the user picked; it moves to sent/ once
  every segment is up, which is how the drive list knows it was sent
"""
import json
import os
import time

from openpilot.common.hardware import PC
from openpilot.common.hardware.hw import Paths
from openpilot.common.utils import atomic_write


def root() -> str:
  if os.environ.get("ZOOMLINK_ROOT"):
    return os.environ["ZOOMLINK_ROOT"]
  return os.path.join(Paths.comma_home(), "zoomlink") if PC else "/data/zoomlink"


def outbox_dir() -> str:
  return os.path.join(root(), "outbox")


def sent_dir() -> str:
  return os.path.join(root(), "sent")


def write(path: str, data: dict) -> None:
  os.makedirs(os.path.dirname(path), exist_ok=True)
  with atomic_write(path, overwrite=True) as f:
    json.dump(data, f)


def read(path: str) -> dict | None:
  try:
    with open(path) as f:
      return json.load(f)
  except (OSError, ValueError):
    return None


def items() -> list[str]:
  """Paths of everything waiting, oldest first (reports before drives at the same time)."""
  names = [n for n in _names(outbox_dir()) if n.endswith(".json")]
  return [os.path.join(outbox_dir(), n) for n in sorted(names, key=lambda n: (not n.startswith("report-"), n))]


def report(kind: str, body) -> str | None:
  """Queue a report and return its file name, for queued(). Safe from any process; never raises, so a caller's own
  work is never at risk."""
  try:
    t = time.time()  # noqa: TID251  wall clock, the server stores it
    name = f"report-{int(t * 1000)}-{kind}.json"
    write(os.path.join(outbox_dir(), name), {"kind": kind, "t": t, "body": body})
    return name
  except Exception:
    from openpilot.common.swaglog import cloudlog
    cloudlog.exception("zoomlink: could not queue report")
    return None


def queued(name: str) -> bool:
  """The report is still waiting to be sent: zoomlinkd deletes it once the server has it."""
  return os.path.exists(os.path.join(outbox_dir(), os.path.basename(name)))


def is_report(path: str) -> bool:
  return os.path.basename(path).startswith("report-")


def _names(d: str) -> list[str]:
  try:
    return os.listdir(d)
  except FileNotFoundError:
    return []


def picked() -> tuple[set[str], set[str]]:
  """Routes being sent and routes sent, from two directory listings."""
  sending = {n[len("drive-"):-len(".json")] for n in _names(outbox_dir()) if n.startswith("drive-") and n.endswith(".json")}
  sent = {n[:-len(".json")] for n in _names(sent_dir()) if n.endswith(".json")}
  return sending, sent


def drive_path(route: str) -> str:
  return os.path.join(outbox_dir(), f"drive-{route}.json")


def sent_path(route: str) -> str:
  return os.path.join(sent_dir(), f"{route}.json")


def send_drive(route: str) -> None:
  if not os.path.exists(drive_path(route)):
    write(drive_path(route), {"route": route, "t": time.time(), "done": []})  # noqa: TID251


def drive_state(route: str) -> dict | None:
  """{"state": "sending", "done": [...]} or {"state": "sent", ...}, or None if never picked."""
  item = read(drive_path(route))
  if item is not None:
    return {"state": "sending", **item}
  item = read(sent_path(route))
  if item is not None:
    return {"state": "sent", **item}
  return None
