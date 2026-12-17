"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

How many faults and alerts a drive had, for the "send a drive" list and the drive's report. Read once from a
finished drive's qlogs (selfdriveState at 10 Hz there) and kept in <zoomlink root>/routes/<route>.json: a finished
drive never changes. An alert counts when it comes on: alertType is "<event>/<event type>", so a fault is an alert of
a disengaging type (they show only while engaged) and an alert is a warning.

On a Mazda radar race drive (carParams) the same pass also measures the drive (carState vEgo, and carControl
longActive for the part openpilot held the speed) and notes when each fault came on, and race_snapshot queues the
drive's "race" report on its own, so race miles and faults reach the server without anyone sending the drive.
"""
import os

from openpilot.common.hardware.hw import Paths
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import ET
from openpilot.sunnypilot.zoomlink import drives, logstream, outbox, race_snapshot

QLOG = "qlog.zst"
FAULT_TYPES = (ET.IMMEDIATE_DISABLE, ET.SOFT_DISABLE)
ALERT_TYPES = (ET.WARNING,)
MAX_GAP_NS = 1_000_000_000  # carState gaps longer than this (a missing segment) add no distance
SERVICES = ("selfdriveState", "carState", "carControl", "carParams", "initData")

_loaded: dict[str, dict] = {}     # finished drives' summaries, read once per process
_idle_mtime: float | None = None  # the log folder's mtime when every drive in it had a summary


def routes_dir() -> str:
  return os.path.join(outbox.root(), "routes")


def path(route: str) -> str:
  return os.path.join(routes_dir(), f"{os.path.basename(route)}.json")


def is_race(cp) -> bool:
  from opendbc.car.mazda.values import radar_race
  return cp.brand == "mazda" and radar_race(cp)


def count(qlogs: list[str]) -> dict:
  """Over the qlogs in order (an unreadable one is skipped): {"faults": {event: n}, "alerts": {event: n}, "race"},
  and on a radar race drive also the distance in m driven ("m") and with openpilot's longitudinal active ("long_m"),
  "fault_times": [[event, s into the drive]], the build and start time from initData, and "_race_faults":
  [[qlog, logMonoTime, s into the drive]] of each race fault, for its snapshot (not kept)."""
  faults: dict[str, int] = {}
  alerts: dict[str, int] = {}
  fault_times: list[list] = []
  race_faults: list[list] = []
  out: dict = {"m": 0.0, "long_m": 0.0}
  race: bool | None = None    # unknown until carParams: measured meanwhile, then only on a race drive
  prev = ""
  t0 = last_cs = None
  long_active = False
  for q in qlogs:
    try:
      for e in logstream.events(q, SERVICES):
        w = e.which()
        if t0 is None:
          t0 = e.logMonoTime
        if w == "selfdriveState":
          t = e.selfdriveState.alertType
          if t and t != prev:
            name, _, kind = t.partition("/")
            into = faults if kind in FAULT_TYPES else alerts if kind in ALERT_TYPES else None
            if into is not None:
              into[name] = into.get(name, 0) + 1
            if kind in FAULT_TYPES and race is not False:
              at = round((e.logMonoTime - t0) * 1e-9, 1)
              fault_times.append([name, at])
              if name in race_snapshot.RACE_FAULTS:
                race_faults.append([q, e.logMonoTime, at])
          prev = t
        elif race is False:
          continue
        elif w == "carState":
          if last_cs is not None and 0 < e.logMonoTime - last_cs < MAX_GAP_NS:
            d = abs(e.carState.vEgo) * (e.logMonoTime - last_cs) * 1e-9
            out["m"] += d
            if long_active:
              out["long_m"] += d
          last_cs = e.logMonoTime
        elif w == "carControl":
          long_active = e.carControl.longActive
        elif w == "carParams":
          race = bool(race) or is_race(e.carParams)
        elif w == "initData" and "git_commit" not in out:
          out["git_commit"] = e.initData.gitCommit[:10]
          out["git_branch"] = e.initData.gitBranch
          if e.initData.wallTimeNanos > 1_600_000_000 * 10**9:   # a set clock
            out["start"] = e.initData.wallTimeNanos // 10**9
    except Exception:
      continue    # a cut-off or corrupt segment: the rest still counts
  summary = {"faults": faults, "alerts": alerts, "race": bool(race)}
  if not race:
    return summary
  out["m"], out["long_m"] = round(out["m"]), round(out["long_m"])
  return summary | out | {"fault_times": fault_times, "_race_faults": race_faults}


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


def step(limit: int, log_root: str | None = None, onroad=lambda: False) -> bool:
  """Summarize the newest finished drive that has none yet (or one from before the race fields, while its qlogs are
  there). True when it wrote one. Run offroad only: the qlogs of an hour's drive take a few seconds of CPU; onroad()
  stops a race drive's snapshots once the car starts."""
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
    old = load(d.route)
    if old is not None and "race" in old:
      continue
    qlogs = finished(d.route, log_root)
    if qlogs is None:
      pending = True
      continue
    if old is not None and not qlogs:   # an older summary whose qlogs are gone keeps its counts
      continue
    s = count(qlogs) | {"segments": len(qlogs)}
    race_faults = s.pop("_race_faults", [])
    if s["race"]:   # before the summary: a crash between the two sends it twice, which the server keeps as one
      race_snapshot.on_drive(d.route, s, race_faults, onroad)
    outbox.write(path(d.route), s)
    _loaded[d.route] = s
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
