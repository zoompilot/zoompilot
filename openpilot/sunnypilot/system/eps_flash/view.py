"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the developer page shows for an EpsFlashStatus snapshot (epsflashd.Daemon.snapshot). No UI imports, so
it is tested without a window.

One card, laid out as the models page's download card: a header (what to do, or what is running), a small line, a
bar when there is something to wait for, and a detail sentence that wraps into the rest of the card. On the stock
install path the card walks the owner's procedure as five steps (card()): back up with the engine running, the
engine off 2 min (a countdown to REST_S, ignition on or off, cut short when the bus goes quiet), ignition on without
the engine (START twice, no brake), install, restart. An angle unit with an update offered gets the same rest cards
without the steps. Every other state (an unfinished flash, a stop, a refusal) is status(): a title and a sentence.
While an operation runs, or after one stopped, a steps card shows where it is: the last finished step, the current
one with its percent, the next. One primary action per state, a secondary only for an unfinished flash. The page
reads the EPS by itself when it opens and the daemon reads it again after every operation, so there is no read
button. Detail (blocks, CRCs, erase counts, paths) is in the log.
"""
import functools
import re
from typing import NamedTuple

from openpilot.sunnypilot.system.eps_flash.session import STOCK_F188, load_releases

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
              ("engine running: switch", "engine off, charger on"), ("START twice", "car off 2 min"),
              ("no engine signal", "wait"),
              ("engine off: start", "start engine"), ("no battery voltage", "wait"),
              ("charger on)", "charger on"), ("battery", "start engine"),
              ("not a Mazda", "not a Mazda"), ("no panda", "wait"), ("no deviceState", "wait"),
              ("flash safety mode", "wait"))
VOLT_WORDS = ("charger on", "start engine")      # shown with the voltage the gate saw

# an unmet gate as a sentence for the card's detail, which wraps (3 lines on a status card, 2 under a step line);
# first match wins. The battery leads: a charger fixes it at once, and keeps the comma up through a rest.
TEXT_BUDGET = 66        # characters a 3-line detail holds at the mici's 32 pt, with room for word wrap
LOW_BATTERY_V = 12.0    # under this, the comma may shut down while the car rests (power_monitoring: 11.8 V)
GATE_TEXT = (("key refused", "The EPS refused the key. Car off 10 min, then try again."),
             ("car not read", "Start the car once with the comma on."),
             ("onroad", "Going offroad."), ("controls running", "Going offroad."),
             ("engine running: switch the engine", "Switch the engine off. 12 V charger recommended."),
             ("engine running", "Switch the engine off, then wait 4 min."),
             ("ignition off", "Ignition on: press START twice, no brake."),
             ("no engine signal", "Waiting for the engine signal."),
             ("engine off: start", "Start the engine, or use a 12 V charger."),
             ("no battery voltage", "Reading the battery."),
             ("not a Mazda", "Not a Mazda."), ("no panda", "Waiting for the panda."),
             ("no deviceState", "Waiting for the comma."), ("flash safety mode", "Waiting for the panda."))
BATTERY_RE = re.compile(r"battery ([\d.]+) V, need ([\d.]+) V \((.*)\)")
BACKUP_TIME = "takes about 17 min"       # one code read (923 s) and one data read (79 s), the 2026-12-14 backup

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
           "programming": ("EPS said not now", "engine off, 12 V charger"),
           "panda": ("Panda not ready", "restart the comma"),
           "vin": ("Car not read yet", "start car once")}
MARK = {"done": "ok", "fail": "failed", "todo": ""}


def _min_left(eta_s) -> str:
  return f"{max(1, round(eta_s / 60))} min left" if isinstance(eta_s, (int, float)) else ""


def short(text: str | None, n: int = LINE_MAX) -> str:
  t = (text or "").strip()
  if len(t) <= n:
    return t
  return t[:n].rsplit(" ", 1)[0]


def gate_phrase(gates: list[str] | None, volts: float | None = None, parts: int = 2) -> str:
  """'ignition on, engine on': what to do, at most `parts` parts, whole parts only (a part that does not fit the
  line is left for the next look). A battery gate shows the voltage it saw and goes first: it is fixed at once,
  where a rest takes minutes after it."""
  words: list[str] = []
  for g in gates or []:
    w = next((w for k, w in GATE_WORDS if k in g), None)
    if w and w not in words:
      words.append(w)
  words = words[:parts]
  if volts is not None:
    k = next((k for k, w in enumerate(words) if w in VOLT_WORDS), None)
    if k is not None:
      words.insert(0, f"{volts:.1f} V, {words.pop(k)}")
  line = short(words[0]) if words else ""
  for w in words[1:]:
    if len(f"{line}, {w}") > LINE_MAX:
      break
    line = f"{line}, {w}"
  return line


def _battery_text(gate: str) -> str | None:
  m = BATTERY_RE.match(gate)
  if not m:
    return None
  have, need, how = float(m[1]), m[2], m[3]
  fix = "12 V charger recommended." if how == "charger on" else "Start the engine, or use a 12 V charger."
  return f"Battery {have:.1f} V, needs {need} V. {fix}"


def gate_text(gates: list[str] | None, parts: int = 2, budget: int = TEXT_BUDGET) -> str:
  """What to do: the first sentence (the battery first, then the gates in order), and up to `parts` in all while
  they fit `budget` characters."""
  out: list[str] = []
  for g in gates or []:
    t = _battery_text(g)
    if t is not None and t not in out:
      out.insert(0, t)
  for g in gates or []:
    t = next((t for k, t in GATE_TEXT if k in g), None)
    if t is not None and t not in out:
      out.append(t)
  text = out[0] if out else ""
  for t in out[1:parts]:
    if len(f"{text} {t}") > budget:
      break
    text = f"{text} {t}"
  return text


@functools.cache
def _release_names() -> tuple[dict, dict]:
  # the numbered releases (V3 on); the first two, from before the numbering, keep "build 0A" / "build 0C"
  rel = [r for r in load_releases() if re.fullmatch(r"V\d+(\.\d+)*", r.get("name") or "")]
  return ({r["result_sha256"]: r["name"] for r in rel if r.get("result_sha256")},
          {r["build"]: r["name"] for r in rel if isinstance(r.get("build"), int)})


def release_name(sha: str | None = None, build: int | None = None) -> str | None:
  """The release's own name (V5.1), as the releases list and the patch files call it."""
  by_sha, by_build = _release_names()
  return by_sha.get(sha or "") or (by_build.get(build) if isinstance(build, int) else None)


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
      left = _min_left(st.get("eta_s"))
      return title, f"{pct}%, {left}" if left else f"{pct}%"
    return title, f"{pct}%, don't turn off"
  if state in ("failed", "fatal") and reason in REASONS and not (state == "fatal" and action != "identify"):
    if reason == "programming" and (st.get("result") or {}).get("hint") == "cycle":
      return REASONS[reason][0], "ignition off/on, no engine"
    return REASONS[reason]
  if firmware(st) in ("none", "unread") and (st.get("car") or {}).get("ignition") is False:
    # the EPS answers only with the ignition on; the flasher reads it by itself once it is
    return "Ignition on", "The EPS answers only with the ignition on. START twice, no brake."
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
      return DONE["backup"][0], gate_text(st.get("gates_erase")) or DONE["backup"][1]
    return DONE[action]
  fw = firmware(st)
  gate = gate_text(_primary_gates(st))
  if fw == "unfinished":
    return "Flash unfinished", gate or "no steering assist"
  if fw == "angle":
    i = _ident(st)
    o = st.get("offers") or {}
    now = release_name(i.get("result_sha256"), i.get("build"))
    sub = now or (f"build {i['build']:02X}" if isinstance(i.get("build"), int) else short(i.get("image") or ""))
    if o.get("update"):
      patch = o.get("patch") or {}
      to = o.get("update_to")
      to = release_name(patch.get("result_sha256"), to) or (f"{to:02X}" if isinstance(to, int) else None)
      sub = short(f"{sub}, update to {to}" if to else f"{sub}, update available")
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
    return "No EPS answer", gate or "Trying again every 15 s."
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


# ------------------------------------------------------------------ the card

STEPS = 5
CARD_HEADER_MAX = 13      # characters of a card header at 48 pt, a detail at 32 pt; the mici test measures the font
CARD_DETAIL_MAX = 24
NOTE_BACKUP = ("backup saved", "copy it off the device")


class Card(NamedTuple):
  title: str
  sub: str = ""
  bar: float | None = None        # 0..1, None for no bar
  detail: str = ""
  tone: str | None = None         # "busy" (shimmer), "warn", "error" or None


def _step(n: int) -> str:
  return f"step {n} of {STEPS}"


def _clock(s: float) -> str:
  s = max(0, int(round(s)))
  return f"{s // 60}:{s % 60:02d}"


def guide(st: dict | None) -> Card | None:
  """The stock install path as five steps, or None where status() says it better."""
  st = st or {}
  action, state = st.get("action") or "", st.get("state")
  pct = int(st.get("pct") or 0)
  if _running(st):
    if action == "backup":
      left = _min_left(st.get("eta_s"))
      return Card("backing up", _step(1), pct / 100, f"{pct}% | {left}" if left else f"{pct}%", "busy")
    if action == "install":
      return Card("installing", _step(4), pct / 100, f"{pct}% | keep car on", "busy")
    return None
  if state in ("failed", "fatal") and action != "identify":
    return None
  if action == "install" and state == "done":
    return Card("installed", _step(5), None, "restart the car")
  if firmware(st) == "angle":
    return _angle_update(st)
  if firmware(st) != "stock" or st.get("key_refused"):
    return None
  o = st.get("offers") or {}
  car = st.get("car")
  if not o.get("flash"):
    if not o.get("backup"):
      return None
    gates = st.get("gates_backup") or []
    if not gates:
      return Card("back up", _step(1), None, "engine on, ~17 min")
    phrase = gate_phrase(gates, st.get("battery_v"), parts=1)
    if any(w in phrase for w in VOLT_WORDS) or "ignition on" in phrase:
      return Card("start engine", _step(1), None, "stay parked", "warn" if "V," in phrase else None)
    return Card("back up", _step(1), None, gate_text(gates, parts=1), "warn")
  if not car:
    return None             # a flasher without the car watch: the plain card
  rest = rest_card(st, car, steps=True)
  if rest is not None:
    return rest
  gates = st.get("gates_erase") or []
  if gates:
    return Card("install", _step(4), None, gate_text(gates, parts=1), "warn")
  return Card("install", _step(4), None, "takes about 1 min")


def rest_card(st: dict, car: dict, steps: bool) -> Card | None:
  """The rest before an erase from the application: the engine off REST_S, then the ignition on (a fresh cycle).
  None once that holds. steps: the stock install's step line."""
  sub = (lambda n: _step(n)) if steps else (lambda n: "")
  rest = float(car.get("rest_s") or 240.0)
  mins = f"{rest / 60:.0f} min"
  if car.get("ignition") and st.get("engine"):
    return Card("engine off", sub(2), None, f"Switch the engine off, then wait {mins}.", "warn")
  if car.get("rested"):
    return None
  off = car.get("engine_off_s")
  if off is None:
    return Card("engine off", sub(2), None, "Waiting for the engine signal.")
  if off < rest:
    v = st.get("battery_v")
    low = isinstance(v, (int, float)) and v < LOW_BATTERY_V
    then = "12 V charger." if low else "then ignition off/on." if car.get("ignition") else "Keep the engine off."
    return Card("engine off", sub(2), min(off / rest, 1.0), f"{_clock(rest - off)} left, {then}" if
                then.startswith("then") else f"{_clock(rest - off)} left. {then}", "busy")
  if car.get("ignition"):
    # rested, but this ignition cycle began before the rest: the EPS judges the cycle
    return Card("turn off/on", sub(3), None, "START once (off), then twice (on), no brake.")
  return Card("ignition on", sub(3), None, "Press START twice, no brake.")


def _angle_update(st: dict) -> Card | None:
  """An angle unit with a newer release: the same rest as the install, without its step line. The battery
  comes first, as a charger also keeps the comma up through the rest."""
  car = st.get("car")
  if not car or firmware(st) != "angle" or not (st.get("offers") or {}).get("update") or st.get("key_refused"):
    return None
  gates = st.get("gates_erase") or []
  battery = next((t for g in gates if (t := _battery_text(g)) is not None), None)
  if battery is not None:
    return Card("low battery", "", None, battery, "warn")
  return None


def not_ready_card(st: dict) -> Card | None:
  """After the EPS refused the programming session (nothing changed): how to get it ready, as it goes."""
  res = st.get("result") or {}
  if st.get("state") != "failed" or res.get("reason") != "programming":
    return None
  car = st.get("car") or {}
  if res.get("hint") == "charger" or not car:
    return Card("eps not ready", "", None, "Engine off and a 12 V charger on, then try again.", "warn")
  rest = float(car.get("rest_s") or 240.0)
  off = car.get("engine_off_s")
  if car.get("ignition") is not False:
    if car.get("rested") and not st.get("engine"):
      return Card("eps not ready", "", None, "Ready to try again.")
    how = f"Ignition off (START once), wait {rest / 60:.0f} min, then START twice, no brake."
    return Card("eps not ready", "", None, how, "warn")
  if off is not None and off < rest:
    return Card("eps not ready", "", min(off / rest, 1.0), f"{_clock(rest - off)} left, then START twice.", "busy")
  return Card("eps not ready", "", None, "Press START twice, no brake.")


def card(st: dict | None, is_stale: bool = False) -> Card:
  """The page's card: the guided step, or the status as a title and one line."""
  g = None if is_stale else (not_ready_card(st or {}) or guide(st))
  if g is not None:
    return g
  title, line = status(st, is_stale)
  st = st or {}
  tone = "busy" if _running(st) else "error" if st.get("state") == "fatal" or is_stale else \
    "warn" if st.get("state") == "failed" else None
  pct = st.get("pct") if _running(st) and st.get("action") != "identify" else None
  return Card(title.lower(), "", pct / 100 if isinstance(pct, (int, float)) else None, line, tone)


def note(st: dict | None) -> tuple[str, str] | None:
  """A second card under the first: the backup lives only on the device until someone copies it off."""
  st = st or {}
  if _running(st) or firmware(st) != "stock" or not st.get("backup"):
    return None
  return NOTE_BACKUP
