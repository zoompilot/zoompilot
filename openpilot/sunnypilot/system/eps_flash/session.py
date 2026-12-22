"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

One EPS session (back up, flash, restore, resume), run by epsflashd in a worker thread and driven
through any Transport (pandad on the device, the emulator's fake panda in the rehearsal).

Everything the device keeps lives under ROOT (/data/eps_flash, outside the openpilot tree and never
uploaded), one directory per unit:
  backup.json        every backup: two code passes, two data passes, their sha256, what the code is
  dumps/             the passes themselves (copy them off the device)
  journal.json       the last flash or restore: direction, source and target sha, phase
  erase_cycles.json  erase count per block (the flasher refuses past 90; the part guarantees 100)
  logs/              one log per session, named by its start time

What is offered (offers()):
- Back up: the application answers (CCP is the application's).
- Flash: only with a backup whose code is the stock image a patch applies to, an application that
  reports the stock F188, and exactly one usable patch. Never on a unit whose dump is not stock.
- Restore: the application reports a modified F188, or the unit sits in its boot; the image is the
  unit's own first stock dump.
- Resume: the unit sits in its boot (after any cut); continues the journal's direction.
In the boot, only Resume and Restore are offered, unless the last stop was the driver refusing an erase
(NRC 0x72, a lock bit): a resume would hit the same refusal, so then
- Release (the FIRST erase, 0x50000, was refused: nothing erased): clears "Writ" without an erase once
  every entry is proven equal to the source (uds_flash.release_writ_unchanged, review L5);
- Repair (a LATER erase was refused): CRCs all nine entries against the unit's own dump, refuses if anything
  outside 0x30000-0x5FFFF differs, and rewrites from the dump only the kit blocks that differ, 0x50000
  always (the CANExplorer kit's restore-changed, flash_kit_cx5/kit/uds_flash_canexplorer.py).
A unit reporting a modified F188 is never trusted on F188 alone: identify_full() CRCs all nine entries
against the expected patch result, and a flash or restore only ends (lock cleared) when all nine equal its
target. Any stop after an erase is fatal: power-cycle, then Resume; nothing is retried in place.
"""
import hashlib
import json
import os
import re
import threading
import time

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import ccp as C
from openpilot.sunnypilot.system.eps_flash import checksums
from openpilot.sunnypilot.system.eps_flash import patch as P
from openpilot.sunnypilot.system.eps_flash import release as R
from openpilot.sunnypilot.system.eps_flash import uds_flash as U
from openpilot.sunnypilot.system.eps_flash import vbf as V

ROOT = "/data/eps_flash"
DRIVERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "drivers")
RELEASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "releases.json")
# The V5.3 image's result sha256 (cal_target_r9g): the V5.3 freeze's (INTERFACE_CHANGES.md FROZEN; the for-car build must
# reproduce it), with its patch patches/angle_15_r9g.json and its releases.json line "V5.3" (test_v53_release_is_frozen).
# It is offered only once release.V53_RELEASED.
V53_RESULT_SHA256: str | None = "6b75894084ad94cfb778c15d91d2b1eefb87f61a268bf37838f1bd99355d4bdb"
V53_BUILD = A.V53_BUILD

# The EPS's active assist set, read over CCP during the backup (reads only) and kept in the backup's metadata for support,
# checked as V5.3's G item checks it (spec30 stage_v53): no config learn pending (0xFFF8A45A), the configuration word not
# erased, the set decode run, the set 1..10 and its table offsets consistent. V5.3 steers every valid set
# (A.V53_ALLOWED_SETS); an unread or invalid one is a warning in the install log, never a refusal (v53_set_warning).
ASSIST_LEARN = 0xFFF8A45A        # u8 != 0: config learn pending or an invalid configuration
ASSIST_BLOCK = (0xFFF8A47C, 0x18)  # u32 config word, u32 set, u8 mode (bit 0: decoded), u32 (set-1) x 0x300 at +0x0C,
                                   # u32 (set-1) x 0x80 at +0x14
CONFIG_ERASED = 0xFFFFFF
PATCH_DIRS = (os.path.join(os.path.dirname(os.path.abspath(__file__)), "patches"), os.path.join(ROOT, "patches"))

STOCK_SHA256 = "a7cb3861d8477bf17005695272feeb0a875b9ddba7be82d2e68b6358f7d6528c"   # KSD5-3210X-C-00 / KJ01-3210X-A-00
STOCK_F188 = "KSD5-3210X-C-00"
BOOT_F188 = "KJ01-3210X-A-00"
MAX_CYCLES = 90

# Car battery as pandaStates.voltage reads it, minimum over the last 10 s. This car's segment starts in
# device_data (40 segments, 32 starting with the engine off, read 2026-12-06): engine off, ignition on reads
# 11.84-12.45 V before cranking (median 12.12 V), cranking dips to 8.8-10.2 V, and with the engine running the
# segment medians are 12.56-13.79 V (Mazda's variable-voltage alternator).
# Engine state (epsflashd, ENGINE_DATA 0x202): an erase needs the engine off, because a tester's EPS refused the
# programming session (NRC 0x22 to 10 02) with the engine running, and ours accepted it parked with the engine off.
# A read-only backup needs the engine running or a charger (CHARGER_MV with the engine off; it takes 30-60 min and a
# rested battery sags below the floor), and stops below the floor.
# Erase floor 11.3 V: owner decision 2026-12-15 (11.5 V from 2026-12-07), so a rested battery can try: the owner's
# car read 11.49-11.74 V with the ignition on and the engine off, and its EPS accepted programming then. A charger is
# still advised (the page says so); the tester's EPS refused programming at 11.99 V with the engine off, cause not
# known yet. A dip during the write leaves the unit in its boot, recovered by Finish install (emulated, never on a
# chip).
ERASE_NEEDS_ENGINE_OFF = True
VOLTAGE_BACKUP_MV = 12000
VOLTAGE_ERASE_MV = 11300
CHARGER_MV = 12500
VOLTAGE_BACKUP_FLOOR_MV = 11500



KIT_BLOCKS = ((0x30000, 0x40000), (0x40000, 0x50000), (0x50000, 0x60000))
PART = {a: i + 1 for i, (a, _) in enumerate(KIT_BLOCKS)}     # the page's "part n of 3"
POWER_CYCLE = ("The EPS stays in its boot (no power steering). Switch the ignition off, wait 10 s, switch it on, " +
               "then come back here")


class Abort(Exception):
  """Stops the session with a message for the page. fatal: an erase had started; the unit sits in its boot and
  the only way on is a power cycle, then Resume / Release / Repair."""

  def __init__(self, msg, fatal=False):
    super().__init__(msg)
    self.fatal = fatal


def sha256(b: bytes) -> str:
  return hashlib.sha256(bytes(b)).hexdigest()


def _write_json(path: str, obj) -> None:
  tmp = path + ".tmp"
  with open(tmp, "w") as f:
    json.dump(obj, f, indent=1)
    f.flush()
    os.fsync(f.fileno())
  os.replace(tmp, path)


def _read_json(path: str, default):
  try:
    with open(path) as f:
      return json.load(f)
  except (OSError, ValueError):
    return default


def unit_key(vin: str | None, dongle_id: str | None = None) -> str:
  """Where this car's backups are filed: its VIN, or, for a car that never answers the VIN request (a fingerprint
  read, carVin all zeros: a tester's car, 2026-12-17), the comma's dongle id. "unknown-vin" when neither is known."""
  vin = (vin or "").strip()
  if vin and vin.isalnum() and vin != "0" * len(vin):
    return vin
  dongle_id = (dongle_id or "").strip()
  return f"dongle-{dongle_id}" if dongle_id.isalnum() else "unknown-vin"


class Store:
  def __init__(self, root: str = ROOT, unit: str = "unknown-vin"):
    self.root = root
    self.unit_dir = os.path.join(root, unit)
    self.dumps = os.path.join(self.unit_dir, "dumps")
    self.logs = os.path.join(self.unit_dir, "logs")
    for d in (self.dumps, self.logs):
      os.makedirs(d, exist_ok=True)
    self.backup_path = os.path.join(self.unit_dir, "backup.json")
    self.journal_path = os.path.join(self.unit_dir, "journal.json")
    self.cycles_path = os.path.join(self.unit_dir, "erase_cycles.json")
    self.key_refusal_path = os.path.join(self.unit_dir, "key_refused.json")

  # The EPS refused a security key (NRC 0x35/0x36/0x37 to 27): each try costs an attempt, and on the owner's car two
  # wrong keys left it refusing programming for a long time. No key is sent again until the car has been off.
  def key_refusal(self) -> dict | None:
    return _read_json(self.key_refusal_path, None)

  def set_key_refusal(self, entry: dict) -> None:
    _write_json(self.key_refusal_path, entry)

  def clear_key_refusal(self) -> None:
    try:
      os.remove(self.key_refusal_path)
    except FileNotFoundError:
      pass

  def backups(self) -> list[dict]:
    return _read_json(self.backup_path, [])

  def add_backup(self, entry: dict) -> None:
    _write_json(self.backup_path, self.backups() + [entry])

  def journal(self) -> dict | None:
    return _read_json(self.journal_path, None)

  def set_journal(self, j: dict) -> None:
    _write_json(self.journal_path, j)

  def cycles(self) -> dict[str, int]:
    return _read_json(self.cycles_path, {}).get("erase_cycles", {})

  def read_dump(self, entry: dict) -> bytes:
    with open(os.path.join(self.dumps, entry["code"]), "rb") as f:
      b = f.read()
    if sha256(b) != entry["code_sha256"]:
      raise Abort(f"dump {entry['code']} no longer has its recorded sha256")
    return b

  def restore_entry(self, result_shas=()) -> dict | None:
    """The unit's own first dump that is not a known patch result: what Restore writes back."""
    for e in self.backups():
      if e.get("code_ok") and e["code_sha256"] not in set(result_shas):
        return e
    return None


_PATCH_CACHE: dict[str, tuple[float, int, dict]] = {}


def load_patches(dirs=PATCH_DIRS) -> list[tuple[str, dict]]:
  """Every readable patch in dirs. The daemon asks twice a second: a file is parsed again only when it changed."""
  out = []
  for d in dirs:
    if not os.path.isdir(d):
      continue
    for n in sorted(os.listdir(d)):
      if n.endswith(".json"):
        path = os.path.join(d, n)
        try:
          stt = os.stat(path)
          hit = _PATCH_CACHE.get(path)
          if hit is None or hit[:2] != (stt.st_mtime, stt.st_size):
            hit = (stt.st_mtime, stt.st_size, P.load(path))
            _PATCH_CACHE[path] = hit
          out.append((path, hit[2]))
        except (OSError, ValueError, P.PatchError):
          _PATCH_CACHE.pop(path, None)
          continue
  return out


def drivers() -> tuple[bytes, bytes]:
  """Production and guard driver VBFs from the shipped blobs (allow-listed by sha256 in vbf.DRIVER_ALLOW)."""
  out = []
  for n in ("flashdrv.bin", "flashdrv_guard.bin"):
    with open(os.path.join(DRIVERS, n), "rb") as f:
      out.append(V.build_driver_vbf(f.read()))
  return out[0], out[1]


class Status:
  """What the page shows. publish() is called with a snapshot, rate-limited by the daemon."""

  def __init__(self, log_path: str | None = None, keep_lines: int = 8):
    self.lock = threading.Lock()
    self.d: dict = {"state": "idle", "step": "", "result": None, "blocks": {}, "lines": [], "plain": [], "progress": None}
    self.keep_lines = keep_lines
    self.log_path = log_path
    self._f = open(log_path, "a") if log_path else None
    self.t0 = time.monotonic()

  def set(self, **kw) -> None:
    with self.lock:
      self.d.update(kw)

  def block(self, a: int, **kw) -> None:
    with self.lock:
      self.d["blocks"].setdefault(f"0x{a:05X}", {}).update(kw)

  def line(self, msg: str) -> None:
    stamp = time.strftime("%H:%M:%S")
    with self.lock:
      self.d["lines"] = (self.d["lines"] + [f"{stamp} {msg}"])[-self.keep_lines:]
    if self._f:
      self._f.write(f"{stamp} {msg}\n")
      self._f.flush()

  # the page's live step list: [{"k", "label", "state": todo / run / done / fail, "pct"}]
  def steps(self, seq: list[tuple[str, str]]) -> None:
    with self.lock:
      self.d["steps"] = [{"k": k, "label": label, "state": "todo", "pct": None} for k, label in seq]

  def resize_steps(self, seq: list[tuple[str, str]]) -> None:
    """New sequence, keeping the state of steps that are in both (a plan that erases fewer blocks)."""
    with self.lock:
      old = {s["k"]: s for s in self.d.get("steps") or []}
      self.d["steps"] = [old.get(k, {"k": k, "state": "todo", "pct": None}) | {"label": label} for k, label in seq]

  def step(self, k: str, state: str, pct: int | None = None) -> None:
    with self.lock:
      for s in self.d.get("steps") or []:
        if s["k"] == k:
          s["state"], s["pct"] = state, pct
    if state in ("done", "fail"):
      label = next((s["label"] for s in self.d.get("steps") or [] if s["k"] == k), k)
      self.line(f"step {label}: {state}")

  def fail_running(self) -> str | None:
    """Marks the step that was running as failed; its label, or None when no step had started."""
    with self.lock:
      run = [s for s in self.d.get("steps") or [] if s["state"] == "run"]
      if run:
        run[0]["state"] = "fail"
        return run[0]["label"]
    return None

  def plain(self, msg: str) -> None:
    """One short sentence for the page's log screen (no hex); the file gets it too, among the detail."""
    with self.lock:
      self.d["plain"] = (self.d["plain"] + [msg])[-self.keep_lines:]
    self.line("> " + msg)

  def snapshot(self) -> dict:
    with self.lock:
      return json.loads(json.dumps(self.d))

  def close(self):
    if self._f:
      self._f.close()
      self._f = None


class Ctx:
  """What an action needs. gates(min_mv) -> list of unmet conditions; confirm(summary) -> bool (blocks up
  the daemon answers True: the page slider was the confirmation); cancelled() -> bool; set_lock(bool) persists the angle-mode lockout."""

  def __init__(self, transport, store: Store, status: Status, patches: list, gates, confirm, cancelled, set_lock,
               clock_sleep=None):
    self.tr = transport
    self.store = store
    self.status = status
    self.patches = patches
    self.gates = gates
    self.confirm = confirm
    self.cancelled = cancelled
    self.set_lock = set_lock
    self.sleep = clock_sleep or transport.sleep


def result_shas(patches) -> set[str]:
  return {p["result_sha256"] for _, p in patches}


def load_releases(path: str = RELEASES) -> list[dict]:
  """releases.json: every released angle image as hashes and names (patch.release_entry)."""
  try:
    with open(path) as f:
      return list(json.load(f).get("releases") or [])
  except (OSError, ValueError):
    return []


def _build(p: dict) -> int:
  return p.get("build") if isinstance(p.get("build"), int) else -1


def usable_patch(patches, stock_sha: str, hardware: bool):
  """The newest patch for this stock image (highest build): what Install and Update write. Test-only patches never
  go to a hardware transport, and a release not yet released (release.offered) is never offered. Two patches with the
  same newest build are refused."""
  cands = [(path, p) for path, p in patches if p["stock_sha256"] == stock_sha and R.offered(_build(p))]
  if hardware:
    cands = [(path, p) for path, p in cands if not p["test_only"]]
  if not cands:
    return None, "no patch for this image"
  top = max(_build(p) for _, p in cands)
  newest = [c for c in cands if _build(c[1]) == top]
  if len(newest) != 1:
    return None, f"{len(newest)} patches for this image: keep one"
  return newest[0], None


def _newer(patches, cand: dict, held_sha: str | None) -> bool:
  """An update only ever goes to a higher build: a unit on a release not yet offered (release.V53_RELEASED) is never
  offered the older one as an update."""
  held = patch_by_result(patches, held_sha)
  return held is None or _build(cand) > _build(held[1])


def patch_by_result(patches, result_sha: str | None):
  return next(((path, p) for path, p in patches if p["result_sha256"] == result_sha), None) if result_sha else None


# ------------------------------------------------------------------ identity

def identify(ctx: Ctx, listen_s: float = 0.0) -> dict:
  """F188 (and F111 in the app, D100 in the boot) over UDS; optionally the angle image's 0x6B3 IDENT page."""
  log = U.Log(lambda line: None)
  uds = U.Uds(ctx.tr, log)
  out = {"where": "none", "f188": None, "t": time.strftime("%Y-%m-%d %H:%M:%S")}
  try:
    r = uds.request(b"\x22\xF1\x88", p2_s=0.3, retries=2)
  except (U.Timeout, U.FlashError):
    return out
  if r[:3] != b"\x62\xF1\x88":
    return out
  f188 = r[3:].rstrip(b"\0").decode("latin1")
  out["f188"] = f188
  if f188 == BOOT_F188:
    out["where"] = "boot"
    try:
      d = uds.request(b"\x22\xD1\x00", p2_s=0.3, retries=1)
      out["d100"] = d[3] if d[:3] == b"\x62\xD1\x00" and len(d) > 3 else None
    except (U.Timeout, U.FlashError):
      out["d100"] = None
  elif f188.startswith("KSD5"):
    out["where"] = "app"
    out["modified"] = "+" in f188
  else:
    out["where"] = "other"
  if listen_s and out["where"] == "app" and hasattr(ctx.tr, "listen"):
    for _, d in ctx.tr.listen({0x6B3}, listen_s):
      if len(d) >= 7 and d[1] >> 5 == 0:     # page IDENT
        out["build"], out["cal_id"] = d[4], int.from_bytes(d[5:7], "big")
        break
  return out


# Read back after the EPS refuses a programming session (NRC 0x22 to 10 02), to name the condition it disliked: what
# it measures and believes. Reads only, no key (owner OK 2026-12-07). Formats from our car's DID scan (2026-10-21,
# extended session): D111 0x8B = 13.9 V at 0.1 V/bit; F40C 0x0C80 = 800 rpm (OBD PID 0C, rpm/4); F40D km/h.
REFUSAL_DIDS = (("eps_volts", 0xD111), ("eps_rpm", 0xF40C), ("eps_kph", 0xF40D))


def _decode_did(name: str, data: bytes):
  if name == "eps_volts":
    return round(data[0] / 10, 1)
  if name == "eps_rpm" and len(data) >= 2:
    return int.from_bytes(data[:2], "big") / 4
  if name == "eps_kph":
    return data[0]
  return data.hex()


def refusal_context(ctx: Ctx) -> dict:
  """What the EPS reports after refusing programming: in the default session, and if a read is refused there, in the
  extended one (10 03, then back with 10 01). The refused 10 02 leaves the application running."""
  uds = U.Uds(ctx.tr, U.Log(lambda line: None))

  def read_all() -> dict:
    got: dict = {}
    for name, did in REFUSAL_DIDS:
      req = bytes([0x22, did >> 8, did & 0xFF])
      try:
        r = uds.request(req, p2_s=0.3, retries=1)
      except U.NegativeResponse as e:
        got[name] = f"NRC 0x{e.nrc:02X}"
        continue
      except (U.Timeout, U.FlashError):
        got[name] = "no answer"
        continue
      got[name] = _decode_did(name, r[3:]) if r[:3] == bytes([0x62]) + req[1:] and len(r) > 3 else "bad reply"
    return got

  out = {"eps_session": "default", **read_all()}
  if all(not isinstance(out[n], str) for n, _ in REFUSAL_DIDS):
    return out
  try:
    r = uds.request(b"\x10\x03", p2_s=1.0, retries=1)
  except (U.Timeout, U.FlashError) as e:
    out["extended"] = f"refused: {e}"
    return out
  if r[:2] != b"\x50\x03":
    out["extended"] = "bad reply"
    return out
  try:
    out = {**out, **read_all(), "eps_session": "extended"}
  finally:
    try:
      uds.request(b"\x10\x01", p2_s=1.0, retries=1)
    except (U.Timeout, U.FlashError):
      pass
  return out


def identify_known(ctx: Ctx, listen_s: float = 1.0) -> dict:
  """What the page reads: identify() only, no programming session, no key, no driver. A modified application is
  "recognized" when its F188 and the build and calibration it broadcasts (0x6B3 IDENT) match a released image.
  That is a claim the unit makes, not a check of its flash: every action that writes checks all nine entries
  itself before it erases (identify_full, the kit's pre-flight).
  The EPS sends 0x6B3 only while openpilot steers it in angle mode, so parked it is silent (a tester's car,
  2026-12-07: "Unknown firmware" after a good install, and no Restore offered). Without IDENT, a modified application
  is recognized by this unit's own journal: the last flash or update finished (its whole-flash check passed) with a
  released image whose F188 the unit reports now."""
  ident = identify(ctx, listen_s)
  if ident["where"] == "app" and ident.get("modified"):
    ident["verified"] = False
    ident["recognized"] = False
    releases = load_releases()
    for r in releases:
      if (r.get("result_f188") == ident.get("f188") and r.get("build") == ident.get("build")
          and r.get("cal_id") == ident.get("cal_id")):
        ident.update(recognized=True, recognized_by="ident", image=r.get("name"), result_sha256=r.get("result_sha256"))
        break
    else:
      # what the last operation left: the target it finished, or, stopped before any erase, the source it had
      # checked (all nine entries) and left untouched
      j = ctx.store.journal() or {}
      held = None
      if j.get("phase") == "done" and j.get("direction") in ("flash", "update"):
        held = j.get("target_sha256") if j.get("target_f188") == ident.get("f188") else None
      elif j.get("phase") == "aborted before erase" and not j.get("erased_blocks"):
        held = j.get("source_sha256")
      r = next((r for r in releases if held is not None and r.get("result_sha256") == held), None)
      if r is not None and r.get("result_f188") == ident.get("f188"):
        ident.update(recognized=True, recognized_by="journal", image=r.get("name"), result_sha256=r.get("result_sha256"),
                     build=r.get("build"), cal_id=r.get("cal_id"))
  return ident


def trusted(identity: dict | None) -> bool:
  """A modified application the page may offer update or restore for: checked (verified) or recognized."""
  i = identity or {}
  return i.get("verified") is True or i.get("recognized") is True


KEY_NRCS = (0x35, 0x36, 0x37)


def key_refused(text: str) -> int | None:
  """The NRC when an error text is the EPS refusing a security key (27 xx), else None."""
  m = re.search(r"NRC 0x([0-9A-F]{2}) to SID 0x27", text or "")
  nrc = int(m.group(1), 16) if m else None
  return nrc if nrc in KEY_NRCS else None


def programming_refused(text: str) -> bool:
  """The application refused the programming session (7F 10 22, conditions not correct)."""
  return "NRC 0x22 to SID 0x10" in (text or "")


# ------------------------------------------------------------------ offers

def offers(identity: dict | None, store: Store, patches: list, hardware: bool) -> dict:
  """Which actions the page offers, and why the others are not. Pure: no CAN."""
  out = {"backup": False, "flash": False, "update": False, "restore": False, "resume": False, "release": False,
         "repair": False, "why": {}}
  backups = store.backups()
  rs = result_shas(patches)
  restore_e = store.restore_entry(rs)
  where = (identity or {}).get("where", "none")
  if where == "app":
    out["backup"] = True
  else:
    out["why"]["backup"] = "the EPS application must answer (CCP backup)"
  latest = backups[-1] if backups else None
  stock_backup = next((e for e in backups if e.get("code_ok") and e["code_sha256"] == STOCK_SHA256), None)
  if where == "boot":
    j = store.journal() or {}
    lock = j.get("lock_refusal")
    out["why"]["flash"] = "the unit is in its boot: only Resume or Restore"
    if lock == "first":
      # the same erase would be refused again: Release (nothing was erased) is the only way on
      out["release"] = restore_e is not None
      out["why"]["resume"] = out["why"]["restore"] = "the first erase was refused (lock bit?): Release"
      return out
    if lock == "later":
      out["repair"] = restore_e is not None
      out["why"]["resume"] = out["why"]["restore"] = "a later erase was refused (lock bit?): Repair"
      return out
    out["resume"] = bool(j) and restore_e is not None
    if not out["resume"]:
      out["why"]["resume"] = "no journal of an earlier flash, or no own dump"
    out["restore"] = restore_e is not None
    if not out["restore"]:
      out["why"]["restore"] = "no dump of this unit to restore"
    return out
  if where != "app":
    out["why"]["flash"] = out["why"]["restore"] = "the EPS does not answer"
    return out
  if identity.get("modified"):
    out["restore"] = restore_e is not None and trusted(identity)
    if restore_e is None:
      out["why"]["restore"] = "no dump of this unit taken before it was modified"
    elif not out["restore"]:
      out["why"]["restore"] = "its nine entries do not equal a known patch result (read EPS checks them)"
    out["why"]["flash"] = "the EPS already runs a modified image"
    if out["restore"] and (store.journal() or {}).get("locked"):
      # a repair could only complete the old release: restoring stock needs the block that refused its erase
      out["restore"] = False
      out["why"]["restore"] = "a block refused its erase: stock cannot be written"
    # update: a known older release -> the newest patch, built from the unit's own stock backup (never patch on patch)
    cand, why = usable_patch(patches, STOCK_SHA256, hardware)
    if (store.journal() or {}).get("locked"):
      out["why"]["update"] = "a block refused its erase: no update"
    elif not trusted(identity):
      out["why"]["update"] = "the EPS holds neither stock nor a known release"
    elif stock_backup is None:
      out["why"]["update"] = "no verified stock backup of this unit"
    elif cand is None:
      out["why"]["update"] = why
    elif cand[1]["result_sha256"] == identity.get("result_sha256") or not _newer(patches, cand[1], identity.get("result_sha256")):
      out["why"]["update"] = "already the newest release"
    else:
      out["update"] = True
      out["update_to"] = cand[1].get("build")
      out["patch"] = {k: cand[1].get(k) for k in ("name", "build", "cal_id", "result_sha256", "result_f188", "test_only")}
    return out
  out["why"]["restore"] = "the EPS runs its stock image"
  if identity.get("f188") != STOCK_F188:
    out["why"]["flash"] = f"F188 {identity.get('f188')} is not {STOCK_F188}"
  elif stock_backup is None:
    out["why"]["flash"] = ("back up first" if latest is None else
                           "this unit's dump is not the stock image the patch applies to: never flashed")
  elif (store.journal() or {}).get("locked"):
    out["why"]["flash"] = "a block refused its erase: no install"
  else:
    cand, why = usable_patch(patches, STOCK_SHA256, hardware)
    if cand is None:
      out["why"]["flash"] = why
    else:
      p = cand[1]
      out["flash"] = True
      out["patch"] = {k: p.get(k) for k in ("name", "result_sha256", "result_f188", "test_only")}
  return out


# ------------------------------------------------------------------ backup

# Read firmware once; a second read only when the first is not the known stock image (a byte-exact match to
# STOCK_SHA256 proves the read, and on the 2026-12-14 backup the second read cost 920 s of 2064). Settings once:
# the application rewrites its data flash while it runs (14 of 16 blocks changed between two reads that night),
# so a second read proves nothing, and no flash or restore writes the data dump: it is kept as a record.
BACKUP_STEPS = [("code1", "Read firmware"), ("compare", "Check firmware"), ("data", "Read settings"),
                ("stock", "Check stock")]


def flash_steps(direction: str, n_erase: int = 3, n_write: int = 3) -> list[tuple[str, str]]:
  """Install / restore in the order the flasher does it: every erase first (0x50000 first, the M1 guard), then
  each block written and its CRC checked, then the whole flash, the restart and the identity."""
  first = [("held", "Read EPS firmware")] if direction in ("update", "restore") else []
  first += [("backup", "Check backup"), ("image", "Build image" if direction != "restore" else "Backup image")]
  mid = [("unlock", "Unlock EPS"), ("driver", "Load flash driver"), ("check", "Check EPS")]
  mid += [(f"erase{i}", f"Erase {i}/{n_erase}") for i in range(1, n_erase + 1)]
  for i in range(1, n_write + 1):
    mid += [(f"write{i}", f"Write {i}/{n_write}"), (f"verify{i}", f"Verify {i}/{n_write}")]
  last = [("whole", "Check whole flash"), ("restart", "Restart EPS"),
          ("final", "Check stock firmware" if direction == "restore" else "Check new firmware")]
  return first + mid + last


def _check_gates(ctx: Ctx, min_mv: int) -> None:
  bad = ctx.gates(min_mv)
  if bad:
    raise Abort("not now: " + "; ".join(bad))


def run_backup(ctx: Ctx) -> dict:
  st = ctx.status
  _check_gates(ctx, VOLTAGE_BACKUP_MV)
  ident = identify(ctx)
  st.set(identity=ident)
  if ident["where"] != "app":
    raise Abort("the EPS application does not answer: CCP backup needs it running")
  ts = time.strftime("%Y%m%d-%H%M%S")
  st.steps(BACKUP_STEPS)
  reader = C.CcpReader(ctx.tr, log=st.line, cancelled=lambda: ctx.cancelled() or _low_battery(ctx))
  st.set(step="CCP connect")
  try:
    reader.connect()
  except C.CcpError as e:
    reader.disconnect()   # a CONNECT may have landed with its reply lost
    raise Abort(f"CCP CONNECT: {e}") from e
  try:
    return _backup_reads(ctx, reader, ident, ts)
  finally:
    # the app's connected bit otherwise stays set until power-off, and V5.3 does not steer while it is
    if not reader.disconnect():
      st.line("CCP DISCONNECT not acknowledged: power the car fully off before driving")
      st.plain("Turn the car fully off before driving.")


def read_assist_set(reader) -> tuple[int | None, str | None]:
  """(set, None) when the EPS's decoded assist set is consistent, else (None, why). SET_MTA and UPLOAD only."""
  try:
    learn = reader.read(ASSIST_LEARN, 1)[0]
    b = reader.read(*ASSIST_BLOCK)
  except C.Cancelled:
    raise
  except C.CcpError as e:
    return None, f"read failed: {e}"
  cfg, s, mode = int.from_bytes(b[0:4], "big"), int.from_bytes(b[4:8], "big"), b[8]
  off_a, off_b = int.from_bytes(b[12:16], "big"), int.from_bytes(b[20:24], "big")
  if learn:
    return None, f"config learn pending ({learn:#x})"
  if cfg == CONFIG_ERASED:
    return None, "configuration erased"
  if not mode & 1:
    return None, "set not decoded"
  if not 1 <= s <= 10:
    return None, f"set word {s:#x} out of range"
  if off_a != (s - 1) * 0x300 or off_b != (s - 1) * 0x80:
    return None, f"set {s} decode inconsistent"
  return s, None


def recorded_assist_set(store: Store) -> tuple[int | None, str]:
  """The newest assist set a backup of this unit read, else (None, why)."""
  with_set = [e for e in store.backups() if "assist_set" in e]
  read = [e for e in with_set if isinstance(e["assist_set"], int)]
  if read:
    return read[-1]["assist_set"], ""
  if with_set:
    return None, with_set[-1].get("assist_set_why") or "not read"
  return None, "no backup has read it; back up again"


def v53_set_warning(store: Store, patch: dict | None) -> str | None:
  """For an install or update to V5.3 or later on a car whose backup did not read a valid assist set: a warning for the
  log (V5.3 does not steer while the EPS reads its set word as invalid, SET_BAD). Never a refusal. None otherwise."""
  if patch is None or _build(patch) < A.V53_BUILD:
    return None
  s, why = recorded_assist_set(store)
  if s is None:
    return f"assist set not read ({why}): V5.3 steers only while the EPS reads a valid set (1 to 10)"
  if s not in A.V53_ALLOWED_SETS:
    return f"assist set {s} not one V5.3 steers"
  return None


def _backup_reads(ctx: Ctx, reader, ident: dict, ts: str) -> dict:
  st = ctx.status
  st.set(step="reading assist set")
  try:
    assist_set, assist_why = read_assist_set(reader)
  except C.Cancelled:
    raise Abort(f"backup stopped (cancelled, or the battery fell below {VOLTAGE_BACKUP_FLOOR_MV / 1000:.1f} V)") from None
  st.line(f"assist set {assist_set}" if assist_set is not None else f"assist set not read: {assist_why}")
  t_all = time.monotonic()
  done_before = 0
  whole = C.CODE[1] + C.DATA[1]       # grows by a code read when the first is not the known stock image

  def read(label: str, start: int, n: int, sk: str, name: str) -> bytes:
    """One pass of [start, start + n) into dumps/name, with the backup's progress."""
    st.set(step=f"reading {label}", progress={"done": 0, "total": n, "what": label})
    st.step(sk, "run", 0)
    t0 = time.monotonic()

    def prog(d, t):
      done = done_before + d
      # minutes left at the rate so far; none until 1% is read
      el = time.monotonic() - t_all
      eta = round(el * (whole - done) / done) if done * 100 >= whole and el > 0 else None
      st.set(progress={"done": d, "total": t, "what": label}, pct=min(99, 100 * done // whole), eta_s=eta)
      st.step(sk, "run", 100 * d // max(1, t))
    try:
      b = reader.read(start, n, progress=prog)
    except C.Cancelled:
      raise Abort(f"backup stopped (cancelled, or the battery fell below {VOLTAGE_BACKUP_FLOOR_MV / 1000:.1f} V)") from None
    except C.CcpError as e:
      raise Abort(f"CCP read of {label} failed: {e}") from e
    dt = time.monotonic() - t0
    per_read = 1000 * dt / max(1, -(-n // C.UPLOAD_BYTES))      # the CAN round trip: the backup's whole cost
    st.line(f"{label}: {len(b)} bytes, sha256 {sha256(b)[:16]}, {dt:.0f} s, {per_read:.1f} ms a read, restarts {reader.restarts}")
    with open(os.path.join(ctx.store.dumps, name), "wb") as f:
      f.write(b)
    return b

  code_name = f"{ts}_code_1.bin"
  c1 = read("code pass 1", *C.CODE, "code1", code_name)
  done_before += C.CODE[1]
  st.step("code1", "done")
  st.plain("Read the firmware.")
  st.step("compare", "run")
  code_2 = None
  if sha256(c1) == STOCK_SHA256:
    st.line("code pass 1 is the known stock image byte for byte: no second read")
  else:
    # not the known image: only a second read that matches proves the first
    whole += C.CODE[1]
    code_2 = f"{ts}_code_2.bin"
    c2 = read("code pass 2", *C.CODE, "compare", code_2)
    done_before += C.CODE[1]
    st.plain("Read the firmware again to check it.")
    if c1 != c2:
      st.plain("The two reads differ: no backup saved.")
      raise Abort("the two code passes differ: dumps kept, nothing recorded as a backup")
  st.step("compare", "done")
  data_name = f"{ts}_data_1.bin"
  d1 = read("data", *C.DATA, "data", data_name)
  st.step("data", "done")
  st.plain("Read the settings.")
  st.line(f"backup read time {time.monotonic() - t_all:.0f} s")
  st.step("stock", "run")
  bad = [r[0] for r in checksums.report(c1) if not r[-1]]
  code_ok = not bad
  code_sha = sha256(c1)
  rs = result_shas(ctx.patches)
  kind = "stock" if code_sha == STOCK_SHA256 else "patch result" if code_sha in rs else "unknown image"
  entry = {"ts": ts, "code": code_name, "code_sha256": code_sha, "code_ok": code_ok, "code_checks_failed": bad,
           "code_is": kind, "code_proof": "known stock image" if code_2 is None else "two equal reads",
           "f188": ident["f188"], "data": data_name, "data_sha256": sha256(d1), "assist_set": assist_set}
  if assist_set is None:
    entry["assist_set_why"] = assist_why
  if code_2 is not None:
    entry["code_2"] = code_2
  ctx.store.add_backup(entry)
  st.step("stock", "done" if kind == "stock" and code_ok else "fail")
  msg = f"backup done: code {kind} ({code_sha[:16]}), checks {'pass' if code_ok else 'FAIL: ' + ', '.join(bad)}"
  st.line(msg)
  st.line(f"copy {ctx.store.dumps} off the device and keep it")
  st.plain("Backup saved." if code_ok else "Backup saved, but its checks fail.")
  st.plain("Copy /data/eps_flash off the device.")
  return entry


def _low_battery(ctx: Ctx) -> bool:
  return bool(ctx.gates(VOLTAGE_BACKUP_FLOOR_MV, voltage_only=True))


# ------------------------------------------------------------------ flash / restore / resume

def plan_images(ctx: Ctx, direction: str, old_sha: str | None = None) -> tuple[bytes, bytes, str]:
  """(source, target, what) for direction 'flash' (stock dump -> patched), 'restore' (patched -> own dump) or
  'update' (old release -> newest release, both built from the own stock dump; old_sha names the old release)."""
  rs = result_shas(ctx.patches)
  own = ctx.store.restore_entry(rs)
  if own is None:
    raise Abort("no dump of this unit: back up first")
  own_img = ctx.store.read_dump(own)
  hw = getattr(ctx.tr, "hardware", True)
  if direction == "update":
    if own["code_sha256"] != STOCK_SHA256:
      raise Abort("this unit's dump is not the stock image: no update")
    old = patch_by_result(ctx.patches, old_sha)
    if old is None:
      raise Abort("the EPS holds neither stock nor a known release: no update")
    cand, why = usable_patch(ctx.patches, STOCK_SHA256, hw)
    if cand is None:
      raise Abort(why)
    if cand[1]["result_sha256"] == old_sha or not _newer(ctx.patches, cand[1], old_sha):
      raise Abort("the EPS already holds the newest release")
    try:
      src, tgt = P.apply(old[1], own_img), P.apply(cand[1], own_img)
    except P.PatchError as e:
      raise Abort(str(e)) from e
    return src, tgt, f"update {os.path.basename(old[0])} -> {os.path.basename(cand[0])}"
  if direction == "flash":
    if own["code_sha256"] != STOCK_SHA256:
      raise Abort("this unit's dump is not the stock image: never flashed")
    cand, why = usable_patch(ctx.patches, STOCK_SHA256, hw)
    if cand is None:
      raise Abort(why)
    path, p = cand
    try:
      tgt = P.apply(p, own_img)
    except P.PatchError as e:
      raise Abort(str(e)) from e
    return own_img, tgt, os.path.basename(path)
  # restore: the unit holds a patch result (or a mix of it and stock). The source names the image whose
  # blocks are outside the rewritten ones; every patch changes only 0x30000-0x5FFFF, so any of them does.
  cands = [(path, p) for path, p in ctx.patches if p["stock_sha256"] == own["code_sha256"]]
  j = ctx.store.journal() or {}
  cands.sort(key=lambda c: c[1]["result_sha256"] != (old_sha or j.get("target_sha256")))
  if not cands:
    raise Abort("no patch file for this unit's image on the device: the restore source cannot be rebuilt")
  path, p = cands[0]
  try:
    src = P.apply(p, own_img)
  except P.PatchError as e:
    raise Abort(str(e)) from e
  return src, own_img, "own dump " + own["ts"]


def run_flash(ctx: Ctx, direction: str, resume: bool = False, recovered: bool = False) -> dict:
  st = ctx.status
  if direction not in ("flash", "restore", "update"):
    raise Abort(direction)
  _check_gates(ctx, VOLTAGE_ERASE_MV)
  st.steps(flash_steps(direction))
  old_sha = None
  # no frame before a usable backup exists: Install, Update and Restore all start from this unit's own dump
  own = ctx.store.restore_entry(result_shas(ctx.patches))
  if own is None:
    raise Abort("no dump of this unit: back up first")
  if direction in ("flash", "update") and own["code_sha256"] != STOCK_SHA256:
    raise Abort("this unit's dump is not the stock image: never flashed")
  if direction in ("flash", "update") and not (resume or recovered):
    # V5.3 does not steer while the EPS reads the car's assist set word as invalid: a warning in the log, never a refusal
    cand, _ = usable_patch(ctx.patches, STOCK_SHA256, getattr(ctx.tr, "hardware", True))
    warning = v53_set_warning(ctx.store, cand[1] if cand else None)
    if warning is not None:
      st.line(f"warning: {warning}")
  if direction in ("update", "restore"):
    st.step("held", "run")
    j0 = ctx.store.journal() or {}
    if resume or recovered:
      if direction == "update" and j0.get("direction") != "update":
        raise Abort("no unfinished update to finish")
      # resuming an update rebuilds its old release; restoring after any stop rebuilds what was being written
      old_sha = j0.get("source_sha256") if direction == "update" else j0.get("target_sha256")
    else:
      # which release the unit holds: all nine entries against each known release (F188 alone is never trusted)
      held = identify_full(ctx)
      if held["where"] != "app" or held.get("verified") is not True:
        raise Abort("the EPS holds neither stock nor a known release: not touching it")
      old_sha = held.get("result_sha256")
    st.step("held", "done")
  st.step("backup", "run")
  src, tgt, what = plan_images(ctx, direction, old_sha)
  st.step("backup", "done")
  st.step("image", "run")
  ident = identify(ctx)
  st.set(identity=ident)
  if ident["where"] == "boot":
    resume = True
    lock = (ctx.store.journal() or {}).get("lock_refusal")
    if lock:
      raise Abort(f"the last stop was a refused erase ({lock}): the same erase would be refused again; use "
                  + ("Release" if lock == "first" else "Repair"), fatal=True)
  elif ident["where"] == "app":
    if resume:
      raise Abort("the EPS application is running: nothing to resume")
    if direction == "flash" and ident["f188"] != STOCK_F188:
      raise Abort(f"the EPS reports {ident['f188']}, not {STOCK_F188}")
    if direction == "update" and not ident.get("modified"):
      raise Abort("the EPS reports its stock F188: install, not update")
    if direction == "restore" and not ident.get("modified"):
      raise Abort("the EPS reports its stock F188: nothing to restore")
  elif not recovered:
    raise Abort("the EPS does not answer")
  if resume and not recovered and ident.get("d100") not in (1, None):
    raise Abort("the EPS is still in an earlier programming session: switch the ignition off, wait 10 s, " +
                "switch it on again, then Resume")
  allow_resume = resume or direction == "restore"
  app_vbf = V.build_app_vbf(src, tgt)
  drv, guard = drivers()
  tgt_pn = V.part_number(tgt)
  st.step("image", "done")
  st.step("unlock", "run")
  j = {"direction": direction, "what": what, "source_sha256": sha256(src), "target_sha256": sha256(tgt),
       "target_f188": tgt_pn, "phase": "started", "resume": resume, "ts": time.strftime("%Y%m%d-%H%M%S")}
  ctx.store.set_journal(j)
  ctx.set_lock(True)
  st.plain("Checking the EPS before erasing.")
  st.set(step="pre-flight", plan={"direction": direction, "what": what, "to": tgt_pn,
                                  "blocks": [f"0x{a:05X}" for a, _ in V.plan(src, tgt)[1]]})

  on_event = _on_event(ctx, j, direction)

  def confirm(plan):
    on_event.planned(plan)
    bad = ctx.gates(VOLTAGE_ERASE_MV)
    if bad:
      st.line("not erasing: " + "; ".join(bad))
      st.set(stopped_by=bad)
      st.plain("Stopped before erasing: " + bad[0] + ".")
      return False
    cyc = {f"0x{a:05X}": ctx.store.cycles().get(f"0x{a:05X}", 0) for a, _ in plan.erase}
    st.line(f"pre-flight passed, {plan.src_pn} -> {plan.tgt_pn}, erasing " +
            ", ".join(f"{a} (erase #{n + 1} of {MAX_CYCLES})" for a, n in cyc.items()))
    ok = ctx.confirm({"erase": [a for a, _ in plan.erase], "cycles": cyc})
    st.set(erasing_started=ok)
    st.line("erase confirmed" if ok else "erase not confirmed: nothing erased")
    st.plain("Checks passed, erasing." if ok else "Stopped before erasing.")
    return ok

  f = U.EpsFlasher(ctx.tr, log_sink=None, manifest_path=ctx.store.cycles_path, max_cycles=MAX_CYCLES, on_event=on_event)
  _run_flasher(ctx, f, j, lambda: f.flash(app_vbf, drv, src, src, allow_resume=allow_resume, confirm=confirm,
                                          guard_driver_vbf=guard, recovered=recovered))
  return _finish(ctx, f, j, tgt, tgt_pn)


def _on_event(ctx: Ctx, j: dict, direction: str = "flash"):
  st = ctx.status
  prog = {"erase": 0, "write": 0, "cur": None, "n_erase": 3, "n_write": 3, "erasing": False}

  def planned(plan):
    """Called from confirm(): the real number of erases and writes, before the first erase."""
    prog.update(n_erase=len(plan.erase), n_write=len(plan.vbf.blocks))
    st.resize_steps(flash_steps(direction, prog["n_erase"], prog["n_write"]))

  def on_event(kind, **kw):
    if kind == "log":
      st.line(kw["msg"])
    elif kind == "erase_count":
      st.block(kw["block"], cycles=kw["n"])
    elif kind == "erase":
      if not prog["erasing"]:
        prog["erasing"] = True
        st.step("check", "done")
      prog["erase"] += 1
      st.step(f"erase{prog['erase']}", "run")
      st.set(step=f"erasing 0x{kw['block']:05X}")
      st.block(kw["block"], state="erasing")
      if kw["block"] in PART:
        st.plain(f"Erasing part {PART[kw['block']]} of 3.")
    elif kind == "erased":
      st.step(f"erase{prog['erase']}", "done")
      st.block(kw["block"], state="erased")
      j["phase"] = "erased"
      ctx.store.set_journal(j)
    elif kind == "download" and kw["block"] == V.DRIVER_ADDR:
      if not prog["erasing"] and kw["done"] == 0:
        st.step("unlock", "done")
        st.step("driver", "run", 0)
      elif not prog["erasing"]:
        st.step("driver", "run", 100 * kw["done"] // max(1, kw["total"]))
    elif kind == "crc" and kw["block"] == V.DRIVER_ADDR:
      if not prog["erasing"]:
        st.step("driver", "done" if kw["got"] == kw["want"] else "fail")
        st.step("check", "run")
    elif kind == "download":
      if kw["block"] != V.DRIVER_ADDR:
        if prog["cur"] != kw["block"]:
          prog["cur"] = kw["block"]
          prog["write"] += 1
        frac = 100 * kw["done"] // max(1, kw["total"])
        st.step(f"write{prog['write']}", "run", frac)
        st.set(step=f"writing 0x{kw['block']:05X}", progress={"done": kw["done"], "total": kw["total"], "what": f"0x{kw['block']:05X}"},
               pct=min(99, (100 * (prog["write"] - 1) + frac) // max(1, prog["n_write"])))
        st.block(kw["block"], state="writing", done=kw["done"], total=kw["total"])
    elif kind == "crc" and kw["block"] != V.DRIVER_ADDR:
      ok = kw["got"] == kw["want"]
      st.block(kw["block"], crc=f"{kw['got']:04X}", want=f"{kw['want']:04X}", state="written" if ok else "CRC MISMATCH")
      st.step(f"write{prog['write']}", "done")
      st.step(f"verify{prog['write']}", "done" if ok else "fail")
      if ok and prog["write"] >= prog["n_write"]:
        st.step("whole", "run")
      if kw["block"] in PART:
        st.plain(f"Part {PART[kw['block']]} of 3 written and checked." if ok else f"Part {PART[kw['block']]} of 3 failed its check.")
  on_event.planned = planned
  return on_event


def _lock_refusal(e, f) -> str | None:
  """'first' / 'later' when the driver refused an erase (NRC 0x72 to 31 01 FF00: a lock bit or the FCU)."""
  if isinstance(e, U.NegativeResponse) and "NRC 0x72 to SID 0x31" in str(e):
    return "later" if f.erased_session else "first"
  return None


def _run_flasher(ctx: Ctx, f, j: dict, fn) -> None:
  """Runs fn (an EpsFlasher call that may erase). A stop before any erase: the application comes back by itself
  (S3) and the lock is cleared. A stop after an erase is fatal: journal, power-cycle text, never retried here."""
  st = ctx.status
  try:
    fn()
    return
  except Exception as e:
    # a raw Timeout or NegativeResponse carries the class default (False): the flasher's own flag decides
    erased = f.erased or getattr(e, "erased", False)
    err = str(e) if isinstance(e, U.FlashError) else f"{type(e).__name__}: {e}"
    j["phase"] = "aborted after erase" if erased else "aborted before erase"
    j["error"] = err
    j["erased_blocks"] = [f"0x{a:05X}" for a in sorted(f.erased_session)]
    lock = _lock_refusal(e, f)
    if lock:
      j["lock_refusal"] = lock
    ctx.store.set_journal(j)
  if not erased:
    # no "Writ": after S3 (5 s without requests) the boot restarts the unchanged application
    ctx.sleep(6.0)
    back = identify(ctx)
    st.set(identity=back)
    if back["where"] == "app":
      ctx.set_lock(False)
    raise Abort(f"stopped, nothing erased: {err}")
  if lock == "first":
    raise Abort(f"FATAL: {err}. The driver refused the FIRST erase (0x50000; lock bit?): nothing is erased, but the " +
                f"boot has set \"Writ\". {POWER_CYCLE} and run Release.", fatal=True)
  if lock == "later":
    raise Abort(f"FATAL: {err}. The driver refused an erase after {', '.join(j['erased_blocks'])} had been erased " +
                f"(lock bit on a later block?). {POWER_CYCLE} and run Repair.", fatal=True)
  raise Abort(f"FATAL: stopped after an erase: {err}. {POWER_CYCLE} and Resume (or Restore).", fatal=True)


def _finish(ctx: Ctx, f, j: dict, tgt: bytes, tgt_pn: str) -> dict:
  """After the last 0304 / 11 01: the application must report tgt_pn AND all nine entries must equal tgt
  (F188 alone is never trusted). Only then the journal is done and the lock cleared."""
  st = ctx.status
  j["phase"] = "written"
  ctx.store.set_journal(j)
  st.step("whole", "done")
  st.step("restart", "run")
  st.set(step="waiting for the application")
  ok = f.check_after(tgt_pn, wait_s=30.0)
  back = identify(ctx)
  st.set(identity=back)
  if not (ok and back["where"] == "app" and back["f188"] == tgt_pn):
    j["phase"] = "written, application not confirmed"
    ctx.store.set_journal(j)
    raise Abort(f"written, but the application did not report {tgt_pn}: angle mode stays locked", fatal=True)
  st.plain("The EPS restarted.")
  st.step("restart", "done")
  st.step("final", "run")
  st.set(step="CRC of all nine entries against the target")
  bad = verify_image(ctx, tgt, "target")
  if bad:
    j["phase"] = "written, entries differ"
    ctx.store.set_journal(j)
    raise Abort(f"the application reports {tgt_pn} but {', '.join(bad)} differ from the target: angle mode stays " +
                "locked; send the log", fatal=True)
  j["phase"] = "done"
  ctx.store.set_journal(j)
  ctx.set_lock(False)
  back = identify(ctx)
  st.set(identity={**back, "verified": True})
  st.line(f"done: the EPS application reports {tgt_pn} and all nine entries equal the target")
  st.plain("All checks match the backup." if j.get("direction") == "restore" else "All checks match the new firmware.")
  st.step("final", "done")
  return j


def _leave_programming(ctx: Ctx, f) -> None:
  """10 01 then 11 01 back to whatever the flash holds (the kit's verify step). The boot may restart on 10 01
  already, so an unanswered 11 01 is expected."""
  r = f.uds.request(b"\x10\x01")
  U.expect(r, [0x50, 0x01], "10 01")
  try:
    r = f.uds.request(b"\x11\x01")
    U.expect(r, [0x51, 0x01], "11 01")
  except U.Timeout:
    pass
  f.uds.keepalive_on = False
  ctx.sleep(2.5)


def crc_entries(ctx: Ctx, img: bytes) -> dict:
  """{(a, b): (unit CRC-16, img CRC-16)} for all nine table entries, from the application or the boot, without
  any erase. Needs the boot's programming session and the production driver (FF01)."""
  img = bytes(img)
  V.use_image(img)
  drv, _ = drivers()
  f = U.EpsFlasher(ctx.tr, log_sink=None, manifest_path=ctx.store.cycles_path, max_cycles=MAX_CYCLES,
                   on_event=lambda kind, **kw: ctx.status.line(kw["msg"]) if kind == "log" else None)
  where, _ = f.identify()
  if where != "app" and f.read_did(0xD100) != b"\x01":
    raise Abort("the boot is still in an earlier programming session: power-cycle first (nothing erased)",
                fatal=True)
  out = {}
  try:
    if where == "app":
      f.enter_programming()
      f.check_boot()
      f.unlock()
    else:
      f.enter_programming_boot()
    dp = V.parse_vbf(drv)
    f.load_driver(dp, V.driver_role(dp.blocks[0][1], False))
    for e in V.MEM_TABLE:
      out[e] = (f.range_crc(*e), V.crc16(V.to_file_form(e[0], img[e[0]:e[1]])))
      verdict = "ok" if out[e][0] == out[e][1] else f"DIFFERS (want {out[e][1]:04X})"
      ctx.status.line(f"0x{e[0]:05X}-0x{e[1] - 1:05X} CRC {out[e][0]:04X} {verdict}")
  finally:
    # nothing was erased: back to whatever the flash holds, also when a step above failed
    try:
      _leave_programming(ctx, f)
    except Exception as e:
      ctx.status.line(f"leaving programming: {e} (the boot restarts the application after 5 s without requests)")
      f.uds.keepalive_on = False
      ctx.sleep(6.0)
  return out


def verify_image(ctx: Ctx, img: bytes, name: str) -> list[str]:
  """Entries that differ from img (empty: all nine equal). 0x0-0x7FFF is not visible from the boot."""
  c = crc_entries(ctx, img)
  bad = [f"0x{a:05X}-0x{b - 1:05X}" for (a, b), (got, want) in c.items() if got != want]
  ctx.status.line(f"all nine entries equal the {name}" if not bad else f"{len(bad)} entries differ from the {name}")
  return bad


def expected_targets(ctx: Ctx) -> list[tuple[str, bytes, dict]]:
  """What a modified unit should hold: each patch applied to this unit's own stock dump, the journal's first."""
  own = ctx.store.restore_entry(result_shas(ctx.patches))
  if own is None:
    return []
  img = ctx.store.read_dump(own)
  j = ctx.store.journal() or {}
  out = []
  for path, p in sorted(ctx.patches, key=lambda c: c[1]["result_sha256"] != j.get("target_sha256")):
    if p["stock_sha256"] == own["code_sha256"]:
      try:
        out.append((os.path.basename(path), P.apply(p, img), p))
      except P.PatchError:
        continue
  return out


def identify_full(ctx: Ctx, listen_s: float = 0.0) -> dict:
  """identify(), and for an application reporting a modified F188 a CRC of all nine entries against the expected
  patch result: verified True only when they all match (F188 alone is never trusted)."""
  ident = identify(ctx, listen_s)
  if ident["where"] == "app" and ident.get("modified"):
    ident["verified"] = False
    rel = {r.get("result_sha256"): r for r in load_releases()}
    for name, img, p in expected_targets(ctx):
      if not verify_image(ctx, img, name):
        meta = {**p, **{k: v for k, v in rel.get(p["result_sha256"], {}).items() if v is not None}}
        ident.update(verified=True, image=name, result_sha256=p["result_sha256"])
        for k in ("build", "cal_id"):
          if meta.get(k) is not None:
            ident[k] = meta[k]
        break
    back = identify(ctx)
    ident["where"] = back["where"]
  return ident


def release_writ(ctx: Ctx) -> dict:
  """The driver refused the first erase: nothing erased, "Writ" set. Clears it without an erase once every entry
  equals the journal's source image (uds_flash.release_writ_unchanged, review L5)."""
  _check_gates(ctx, VOLTAGE_ERASE_MV)
  j = ctx.store.journal() or {}
  if j.get("lock_refusal") != "first":
    raise Abort("Release is only for a unit whose first erase was refused")
  src, _, _ = plan_images(ctx, j["direction"], j.get("source_sha256"))
  if sha256(src) != j.get("source_sha256"):
    raise Abort("the journal's source image cannot be rebuilt on this device")
  drv, _ = drivers()
  ctx.status.steps([("check", "Check EPS"), ("restart", "Restart EPS"), ("final", "Check firmware")])
  ctx.status.step("check", "run")
  f = U.EpsFlasher(ctx.tr, log_sink=None, manifest_path=ctx.store.cycles_path, max_cycles=MAX_CYCLES,
                   on_event=lambda kind, **kw: ctx.status.line(kw["msg"]) if kind == "log" else None)
  ctx.status.plain("Checking the EPS, then leaving it unchanged.")
  try:
    f.release_writ_unchanged(drv, src)
  except U.FlashError as e:
    raise Abort(f"not released: {e}", fatal=True) from e
  ctx.status.step("check", "done")
  ctx.status.step("restart", "run")
  ctx.sleep(3.0)
  back = identify_full(ctx)
  ctx.status.set(identity=back)
  ctx.status.step("restart", "done" if back["where"] == "app" else "fail")
  if back["where"] == "app" and (not back.get("modified") or back.get("verified")):
    ctx.status.step("final", "done")
    j["phase"] = "released"
    ctx.store.set_journal(j)
    ctx.set_lock(False)
    return j
  raise Abort(f"released, but the EPS reports {back.get('f188')} ({back['where']})")


def repair_changed(ctx: Ctx, recovered: bool = False) -> dict:
  """A later erase was refused (lock bit): CRC all nine entries against the unit's own dump, refuse if anything
  outside 0x30000-0x5FFFF differs, then rewrite only the kit blocks that differ (0x50000 always)."""
  _check_gates(ctx, VOLTAGE_ERASE_MV)
  st = ctx.status
  ident = identify(ctx)
  st.set(identity=ident)
  if ident["where"] != "boot":
    raise Abort("Repair is only for a unit left in its boot; the application answers, so use Restore")
  own = ctx.store.restore_entry(result_shas(ctx.patches))
  if own is None:
    raise Abort("no dump of this unit to repair from")
  stock_img = ctx.store.read_dump(own)
  j0 = ctx.store.journal() or {}
  # Which image can be completed without erasing the refused block: only blocks this run erased (they took an
  # erase) plus 0x50000 may be rewritten. The own dump first; after a refused update, the old release too (the
  # locked block still holds it).
  erasable = {int(a, 16) for a in j0.get("erased_blocks") or []} | {0x50000}
  cands = [("own dump " + own["ts"], stock_img)]
  if j0.get("direction") == "update":
    old = patch_by_result(ctx.patches, j0.get("source_sha256"))
    if old is not None:
      try:
        cands.append(("old release " + os.path.basename(old[0]), P.apply(old[1], stock_img)))
      except P.PatchError:
        pass
  pick = None
  for name, img in cands:
    c = crc_entries(ctx, img)
    outside = [e for e, (g, w) in c.items() if e not in KIT_BLOCKS and g != w]
    changed = [e for e in KIT_BLOCKS if c[e][0] != c[e][1]]
    if outside or not changed:
      continue
    if {a for a, _ in changed} <= erasable:
      pick = (name, img, changed)
      break
    st.line(f"{name}: needs {', '.join(f'0x{a:05X}' for a, _ in changed)}, but only " +
            f"{', '.join(f'0x{a:05X}' for a in sorted(erasable))} took an erase")
  if pick is None:
    raise Abort("no image can be completed without the refused block: send the log (nothing erased)", fatal=True)
  name, dump, changed = pick
  st.plain("Rewriting the damaged parts from the backup." if dump is stock_img else
           "Rewriting the damaged parts of the old firmware.")
  st.line(f"rewriting from the {name}: " + ", ".join(f"0x{a:05X}" for a, _ in changed) + " (0x50000 always)")
  app_vbf = V.build_app_vbf(dump, dump, blocks=[a for a, _ in changed])
  drv, guard = drivers()
  tgt_pn = V.part_number(dump)
  j = {"direction": "restore" if dump is stock_img else "repair_old", "what": "repair from " + name,
       "source_sha256": sha256(dump), "target_sha256": sha256(dump), "target_f188": tgt_pn, "phase": "started",
       "resume": True, "locked": True, "repair": [f"0x{a:05X}" for a, _ in changed],
       "ts": time.strftime("%Y%m%d-%H%M%S")}
  ctx.store.set_journal(j)
  ctx.set_lock(True)
  st.steps(flash_steps("restore"))
  for k in ("held", "backup", "image"):
    st.step(k, "done")
  st.step("unlock", "run")
  on_event = _on_event(ctx, j, "restore")

  def confirm(plan):
    on_event.planned(plan)
    bad = ctx.gates(VOLTAGE_ERASE_MV)
    if bad:
      st.line("not erasing: " + "; ".join(bad))
      st.set(stopped_by=bad)
      st.plain("Stopped before erasing: " + bad[0] + ".")
      return False
    cyc = {f"0x{a:05X}": ctx.store.cycles().get(f"0x{a:05X}", 0) for a, _ in plan.erase}
    st.line("repair pre-flight passed, erasing " +
            ", ".join(f"{a} (erase #{n + 1} of {MAX_CYCLES})" for a, n in cyc.items()))
    ok = ctx.confirm({"erase": [a for a, _ in plan.erase], "cycles": cyc})
    st.set(erasing_started=ok)
    return ok
  f = U.EpsFlasher(ctx.tr, log_sink=None, manifest_path=ctx.store.cycles_path, max_cycles=MAX_CYCLES,
                   on_event=on_event)
  _run_flasher(ctx, f, j, lambda: f.flash(app_vbf, drv, dump, dump, allow_resume=True, confirm=confirm,
                                          guard_driver_vbf=guard, recovered=recovered))
  return _finish(ctx, f, j, dump, tgt_pn)


def recover_and_resume(ctx: Ctx, direction: str, window_s: float = 60.0) -> dict:
  """The unit does not answer (an application that resets itself): spam the boot's start-up window while
  the driver switches the ignition off and on, then resume."""
  _check_gates(ctx, VOLTAGE_ERASE_MV)
  ctx.status.set(step="switch the ignition off, wait 5 s, switch it on")
  if not U.recover(ctx.tr, timeout_s=window_s, log_sink=ctx.status.line):
    raise Abort("the boot's start-up window was not caught")
  return run_flash(ctx, direction, resume=True, recovered=True)
