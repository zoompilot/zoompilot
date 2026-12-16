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
from openpilot.sunnypilot.zoomlink import drives, outbox

QLOG = "qlog.zst"
FAULT_TYPES = ("immediateDisable", "softDisable")
ALERT_TYPES = ("warning",)

_loaded: dict[str, dict] = {}     # finished drives' summaries, read once per process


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
  qlogs = []
  for _, seg in sorted(drives._segments(log_root).get(route, [])):
    if os.path.exists(os.path.join(seg, "qlog.lock")) or os.path.exists(os.path.join(seg, "rlog.lock")):
      return None
    q = os.path.join(seg, QLOG)
    if os.path.isfile(q):
      qlogs.append(q)
  return qlogs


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
  log_root = log_root or Paths.log_root()
  for d in drives.list_drives(limit, log_root):
    if os.path.exists(path(d.route)):
      continue
    qlogs = finished(d.route, log_root)
    if qlogs is None:
      continue
    outbox.write(path(d.route), count(qlogs) | {"segments": len(qlogs)})
    return True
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
