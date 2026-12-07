"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the developer page shows for an EpsFlashStatus snapshot (epsflashd.Daemon.snapshot): the cards'
text and which buttons appear. No UI imports, so it is tested without a window.
"""

ACTIONS = ("identify", "backup", "flash", "restore", "resume", "resume_restore", "release", "repair")
TITLES = {
  "identify": "read EPS",
  "backup": "back up EPS",
  "flash": "flash angle image",
  "restore": "restore own dump",
  "resume": "resume",
  "resume_restore": "restore own dump",
  "release": "release unchanged",
  "repair": "repair from own dump",
  "confirm": "erase now",
  "decline": "do not erase",
  "cancel": "stop",
}

# Shown before the action starts. Every action that can erase asks again after its pre-flight, with the blocks.
CONFIRM = {
  "backup": ("back up the EPS",
             ["Reads the EPS code and data flash twice over CCP. Nothing is written.",
              "About 30 minutes. Park, ignition on. Engine running or a charger is best.",
              "The dumps stay in /data/eps_flash. Copy them off the device."]),
  "flash": ("flash the angle image",
            ["Erases and rewrites three blocks of the EPS. No power steering until it ends.",
             "Park, engine running or a charger on. Do not switch the ignition off.",
             "Proven in the emulator only. Never run on this car before."]),
  "restore": ("restore the stock image",
              ["Writes this unit's own dump back over the angle image.",
               "Park, engine running or a charger on. Do not switch the ignition off."]),
  "resume": ("resume the interrupted flash",
             ["The EPS is in its boot. This erases and rewrites the blocks again.",
              "Park, engine running or a charger on."]),
  "resume_restore": ("restore from the boot",
                     ["The EPS is in its boot. This writes this unit's own dump back.",
                      "Park, engine running or a charger on."]),
  "release": ("release the unchanged EPS",
              ["The driver refused the first erase: nothing was erased.",
               "This checks all nine entries against the source, then leaves the boot without an erase."]),
  "repair": ("repair from the own dump",
             ["The driver refused a later erase: some blocks are erased.",
              "This checks all nine entries against this unit's dump and rewrites only the blocks that differ.",
              "Park, engine running or a charger on."]),
}


def _kb(n):
  return f"{n / 1024:.0f} KB"


def state_text(st: dict) -> tuple[str, str]:
  state = st.get("state", "idle")
  res = st.get("result") or {}
  if state == "await_confirm":
    c = st.get("confirm") or {}
    return "confirm the erase", f"{c.get('from', '')} to {c.get('to', '')}\nerase {', '.join(c.get('erase', []))}"
  if st.get("busy") or state == "running":
    return (st.get("action") or "working"), st.get("step") or ""
  if state == "done":
    return "done", res.get("msg", "")
  if state == "failed":
    return "failed", res.get("msg", "")
  if state == "fatal":
    return "FATAL: power-cycle", res.get("msg", "")
  return "EPS firmware", "read the EPS to start"


def identity_text(st: dict) -> str:
  i = st.get("identity")
  if not i:
    return "not read yet"
  where = {"app": "application", "boot": "IN ITS BOOT", "none": "no answer", "other": "unknown"}.get(i.get("where"), "?")
  s = f"{i.get('f188') or '-'}\n{where}"
  if i.get("verified") is not None:
    s += "\nentries " + ("= " + i.get("image", "target") if i["verified"] else "DO NOT match a known image")
  if i.get("build") is not None:
    s += f"\nbuild 0x{i['build']:02X} cal 0x{i['cal_id']:04X}"
  return s


def gates_text(st: dict) -> str:
  g = st.get("gates_erase")
  b = st.get("gates_backup")
  v = st.get("battery_v")
  if g is None:
    return "-"
  head = f"battery {v:.2f} V" if v is not None else "battery -"
  if not g:
    return head + "\nready to flash"
  if not b:
    return head + "\nready to back up\nflash: " + g[0]
  return head + "\n" + b[0]


def backup_text(st: dict) -> str:
  b = st.get("backup")
  if not b:
    return "no backup yet"
  s = f"{b['ts']}: {b.get('code_is', '?')}"
  if not b.get("code_ok"):
    s += "\ncode checks FAIL"
  u = b.get("data_unstable_blocks") or []
  s += f"\ndata flash {'ok' if not u else f'{len(u)} blocks unstable'}"
  return s


def progress_text(st: dict) -> str | None:
  p = st.get("progress")
  if not p or not (st.get("busy") or st.get("state") == "running"):
    return None
  pct = 100 * p["done"] / max(1, p["total"])
  return f"{p.get('what', '')}: {_kb(p['done'])} of {_kb(p['total'])} ({pct:.0f}%)"


def blocks_text(st: dict) -> str | None:
  bl = st.get("blocks") or {}
  cyc = st.get("cycles") or {}
  if not bl:
    return None
  out = []
  for a in sorted(bl):
    b = bl[a]
    s = f"{a} {b.get('state', '')}"
    if b.get("crc"):
      s += f" CRC {b['crc']}" + (" ok" if b["crc"] == b.get("want") else f" want {b.get('want')}")
    n = b.get("cycles", cyc.get(a))
    if n is not None:
      s += f" erase #{n}"
    out.append(s)
  return "\n".join(out)


def lock_text(st: dict) -> str | None:
  if not st.get("lock") and not st.get("interrupted"):
    return None
  j = st.get("journal") or {}
  return f"angle mode locked\n{j.get('direction', '')}: {j.get('phase', 'unfinished')}"


def cards(st: dict | None) -> list[tuple[str, str]]:
  st = st or {}
  out = [state_text(st), ("EPS", identity_text(st)), ("car", gates_text(st)), ("backup", backup_text(st))]
  for title, f in (("progress", progress_text), ("blocks", blocks_text), ("lockout", lock_text)):
    t = f(st)
    if t:
      out.append((title, t))
  lines = st.get("lines") or []
  if lines:
    out.append(("log", "\n".join(line[9:60] for line in lines[-4:])))
  return out


def buttons(st: dict | None) -> list[str]:
  """Buttons in order. While a session runs: confirm / decline at the erase question, stop for a backup."""
  st = st or {}
  if st.get("state") == "await_confirm":
    return ["confirm", "decline"]
  if st.get("busy"):
    return ["cancel"] if st.get("action") == "backup" else []
  o = st.get("offers") or {}
  where = (st.get("identity") or {}).get("where")
  out = ["identify"]
  if where == "boot" or (where is None and st.get("interrupted")):
    # after a cut: Resume and Restore only; after a refused erase: Release or Repair only
    for a in ("release", "repair"):
      if o.get(a):
        out.append(a)
    if o.get("resume"):
      out.append("resume")
    if o.get("restore"):
      out.append("resume_restore")
    return out
  for a in ("backup", "flash", "restore"):
    if o.get(a):
      out.append(a)
  return out
