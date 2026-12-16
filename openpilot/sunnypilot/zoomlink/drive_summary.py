"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

How many faults and alerts a drive had, for the "send a drive" list and the drive's report. Read once from a
finished drive's qlogs (selfdriveState at 10 Hz there) and kept in <zoomlink root>/routes/<route>.json: a finished
drive never changes. An alert counts when it comes on: alertType is "<event>/<event type>", so a fault is an alert of
a disengaging type (they show only while engaged) and an alert is a warning.
"""
import os

import zstandard

from openpilot.common.hardware.hw import Paths
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import ET
from openpilot.sunnypilot.zoomlink import drives, outbox

QLOG = "qlog.zst"
FAULT_TYPES = (ET.IMMEDIATE_DISABLE, ET.SOFT_DISABLE)
ALERT_TYPES = (ET.WARNING,)

_loaded: dict[str, dict] = {}     # finished drives' summaries, read once per process
_idle_mtime: float | None = None  # the log folder's mtime when every drive in it had a summary


def routes_dir() -> str:
  return os.path.join(outbox.root(), "routes")


def path(route: str) -> str:
  return os.path.join(routes_dir(), f"{os.path.basename(route)}.json")


def count(qlogs: list[str]) -> dict:
  """{"faults": {event: n}, "alerts": {event: n}} over the qlogs in order; an unreadable one is skipped."""
  from openpilot.cereal import log
  faults: dict[str, int] = {}
  alerts: dict[str, int] = {}
  prev = ""
  for q in qlogs:
    try:
      with open(q, "rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as r:
        dat = r.read()
      for e in log.Event.read_multiple_bytes(dat):
        if e.which() != "selfdriveState":
          continue
        t = e.selfdriveState.alertType
        if t and t != prev:
          name, _, kind = t.partition("/")
          into = faults if kind in FAULT_TYPES else alerts if kind in ALERT_TYPES else None
          if into is not None:
            into[name] = into.get(name, 0) + 1
        prev = t
    except Exception:
      continue    # a cut-off or corrupt segment: the rest still counts
  return {"faults": faults, "alerts": alerts}


def finished(route: str, log_root: str) -> list[str] | None:
  """The route's qlogs, or None while a segment is still being written."""
  logs, recording = drives.segment_logs(route, log_root, QLOG)
  return None if recording else [q for _, q in logs]


def load(route: str) -> dict | None:
  if route in _loaded:
    return _loaded[route]
  s = outbox.read(path(route))
  if isinstance(s, dict):
    _loaded[route] = s
    return s
  return None


def step(limit: int, log_root: str | None = None) -> bool:
  """Summarize the newest finished drive that has none yet. True when it wrote one. Run offroad only: the qlogs of
  an hour's drive take a few seconds of CPU."""
  global _idle_mtime
  log_root = log_root or Paths.log_root()
  try:
    mtime = os.stat(log_root).st_mtime
  except OSError:
    return False
  if mtime == _idle_mtime:      # no segment added or deleted since every drive had one
    return False
  pending = False
  for d in drives.list_drives(limit, log_root):
    if os.path.exists(path(d.route)):
      continue
    qlogs = finished(d.route, log_root)
    if qlogs is None:
      pending = True
      continue
    outbox.write(path(d.route), count(qlogs) | {"segments": len(qlogs)})
    return True
  if not pending:
    _idle_mtime = mtime
  return False


def _plural(n: int, word: str) -> str:
  return f"{n} {word}" + ("" if n == 1 else "s")


def text(s: dict | None) -> str:
  """'2 faults, 5 alerts'; empty for a clean drive or one not read yet."""
  if not s:
    return ""
  parts = []
  if n := sum((s.get("faults") or {}).values()):
    parts.append(_plural(n, "fault"))
  if n := sum((s.get("alerts") or {}).values()):
    parts.append(_plural(n, "alert"))
  return ", ".join(parts)
