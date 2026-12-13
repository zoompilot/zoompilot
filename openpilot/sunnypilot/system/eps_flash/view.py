"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the developer page shows for an EpsFlashStatus snapshot (epsflashd.Daemon.snapshot). No UI imports, so
it is tested without a window.

One status card says what the EPS has (or what is running, or how the last operation ended), with at most one
short line. While an operation runs, or after one stopped, a steps card shows where it is: the last finished
step, the current one with its percent, the next. One primary action per state, a secondary only for an
unfinished flash. The page reads the EPS by itself when it opens and the daemon reads it again after every
operation, so there is no read button. Detail (blocks, CRCs, erase counts, paths) is in the log.
"""
from openpilot.sunnypilot.system.eps_flash.session import STOCK_F188

TITLES = {
  "backup": "back up",
  "install": "install angle firmware",
  "update": "update",
  "finish": "finish install",
  "restore_stock": "restore stock",
  "stop": "stop",
  "log": "view log",
}
ACTIONS = tuple(TITLES)

# the one confirmation of an erasing action: the mici slider
SLIDER = {"install": "slide to install", "update": "slide to update", "restore_stock": "slide to restore",
          "finish": "slide to install"}

LINE_MAX = 26      # characters on one line of a mici card at its font; longer text drops words, never shrinks

# an unmet gate as what to do (gate texts from epsflashd.gate_problems); first match wins
# The engine: a backup runs with it running (or a charger), an install with it off and a charger on.
GATE_WORDS = (("key refused", "car off 10 min"), ("car not read", "start car once"),
              ("onroad", "going offroad"), ("controls running", "going offroad"), ("ignition off", "ignition on"),
              ("engine running:", "engine off, charger on"), ("no engine signal", "wait"),
              ("engine off: start", "start engine"), ("no battery voltage", "wait"),
              ("charger on)", "charger on"), ("battery", "start engine"),
              ("not a Mazda", "not a Mazda"), ("no panda", "wait"), ("no deviceState", "wait"),
              ("flash safety mode", "wait"))
VOLT_WORDS = ("charger on", "start engine")      # shown with the voltage the gate saw
BACKUP_TIME = "takes about 35 min"       # the tester's backup, 2026-12-07: 21:12 to 21:46

RUNNING = {"identify": "Reading EPS", "backup": "Backing up", "install": "Installing", "update": "Updating",
           "finish": "Installing",
           "restore_stock": "Restoring"}
# the camera latches an LKAS fault while the EPS is in its boot, and other modules log it as missing: a restart
# clears the dash
DONE = {"backup": ("Backed up", "copy backup off device"), "install": ("Installed", "restart the car"),
        "update": ("Updated", "restart the car"), "finish": ("Installed", "restart the car"),
        "restore_stock": ("Restored", "restart the car")}

STALE_S = 3.0        # a status older than this: the flasher is not running
START_GRACE_S = 6.0  # no status at all this long after the page opened: the flasher is not running

# why an operation (or a read) stopped, as (title, line)
REASONS = {"key": ("Key refused", "car off 10 min, then retry"),
           "programming": ("EPS said not now", "engine off, charger on"),
           "panda": ("Panda not ready", "restart the comma"),
           "vin": ("Car not read yet", "start car once")}
MARK = {"done": "ok", "fail": "failed", "todo": ""}


def short(text: str | None, n: int = LINE_MAX) -> str:
  t = (text or "").strip()
  if len(t) <= n:
    return t
  return t[:n].rsplit(" ", 1)[0]


def gate_phrase(gates: list[str] | None, volts: float | None = None) -> str:
  """'ignition on, engine on': what to do, at most two parts. A battery gate shows the voltage it saw."""
  words: list[str] = []
  for g in gates or []:
    w = next((w for k, w in GATE_WORDS if k in g), None)
    if w and w not in words:
      words.append(w)
  words = words[:2]
  if volts is not None:
    k = next((k for k, w in enumerate(words) if w in VOLT_WORDS), None)
    if k is not None:
      words[k] = f"{volts:.1f} V, {words[k]}"
  return short(", ".join(words))


def _ident(st: dict) -> dict:
  return st.get("identity") or {}


def firmware(st: dict) -> str:
  """What the EPS holds: stock / angle / unfinished / unknown / none (no answer) / unread."""
  i = _ident(st)
  where = i.get("where")
  if where == "boot" or (where is None and st.get("interrupted")):
    return "unfinished"
  if where is None:
    return "unread"
  if where != "app":
    return "none"
  if i.get("modified"):
    return "angle" if i.get("verified") or i.get("recognized") else "unknown"
  return "stock" if i.get("f188") == STOCK_F188 else "unknown"


def _primary_gates(st: dict) -> list[str]:
  if firmware(st) == "stock" and not (st.get("offers") or {}).get("flash"):
    return st.get("gates_backup") or []
  return st.get("gates_erase") or []


def _running(st: dict) -> bool:
  return bool(st.get("busy")) or st.get("state") == "running"


def busy(st: dict | None) -> bool:
  return _running(st or {})


def stale(st: dict | None, now: float, opened: float) -> bool:
  """The flasher is not running: no status since the page opened (after a grace), or its last one is old."""
  if not st:
    return now - opened > START_GRACE_S
  t = st.get("t")
  return isinstance(t, (int, float)) and now - t > STALE_S


def status(st: dict | None, is_stale: bool = False) -> tuple[str, str]:
  """The one status card: (title, line)."""
  if is_stale:
    return "Flasher not running", "restart the comma"
  st = st or {}
  if st.get("error") and not st.get("identity"):
    return "Flasher error", short(st["error"])
  state = st.get("state", "idle")
  action = st.get("action") or ""
  reason = (st.get("result") or {}).get("reason")
  if _running(st):
    title = RUNNING.get(action, "Working")
    pct = int(st.get("pct") or 0)
    if action == "identify":
      return title, ""
    if action == "backup":
      eta = st.get("eta_s")
      return title, f"{pct}%, {max(1, round(eta / 60))} min left" if isinstance(eta, (int, float)) else f"{pct}%"
    return title, f"{pct}%, don't turn off"
  if state in ("failed", "fatal") and reason in REASONS and not (state == "fatal" and action != "identify"):
    if reason == "programming" and (st.get("result") or {}).get("hint") == "cycle":
      return REASONS[reason][0], "ignition off/on, no engine"
    return REASONS[reason]
  if action == "identify" and state in ("failed", "fatal") and not _ident(st):
    return "Can't read EPS", short((st.get("result") or {}).get("msg") or "")
  if st.get("key_refused") and firmware(st) in ("stock", "angle", "unfinished"):
    return REASONS["key"]
  if action != "identify" and state == "fatal":
    j = st.get("journal") or {}
    then = "restore stock" if j.get("lock_refusal") or j.get("direction") == "restore" else "finish install"
    return "Stopped", f"power-cycle, then {then}"
  if action != "identify" and state == "failed":
    return "Stopped", "nothing changed"
  if action == "restore_stock" and state == "done" and _ident(st).get("modified"):
    return "Kept old firmware", "a block refused its erase"     # repair could only complete the old release
  if action != "identify" and state == "done" and action in DONE:
    if action == "backup":
      # the next step is the install: say what it needs (engine off, a charger) before the reminder
      return DONE["backup"][0], gate_phrase(st.get("gates_erase"), st.get("battery_v")) or DONE["backup"][1]
    return DONE[action]
  fw = firmware(st)
  gate = gate_phrase(_primary_gates(st), st.get("battery_v"))
  if fw == "unfinished":
    return "Flash unfinished", gate or "no steering assist"
  if fw == "angle":
    i = _ident(st)
    o = st.get("offers") or {}
    sub = f"build {i['build']:02X}" if isinstance(i.get("build"), int) else short(i.get("image") or "")
    if o.get("update"):
      to = o.get("update_to")
      sub = short(f"{sub}, update to {to:02X}" if isinstance(to, int) else f"{sub}, update available")
    return "Angle firmware", gate or sub
  if fw == "stock":
    # the backup lives only on the device until someone copies it off; say so until the install
    if not gate and st.get("backup") and (st.get("offers") or {}).get("flash"):
      return "Stock firmware", "copy backup off device"
    if not gate and (st.get("offers") or {}).get("backup") and not (st.get("offers") or {}).get("flash"):
      return "Stock firmware", BACKUP_TIME
    return "Stock firmware", gate
  if fw == "unknown":
    return "Unknown firmware", "not supported"
  if fw == "none":
    return "No EPS answer", gate or "ignition on"
  return "EPS firmware", gate or "starting"


def _row(s: dict) -> tuple[str, str, str]:
  if s["state"] == "run":
    return s["label"], f"{s['pct']}%" if s.get("pct") is not None else "now", "run"
  return s["label"], MARK.get(s["state"], ""), s["state"]


def steps(st: dict | None) -> list[tuple[str, str, str]] | None:
  """While an operation runs, or after it stopped: (label, mark, state) for the last finished step, the current
  (or failed) one and the next. None when there is nothing to show."""
  st = st or {}
  seq = st.get("steps") or []
  stopped = st.get("state") in ("failed", "fatal") and st.get("action") != "identify"
  if not seq or not (_running(st) or stopped):
    return None
  cur = next((k for k, s in enumerate(seq) if s["state"] in ("run", "fail")), None)
  if cur is None:
    cur = next((k for k, s in enumerate(seq) if s["state"] == "todo"), len(seq) - 1)
  lo = max(0, min(cur - 1, len(seq) - 3))
  return [_row(s) for s in seq[lo:lo + 3]]


def steps_all(st: dict | None) -> list[tuple[str, str, str]]:
  """Every step of the last operation, for the log page."""
  return [_row(s) for s in (st or {}).get("steps") or []]


def _stop_allowed(st: dict) -> bool:
  """Stop only where it changes nothing: a backup, or an install / restore from the running application before
  its first erase. After an erase, or when the unit already sits in its boot, it is not offered."""
  if st.get("action") == "backup":
    return True
  if st.get("action") == "identify":
    return False
  return not st.get("erasing_started") and not st.get("from_boot")


def buttons(st: dict | None) -> list[tuple[str, bool]]:
  """(action, enabled), primary first. Greyed by the gates, with no extra line (the status card says why)."""
  st = st or {}
  if _running(st):
    return [("stop", True)] if _stop_allowed(st) else []
  log = [("log", True)] if st.get("log") else []
  o = st.get("offers") or {}
  ready_erase = not (st.get("gates_erase") or [])
  ready_backup = not (st.get("gates_backup") or [])
  fw = firmware(st)
  j = st.get("journal") or {}
  out: list[tuple[str, bool]] = []
  if fw == "stock":
    if o.get("flash"):
      out.append(("install", ready_erase))
    else:
      out.append(("backup", bool(o.get("backup")) and ready_backup))
  elif fw == "angle":
    if o.get("update"):
      out.append(("update", ready_erase))
    out.append(("restore_stock", bool(o.get("restore")) and ready_erase))
  elif fw == "unfinished":
    if o.get("resume") and j.get("direction") in ("flash", "update") and not j.get("lock_refusal"):
      out.append(("finish", ready_erase))
    if o.get("restore") or o.get("release") or o.get("repair"):
      out.append(("restore_stock", ready_erase))
  return out + log


def log_path_short(path: str | None) -> str:
  """/data/eps_flash/<VIN>/logs/<file> as eps_flash/logs/<file>."""
  return "eps_flash/logs/" + path.rsplit("/", 1)[-1] if path else ""


def log_lines(st: dict | None) -> list[str]:
  """Short sentences of the last operation (no hex); the file has everything."""
  return list((st or {}).get("plain") or [])[-8:]
