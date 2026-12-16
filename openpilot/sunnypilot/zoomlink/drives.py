"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The drives on this device, read from the log folders loggerd writes (<route>--<segment>/rlog.zst). A drive is a
route; its length is its segments at a minute each, and its start is when its first segment folder was made.
Only rlogs are sent: a qlog is a thinned copy of the same log.
"""
import os
import re
from dataclasses import dataclass

from openpilot.common.hardware.hw import Paths
from openpilot.tools.lib.helpers import RE

SEGMENT_RE = re.compile(fr"^({RE.LOG_ID_V2})--(\d+)$")
LOG_FILE = "rlog.zst"


@dataclass
class Drive:
  route: str
  start: float              # unix time of the first segment on disk
  segments: list[int]       # on disk, ascending


def _segments(log_root: str) -> dict[str, list[tuple[int, str]]]:
  routes: dict[str, list[tuple[int, str]]] = {}
  try:
    names = os.listdir(log_root)
  except FileNotFoundError:
    return routes
  for name in names:
    m = SEGMENT_RE.match(name)
    if m:
      routes.setdefault(m.group(1), []).append((int(m.group(4)), os.path.join(log_root, name)))
  return routes


def list_drives(limit: int, log_root: str | None = None) -> list[Drive]:
  """The newest drives, by loggerd's route counter (a folder's time is wrong until the clock is set)."""
  routes = _segments(log_root or Paths.log_root())
  drives = []
  for route in sorted(routes, reverse=True)[:limit]:
    segs = sorted(routes[route])
    drives.append(Drive(route, os.path.getmtime(segs[0][1]), [n for n, _ in segs]))
  return drives


def segment_logs(route: str, log_root: str | None = None, log_file: str = LOG_FILE) -> tuple[list[tuple[int, str]], bool]:
  """(segment, log path) for every finished segment of a route, and whether it is still recording."""
  logs, recording = [], False
  for n, path in sorted(_segments(log_root or Paths.log_root()).get(route, [])):
    if any(os.path.exists(os.path.join(path, lock)) for lock in ("rlog.lock", "qlog.lock")):
      recording = True
      continue
    log = os.path.join(path, log_file)
    if os.path.isfile(log):
      logs.append((n, log))
  return logs, recording


def size(route: str, log_root: str | None = None) -> int:
  logs, _ = segment_logs(route, log_root)
  return sum(os.path.getsize(p) for _, p in logs)
