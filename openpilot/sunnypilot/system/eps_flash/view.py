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
import time
from typing import NamedTuple

from openpilot.sunnypilot.system.eps_flash.session import KIT_NAMES, counted, NEWER_OPEN, PART, STOCK_F188, closed, load_releases

TITLES = {
  "backup": "back up",
  "check": "check eps",
  "install": "install angle firmware",
  "update": "update",
  "update_v6": "update to V6",
  "finish": "finish install",
  "restore_stock": "restore stock",
  "stop": "stop",
  "log": "last log",       # named after the operation once one ran: log_title()
}
ACTIONS = tuple(TITLES)

# the one confirmation of an erasing action: the mici slider
SLIDER = {"install": "slide to install", "update": "slide to update", "update_v6": "slide to\nupdate to V6", "restore_stock": "slide to restore",
          "finish": "slide to install", "check": "slide to check"}
# the same confirmation on the tizi, which has no slider: a dialog with the action as its red button
_ERASE = "The EPS is erased and rewritten. Keep the ignition on until it is done."
CONFIRM = {"install": f"Install the angle firmware? {_ERASE}", "update": f"Update the angle firmware? {_ERASE}",
           "restore_stock": f"Restore the stock firmware? {_ERASE}",
           "finish": "Finish the install? The EPS is written again. Keep the ignition on until it is done.",
           "check": "Check the EPS? Park the car. Do not start the engine or move the car: steering assist is off for about " +
                    "10 seconds. Nothing is erased."}

# V6 (session.v6_problem): what to know before the slider, as (header, text), and why there is no button
V6_TEXT = (("before V6", 'No power steering until it says "Updated". Do not touch the wheel, the ignition or the comma.'),
           ("the risk", "One part of the EPS memory was never erased on any car. Worst case: no power steering until the EPS is replaced."))
CONFIRM["update_v6"] = " ".join(["Update to V6?", *(t for _, t in V6_TEXT)])
V6_WHY = {"backup": "no stock backup here.",
          "refused": "this EPS refused an erase before.",
          "memory": "the record of its erases is damaged.",
          "record": "no clean V5.2 install on record. Restore stock first.",
          "worn": "a part has reached its erase limit.",
          "set": "its backup has no assist set that V6 is made for.",
          "image": "this comma lacks the V6 image."}

# on the card with the check button (the mici's slider has no room for more)
BACKUP_FIRST = "Back up this EPS: the read shows what it holds."
OTHER_F188 = "Not firmware this comma knows. Back up, then send us the log."
CHECK_FIRST = "Stay parked, engine off: check eps stops steering assist for 10 s."

LINE_MAX = 26      # characters on one line of a mici card at its font; longer text drops words, never shrinks

# an unmet gate as a sentence for the card's detail, which wraps (3 lines on a status card, 2 under a step line);
# first match wins. Each is what to do (an instruction), or "Wait:" and what is happening. The battery leads: charging
# it fixes the gate at once, and keeps the comma up through a rest.
TEXT_BUDGET = 66        # characters a 3-line detail holds at the mici's 32 pt, with room for word wrap
LOW_BATTERY_V = 12.0    # under this, the comma may shut down while the car rests (power_monitoring: 11.8 V)
GATE_TEXT = (("storage full", "The comma's storage is full. Delete drives, then try again."),
             ("car moving", "Stop the car and shift to park."),
             ("key refused", "Ignition off for 10 min, then try again."),
             ("car not read", "Start the car once with the comma connected."),
             ("onroad", "Wait: going offroad."), ("controls running", "Wait: going offroad."),
             ("engine running: switch the engine", "Switch the engine off."),
             ("engine running", "Switch the engine off, then wait 4 min."),
             ("erase refused", "Ignition off for 10 s, then on, then try again."),
             ("ignition off", "Press START twice, no brake, for ignition on."),
             ("no engine signal", "Wait: reading the engine."),
             ("engine off: start", "Start the engine, or charge the battery."),
             ("no battery voltage", "Wait: reading the battery."),
             ("not a Mazda", "This is for Mazda only."), ("no panda", "Wait: the panda is starting."),
             ("no deviceState", "Wait: the comma is starting."), ("flash safety mode", "Wait: the panda is starting."))
BATTERY_RE = re.compile(r"battery ([\d.]+) V, need ([\d.]+) V \((.*)\)")
BACKUP_TIME = "Start the engine, then back up. About 10 min."   # 85,200 reads of 5 bytes, 6.5 ms each on the emulator

RUNNING = {"identify": "Reading EPS", "backup": "Backing up", "install": "Installing", "update": "Updating",
           "finish": "Installing",
           "restore_stock": "Restoring", "check": "Checking EPS"}
# the camera latches an LKAS fault while the EPS is in its boot, and other modules log it as missing: a restart
# clears the dash
RESTART = "Ignition off and on to clear the dash."
WINDOW = "Ignition off 5 s, then on."
DONE = {"backup": ("Backed up", "Copy the backup off the comma."), "install": ("Installed", RESTART),
        "update": ("Updated", RESTART), "finish": ("Installed", RESTART), "restore_stock": ("Restored", RESTART),
        "check": ("Checked", RESTART)}

STALE_S = 3.0        # a status older than this: the flasher is not running
START_GRACE_S = 6.0  # no status at all this long after the page opened: the flasher is not running

NO_DUMP = "No backup of this EPS on the comma. Copy it back, or ask us."
NO_RELEASE = "This version has no release for this EPS."
PART_CARD = "Started by a newer version or another project. Put that version back."      # session.NEWER, for the card
# session.FOREIGN, cut to the card's three lines; the log page has the whole sentence
FOREIGN_CARD = "Another project's firmware. Restore stock with its software first."
# the same two while that firmware runs and the angle lock is on: what the driver loses, and until when
RUNS = {"part": "Newer or another project's. openpilot will not steer until that version or stock is back.",
        "unknown": "Another project's firmware. openpilot will not steer until its software restores stock."}
# a lock that is on, over firmware that may be fine: only the read takes it off
UNLOCK_CHECK = "check eps to let openpilot steer again. Parked, engine off: no steering assist for 10 s."
UNLOCK_BACKUP = "Back up to let openpilot steer again. Parked, engine on, about 10 min."
UNLOCK_START = "Start the engine, stay parked, then back up to let openpilot steer again."
# why an operation (or a read) stopped, as (title, line)
REASONS = {"key": ("Key refused", "Ignition off for 10 min, then try again."),
           "programming": ("EPS not ready", "Engine off 4 min, then ignition off and on."),
           "moving": ("Car moving", "Stop the car and shift to park, then try again."),
           "speed": ("No speed signal", "No speed on the car's bus. Ignition off and on, then try again."),
           "unknown": ("Unknown firmware", FOREIGN_CARD),
           "part": ("Unknown part", PART_CARD),
           "unlisted": ("Unknown firmware", "openpilot will not steer with this EPS firmware. Send us the log."),
           "other": ("Unknown firmware", "A stock version we do not know: no release fits it. Send us the log."),
           "reads": ("Unknown firmware", "Two reads of it differ: openpilot will not steer until a check or a backup proves it."),
           "worn": ("Erase limit", "A part has reached its erase limit. Send us the log."),
           "rest": ("Key refused", "Ignition off for 10 min, then try again."),
           "read": ("Read failed", "Nothing was written. Ignition off and on, then try again."),
           "storage": ("Storage error", "The comma cannot save files. Free space or restart it, then try again."),
           "backup": ("No stock backup", "No stock backup of this EPS on the comma."),
           "refused": ("Stopped", "A part refused its erase: only restore stock is open."),
           "session": ("Stopped", "Ignition off for 10 s, then on, then try again."),
           "finish": ("Cannot finish", "The EPS holds something else. Tap restore stock."),
           "content": ("Not stock", "This EPS does not hold the stock image. Back up again."),
           "changed": ("Stopped", "The EPS is not as it was read. Look again, then choose."),
           "silent": ("No EPS answer", "Ignition on, then try again."),
           "no_release": ("No release", NO_RELEASE),
           "image": ("Stopped", "The new firmware failed its checks. Nothing changed."),
           "held": ("Update held", "V5.2 was put on by command. Nothing changed."),
           "v6": ("No V6 update", "Nothing changed. The log says why."),
           "panda": ("Panda not ready", "Restart the comma."),
           "vin": ("Car not read yet", "Start the car once with the comma connected.")}
MARK = {"done": "ok", "fail": "failed", "todo": ""}


def _min_left(eta_s) -> str:
  return f"{max(1, round(eta_s / 60))} min left" if isinstance(eta_s, (int, float)) else ""


def short(text: str | None, n: int = LINE_MAX) -> str:
  t = (text or "").strip()
  if len(t) <= n:
    return t
  return t[:n].rsplit(" ", 1)[0]


def _battery_text(gate: str) -> str | None:
  m = BATTERY_RE.match(gate)
  if not m:
    return None
  have, need, how = float(m[1]), m[2], m[3]
  fix = "Charge the battery." if how == "charger on" else "Start the engine, or charge the battery."
  shown = f"{have:.1f}" if f"{have:.1f}" != need else f"{have:.2f}"     # never "11.3 V, needs 11.3 V"
  return f"Battery {shown} V, needs {need} V. {fix}"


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
          {(r["build"], r["cal_id"]): r["name"] for r in rel if isinstance(r.get("build"), int) and r.get("cal_id") is not None})


def release_name(sha: str | None = None, build: int | None = None, cal_id: int | None = None) -> str | None:
  """The release's own name (V5.1), as the releases list and the patch files call it. Never by its build number alone:
  others' images reuse ours."""
  by_sha, by_pair = _release_names()
  return by_sha.get(sha or "") or by_pair.get((build, cal_id))


def angle_line(st: dict) -> str:
  """'V5, update to V5.1': the release the unit holds, and the newer one offered."""
  i = _ident(st)
  o = st.get("offers") or {}
  now = release_name(i.get("result_sha256"), i.get("build"), i.get("cal_id"))
  line = now or (f"build {i['build']:02X}" if isinstance(i.get("build"), int) else short(i.get("image") or ""))
  if o.get("update"):
    patch = o.get("patch") or {}
    to = o.get("update_to")
    to = release_name(patch.get("result_sha256"), to, patch.get("cal_id")) or (f"{to:02X}" if isinstance(to, int) else None)
    line = short(f"{line}, update to {to}" if to else f"{line}, update available")
  elif o.get("v6"):
    line = f"{line}, update to V6"
  return line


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
  return "No steering assist", f"{_parts(stuck)} of the EPS will not erase. Send us the log."


def _limit(st: dict) -> tuple[str, str] | None:
  """A part of a running EPS reached the kit's erase limit, and nothing else is left to do about it."""
  o, fw = st.get("offers") or {}, firmware(st)
  if not o.get("worn") or o.get("no_dump") or fw not in ("stock", "angle") or any(o.get(k) for k in ("flash", "update", "restore", "check")):
    return None
  return ("Stock firmware" if fw == "stock" else "Angle firmware"), f"The EPS works. {_reached(o['worn'])}: no more changes."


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


def _warning(part: str, barred: bool) -> str:
  """On the card, for both screens: what the next erase may cost. No promise that a restore works after it: a block can
  refuse for good."""
  if barred:
    return f"{part} refused: no updates. A restore could leave the car without power steering."
  return f"{part} refused an erase. Trying again could leave the car without power steering."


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


def slider(action: str, st: dict | None) -> str:
  """The mici's confirmation; two lines fit beside its handle."""
  if ask_parked(st):
    return "slide if parked,\nengine off"
  return "may stop power\nsteering: slide" if _marked(st or {}) and action not in ("finish", "check") else SLIDER[action]


def confirm(action: str, st: dict | None) -> str:
  """The question before an erase."""
  if ask_parked(st):
    return f"Is the car parked with the engine off? The comma cannot read it from this car. {CONFIRM[action]}"
  part = _marked(st or {}) if action not in ("finish", "check") else None
  if part is None:
    return CONFIRM[action]
  return (f"{part} of this EPS refused an erase before. Trying again could leave the car without power steering. If it does: ignition " +
          f"off and on, then restore stock. If that fails, send us the log. {CONFIRM[action]}")


def _found(st: dict, why: str) -> str:
  """What a read found (REASONS); of firmware that runs with the lock on, what that costs."""
  return RUNS[why] if why in RUNS and st.get("lock") and firmware(st) in ("unknown", "angle", "stock") else REASONS[why][1]


def status(st: dict | None, is_stale: bool = False) -> tuple[str, str]:
  """The one status card: (title, line)."""
  if is_stale:
    return "Flasher not running", "Restart the comma."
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
    if st.get("window"):
      # recovery: the boot answers only from its start-up window, right after the ignition comes on
      return title, WINDOW
    if action == "backup":
      left = _min_left(st.get("eta_s"))
      return title, f"{pct}%, {left}" if left else f"{pct}%"
    if action == "check":
      return title, "No steering assist. Do not start the engine or move the car."
    return title, f"{pct}%. Keep the ignition on."
  if state == "failed" and reason == "gate":
    # stopped by a check right before the erase (the battery dipped): nothing changed
    return "Stopped", gate_text((st.get("result") or {}).get("gates")) or "Nothing changed. Try again."
  if state in ("failed", "fatal") and reason in REASONS and not (state == "fatal" and action != "identify"):
    return REASONS[reason][0], _found(st, reason)
  if firmware(st) in ("none", "unread") and (st.get("car") or {}).get("ignition") is False:
    # the EPS answers only with the ignition on; the flasher reads it by itself once it is
    return "Ignition on", "Press START twice, no brake, to read the EPS."
  if action == "identify" and state in ("failed", "fatal") and not _ident(st):
    return "Can't read EPS", short((st.get("result") or {}).get("msg") or "")
  if st.get("key_refused") and firmware(st) in ("stock", "angle", "unfinished"):
    return REASONS["key"]
  if (limit := _limit(st)) is not None:
    return limit
  blocked = (st.get("offers") or {}).get("blocked")
  if firmware(st) == "unfinished" and (st.get("offers") or {}).get("no_dump"):
    return "No steering assist", NO_DUMP
  if firmware(st) == "unfinished" and blocked in REASONS:
    return "No steering assist", REASONS[blocked][1]
  if (stuck := _stuck(st)) is not None:
    return stuck
  if action != "identify" and state == "fatal" and _way_on(st):
    if firmware(st) != "unfinished" and (st.get("offers") or {}).get("check"):
      return "Stopped", CHECK_FIRST            # it stopped after the last write: the EPS runs
    then = "finish install" if (st.get("offers") or {}).get("resume") else "restore stock"
    return "Stopped", f"Ignition off and on, then {then}."
  if action != "identify" and state == "failed" and _way_on(st):
    return "Stopped", "Nothing changed. Try again."
  if action == "restore_stock" and state == "done" and _ident(st).get("modified"):
    # the recovery could only complete an angle release, or did with the fewest erases
    part = _marked({**st, "identity": {**_ident(st), "recognized": True}})
    return "Stock not restored", (f"The EPS works. {part} of it would not erase." + (" Tap update." if _update_first(st) else "") if part else
                                  "The EPS works, on angle firmware." + (" You can try again." if _way_on(st) else ""))
  if action == "backup" and state == "done" and blocked in REASONS:
    return DONE["backup"][0], _found(st, blocked)          # the read is saved; what it found comes first
  if action not in ("identify", "check") and state == "done" and action in DONE and (st.get("offers") or {}).get("check"):
    return DONE[action][0], CHECK_FIRST          # it runs; the end check did not (session._may_read_again)
  if action != "identify" and state == "done" and action in DONE:
    if action == "backup":
      # the next step is the install: say what it needs (engine off, a charger) before the reminder
      return DONE["backup"][0], gate_text(st.get("gates_erase")) or DONE["backup"][1]
    return DONE[action]
  fw = firmware(st)
  gate = gate_text(_primary_gates(st))
  if fw == "unfinished":
    o = st.get("offers") or {}
    if o.get("no_finish") and not gate:
      return "Flash unfinished", "This version cannot finish it. Restore stock."
    if ask_parked(st) and not gate:
      return "Flash unfinished", "No engine signal. Go on only if parked with the engine off."
    return "Flash unfinished", gate or "No steering assist until it is finished."
  part, o = _marked(st), st.get("offers") or {}
  if (st.get("journal") or {}).get("newer_open") and part and (o.get("flash") or o.get("update") or o.get("restore")) and not gate and not o.get("check"):
    return "Newer flash open", _warning(part, False)          # the warning goes first; the title keeps the note
  if (st.get("journal") or {}).get("newer_open") and fw in ("stock", "angle") and not gate and not o.get("check"):
    return "Stock firmware" if fw == "stock" else "Angle firmware", NEWER_OPEN
  if fw == "angle":
    if o.get("v6_hold") and not gate:
      return "Angle locked", (f"The EPS works. {part or 'A part'} of it would not erase. Send us the log." if o.get("restore_given_up")
                              else "The EPS works. Restore stock.")
    if o.get("check") and not gate:
      return "Angle locked", UNLOCK_CHECK if st.get("lock") else CHECK_FIRST
    if o.get("backup_first"):
      return "Angle locked", gate_text(st.get("gates_backup")) or (_found(st, blocked) if blocked in REASONS else BACKUP_FIRST)
    if (why := _no_restore(st)) and not gate:
      return "Angle firmware", f"{angle_line(st)}. {why}"
    if part and not gate:
      now = release_name(_ident(st).get("result_sha256"), _ident(st).get("build"), _ident(st).get("cal_id"))
      line = f"{part} refused: tap update. A restore could leave the car without power steering."
      return f"{now} firmware" if now else "Angle firmware", line if _update_first(st) else _warning(part, closed(st.get("journal")))
    if o.get("v6_why") in V6_WHY:
      return "Angle firmware", f"{angle_line(st)}. No V6: {V6_WHY[o['v6_why']]}"
    return "Angle firmware", gate or ("V5.2, installed by command. Its update is held back." if o.get("update_held") else angle_line(st))
  if fw == "stock" and blocked in REASONS:
    return "Unknown firmware", _found(st, blocked)           # why there is no install: before what the backup needs
  if fw == "stock" and o.get("check"):
    return "Check needed", gate_text(st.get("gates_erase")) or (UNLOCK_CHECK if st.get("lock") else CHECK_FIRST)
  if fw == "stock" and part and not o.get("no_dump"):
    return "Stock firmware", (gate or _warning(part, False)) if o.get("flash") else f"The EPS works. {part} refused its erase: no install."
  if fw == "stock":
    # the backup lives only on the device until someone copies it off; say so until the install
    if not gate and st.get("backup") and (st.get("offers") or {}).get("flash"):
      return "Stock firmware", "Copy the backup off the comma."
    if not gate and o.get("no_release"):
      return "Stock firmware", NO_RELEASE
    if not gate and o.get("backup") and not o.get("flash"):
      return "Stock firmware", BACKUP_TIME
    return "Stock firmware", gate
  if fw == "unknown":
    if blocked in REASONS:
      # the gates of the button that is there; steering that a failed backup took away is said first
      gate = "" if blocked == "reads" else gate if o.get("check") else gate_text(st.get("gates_backup"))
      return "Unknown firmware", gate or _found(st, blocked)
    if o.get("check"):
      return "Unknown firmware", gate or CHECK_FIRST
    back = gate_text(st.get("gates_backup"))
    if not _ident(st).get("modified"):
      return "Unknown firmware", back or OTHER_F188
    return "Unknown firmware", back or BACKUP_FIRST
  if _ident(st).get("where") == "other":
    return "Unknown EPS", "Not an EPS this comma knows. Send us the log."
  if fw == "none":
    return "No EPS answer", gate or ("Tap restore stock." if (st.get("offers") or {}).get("recover") else "Trying again every 15 s.")
  return "EPS firmware", gate or "Wait: reading the EPS."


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


def v6_text(st: dict | None) -> tuple:
  """V6_TEXT while its button is there: the mici's slider has no room for it."""
  return V6_TEXT if any(a == "update_v6" for a, _ in buttons(st)) else ()


def log_lines(st: dict | None) -> list[str]:
  """Short sentences of the last operation (no hex); the file has everything."""
  return list((st or {}).get("plain") or [])[-8:]


LOG_WORD = {"backup": "backup", "install": "install", "finish": "install", "update": "update",
            "restore_stock": "restore", "check": "check"}


def log_title(st: dict | None) -> str:
  """The main page's button: "update log", "install log"... after the last operation."""
  word = LOG_WORD.get((st or {}).get("op") or "")
  return f"{word} log" if word else TITLES["log"]


def log_card(st: dict | None) -> "Card":
  """The log page's first card: how the last operation ended, and which one it was when. Its steps say how far."""
  st = st or {}
  op, t = st.get("op") or "", st.get("op_started")
  when = time.strftime("%b %-d, %H:%M", time.localtime(t)) if isinstance(t, (int, float)) else ""
  line = ", ".join(x for x in (LOG_WORD.get(op, ""), when) if x)
  rows = steps_all(st)
  failed = next((label for label, _, state in rows if state == "fail"), None)
  if failed is not None:
    return Card("stopped", line, None, f"Failed at: {failed}.", "warn")
  if rows and all(state == "done" for _, _, state in rows):
    return Card(DONE[op][0].lower() if op in DONE else "done", line, None, f"All {len(rows)} steps ok.")
  if st.get("action") == op and _running(st):
    return Card(RUNNING.get(op, "working").lower(), line, None, "Still running.", "busy")
  return Card("stopped", line, None, "Stopped before the end.", "warn")


# ------------------------------------------------------------------ the card

STEPS = 5
CARD_HEADER_MAX = 13      # characters of a card header at 48 pt, a detail at 32 pt; the mici test measures the font
CARD_DETAIL_MAX = 24
NOTE_BACKUP = ("backup saved", "Copy it off the comma.")


class Card(NamedTuple):
  title: str
  sub: str = ""
  bar: float | None = None        # 0..1, None for no bar
  detail: str = ""
  tone: str | None = None         # "busy" (shimmer), "warn", "error" or None
  sub_tone: str | None = None     # "busy": the small line shimmers, something is under way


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
      return Card("installing", _step(4), pct / 100, f"{pct}% | keep the ignition on", "busy")
    return None
  if state in ("failed", "fatal") and action != "identify":
    return None
  if action == "install" and state == "done":
    return Card("installed", _step(5), None, RESTART)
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
    if not gates and lock:
      return Card("back up", "", None, UNLOCK_BACKUP)         # no step line: the reason needs its room
    if not gates:
      return Card("back up", _step(1), None, "Stay parked, engine on. About 10 min.")
    # the backup runs with the engine running: starting it fixes the ignition, the engine and the battery at once
    if any(g.startswith(("ignition off", "engine off: start", "battery")) for g in gates):
      low = any(g.startswith("battery") for g in gates)
      if lock:
        return Card("start engine", "", None, UNLOCK_START, "warn" if low else None)
      return Card("start engine", _step(1), None, "Start the engine and stay parked.", "warn" if low else None)
    return Card("back up", _step(1), None, gate_text(gates, parts=1), "warn")
  if not car:
    return None             # a flasher without the car watch: the plain card
  if _rest_unknown(st, car):
    return Card("install", _step(4), None, _parked(car, "install"))
  rest = rest_card(st, car, steps=True)
  if rest is not None:
    return rest
  gates = st.get("gates_erase") or []
  if gates:
    return Card("install", _step(4), None, gate_text(gates, parts=1), "warn")
  return Card("install", _step(4), None, "Tap install. About 1 min.")


def _rest_unknown(st: dict, car: dict) -> bool:
  """The ignition came on before the watch (a comma restart or update with the car parked): how long the car was off
  is not known and the EPS may well be ready, so the button is offered at once."""
  return car.get("rest") == "unknown" and not st.get("engine")


def _parked(car: dict, verb: str) -> str:
  return f"Parked {float(car.get('rest_s') or 240.0) / 60:.0f} min? Tap {verb}."


def rest_card(st: dict, car: dict, steps: bool) -> Card | None:
  """Advice before an erase from the application (the EPS has the last word, the button is never held): the car off
  REST_S with the engine off, then the ignition on. None once that holds. steps: the stock install's step line."""
  sub = (lambda n: _step(n)) if steps else (lambda n: "")
  rest = float(car.get("rest_s") or 240.0)
  if car.get("rested"):
    return None
  if car.get("ignition") is not False:
    # on now, but this ignition cycle began before the rest (or with the engine): the EPS judges the cycle
    how = "Press START once for ignition off." if not st.get("engine") else "Switch the engine off."
    return Card("engine off", sub(2), None, f"{how} Wait {rest / 60:.0f} min.")
  off = car.get("engine_off_s")
  if off is not None and off < rest:
    v = st.get("battery_v")
    then = "Charge the battery." if isinstance(v, (int, float)) and v < LOW_BATTERY_V else "Keep the engine off."
    return Card("engine off", sub(2), min(off / rest, 1.0), f"{_clock(rest - off)} left. {then}", "busy")
  return Card("ignition on", sub(3), None, "Press START twice, no brake.")


def _angle_update(st: dict) -> Card | None:
  """An angle unit with a newer release: the same rest as the install, without its step line. The battery
  comes first: charging it also keeps the comma up through the rest."""
  car = st.get("car")
  v6 = bool((st.get("offers") or {}).get("v6"))
  if not car or firmware(st) != "angle" or not (v6 or (st.get("offers") or {}).get("update")) or st.get("key_refused") or \
     (st.get("offers") or {}).get("check") or _marked(st):
    return None
  gates = st.get("gates_erase") or []
  battery = next((t for g in gates if (t := _battery_text(g)) is not None), None)
  line = angle_line(st)
  if battery is not None:
    return Card("low battery", line, None, battery, "warn")
  if any(not g.startswith("ignition off") for g in gates):
    return None             # the status card says what
  if _rest_unknown(st, car):
    return Card("update", line, None, _parked(car, "update to V6" if v6 else "update"))
  rest = rest_card(st, car, steps=False)
  return rest._replace(sub=line) if rest is not None else \
    Card("angle firmware", line, None, "Read on, then tap update to V6." if v6 else "Tap update. About 1 min.")


def not_ready_card(st: dict) -> Card | None:
  """After the EPS refused the programming session (nothing changed): how to get it ready, as it goes."""
  res = st.get("result") or {}
  if st.get("state") != "failed" or res.get("reason") != "programming":
    return None
  car = st.get("car") or {}
  if res.get("hint") == "charger" or not car:
    return Card("eps not ready", "", None, "Switch the engine off and charge the battery, then try again.", "warn")
  if car.get("rested") and car.get("ignition") and not st.get("engine"):
    return Card("eps not ready", "", None, "Ready now: try again.")
  rest = rest_card(st, car, steps=False)
  return rest._replace(title="eps not ready") if rest is not None else None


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
