"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

How many faults, alerts and bookmarks a drive had, and when it started, for the "send a drive" list and the drive's
report. Read once from a
finished drive's qlogs (selfdriveState at 10 Hz there) and kept in <zoomlink root>/routes/<route>.json: a finished
drive never changes. An alert counts when it comes on: alertType is "<event>/<event type>", so a fault is an alert of
a disengaging type (they show only while engaged) and an alert is a warning. A bookmark is one userBookmark message
(one per press). The start is the first set clock in the drive's initData, wound back to its first message.

On a drive a feature claims from carParams (race_snapshot.Race: Mazda's radar race; angle_report.Angle: the angle EPS
firmware; lateral_report.Lateral: a Mazda's steering against its limits; lane_turn_report.LaneTurn: every car's
turns under a blinker) the same pass also measures the drive
(carState vEgo, carControl longActive / latActive for the parts openpilot held the speed / steered), notes when each
fault came on, hands the feature its messages and alerts, and the feature queues the drive's report on its own, so
those miles and faults reach the server without anyone sending the drive. Each feature has a version: a summary from
before a feature's current version is read again (once, while its qlogs are there), and only that feature reports
again.
"""
import os

from openpilot.common.hardware.hw import Paths
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import ET
from openpilot.sunnypilot.zoomlink.feature import Drive
from openpilot.sunnypilot.zoomlink import angle_report, drives, lane_turn_report, lateral_report, logstream, outbox, race_snapshot

QLOG = "qlog.zst"
FAULT_TYPES = (ET.IMMEDIATE_DISABLE, ET.SOFT_DISABLE)
ALERT_TYPES = (ET.WARNING,)
MAX_GAP_NS = 1_000_000_000  # carState gaps longer than this (a missing segment) add no distance
BASE = ("selfdriveState", "carParams", "userBookmark", "initData")
MEASURE = ("carState", "carControl")
BASE_VERSION = 2   # 2: bookmarks and the start on every drive
FEATURES = (race_snapshot.Race, angle_report.Angle, lateral_report.Lateral, lane_turn_report.LaneTurn)

_loaded: dict[str, dict] = {}     # finished drives' summaries, read once per process
_idle_mtime: float | None = None  # the log folder's mtime when every drive in it had a summary


def routes_dir() -> str:
  return os.path.join(outbox.root(), "routes")


def path(route: str) -> str:
  return os.path.join(routes_dir(), f"{os.path.basename(route)}.json")


def count(qlogs: list[str], features=None) -> tuple[dict, list]:
  """Over the qlogs in order (an unreadable one is skipped): ({"faults": {event: n}, "alerts": {event: n},
  "bookmarks": n, "start": unix s or None (the clock was never set), "v", and per feature whether the drive was one}, the
  features that claimed it). On a claimed drive the summary also has the distance in m driven ("m"), with openpilot's
  longitudinal ("long_m") and lateral ("lat_m") active, "fault_times": [[event, s into the drive]], the build from
  initData, and each feature's own fields."""
  faults: dict[str, int] = {}
  alerts: dict[str, int] = {}
  fault_times: list[list] = []
  dist = dict.fromkeys(("m", "long_m", "lat_m"), 0.)
  info: dict = {}
  bookmarks = 0
  start: int | None = None
  drive = Drive()
  features = FEATURES if features is None else features
  feats = [F(drive) for F in features]
  active: list | None = None          # unknown until carParams: measured meanwhile, then only on a claimed drive
  services = logstream.Services(BASE + MEASURE + tuple(s for f in feats for s in f.SERVICES))
  subs = _subscribers(feats)
  t0 = last_cs = None
  for q in qlogs:
    drive.qlog = q
    try:
      for e in logstream.events(q, services):
        w, mono = e.which(), e.logMonoTime
        t0 = mono if t0 is None else t0
        if w == "selfdriveState":
          t = e.selfdriveState.alertType
          if t and t != drive.alert:
            name, _, kind = t.partition("/")
            fault = kind in FAULT_TYPES
            into = faults if fault else alerts if kind in ALERT_TYPES else None
            if into is not None:
              into[name] = into.get(name, 0) + 1
              at = round((mono - t0) * 1e-9, 1)
              if fault and active != []:
                fault_times.append([name, at])
              for f in feats if active is None else active:
                f.on_alert(name, fault, at, mono, q)
          drive.alert = t
        elif w == "carParams":
          if active is None:
            active = [f for f in feats if f.claim(e.carParams)]
            services.set(BASE + (MEASURE + tuple(s for f in active for s in f.SERVICES) if active else ()))
            subs = _subscribers(active)
        elif w == "carState":
          cs = e.carState
          drive.v, drive.pressed, drive.torque = cs.vEgo, cs.steeringPressed, cs.steeringTorque
          if last_cs is not None and 0 < mono - last_cs < MAX_GAP_NS:
            d = abs(drive.v) * (mono - last_cs) * 1e-9
            dist["m"] += d
            drive.dist = dist["m"]
            dist["long_m"] += d * drive.long_active
            dist["lat_m"] += d * drive.lat_active
          last_cs = mono
        elif w == "carControl":
          drive.long_active, drive.lat_active = e.carControl.longActive, e.carControl.latActive
        elif w == "userBookmark":
          bookmarks += 1
        elif w == "initData":   # one per segment: the build from the first, the start from the first set clock
          info = info or {"git_commit": e.initData.gitCommit[:10], "git_branch": e.initData.gitBranch}
          if start is None and e.initData.wallTimeNanos > 1_600_000_000 * 10**9:
            start = (e.initData.wallTimeNanos - (mono - t0)) // 10**9
        for f in subs.get(w, ()):
          f.on_msg(e, (mono - t0) * 1e-9)
    except Exception:
      continue    # a cut-off or corrupt segment: the rest still counts
  active = active or []
  summary = {"faults": faults, "alerts": alerts, "bookmarks": bookmarks, "start": start, "v": versions(),
             **{f.NAME: f in active for f in feats}}
  if active:
    summary |= {k: round(v) for k, v in dist.items()} | info | {"fault_times": fault_times}
    for f in active:
      summary |= f.summary()
  return summary, active


def _subscribers(feats) -> dict[str, list]:
  """Each service to the features that read it."""
  subs: dict[str, list] = {}
  for f in feats:
    for s in f.SERVICES:
      subs.setdefault(s, []).append(f)
  return subs


def versions() -> dict:
  return {"base": BASE_VERSION, **{F.NAME: F.VERSION for F in FEATURES}}



def stale(old: dict) -> list:
  """The features whose version rose since this summary was written (a summary from before versions: race 1 if it
  had the race fields, else nothing)."""
  seen = old.get("v") if isinstance(old.get("v"), dict) else ({"race": 1} if "race" in old else {})
  return [F for F in FEATURES if seen.get(F.NAME, 0 if F.BACKFILL else F.VERSION) < F.VERSION]


def claimed(qlog: str, features) -> list:
  """The features that claim the drive whose first qlog this is: read up to its carParams only."""
  for e in logstream.events(qlog, ("carParams",)):
    return [F for F in features if F.detect(e.carParams)]
  return []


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
  """Summarize the newest finished drive that has none yet, or whose summary predates a feature's version or
  BASE_VERSION. True when it wrote one. Run offroad only: the qlogs of an hour's drive take a few seconds of CPU; onroad() stops a feature's
  rlog reads once the car starts."""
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
    todo = FEATURES if old is None else stale(old)
    rebase = old is not None and (old.get("v") or {}).get("base", 1) < BASE_VERSION
    if not todo and not rebase:
      continue
    qlogs = finished(d.route, log_root)
    if qlogs is None:
      pending = True
      continue
    if old is not None and (not qlogs or not todo or not claimed(qlogs[0], todo)):
      # an older summary keeps its feature fields: its qlogs are gone, or no feature that rose claims the drive. Its
      # base counts are read again while the qlogs are there, without the features' costlier messages
      s = old | {"v": versions(), **{F.NAME: False for F in todo}}
      if rebase and qlogs:
        s |= count(qlogs, ())[0]
    else:
      s, active = count(qlogs)
      s["segments"] = len(qlogs)
      for f in active:   # before the summary: a crash between the two sends it twice, which the server keeps as one
        if type(f) in todo:
          f.on_drive(d.route, s, onroad)
    outbox.write(path(d.route), s)
    _loaded[d.route] = s
    return True
  if not pending:
    _idle_mtime = mtime
  return False


def _plural(n: int, word: str) -> str:
  return f"{n} {word}" + ("" if n == 1 else "s")


def text(s: dict | None) -> str:
  """'1 bookmark, 2 faults, 5 alerts'; empty for a clean drive or one not read yet."""
  if not s:
    return ""
  parts = []
  if n := s.get("bookmarks"):
    parts.append(_plural(n, "bookmark"))
  if n := sum((s.get("faults") or {}).values()) + (s.get("radar_ended") or 0):
    parts.append(_plural(n, "fault"))
  if n := sum((s.get("alerts") or {}).values()):
    parts.append(_plural(n, "alert"))
  return ", ".join(parts)
