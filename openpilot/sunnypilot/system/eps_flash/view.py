"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the developer page shows for an EpsFlashStatus snapshot (epsflashd.Daemon.snapshot). No UI imports, so
it is tested without a window.

card() is the one place that decides what there is to say: a title and a sentence, which the comma 3X shows under its row.
The sentences that a comma 4 screen has no room for carry their short form with them (Line.brief), so both screens always
show the same decision. What each screen draws from it:

- comma 4: brief(), one card or button, or a whole screen with a bar while something runs or the car rests; buttons().
- comma 3X: rows(), the panel's list; progress() and prompt(), the whole screen while something runs and after it ended.

One primary action per state. The page reads the EPS by itself when it opens and the daemon reads it again after every
operation, so there is no read button. Detail (blocks, CRCs, erase counts, paths) is in the log.
"""
import functools
import math
import re
import time
from typing import NamedTuple

from openpilot.sunnypilot.system.eps_flash import release as R
from openpilot.sunnypilot.system.eps_flash.session import KIT_NAMES, counted, NEWER_OPEN, PART, STOCK_F188, closed, load_releases

TITLES = {
  "backup": "back up",
  "check": "check EPS",
  "install": "install",
  "update": "update",
  "update_v6": "update",
  "finish": "finish",
  "restore_stock": "restore",
  "stop": "stop",
  "log": "log",
}
ACTIONS = tuple(TITLES)

# the one confirmation of an action that erases, or that throws away a running backup. {to}: the release it writes
SLIDER = {"install": "install {to}", "update": "update to {to}", "update_v6": "update to V6", "restore_stock": "restore stock",
          "finish": "finish update", "check": "check EPS", "stop": "stop backup"}
_KEEP = "Stay parked and keep the ignition on."
CONFIRM = {"install": f"Install {{to}}? It takes about 70 seconds. {_KEEP}", "update": f"Update to {{to}}? It takes about 90 seconds. {_KEEP}",
           "update_v6": f"Update to V6? It takes about 90 seconds. {_KEEP}",
           "restore_stock": f"Restore the stock firmware? It takes about 90 seconds. {_KEEP}",
           "finish": f"Finish the update? It takes about 90 seconds. {_KEEP}",
           "check": "Check the EPS? There is no steering assist for 10 seconds. Stay parked, engine off. Nothing is erased.",
           "stop": "Stop the backup? Nothing on the EPS changes, and you can start again later."}

# the icon beside a comma 4 text; OK: nothing left to do
UPDATE, OK, WARN, BAD = "update", "ok", "warn", "bad"


class Brief(NamedTuple):
  """What one comma 4 screen says: a title and at most two short lines. tap: the action the text itself starts, as a button."""
  title: str
  text: str = ""
  icon: str = WARN
  tap: str | None = None


class Progress(NamedTuple):
  """A whole screen while something runs, or while the car has to rest: nothing to touch, nothing to scroll to."""
  title: str
  big: str                  # the one number, large
  line: str                 # how long it takes and what to leave alone
  bar: float                # 0..1
  text: str                 # the comma 3X's line


class Line(str):
  """A sentence of the card with its comma 4 form. Equal to the sentence alone."""
  brief: Brief | Progress | None

  def __new__(cls, text: str, brief: Brief | Progress | None = None):
    s = super().__new__(cls, text)
    s.brief = brief
    return s


def say(text: str, title: str, body: str = "", icon: str = WARN, tap: str | None = None) -> Line:
  return Line(text, Brief(title, body, icon, tap))


# why there is no V6 button (session.v6_problem)
V6_WHY = {"backup": say("no stock backup here.", "", "no V6: there is no\nstock backup here"),
          "refused": say("this EPS refused an erase before.", "", "no V6: a part refused\nan erase before"),
          "memory": say("the record of its erases is damaged.", "", "no V6: its erase\nrecord is damaged"),
          "record": say("no clean V5.2 install on record. Restore stock first.", "", "for V6, first restore\nstock, then V5.2"),
          "worn": say("a part has reached its erase limit.", "", "no V6: a part is\nworn out"),
          "set": say("its backup has no assist set that V6 is made for.", "", "no V6 for this car's\nsteering"),
          "image": say("this comma lacks the V6 image.", "", "no V6 image on\nthis comma")}

BACKUP_FIRST = say("Back up this EPS: the read shows what it holds.", "back up", "unknown firmware,\na backup identifies it", tap="backup")
OTHER_F188 = say("Not firmware this comma knows. Back up, then send us the log.", "back up", "unknown firmware,\nthen send us the log", tap="backup")
_CHECK = Brief("check EPS", "parked, engine off:\nno assist for 10 s", WARN, "check")
CHECK_FIRST = Line("Stay parked, engine off: Check EPS stops steering assist for 10 s.", _CHECK)

LINE_MAX = 26

# an unmet gate as a sentence; first match wins. Each is what to do (an instruction), or "Wait:" and what is happening. The
# battery leads: charging it fixes the gate at once, and keeps the comma up through a rest.
TEXT_BUDGET = 66
LOW_BATTERY = "battery low"
LOW_BATTERY_V = 12.0    # under this, the comma may shut down while the car rests (power_monitoring: 11.8 V)
_READY = Brief("one moment", "getting the comma\nready", UPDATE)
ENGINE_OFF = Brief("switch engine off", "and stay parked", UPDATE)
IGNITION_ON = Brief("turn ignition on", "press START twice,\nno brake", UPDATE)
IGNITION_OFF = Brief("turn ignition off", "press START once,\nthen wait 4 min", UPDATE)
KEY = say("Ignition off for 10 min, then try again.", "EPS refused the key", "ignition off 10 min,\nthen try again")
NOT_READ = say("Start the car once with the comma connected.", "car not read yet", "start the car with\nthe comma plugged in")
GATE_TEXT = (("storage full", say("The comma's storage is full. Delete drives, then try again.", "storage full", "delete some drives,\nthen try again")),
             ("car moving", say("Stop the car and shift to park.", "car is moving", "stop the car and\nshift to park")),
             ("key refused", KEY),
             ("car not read", NOT_READ),
             ("onroad", Line("Wait: going offroad.", _READY)), ("controls running", Line("Wait: going offroad.", _READY)),
             ("engine running: switch the engine", Line("Switch the engine off.", ENGINE_OFF)),
             ("engine running", Line("Switch the engine off, then wait 4 min.", ENGINE_OFF)),
             ("erase refused", say("Ignition off for 10 s, then on, then try again.", "turn ignition off", "wait 10 s, then on,\nthen try again")),
             ("ignition off", Line("Press START twice, no brake, for ignition on.", IGNITION_ON)),
             ("no engine signal", Line("Wait: reading the engine.", _READY)),
             ("engine off: start", say("Start the engine, or charge the battery.", "start the engine", "or charge the battery,\nand stay parked", UPDATE)),
             ("no battery voltage", Line("Wait: reading the battery.", _READY)),
             ("not a Mazda", say("This is for Mazda only.", "not a Mazda", "this page is for\nMazda only")),
             ("no panda", Line("Wait: the panda is starting.", _READY)),
             ("no deviceState", Line("Wait: the comma is starting.", _READY)),
             ("flash safety mode", Line("Wait: the panda is starting.", _READY)))
BATTERY_RE = re.compile(r"battery ([\d.]+) V, need ([\d.]+) V \((.*)\)")
START_ENGINE = Brief("back up stock first", "start the engine\nand stay parked", UPDATE)
BACKUP_TIME = Line("Start the engine, then back up. About 10 min.", START_ENGINE)   # 85,200 reads of 5 bytes, 6.5 ms each on the emulator

RUNNING = {"identify": "Reading EPS", "backup": "Backing up", "install": "Installing", "update": "Updating",
           "finish": "Installing",
           "restore_stock": "Restoring", "check": "Checking EPS"}
# the camera latches an LKAS fault while the EPS is in its boot, and other modules log it as missing: a restart
# clears the dash
RESTART = "Ignition off and on to clear the dash."
CYCLE = "turn the ignition\noff, then on"
WINDOW = say("Ignition off 5 s, then on.", "turn ignition off", "wait 5 seconds, then\nturn it on again", BAD)
DONE = {"backup": ("Backed up", "Copy the backup off the comma."), "install": ("Installed", RESTART),
        "update": ("Updated", RESTART), "finish": ("Installed", RESTART), "restore_stock": ("Restored", RESTART),
        "check": ("Checked", RESTART)}

STALE_S = 3.0        # a status older than this: the flasher is not running
START_GRACE_S = 6.0  # no status at all this long after the page opened: the flasher is not running

NO_ANSWER = Brief("EPS not answering", "trying again every\n15 seconds", WARN)
NO_POWER = "no power steering"
_NO_DRIVE = "do not drive,\nno power steering"
_WORN_OUT = Brief(NO_POWER, "do not drive. a part is\nworn, send us the log", BAD)
NO_DUMP = say("No backup of this EPS on the comma. Copy it back, or ask us.", NO_POWER, "do not drive. ask us,\nthere is no backup", BAD)
NO_RELEASE = say("This version has no release for this EPS.", "nothing to install", "no release fits\nthis EPS")
_ELSEWHERE = Brief("started elsewhere", "finish it with the\nsoftware that began it", WARN)
_NOT_OURS = Brief("not our firmware", "restore stock in the\nsoftware that wrote it", WARN)
PART_CARD = Line("Started by a newer version or another project. Put that version back.", _ELSEWHERE)      # session.NEWER, for the card
# session.FOREIGN, cut short; the log page has the whole sentence
FOREIGN_CARD = Line("Another project's firmware. Restore stock with its software first.", _NOT_OURS)
# the same two while that firmware runs and the angle lock is on: what the driver loses, and until when
RUNS = {"part": say("Newer or another project's. openpilot will not steer until that version or stock is back.",
                    "unknown firmware", "put its version back,\nopenpilot can't steer"),
        "unknown": Line("Another project's firmware. openpilot will not steer until its software restores stock.", _NOT_OURS)}
# a lock that is on, over firmware that may be fine: only the read takes it off
UNLOCK_CHECK = Line("Check EPS to let openpilot steer again. Parked, engine off: no steering assist for 10 s.", _CHECK)
UNLOCK_BACKUP = say("Back up to let openpilot steer again. Parked, engine on, about 10 min.",
                    "back up", "about 10 min, then\nopenpilot can steer", UPDATE, "backup")
UNLOCK_START = Line("Start the engine, stay parked, then back up to let openpilot steer again.", START_ENGINE)
# why an operation (or a read) stopped, as (title, line). {op}: the operation ("update stopped")
REASONS = {"key": ("Key refused", KEY),
           "programming": ("EPS not ready", say("Engine off 4 min, then ignition off and on.", "EPS not ready", "engine off 4 min, then\nignition off and on")),
           "moving": ("Car moving", say("Stop the car and shift to park, then try again.", "car is moving", "stop, shift to park,\nthen try again")),
           "speed": ("No speed signal", say("No speed on the car's bus. Ignition off and on, then try again.",
                                            "no speed signal", "ignition off and on,\nthen try again")),
           "unknown": ("Unknown firmware", FOREIGN_CARD),
           "part": ("Unknown part", PART_CARD),
           "unlisted": ("Unknown firmware", say("openpilot will not steer with this EPS firmware. Send us the log.",
                                                "unknown firmware", "send us the log,\nopenpilot can't steer")),
           "other": ("Unknown firmware", say("A stock version we do not know: no release fits it. Send us the log.",
                                             "new stock version", "no release fits it yet,\nsend us the log")),
           "reads": ("Unknown firmware", say("Two reads of it differ: openpilot will not steer until a check or a backup proves it.",
                                             "two reads differ", "no openpilot steering\nuntil a check passes")),
           "worn": ("Erase limit", say("A part has reached its erase limit. Send us the log.", "erase limit reached", "a part is worn out,\nsend us the log")),
           "rest": ("Key refused", KEY),
           "read": ("Read failed", say("Nothing was written. Ignition off and on, then try again.",
                                       "read failed", "nothing was written.\nignition off, then on")),
           "storage": ("Storage error", say("The comma cannot save files. Free space or restart it, then try again.",
                                            "storage error", "free some space or\nrestart the comma")),
           "backup": ("No stock backup", say("No stock backup of this EPS on the comma.", "no stock backup", "there is none for this\nEPS on the comma")),
           "refused": ("Stopped", say("A part refused its erase: only restore stock is open.",
                                      "part will not erase", "only restoring stock\nis possible now")),
           "session": ("Stopped", say("Ignition off for 10 s, then on, then try again.", "{op} stopped", "ignition off for 10 s,\nthen on, try again")),
           "finish": ("Cannot finish", say("The EPS holds something else. Tap restore stock.",
                                           "restore", "cannot finish, EPS\nholds something else", tap="restore_stock")),
           "content": ("Not stock", say("This EPS does not hold the stock image. Back up again.",
                                        "back up", "the EPS is not stock,\nback it up again", tap="backup")),
           "changed": ("Stopped", say("The EPS is not as it was read. Look again, then choose.", "EPS has changed", "look again, then\nchoose what to do")),
           "silent": ("No EPS answer", say("Ignition on, then try again.", "EPS not answering", "turn ignition on,\nthen try again")),
           "no_release": ("No release", NO_RELEASE),
           "image": ("Stopped", say("The new firmware failed its checks. Nothing changed.", "{op} stopped", "new firmware is bad,\nnothing changed")),
           "held": ("Update held", say("V5.2 was put on by command. Nothing changed.", "update held", "V5.2 was put on by\ncommand, left alone")),
           "v6": ("No V6 update", say("Nothing changed. The log says why.", "V6 not installed", "nothing changed,\nthe log says why")),
           "panda": ("Panda not ready", say("Restart the comma.", "panda not ready", "restart the comma")),
           "vin": ("Car not read yet", NOT_READ)}
# the same findings on a unit in its boot, where the driver has to hear first that the car is not to be driven
BOOT_BLOCKED = {"part": "do not drive. finish\nin the other software", "unknown": "do not drive. restore\nin the other software", "worn": _WORN_OUT.text}
STOPPED, NOT_RESTORED = "Stopped", "Stock not restored"
MARK = {"done": "ok", "fail": "failed", "todo": ""}


def _min_left(eta_s) -> str:
  return f"{max(1, round(eta_s / 60))} min left" if isinstance(eta_s, (int, float)) else ""


def short(text: str | None, n: int = LINE_MAX) -> str:
  t = (text or "").strip()
  if len(t) <= n:
    return t
  return t[:n].rsplit(" ", 1)[0]


def _battery_text(gate: str) -> Line | None:
  m = BATTERY_RE.match(gate)
  if not m:
    return None
  have, need, how = float(m[1]), m[2], m[3]
  fix = "Charge the battery." if how == "charger on" else "Start the engine, or charge the battery."
  shown = f"{have:.1f}" if f"{have:.1f}" != need else f"{have:.2f}"     # never "11.3 V, needs 11.3 V"
  return say(f"Battery {shown} V, needs {need} V. {fix}", LOW_BATTERY,
             f"{shown} V, needs {need} V.\n" + ("charge the battery" if how == "charger on" else "start or charge the car"))


def gate_text(gates: list[str] | None, parts: int = 2) -> Line:
  """What to do: the first sentence (the battery first, then the gates in order), and up to `parts` in all while
  they fit TEXT_BUDGET characters. The comma 4 shows the first one's short form. Empty with nothing in the way."""
  out: list[Line] = []
  for g in gates or []:
    t = _battery_text(g)
    if t is not None and t not in out:
      out.insert(0, t)
  for g in gates or []:
    t = next((t for k, t in GATE_TEXT if k in g), None)
    if t is not None and t not in out:
      out.append(t)
  if not out:
    return Line("")
  # something to do comes before something to wait for
  todo = next((t.brief for t in out if t.brief != _READY), _READY)
  text = Line(out[0], todo)
  for t in out[1:parts]:
    if len(f"{text} {t}") > TEXT_BUDGET:
      break
    text = Line(f"{text} {t}", todo)
  return text


@functools.cache
def _release_names() -> tuple[dict, dict]:
  # the numbered releases (V3 on); the first two, from before the numbering, keep "build 0A" / "build 0C"
  rel = [r for r in load_releases() if re.fullmatch(r"V\d+(\.\d+)*", r.get("name") or "")]
  return ({r["result_sha256"]: r["name"] for r in rel if r.get("result_sha256")},
          {(r["build"], r["cal_id"]): r["name"] for r in rel if isinstance(r.get("build"), int) and r.get("cal_id") is not None})


def release_name(sha: str | None = None, build: int | None = None, cal_id: int | None = None) -> str | None:
  """The release's own name (V5.1), as the releases list and the patch files call it. Never by its build number alone:
  others' images reuse ours."""
  by_sha, by_pair = _release_names()
  return by_sha.get(sha or "") or by_pair.get((build, cal_id))


def _release(st: dict) -> str | None:
  i = _ident(st)
  return release_name(i.get("result_sha256"), i.get("build"), i.get("cal_id"))


def held_name(st: dict) -> str:
  """The release the EPS holds: V5.2, or "build 0A" for one from before the names."""
  i = _ident(st)
  return _release(st) or \
    (f"build {i['build']:02X}" if isinstance(i.get("build"), int) else short(i.get("image") or "") or "custom")


def offered_name(st: dict) -> str | None:
  """The release that Install or Update would write now, or None."""
  o = st.get("offers") or {}
  if o.get("v6") and not o.get("update"):
    return "V6"
  if not (o.get("update") or o.get("flash")):
    return None
  patch, to = o.get("patch") or {}, o.get("update_to")
  return release_name(patch.get("result_sha256"), to, patch.get("cal_id")) or (f"build {to:02X}" if isinstance(to, int) else R.OFFERED_NAME)


def angle_line(st: dict) -> str:
  """'V5, update to V5.1': the release the unit holds, and the newer one offered."""
  held, to = held_name(st), offered_name(st)
  if to and held.startswith("build "):
    to = to.removeprefix("build ")      # both fit one line that way
  return short(f"{held}, update to {to}") if to else held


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


running = busy    # a job the page never closes under


def stale(st: dict | None, now: float, opened: float) -> bool:
  """The flasher is not running: no status since the page opened (after a grace), or its last one is old."""
  if not st:
    return now - opened > START_GRACE_S
  t = st.get("t")
  return isinstance(t, (int, float)) and now - t > STALE_S


def _stuck(st: dict) -> tuple[str, str] | None:
  """The recovery ran out of tries, or no image fits (session.repair_changed). The button stays for another try."""
  j = st.get("journal") or {}
  stuck = [a for a in j.get("stuck") or [] if a in KIT_NAMES]
  if firmware(st) != "unfinished" or not stuck:
    return None
  return "No steering assist", Line(f"{_parts(stuck)} of the EPS will not erase. Send us the log.", _WORN_OUT)


def _limit(st: dict) -> tuple[str, str] | None:
  """A part of a running EPS reached the kit's erase limit, and nothing else is left to do about it."""
  o, fw = st.get("offers") or {}, firmware(st)
  if not o.get("worn") or o.get("no_dump") or fw not in ("stock", "angle") or any(o.get(k) for k in ("flash", "update", "restore", "check")):
    return None
  return ("Stock firmware" if fw == "stock" else "Angle firmware"), say(
    f"The EPS works. {_reached(o['worn'])}: no more changes.", "erase limit reached", "the EPS works, but\ntakes no more changes")


def _reached(worn) -> str:
  n = [str(PART[a]) for a in sorted(worn)]
  return f"Part {n[0]} has reached its erase limit" if len(n) == 1 else f"Parts {', '.join(n[:-1])} and {n[-1]} have reached the erase limit"


def _no_restore(st: dict) -> str:
  """Why a release that runs cannot go back to stock, or "": the button is not there then."""
  o = st.get("offers") or {}
  if o.get("restore") or not o:
    return ""
  return "No stock backup here: no update, no restore." if o.get("no_dump") else f"{_reached(o['worn'])}: no restore." if o.get("worn") else ""


def _way_on(st: dict) -> bool:
  return any(a != "log" for a, _ in buttons(st))


def _parts(blocks) -> str:
  n = sorted(PART[a] for x in blocks if (a := int(x, 16)) in PART)
  return f"Part {' and '.join(map(str, n))}" if n else ""


def _marked(st: dict) -> str | None:
  """The part that refused its erase on a unit that runs again (session.closed): the next erase may fail too."""
  j = st.get("journal") or {}
  ours = [a for a in j.get("refused") or {} if a in counted(j)]
  if not (ours or (j.get("locked") and "refused" not in j)) or firmware(st) not in ("stock", "angle"):      # an older kit names no block
    return None
  return _parts(ours) if len(ours) == 1 else "A part"


_RISK = "it could leave the car\nwithout power steering"


def _warning(part: str, barred: bool) -> Line:
  """On the card, for both screens: what the next erase may cost. No promise that a restore works after it: a block can
  refuse for good."""
  if barred:
    return say(f"{part} refused: no updates. A restore could leave the car without power steering.", "do not restore", _RISK, BAD)
  return say(f"{part} refused an erase. Trying again could leave the car without power steering.", "risky to try again", _RISK, BAD)


def _update_first(st: dict) -> bool:
  """An update is open and erases none of the parts that refused (session.update_blocks, from the patches); a restore would, and
  a second refusal closes the updates."""
  j = st.get("journal") or {}
  marks = {a for a in j.get("refused") or {} if a in counted(j)}
  o = st.get("offers") or {}
  return bool(marks and o.get("update") and "update_erases" in o) and not marks & {*o["update_erases"]}


def ask_parked(st: dict | None) -> bool:
  """The driver has to say that the car is parked with the engine off: the EPS sits in its boot and nothing else can."""
  return bool((st or {}).get("ask_parked"))


def risky(action: str, st: dict | None) -> bool:
  """This action erases a part that refused before: the slider and the dialog's button are red."""
  return action not in ("finish", "check", "stop") and _marked(st or {}) is not None


def slider(action: str, st: dict | None) -> str:
  """The comma 4's confirmation; two lines fit beside its handle."""
  if ask_parked(st) and action != "stop":
    return "parked with\nengine off"
  return "risk losing\nsteering" if risky(action, st) else SLIDER[action].format(to=offered_name(st or {}) or R.OFFERED_NAME)


def confirm(action: str, st: dict | None) -> str:
  """The same question on the comma 3X, which has no slider: a dialog."""
  text = CONFIRM[action].format(to=offered_name(st or {}) or R.OFFERED_NAME)
  if ask_parked(st) and action != "stop":
    return f"Is the car parked with the engine off? The comma cannot read it from this car. {text}"
  if not risky(action, st):
    return text
  return (f"{_marked(st or {})} of this EPS refused an erase before. Trying again could leave the car without power steering. If it does: " +
          f"ignition off and on, then restore stock. If that fails, send us the log. {text}")


def _found(st: dict, why: str) -> Line:
  """What a read found (REASONS); of firmware that runs with the lock on, what that costs."""
  if why == "reads" and _primary(st)[0] == "backup":
    return say(REASONS[why][1], "back up", "two reads differ, no\nsteering until it passes", WARN, "backup")
  return RUNS[why] if why in RUNS and st.get("lock") and firmware(st) in ("unknown", "angle", "stock") else REASONS[why][1]


def _primary(st: dict) -> tuple[str, bool]:
  return next(((a, on) for a, on in buttons(st) if a not in ("log", "stop")), ("", False))


def _for(st: dict, text: Line) -> Line:
  """A gate's sentence with what it is in the way of: "update V5.2 to V6" over "switch engine off"."""
  b, to = text.brief, offered_name(st)
  if b not in (ENGINE_OFF, IGNITION_ON) or to is None:
    return Line(text, b)
  if firmware(st) == "stock":
    return say(text, f"install {to}", "stock installed,\nswitch the engine off" if b == ENGINE_OFF else "stock installed, press\nSTART twice, no brake", UPDATE)
  return say(text, f"update {held_name(st)} to {to}", "switch engine off,\nstay parked" if b == ENGINE_OFF else IGNITION_ON.text, UPDATE)


def _next(st: dict, text: str, body: str, icon: str, title: str) -> Line:
  """The next step on its own button; title where there is none."""
  a, _ = _primary(st)
  return say(text, TITLES.get(a, title), body, icon, a)


def _tries_again(a: str, action: str) -> bool:
  """The button a is the operation that stopped."""
  return a == action or (a == "update_v6" and action == "update")


def _go(st: dict, text: str) -> Line:
  """The offered release, ready to go: both versions on the button."""
  held = "stock" if firmware(st) == "stock" else held_name(st)
  return _next(st, text, f"{offered_name(st)} available\n{held} installed", UPDATE, "update")


def _boot(text: Line) -> Line:
  """A gate in the way of a unit in its boot: the car is not to be driven, that comes first."""
  b = text.brief
  how = {ENGINE_OFF.title: "do not drive.\nswitch the engine off", IGNITION_ON.title: "do not drive. turn\nignition on to finish",
         _READY.title: "do not drive", LOW_BATTERY: "do not drive. charge\nthe battery to finish"}.get(b.title)
  return say(text, NO_POWER, how, BAD) if how else Line(text, b._replace(icon=BAD))


def _done(st: dict, action: str) -> tuple[str, str]:
  title, line = DONE[action]
  what = {"restore_stock": "stock restored", "check": "EPS checked", "backup": "backup saved"}.get(action) or \
    (f"{held_name(st)} installed" if firmware(st) == "angle" else "installed")
  return title, say(line, what, "copy it off the comma" if action == "backup" else CYCLE, OK)


def _again(st: dict, action: str) -> Line:
  """Stopped with nothing changed."""
  if action == "backup":
    return say("Nothing changed. Try again.", "try again", "backup stopped,\nnothing changed", WARN, "backup")
  works = {"stock": "stock still works", "angle": f"{held_name(st)} still works"}.get(firmware(st), "the EPS still works")
  a, _ = _primary(st)
  same = _tries_again(a, action)
  return say("Nothing changed. Try again.", "try again" if same else "{op} stopped", f"nothing changed,\n{works}", WARN, a if same else None)


def status(st: dict | None, is_stale: bool = False) -> tuple[str, str]:
  """The one status card: (title, line)."""
  if is_stale:
    return "Flasher not running", say("Restart the comma.", "flasher not running", "restart the comma")
  st = st or {}
  if st.get("error") and not st.get("identity"):
    return "Flasher error", say(short(st["error"]), "something failed", "restart the comma,\nthen send us the log")
  state = st.get("state", "idle")
  action = st.get("action") or ""
  reason = (st.get("result") or {}).get("reason")
  if _running(st):
    # window: the boot answers only from its start-up window, right after the ignition comes on. All else but a read is progress()'s
    return RUNNING.get(action, "Working"), WINDOW if st.get("window") else say("", "reading the EPS", "one moment", UPDATE)
  if state == "failed" and reason == "gate":
    # stopped by a check right before the erase (the battery dipped): nothing changed
    text = gate_text((st.get("result") or {}).get("gates"))
    if text and text.brief.title == LOW_BATTERY:
      text = say(text, "{op} stopped", "battery too low,\nnothing changed")
    return STOPPED, text or _again(st, action)
  if state in ("failed", "fatal") and reason in REASONS and not (state == "fatal" and action != "identify"):
    return REASONS[reason][0], _found(st, reason)
  if firmware(st) in ("none", "unread") and (st.get("car") or {}).get("ignition") is False:
    # the EPS answers only with the ignition on; the flasher reads it by itself once it is
    return "Ignition on", Line("Press START twice, no brake, to read the EPS.", IGNITION_ON)
  if action == "identify" and state in ("failed", "fatal") and not _ident(st):
    return "Can't read EPS", Line(short((st.get("result") or {}).get("msg") or ""), NO_ANSWER)
  if st.get("key_refused") and firmware(st) in ("stock", "angle", "unfinished"):
    return REASONS["key"]
  if (limit := _limit(st)) is not None:
    return limit
  blocked = (st.get("offers") or {}).get("blocked")
  if firmware(st) == "unfinished" and (st.get("offers") or {}).get("no_dump"):
    return "No steering assist", NO_DUMP
  if firmware(st) == "unfinished" and blocked in REASONS:
    return "No steering assist", say(REASONS[blocked][1], NO_POWER, BOOT_BLOCKED.get(blocked, "do not drive,\nsend us the log"), BAD)
  if (stuck := _stuck(st)) is not None:
    return stuck
  if action != "identify" and state == "fatal" and _way_on(st):
    if firmware(st) != "unfinished" and (st.get("offers") or {}).get("check"):
      return STOPPED, CHECK_FIRST            # it stopped after the last write: the EPS runs
    then = "finish the update" if (st.get("offers") or {}).get("resume") else "restore stock"
    return STOPPED, say(f"Turn the ignition off, then on, and {then}.", NO_POWER, "do not drive. turn the\nignition off, then on", BAD)
  if action != "identify" and state == "failed" and _way_on(st):
    return STOPPED, _again(st, action)
  if action == "restore_stock" and state == "done" and _ident(st).get("modified"):
    # the recovery could only complete an angle release, or did with the fewest erases
    part = _marked({**st, "identity": {**_ident(st), "recognized": True}})
    return NOT_RESTORED, say(
      f"The EPS works. {part} of it would not erase." + (" Tap update." if _update_first(st) else "") if part else
      "The EPS works, on angle firmware." + (" You can try again." if _way_on(st) else ""),
      "stock not restored", "the EPS works, but a\npart would not erase" if part else "the EPS works, still\non custom firmware")
  if action == "backup" and state == "done" and blocked in REASONS:
    return DONE["backup"][0], _found(st, blocked)          # the read is saved; what it found comes first
  if action not in ("identify", "check") and state == "done" and action in DONE and (st.get("offers") or {}).get("check"):
    return DONE[action][0], CHECK_FIRST          # it runs; the end check did not (session._may_read_again)
  if action != "identify" and state == "done" and action in DONE:
    if action == "backup":
      # the next step is the install: say what it needs (engine off, a charger) before the reminder
      saved = _done(st, "backup")
      if (gate := gate_text(st.get("gates_erase"))) or not (st.get("offers") or {}).get("flash"):
        return saved[0], _for(st, gate) if gate else saved[1]
      return saved[0], _go(st, saved[1])
    return _done(st, action)
  fw = firmware(st)
  gate = gate_text(_primary_gates(st))
  if fw == "unfinished":
    o = st.get("offers") or {}
    if o.get("no_finish") and not gate:
      return "Flash unfinished", say("This version cannot finish it. Restore stock.",
                                     "restore", "do not drive, this\nversion can't finish", BAD, "restore_stock")
    if gate:
      return "Flash unfinished", _boot(gate)
    if ask_parked(st):
      return "Flash unfinished", _next(st, "No engine signal. Go on only if parked with the engine off.", "only if parked with\nthe engine off", BAD, NO_POWER)
    return "Flash unfinished", _next(st, "No steering assist until it is finished.", _NO_DRIVE, BAD, NO_POWER)
  part, o = _marked(st), st.get("offers") or {}
  if (st.get("journal") or {}).get("newer_open") and part and (o.get("flash") or o.get("update") or o.get("restore")) and not gate and not o.get("check"):
    return "Newer flash open", _warning(part, False)          # the warning goes first; the title keeps the note
  if (st.get("journal") or {}).get("newer_open") and fw in ("stock", "angle") and not gate and not o.get("check"):
    return "Stock firmware" if fw == "stock" else "Angle firmware", Line(NEWER_OPEN, _ELSEWHERE)
  if fw == "angle":
    now, to = held_name(st), offered_name(st)
    if o.get("v6_hold") and not gate:
      if o.get("restore_given_up"):
        return "Angle locked", say(f"The EPS works. {part or 'A part'} of it would not erase. Send us the log.",
                                   "part will not erase", "the EPS works,\nsend us the log")
      return "Angle locked", say("The EPS works. Restore stock.", "restore", "the EPS works, only\nstock is possible now", tap="restore_stock")
    if o.get("check") and not gate:
      return "Angle locked", UNLOCK_CHECK if st.get("lock") else CHECK_FIRST
    if o.get("backup_first"):
      return "Angle locked", _backup_gate(st) or (_found(st, blocked) if blocked in REASONS else BACKUP_FIRST)
    if (why := _no_restore(st)) and not gate:
      text = f"{angle_line(st)}. {why}"
      if o.get("no_dump"):
        return "Angle firmware", say(text, "no stock backup", f"{now} stays: no update,\nno restore")
      if to:
        return "Angle firmware", _next(st, text, f"{to} available, no\nrestore: part worn", WARN, "update")
      return "Angle firmware", say(text, "erase limit reached", "the EPS works, but it\ncannot go back to stock")
    if part and not gate:
      name = _release(st)
      line = say(f"{part} refused: tap update. A restore could leave the car without power steering.", "do not restore", _RISK, BAD)
      return f"{name} firmware" if name else "Angle firmware", line if _update_first(st) else _warning(part, closed(st.get("journal")))
    if o.get("v6_why") in V6_WHY:
      why = V6_WHY[o["v6_why"]]
      return "Angle firmware", Line(f"{angle_line(st)}. No V6: {why}", why.brief._replace(title=f"{now} installed"))
    if to:
      return "Angle firmware", _for(st, gate) if gate else _go(st, angle_line(st))
    # nothing newer: a gate only stands in the way of a restore, whose own button says so
    if o.get("update_held"):
      return "Angle firmware", say(gate or "V5.2, installed by command. Its update is held back.",
                                   f"{now} installed", "put on by command,\nupdates are held", OK)
    return "Angle firmware", say(gate or angle_line(st), "up to date", f"{now} installed", OK)
  if fw == "stock" and blocked in REASONS:
    return "Unknown firmware", _found(st, blocked)           # why there is no install: before what the backup needs
  if fw == "stock" and o.get("check"):
    return "Check needed", gate_text(st.get("gates_erase")) or (UNLOCK_CHECK if st.get("lock") else CHECK_FIRST)
  if fw == "stock" and part and not o.get("no_dump"):
    if o.get("flash"):
      return "Stock firmware", _for(st, gate) if gate else _warning(part, False)
    return "Stock firmware", say(f"The EPS works. {part} refused its erase: no install.", "cannot install", "a part will not erase,\nstock still works")
  if fw == "stock":
    # the backup lives only on the device until someone copies it off; say so until the install
    if not gate and st.get("backup") and (st.get("offers") or {}).get("flash"):
      return "Stock firmware", _go(st, "Copy the backup off the comma.")
    if not gate and o.get("no_release"):
      return "Stock firmware", NO_RELEASE
    if not gate and o.get("backup") and not o.get("flash"):
      return "Stock firmware", BACKUP_TIME
    return "Stock firmware", _for(st, gate) if gate else say("", "stock installed", "nothing to install", OK)
  if fw == "unknown":
    if blocked in REASONS:
      # the gates of the button that is there; steering that a failed backup took away is said first
      gate = Line("") if blocked == "reads" else gate if o.get("check") else _backup_gate(st)
      return "Unknown firmware", gate or _found(st, blocked)
    if o.get("check"):
      return "Unknown firmware", gate or CHECK_FIRST
    back = _backup_gate(st)
    if not _ident(st).get("modified"):
      return "Unknown firmware", back or OTHER_F188
    return "Unknown firmware", back or BACKUP_FIRST
  if _ident(st).get("where") == "other":
    return "Unknown EPS", say("Not an EPS this comma knows. Send us the log.", "unknown EPS", "not one we support,\nsend us the log")
  if fw == "none":
    if (st.get("offers") or {}).get("recover"):
      return "No EPS answer", _boot(gate) if gate else say("Tap restore stock.", "restore", "do not drive, the\nEPS does not answer", BAD, "restore_stock")
    return "No EPS answer", gate or Line("Trying again every 15 s.", NO_ANSWER)
  return "EPS firmware", gate or say("Wait: reading the EPS.", "reading the EPS", "one moment", UPDATE)


def _backup_gate(st: dict) -> Line:
  """What is in the way of a backup. It runs with the engine on: that fixes the ignition and the battery too."""
  text = gate_text(st.get("gates_backup"))
  if not text or not any(g.startswith(("ignition off", "engine off: start")) for g in st.get("gates_backup") or []):
    return text
  return Line(text, START_ENGINE._replace(title="back up first"))


def _row(s: dict) -> tuple[str, str, str]:
  if s["state"] == "run":
    return s["label"], f"{s['pct']}%" if s.get("pct") is not None else "now", "run"
  return s["label"], MARK.get(s["state"], ""), s["state"]


def steps_all(st: dict | None) -> list[tuple[str, str, str]]:
  """Every step of the last operation, for the log page."""
  return [_row(s) for s in (st or {}).get("steps") or []]


def _stop_allowed(st: dict) -> bool:
  """Stop only where it changes nothing: a backup, or an install / restore from the running application before
  its first erase. After an erase, or when the unit already sits in its boot, it is not offered."""
  if st.get("action") == "backup":
    return True
  if st.get("action") in ("identify", "check"):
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
  out: list[tuple[str, bool]] = []
  if fw in ("unknown", "angle", "stock") and o.get("check"):
    out.append(("check", ready_erase))        # first of all: what runs, and the lock
  elif (fw == "unknown" and o.get("backup")) or (fw == "angle" and o.get("backup_first")):
    out.append(("backup", ready_backup))      # nothing of ours can be done with it; the read says what it is
  elif fw == "stock":
    if o.get("flash"):
      out.append(("install", ready_erase))
    else:
      out.append(("backup", bool(o.get("backup")) and ready_backup))
  elif fw == "angle":
    if o.get("update"):
      out.append(("update", ready_erase))
    if o.get("v6"):
      out.append(("update_v6", ready_erase))
    if o.get("restore"):
      out.append(("restore_stock", ready_erase))        # where not, the card says why (_no_restore)
  elif fw == "unfinished":
    if o.get("resume"):
      out.append(("finish", ready_erase))
    if o.get("restore"):
      out.append(("restore_stock", ready_erase))
  elif fw == "none" and o.get("recover"):
    # after one of our flashes the unit answers nothing (it hangs or resets itself): restored through its boot
    out.append(("restore_stock", ready_erase))
  return out + log


def log_lines(st: dict | None) -> list[str]:
  """Short sentences of the last operation (no hex); the file has everything."""
  return list((st or {}).get("plain") or [])[-8:]


LOG_WORD = {"backup": "backup", "install": "install", "finish": "install", "update": "update",
            "restore_stock": "restore", "check": "check"}


def op_line(st: dict | None) -> str:
  """'update, Dec 22, 23:15'"""
  st = st or {}
  t = st.get("op_started")
  when = time.strftime("%b %-d, %H:%M", time.localtime(t)) if isinstance(t, (int, float)) else ""
  return ", ".join(x for x in (LOG_WORD.get(st.get("op") or "", ""), when) if x)


def button_text(action: str, st: dict | None) -> str:
  """The small text on a comma 4 button that is not the first thing on the page."""
  st = st or {}
  if action == "log":
    return op_line(st).replace(", ", "\n", 1) or "of the last operation"
  gates = st.get("gates_backup" if action == "backup" else "gates_erase") or []
  if (b := gate_text(gates).brief) is not None:
    return b.title
  if action in ("install", "update", "update_v6"):
    return _go(st, "").brief.text
  return {"backup": "with the engine on,\nabout 10 min", "check": "no assist for 10 s", "finish": "the stopped update",
          "restore_stock": "stock firmware,\nfrom your backup"}.get(action, "")


def log_card(st: dict | None) -> "Card":
  """The log page's first card: how the last operation ended, and which one it was when. Its steps say how far."""
  st = st or {}
  op, line = st.get("op") or "", op_line(st)
  rows = steps_all(st)
  failed = next((label for label, _, state in rows if state == "fail"), None)
  if failed is not None:
    return Card("stopped", line, None, f"Failed at: {failed}.", "warn")
  if rows and all(state == "done" for _, _, state in rows):
    return Card(_low(DONE[op][0]) if op in DONE else "done", line, None, f"All {len(rows)} steps ok.")
  if st.get("action") == op and _running(st):
    return Card(_low(RUNNING.get(op, "Working")), line, None, "Still running.", "busy")
  return Card("stopped", line, None, "Stopped before the end.", "warn")


# ------------------------------------------------------------------ the card

NOTE_BACKUP = ("backup saved", "copy it off the comma")


class Said(NamedTuple):
  title: str
  detail: Line


def _low(title: str) -> str:
  """A title inside a line: "Stopped" is "stopped", "EPS not ready" and "V5.2 firmware" stay."""
  return title if title[1:2].isupper() or title[1:2].isdigit() else title[:1].lower() + title[1:]


class Card(NamedTuple):
  """The log page's first card (the race test's page draws one of the same shape)."""
  title: str
  sub: str = ""
  bar: float | None = None        # 0..1, None for no bar
  detail: str = ""
  tone: str | None = None         # "busy" (shimmer), "warn", "error" or None
  sub_tone: str | None = None     # "busy": the small line shimmers, something is under way


def _clock(s: float) -> str:
  s = max(0, int(round(s)))
  return f"{s // 60}:{s % 60:02d}"


def guide(st: dict | None) -> Said | None:
  """The way from stock to an installed release, or None where status() says it better: back up with the engine running, rest
  with the engine off, ignition on without the engine, install, restart."""
  st = st or {}
  action, state = st.get("action") or "", st.get("state")
  if _running(st) or (state in ("failed", "fatal") and action != "identify"):
    return None
  if action == "install" and state == "done" and not (st.get("offers") or {}).get("check"):
    return Said("installed", _done(st, action)[1])
  if firmware(st) == "angle":
    return _angle_update(st)
  o = st.get("offers") or {}
  if firmware(st) != "stock" or st.get("key_refused") or _marked(st) or o.get("check") or o.get("blocked") in REASONS:
    return None              # blocked: the last read found something else than the part number says
  car = st.get("car")
  if not o.get("flash"):
    if not o.get("backup"):
      return None
    gates, lock = st.get("gates_backup") or [], st.get("lock")
    if not gates:
      return Said("back up", UNLOCK_BACKUP if lock else
                  say("Stay parked, engine on. About 10 min.", "back up", "stock installed,\nabout 10 min", UPDATE, "backup"))
    # the backup runs with the engine running: starting it fixes the ignition, the engine and the battery at once
    if any(g.startswith(("ignition off", "engine off: start", "battery")) for g in gates):
      return Said("start engine", UNLOCK_START if lock else Line("Start the engine and stay parked.", START_ENGINE))
    return Said("back up", gate_text(gates, parts=1))
  if not car:
    return None             # a flasher without the car watch: the plain card
  if _rest_unknown(st, car):
    return Said("install", _parked(st, car, "install"))
  if (rest := rest_card(st, car)) is not None:
    return rest._replace(detail=_for(st, rest.detail))
  gates = st.get("gates_erase") or []
  if gates:
    return Said("install", _for(st, gate_text(gates, parts=1)))
  return Said("install", _go(st, f"About 70 seconds. {_KEEP}"))


def _rest_unknown(st: dict, car: dict) -> bool:
  """The ignition came on before the watch (a comma restart or update with the car parked): how long the car was off
  is not known and the EPS may well be ready, so the button is offered at once."""
  return car.get("rest") == "unknown" and not st.get("engine")


def _parked(st: dict, car: dict, verb: str) -> Line:
  mins = f"{float(car.get('rest_s') or 240.0) / 60:.0f} min"
  return _next(st, f"Parked {mins}? Tap {verb}.", f"only if parked {mins}\nwith the engine off", UPDATE, verb)


def rest_card(st: dict, car: dict) -> Said | None:
  """Advice before an erase from the application (the EPS has the last word, the button is never held): the car off
  REST_S with the engine off, then the ignition on. None once that holds."""
  rest = float(car.get("rest_s") or 240.0)
  if car.get("rested"):
    return None
  if car.get("ignition") is not False:
    # on now, but this ignition cycle began before the rest (or with the engine): the EPS judges the cycle
    how = "Press START once for ignition off." if not st.get("engine") else "Switch the engine off."
    line = Line(f"{how} Wait {rest / 60:.0f} min.", ENGINE_OFF if st.get("engine") else IGNITION_OFF)
    return Said("engine off", line)
  off = car.get("engine_off_s")
  if off is not None and off < rest:
    v = st.get("battery_v")
    low = isinstance(v, (int, float)) and v < LOW_BATTERY_V
    clock, bar = _clock(rest - off), min(off / rest, 1.0)
    text = f"{clock} left. {'Charge the battery.' if low else 'Keep the engine off.'}"
    wait = Progress("engine off", clock, "charge the battery now" if low else "keep it off, ignition on is next", bar, text)
    return Said("engine off", Line(text, wait))
  return Said("ignition on", Line("Press START twice, no brake.", IGNITION_ON))


def _angle_update(st: dict) -> Said | None:
  """An angle unit with a newer release: the same rest as the install. The battery comes first: charging it also keeps the
  comma up through the rest."""
  car, to = st.get("car"), offered_name(st)
  if not car or firmware(st) != "angle" or to is None or st.get("key_refused") or (st.get("offers") or {}).get("check") or _marked(st):
    return None
  gates = st.get("gates_erase") or []
  battery = next((t for g in gates if (t := _battery_text(g)) is not None), None)
  if battery is not None:
    return Said("low battery", battery)
  if any(not g.startswith("ignition off") for g in gates):
    return None             # the status card says what
  if _rest_unknown(st, car):
    return Said("update", _parked(st, car, "update"))
  if (rest := rest_card(st, car)) is not None:
    return rest._replace(detail=_for(st, rest.detail))
  return Said("angle firmware", _go(st, f"About 90 seconds. {_KEEP}"))


def not_ready_card(st: dict) -> Said | None:
  """After the EPS refused the programming session (nothing changed): how to get it ready, as it goes."""
  res = st.get("result") or {}
  if st.get("state") != "failed" or res.get("reason") != "programming":
    return None
  car = st.get("car") or {}
  if res.get("hint") == "charger" or not car:
    return Said("EPS not ready", say("Switch the engine off and charge the battery, then try again.",
                                               "EPS not ready", "engine off, charge the\nbattery, then try again"))
  if car.get("rested") and car.get("ignition") and not st.get("engine"):
    a, _ = _primary(st)
    return Said("EPS not ready", say("Ready now: try again.", "try again", "the EPS is ready now", UPDATE, a))
  rest = rest_card(st, car)
  if rest is None:
    return None
  b = rest.detail.brief
  if isinstance(b, Brief):
    b = b._replace(title="EPS not ready", icon=WARN)
  return rest._replace(title="EPS not ready", detail=Line(rest.detail, b))


def card(st: dict | None, is_stale: bool = False) -> Said:
  """What there is to say: the guided step, or the status as a title and one line."""
  g = None if is_stale else (not_ready_card(st or {}) or guide(st))
  if g is not None:
    return g
  title, line = status(st, is_stale)
  return Said(_low(title), line)


def note(st: dict | None) -> bool:
  """Show NOTE_BACKUP: the backup lives only on the device until someone copies it off."""
  st = st or {}
  return not _running(st) and firmware(st) == "stock" and bool(st.get("backup"))


# ------------------------------------------------------------------ while something runs

# seconds each step takes, from the owner's car (2026-12-15 to 12-22): the bar and the time left count these, not the bytes, so
# they move from the first step to the last
STEP_S = {"held": 9.0, "backup": 0.5, "image": 1.0, "unlock": 1.0, "driver": 1.0, "check": 6.5, "erase": 1.3, "write": 14.0, "verify": 0.2,
          "whole": 5.0, "restart": 1.5, "final": 8.5}
CHECK_S = 10.0
OP = {**LOG_WORD, "finish": "update"}


def _step_s(k: str) -> float:
  return STEP_S.get(k.rstrip("0123456789"), 1.0)


def _spent(st: dict, s: dict) -> float:
  """Seconds of a step that are behind us. One that runs long stops short of its end: the bar waits, it never lies."""
  full = _step_s(s["k"])
  if s["state"] == "done":
    return full
  if s["state"] != "run":
    return 0.0
  if s["k"].startswith("write"):
    return full * (s.get("pct") or 0) / 100
  return min(max((st.get("t") or 0.0) - (s.get("at") or st.get("t") or 0.0), 0.0), 0.9 * full)


def _left(s: float) -> str:
  """'35 s left' in steps of 5, minutes from 90 s on: a number that jumps every second is no help."""
  return _min_left(s) if s >= 90 else f"{max(5, 5 * math.ceil(s / 5))} s left"


def _doing(st: dict) -> str:
  s = next((s for s in st.get("steps") or [] if s["state"] == "run"), None)
  k = s["k"].rstrip("0123456789") if s else ""
  if k in ("erase", "write", "verify"):
    # each part is checked as it is written, in no time: no word of its own
    return f"{'erasing' if k == 'erase' else 'writing'} {s['label'].split()[-1].replace('/', ' of ')}..."
  return "verifying..." if k in ("whole", "restart", "final") else "checking..."


def progress(st: dict | None, at_least: float = 0.0) -> Progress | None:
  """What runs now, for the whole screen. at_least: the bar was there already. None for a read (seconds, nothing at stake) and
  while the recovery waits for the driver to cycle the ignition (WINDOW)."""
  st = st or {}
  action = st.get("action")
  if not _running(st) or action not in OP or st.get("window"):
    return None
  if action == "check":
    gone = max((st.get("t") or 0.0) - (st.get("op_at") or st.get("t") or 0.0), 0.0)
    left = max(1, round(CHECK_S - gone))
    return Progress("checking...", f"{left} s", "no assist, do not start or drive", max(min(gone / CHECK_S, 0.99), at_least),
                    "No steering assist for about 10 seconds. Do not start the engine or move the car.")
  if action == "backup":
    title, keep, left = "backing up...", "ignition" if st.get("engine") is False else "engine", _min_left(st.get("eta_s"))
    pct = int(st.get("pct") or 0)
    bar = max(pct / 100, at_least)
  else:
    seq = st.get("steps") or []
    total = sum(_step_s(s["k"]) for s in seq)
    spent = sum(_spent(st, s) for s in seq)
    title, keep, left = _doing(st), "ignition", _left(total - spent) if total else ""
    bar = min(max(spent / total, at_least), 0.99) if total else 0.0
    pct = int(100 * bar)
  return Progress(title, f"{pct}%", ", ".join(x for x in (left, f"keep {keep} on") if x), bar,
                  f"{', '.join(x for x in (f'{pct}%', left) if x)}. Keep the {keep} on.")


# ------------------------------------------------------------------ the comma 4

def brief(st: dict | None, is_stale: bool = False) -> Brief | Progress:
  """The one thing the comma 4 page shows first. Its tap is set only while that action's button is there and enabled."""
  st = st or {}
  if not is_stale and (p := progress(st)) is not None:
    return p
  b = card(st, is_stale).detail.brief
  if isinstance(b, Progress):
    return b
  return b._replace(title=b.title.format(op=OP.get(st.get("action") or "", "update")), tap=b.tap if b.tap and (b.tap, True) == _primary(st) else None)


# ------------------------------------------------------------------ the comma 3X

class Rows(NamedTuple):
  installed: str
  available: str            # beside the button
  action: str | None        # what the button does, None for none
  label: str
  enabled: bool
  text: str                 # under the row: what to do next, always open
  restore: bool | None      # the Restore row: enabled, disabled, or not there


def rows(st: dict | None, is_stale: bool = False) -> Rows:
  st = st or {}
  c, fw, shown = card(st, is_stale), firmware(st), dict(buttons(st))
  to = offered_name(st)
  a = next((k for k in shown if k not in ("log", "stop", "restore_stock")), None)
  installed = {"stock": "Stock", "angle": held_name(st), "unfinished": "Not finished", "unknown": "Unknown"}.get(fw, "Not read yet")
  o, restore, text = st.get("offers") or {}, shown.get("restore_stock"), str(c.detail)
  available = c.title
  if st.get("state") not in ("failed", "fatal") and not is_stale and not _running(st):
    if a == "backup" and fw == "stock" and o.get("blocked") not in REASONS:
      available = "nothing to install" if st.get("backup") else "back up first"
    elif to:
      available = f"{to} available"
    elif fw == "angle" and a is None and c.title != _low(NOT_RESTORED):
      up_to_date = c.detail.brief.icon == OK
      available = "updates are held" if o.get("update_held") else "up to date" if up_to_date else "no update"
      if up_to_date:
        # nothing to do: a gate only stands in the way of a restore, whose button is grey then
        text = "" if restore is not False else str(gate_text(st.get("gates_erase")))
  label = TITLES[a] if a else TITLES["install" if fw == "stock" else "update"]
  return Rows(installed, available, a, label, bool(a) and shown[a], text, restore)


def _title(text: str) -> str:
  return " ".join(w[:1].upper() + w[1:] for w in text.split())


class Prompt(NamedTuple):
  title: str
  text: str
  action: str | None = None         # the blue button, when there is a way on from here
  label: str = ""
  leave: bool = True                # there is a button back to the page


def prompt(st: dict | None) -> Prompt | None:
  """The screen after an operation, until the driver leaves it or the ignition is cycled; None when the page itself says it."""
  st = st or {}
  action, state = st.get("action") or "", st.get("state")
  if _running(st):
    return Prompt("Turn the Ignition Off", "Wait 5 seconds, then turn it on again.", leave=False) if st.get("window") else None
  if action not in OP or state not in ("done", "failed", "fatal"):
    return None
  c = card(st)
  b = c.detail.brief
  if state == "done":
    if action in ("backup", "check") or not isinstance(b, Brief):
      return None
    return Prompt(_title(b.title), "Turn the ignition off, then on. This clears the dash warnings." if b.text == CYCLE else str(c.detail))
  a, on = _primary(st)
  label = "Try Again" if _tries_again(a, action) and state == "failed" else \
    {"finish": "Finish Update", "restore_stock": "Restore Stock", "backup": "Back Up", "check": "Check EPS"}.get(a, TITLES.get(a, "").capitalize())
  a = a if on else None
  if firmware(st) == "unfinished" and isinstance(b, Brief) and b.title == NO_POWER:
    return Prompt("No Power Steering", f"Do not drive. {c.detail}", a, label)
  title = f"{OP[action]} stopped" if c.title == _low(STOPPED) else c.title
  return Prompt(_title(title), str(c.detail), a, label)


def seen(st: dict) -> dict:
  """The status without the end of its last operation: the driver has read it, or cycled the ignition since. What the EPS
  holds now is what counts; the log keeps the rest."""
  return st if _running(st) or st.get("state") not in ("done", "failed", "fatal") else {**st, "state": "idle", "action": "identify", "result": None}
