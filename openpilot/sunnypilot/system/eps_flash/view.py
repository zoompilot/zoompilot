"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the developer page shows for an EpsFlashStatus snapshot (epsflashd.Daemon.snapshot). No UI imports, so
it is tested without a window.

The page answers "what is happening and what do I do", in the fewest words: one status card (a short title,
at most one short line), one blocks card while blocks are written, the buttons. Numbers only where they
matter (block x/3, percent, CRC as ok / bad). Everything else is in the session's log file, which "view log"
opens. A button greyed for a reason the driver would not expect carries that reason as its one line.
"""

TITLES = {
  "identify": "read EPS",
  "backup": "back up",
  "flash": "flash",
  "restore": "restore",
  "resume": "resume",
  "resume_restore": "restore",
  "release": "release",
  "repair": "repair",
  "confirm": "erase now",
  "decline": "cancel",
  "cancel": "stop",
  "log": "view log",
}
ACTIONS = tuple(TITLES)

# The slider page before an action: a short question and at most one line.
CONFIRM = {
  "backup": ("Back up EPS?", "about 30 min, read only"),
  "flash": ("Erase and flash EPS?", "no steering until done"),
  "restore": ("Erase and restore EPS?", "writes this car's backup"),
  "resume": ("Erase and resume?", "no steering until done"),
  "resume_restore": ("Erase and restore EPS?", "writes this car's backup"),
  "release": ("Release EPS?", "nothing is erased"),
  "repair": ("Erase and repair EPS?", "rewrites damaged blocks"),
}
ERASING = ("flash", "restore", "resume", "resume_restore", "repair")

LINE_MAX = 26      # characters on one line of a mici card at its font; longer text drops words, never shrinks

# an unmet gate, as what to do (gate texts from epsflashd.gate_problems)
GATE_HINTS = (("onroad", "turn on Force Offroad"), ("controls running", "wait for controls to stop"),
              ("ignition off", "switch the ignition on"), ("battery", "start the engine"),
              ("not a Mazda", "not a Mazda"), ("no panda", "waiting for the panda"),
              ("no deviceState", "waiting for the device"), ("no battery voltage", "waiting for the panda"),
              ("flash safety mode", "waiting for the panda"))
DONE = {"flash": "angle image on", "resume": "flash finished", "restore": "stock image back",
        "resume_restore": "stock image back", "repair": "stock image back", "release": "EPS released",
        "backup": "backup saved"}


def short(text: str | None, n: int = LINE_MAX) -> str:
  """The first clause of a message, cut at a word boundary."""
  t = (text or "").replace("FATAL: ", "").split(". ")[0].split(": ")[0].strip()
  t = t.removeprefix("stopped, ").removeprefix("stopped ")
  if len(t) <= n:
    return t
  return t[:n].rsplit(" ", 1)[0]


def _where(st: dict) -> str | None:
  return (st.get("identity") or {}).get("where")


def _in_boot(st: dict) -> bool:
  return _where(st) == "boot" or (_where(st) is None and bool(st.get("interrupted")))


def _pct(p: dict) -> int:
  return 100 * p.get("done", 0) // max(1, p.get("total", 1))


def _progress(st: dict) -> str:
  bl = st.get("blocks") or {}
  p = st.get("progress") or {}
  what = p.get("what", "")
  if what in bl:
    order = sorted(bl)
    return f"block {order.index(what) + 1}/{max(3, len(order))}, {_pct(p)}%"
  if p:
    return f"{what}, {_pct(p)}%"
  return short(st.get("step"))


def status(st: dict | None) -> tuple[str, str]:
  """The one status card: (title, line)."""
  st = st or {}
  state = st.get("state", "idle")
  res = st.get("result") or {}
  if state == "await_confirm":
    c = st.get("confirm") or {}
    worst = max((c.get("cycles") or {}).values(), default=0)
    return f"erase {len(c.get('erase') or [])} blocks?", f"erase #{worst + 1} of 90"
  if st.get("busy") or state == "running":
    action = st.get("action") or ""
    title = {"backup": "backing up", "identify": "reading EPS", "release": "releasing", "repair": "repairing"}.get(
      action, "restoring" if "restore" in action else "flashing")
    return title, _progress(st)
  if state == "fatal":
    return "EPS in its boot", "ignition off 10 s, then on"
  if state == "failed":
    return "stopped", short(res.get("msg"))
  if state == "done" and st.get("action") not in (None, "identify"):
    return "done", DONE.get(st.get("action"), "")
  i = st.get("identity")
  if _in_boot(st):
    return "EPS in its boot", "no steering assist"
  if not i or i.get("where") in (None, "none", "other"):
    return "EPS", "not read yet" if not i else "no answer"
  if i.get("modified"):
    return "angle image", "CRC ok" if i.get("verified") else "CRC bad"
  gate = (st.get("gates_backup") or st.get("gates_erase") or [""])[0]
  if gate:
    return "stock EPS", next((h for k, h in GATE_HINTS if k in gate), short(gate))
  return "stock EPS", "" if st.get("backup") else "back up first"


def blocks(st: dict | None) -> str | None:
  """While a flash runs, or after one stopped: one mark per block, CRC as ok / bad."""
  st = st or {}
  bl = st.get("blocks") or {}
  if not bl or not (st.get("busy") or st.get("state") in ("running", "fatal", "failed")):
    return None
  marks = []
  for a in sorted(bl):
    b = bl[a]
    if b.get("crc"):
      marks.append("ok" if b["crc"] == b.get("want") else "bad")
    else:
      marks.append({"erasing": "erasing", "erased": "erased", "writing": "writing"}.get(b.get("state"), "-"))
  return ", ".join(marks)


def cards(st: dict | None) -> list[tuple[str, str]]:
  out = [status(st)]
  b = blocks(st)
  if b:
    out.append(("blocks", b))
  return out


def buttons(st: dict | None) -> list[tuple[str, bool, str]]:
  """(action, enabled, line). A greyed button carries a line only when the lock is not what one would expect."""
  st = st or {}
  if st.get("state") == "await_confirm":
    return [("confirm", True, ""), ("decline", True, "")]
  log = [("log", True, "")] if st.get("log") else []
  if st.get("busy"):
    return ([("cancel", True, "")] if st.get("action") == "backup" else []) + log
  o = st.get("offers") or {}
  ready_erase = not (st.get("gates_erase") or [])
  ready_backup = not (st.get("gates_backup") or [])
  out = [("identify", True, "")]
  if _in_boot(st):
    # after a cut: Resume / Restore only; after a refused erase: Release or Repair only
    for a in ("release", "repair", "resume", "resume_restore"):
      if o.get("restore" if a == "resume_restore" else a):
        out.append((a, ready_erase, ""))
    return out + log
  if _where(st) != "app":
    return out + log
  out.append(("backup", bool(o.get("backup")) and ready_backup, ""))
  if (st.get("identity") or {}).get("modified"):
    out.append(("restore", bool(o.get("restore")) and ready_erase, "" if o.get("restore") else "no backup"))
  elif o.get("flash"):
    out.append(("flash", ready_erase, ""))
  else:
    why = (o.get("why") or {}).get("flash", "")
    out.append(("flash", False, "back up first" if "back up" in why else "not this EPS" if why else ""))
  return out + log


def log_lines(st: dict | None) -> list[str]:
  """The last lines of the session log for the log page (time stamp dropped); the file has everything."""
  return [line[9:] for line in ((st or {}).get("lines") or [])][-8:]
