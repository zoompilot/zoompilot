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
  locks.json         every erase the unit refused (block, kind): kept across later flashes, never removed by the kit
  erase_cycles.json  erase count per block (the flasher refuses past 90; the part guarantees 100)
  logs/              one log per session, named by its start time

What is offered (offers()):
- Back up: the application answers (CCP is the application's).
- Flash: only with a backup whose code is the stock image a patch applies to, an application that
  reports the stock F188, and exactly one usable patch (usable_patch: for V6, the one image for this car's
  calibration set and stage). Never on a unit whose dump is not stock.
- Restore: the application reports a modified F188, or the unit sits in its boot; the image is the
  unit's own first stock dump.
- Resume: the unit sits in its boot (after any cut); continues the journal's direction to the journal's target.
- Recover: the unit answers nothing after one of our flashes (an application that hangs or resets itself): the
  boot's start-up window is caught across an ignition cycle, then the unit is restored (recover_and_resume).
In the boot, only Resume and Restore are offered, unless the last stop was the driver refusing an erase
(an NRC to FF00: a lock bit): a resume would hit the same refusal, so then
- Release (the FIRST erase, 0x50000, was refused: nothing erased): clears "Writ" without an erase once
  every entry is proven equal to the source (uds_flash.release_writ_unchanged, review L5);
- Repair (a LATER erase was refused): CRCs all nine entries against the unit's own dump and the release the
  journal started from, refuses an image if anything outside the kit blocks (0x10000 and 0x30000-0x5FFFF) differs,
  and rewrites only the kit blocks that differ and took an erase, 0x50000 always (the CANExplorer kit's
  restore-changed, flash_kit_cx5/kit/uds_flash_canexplorer.py). The image it completes is the one the unit ran
  before: the old release after an update or a restore, the own dump after an install. When no image fits because
  the refused erase itself changed its block (not NRC 0x72), that block's erase is tried once more (repair_retry).
A refused erase is kept in locks.json. A refusal at block 0x10000 locks that block only: an image that needs it
rewritten is refused, everything else stays offered (lock_blocks_image). Any other refusal locks the whole unit.
Every image written passes block1.problems() first (the V6 seal and block 0x10000 rules), before any frame that
can lead to an erase. Block order is the VBF's: 0x50000 (validity word) erased first and written last, so a V6
image's block 0x10000 is erase #2 and write #1.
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
from openpilot.sunnypilot.system.eps_flash import block1 as B1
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


# the table entries the kit ever writes: Repair rewrites only these. 0x10000 since V6 (its R images; D01, FLASH_BLOCK1)
KIT_BLOCKS = ((0x10000, 0x20000), (0x30000, 0x40000), (0x40000, 0x50000), (0x50000, 0x60000))
POWER_CYCLE = ("The EPS stays in its boot (no power steering). Switch the ignition off, wait 10 s, switch it on, " +
               "then come back here")

# What a V6-to-V6 change may write (D11 K4). A stage change R-Sx -> R-Sy: V6-B9's calibration blocks and the SUM-16
# word only. K-S0 -> R-S0: those, the two ceiling table copies (the monitor's at 0x1D12C, the application's at 0x5666C)
# and the CRC-B word (block1.MAY_CHANGE). Ends exclusive.
V6_STAGE_RANGES = ((0x4F00C, 0x50000), (0x57B00, 0x57B40), (0x5BF00, 0x5BF0C), (0x5FF80, 0x5FF82))
K_TO_R_RANGES = (*B1.MAY_CHANGE, B1.APP_TABLE, *V6_STAGE_RANGES)

# A refused erase (D11 K1, K2): its kind, as _lock_refusal tells it. "unknown" (a refusal from a journal written before
# locks.json, or an unreadable locks.json) counts as a whole-unit lock, as does any refusal not of block 0x10000.
REFUSAL_KINDS = ("nrc72", "nrc", "driver")
LOCK_BLOCK = "0x10000"
LOCKED_UNIT = "a block refused its erase"
LOCKED_BLOCK1 = "block 0x10000 refused its erase: this image needs it rewritten"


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
    self.locks_path = os.path.join(self.unit_dir, "locks.json")

  # Every erase this unit refused (D11 K1): {"block", "kind", "direction", "source_sha256", "target_sha256", "ts"}, ts the
  # refused run's journal ts. Kept across every later flash (the journal is not: set_journal overwrites it); the kit
  # never removes an entry.
  def locks(self) -> list[dict]:
    """The lock record. A journal with a refusal (lock_refusal, or a Repair's locked) that the record does not hold,
    written before the record existed, is added to it once, kind "unknown" (a whole-unit lock). A record that exists but
    cannot be read counts as one unknown refusal."""
    out = _read_json(self.locks_path, None)
    if out is None or not isinstance(out, list) or not all(isinstance(e, dict) for e in out):
      if os.path.exists(self.locks_path):
        return [{"block": None, "kind": "unknown", "why": "locks.json unreadable"}]
      out = []
    j = self.journal() or {}
    if j.get("lock_refusal") or j.get("locked"):
      key = j.get("refusal_ts") or j.get("ts")
      if not any(e.get("ts") == key for e in out):
        e = {"block": j.get("refused_block"), "kind": "unknown", "direction": j.get("direction"),
             "source_sha256": j.get("source_sha256"), "target_sha256": j.get("target_sha256"), "ts": key, "migrated": True}
        out.append(e)
        _write_json(self.locks_path, out)
    return out

  def add_lock(self, entry: dict) -> None:
    cur = _read_json(self.locks_path, None)
    _write_json(self.locks_path, (cur if isinstance(cur, list) else []) + [entry])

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


def _v6(p: dict | None) -> bool:
  return p is not None and _build(p) >= A.V6_BUILD


def stage_name(p: dict) -> str:
  return f"{p.get('rom')}-S{p.get('stage')}"


def usable_patch(patches, stock_sha: str, hardware: bool, store: Store | None = None, held_sha: str | None = None,
                 stage: int | None = None, rom: str | None = None, explicit: bool | None = None):
  """The patch Install and Update write: the newest offered build (highest build) for this stock image. Test-only
  patches never go to a hardware transport, and a release not yet released (release.offered) is never offered. Two
  patches with the same newest build are refused, except V6, one build with several images, picked by _v6_pick from
  the unit's calibration set (store), the release it holds (held_sha), an explicit stage and an explicit ROM variant
  (rom, "K" or "R"). explicit: the command named a rom or a stage (the default when either is given; the page's own
  offers pass False). Before V6 is released only an explicit command may take it (release.offered, D11 K5), and an
  explicit command never falls back to an older build."""
  if explicit is None:
    explicit = rom is not None or stage is not None
  cands = [(path, p) for path, p in patches if p["stock_sha256"] == stock_sha and R.offered(_build(p), explicit)]
  if hardware:
    cands = [(path, p) for path, p in cands if not p["test_only"]]
  if not cands:
    return None, "no patch for this image"
  top = max(_build(p) for _, p in cands)
  newest = [c for c in cands if _build(c[1]) == top]
  if top >= A.V6_BUILD:
    return _v6_pick(newest, patches, store, held_sha, stage, rom)
  if explicit:
    return None, "V6 is not offered here: a rom or a stage needs V6 released or " + R.V6_TEST_FILE
  if len(newest) != 1:
    return None, f"{len(newest)} patches for this image: keep one"
  return newest[0], None


def _v6_pick(v6, patches, store: Store | None, held_sha: str | None, stage: int | None, rom: str | None = None):
  """V6's image for this unit. A unit not on V6 gets S0: R-S0 when its set is qualified (qualified_set), else K-S0,
  which never writes block 0x10000; rom asks for one of them by name (R only on a qualified set). A unit on K-S0 has no
  other image, except R-S0 asked for by rom on a qualified set (the K-S0 -> R-S0 update, D11 K3). A unit on R-Sx moves
  only to the stage asked for (stage), within release.V6_MAX_STAGE for its set, and never back to K. The default never
  raises a stage or changes the ROM: S1, S2 and R are asked for by name (the staging protocol, D01, D11), and so is a
  step back."""
  if any(p.get("rom") not in P.ROMS or not isinstance(p.get("stage"), int) for _, p in v6):
    return None, "a V6 patch without its ROM variant and stage: keep it out"
  s, why = qualified_set(store) if store is not None else (None, "no backup")
  held = patch_by_result(patches, held_sha)
  held = held[1] if held is not None and _v6(held[1]) else None
  if held is not None and held.get("rom") == "K":
    if rom != "R" or stage not in (None, 0) or s is None:
      return None, "K-S0 is the only V6 image for this unit"
    want = ("R", 0)
  elif held is not None:
    if rom == "K":
      return None, "R to K: Restore stock, then install"
    if s is None:
      return None, f"the set is not qualified now ({why}): restore only"
    if stage is None:
      return None, f"on {stage_name(held)}: a stage change is asked for by stage"
    if stage > R.V6_MAX_STAGE.get(s, 0):
      return None, f"S{stage} is not offered for set {s}"
    want = ("R", stage)
  else:
    if stage not in (None, 0):
      return None, "S0 first"
    if rom == "R" and s is None:
      return None, "the set is not qualified: K-S0 only"
    want = (rom, 0) if rom is not None else ("R", 0) if s is not None else ("K", 0)
  m = [c for c in v6 if (c[1]["rom"], c[1]["stage"]) == want]
  if len(m) != 1:
    return None, f"{len(m)} patches for V6 {want[0]}-S{want[1]}: keep one"
  return m[0], None


def v6_stages(patches, store: Store, held_sha: str | None, hardware: bool) -> list[int]:
  """The stages a unit on an R image may be moved to (offers()["stages"]), its own excluded, and none whose image a
  refused erase rules out (lock_blocks_image). The page's own list: never explicit, so nothing before V6 is released."""
  out = []
  for k in P.STAGES:
    cand, _ = usable_patch(patches, STOCK_SHA256, hardware, store, held_sha, k, explicit=False)
    if cand is not None and _v6(cand[1]) and cand[1]["result_sha256"] != held_sha and \
       _lock_why(store, patches, held_sha, cand[1]) is None:
      out.append(k)
  return out


# ------------------------------------------------------------------ refused erases (D11 K2)

def lock_scope(store: Store) -> str | None:
  """None: no erase was ever refused. LOCK_BLOCK: only block 0x10000 refused (NRC or driver, the block known): that block
  alone is locked. "unit": any other refusal, or one whose block or kind is unknown: the whole unit is locked."""
  locks = store.locks()
  if not locks:
    return None
  if all(e.get("block") == LOCK_BLOCK and e.get("kind") in REFUSAL_KINDS for e in locks):
    return LOCK_BLOCK
  return "unit"


def lock_blocks_image(store: Store, held_img: bytes, target_img: bytes) -> str | None:
  """Why the lock record rules out writing target_img over held_img (pure, no CAN), or None. A whole-unit lock rules
  out every image; a block 0x10000 lock every image whose block 0x10000 differs from the one the unit holds (an R
  install, an R image to stock). held_img: the release the unit holds applied to its own dump, or the own dump."""
  scope = lock_scope(store)
  if scope is None:
    return None
  if scope != LOCK_BLOCK:
    return LOCKED_UNIT
  a, b = B1.BLOCK1
  return LOCKED_BLOCK1 if bytes(target_img[a:b]) != bytes(held_img[a:b]) else None


def _lock_why(store: Store, patches, held_sha: str | None, target: dict | None) -> str | None:
  """lock_blocks_image for offers(): the unit holds the release held_sha names (None: its own stock dump); target is a
  patch, or None for Restore stock. Images are built only when a refusal is on record. An image that cannot be built
  counts as locked."""
  if lock_scope(store) is None:
    return None
  try:
    own = store.read_dump(store.restore_entry(result_shas(patches)))
    held = patch_by_result(patches, held_sha) if held_sha is not None else None
    held_img = own if held_sha is None else P.apply(held[1], own)
    tgt_img = own if target is None else P.apply(target, own)
  except (Abort, P.PatchError, TypeError, KeyError, OSError):
    return LOCKED_UNIT
  return lock_blocks_image(store, held_img, tgt_img)


def _newer(patches, cand: dict, held_sha: str | None) -> bool:
  """An update only ever goes to a higher build: a unit on a release not yet offered (release.V53_RELEASED) is never
  offered the older one as an update. Within V6 a stage change (another image of the same build, asked for by
  stage) is allowed both ways."""
  held = patch_by_result(patches, held_sha)
  if held is not None and _v6(cand) and _build(cand) == _build(held[1]):
    return cand["result_sha256"] != held_sha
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

def recoverable(journal: dict | None) -> bool:
  """A flash, update or restore of ours that did not end: if the unit then answers nothing (its application hangs
  or resets itself, e.g. a bad seal), it is recovered through the boot's start-up window. A refused erase leaves the
  unit answering in its boot (Release / Repair), so it is not this case."""
  j = journal or {}
  return (j.get("direction") in ("flash", "update", "restore") and j.get("phase") not in (None, "done", "aborted before erase")
          and not j.get("lock_refusal"))


def offers(identity: dict | None, store: Store, patches: list, hardware: bool) -> dict:
  """Which actions the page offers, and why the others are not. Pure: no CAN."""
  out = {"backup": False, "flash": False, "update": False, "restore": False, "resume": False, "release": False,
         "repair": False, "recover": False, "why": {}}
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
    # after one of our flashes: an application that hangs or resets itself is recovered through the start-up window
    out["recover"] = where == "none" and recoverable(store.journal()) and restore_e is not None
    if not out["recover"]:
      out["why"]["recover"] = "no unfinished flash of this unit, or no own dump"
    return out
  if identity.get("modified"):
    out["restore"] = restore_e is not None and trusted(identity)
    if restore_e is None:
      out["why"]["restore"] = "no dump of this unit taken before it was modified"
    elif not out["restore"]:
      out["why"]["restore"] = "its nine entries do not equal a known patch result (read EPS checks them)"
    out["why"]["flash"] = "the EPS already runs a modified image"
    scope = lock_scope(store)
    if out["restore"] and scope is not None:
      # a refused erase (locks.json): restoring stock needs every block it writes erasable. With only block 0x10000
      # locked, a release that keeps it stock (K-S0, V5.x) still restores; an R image does not
      why = _lock_why(store, patches, identity.get("result_sha256"), None)
      if why is not None:
        out["restore"] = False
        out["why"]["restore"] = "a block refused its erase: stock cannot be written" if why == LOCKED_UNIT else why
    # update: a known older release -> the newest patch, built from the unit's own stock backup (never patch on patch)
    cand, why = usable_patch(patches, STOCK_SHA256, hardware, store, identity.get("result_sha256"))
    held_p = patch_by_result(patches, identity.get("result_sha256"))
    if held_p is not None and _v6(held_p[1]) and held_p[1].get("rom") == "R" and trusted(identity):
      out["stages"] = v6_stages(patches, store, identity.get("result_sha256"), hardware)
    if scope not in (None, LOCK_BLOCK):
      out["why"]["update"] = "a block refused its erase: no update"
    elif not trusted(identity):
      out["why"]["update"] = "the EPS holds neither stock nor a known release"
    elif stock_backup is None:
      out["why"]["update"] = "no verified stock backup of this unit"
    elif cand is None:
      out["why"]["update"] = why
    elif cand[1]["result_sha256"] == identity.get("result_sha256") or not _newer(patches, cand[1], identity.get("result_sha256")):
      out["why"]["update"] = "already the newest release"
    elif (lock := _lock_why(store, patches, identity.get("result_sha256"), cand[1])) is not None:
      out["why"]["update"] = lock
    else:
      out["update"] = True
      out["update_to"] = cand[1].get("build")
      out["patch"] = {k: cand[1].get(k) for k in ("name", "build", "cal_id", "result_sha256", "result_f188", "test_only",
                                                  "rom", "stage") if k in cand[1] or k not in P.V6_KEYS}
    return out
  out["why"]["restore"] = "the EPS runs its stock image"
  if identity.get("f188") != STOCK_F188:
    out["why"]["flash"] = f"F188 {identity.get('f188')} is not {STOCK_F188}"
  elif stock_backup is None:
    out["why"]["flash"] = ("back up first" if latest is None else
                           "this unit's dump is not the stock image the patch applies to: never flashed")
  elif lock_scope(store) not in (None, LOCK_BLOCK):
    out["why"]["flash"] = "a block refused its erase: no install"
  else:
    cand, why = usable_patch(patches, STOCK_SHA256, hardware, store)
    lock = _lock_why(store, patches, None, cand[1]) if cand is not None else None
    if cand is None:
      out["why"]["flash"] = why
    elif lock is not None:
      out["why"]["flash"] = lock
    else:
      p = cand[1]
      out["flash"] = True
      out["patch"] = {k: p.get(k) for k in ("name", "result_sha256", "result_f188", "test_only", "rom", "stage")
                      if k in p or k not in P.V6_KEYS}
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


def qualified_set(store: Store) -> tuple[int | None, str]:
  """The calibration set V6 may raise on this unit (its R images), else (None, why) and the unit gets K-S0: the two
  newest reads of the set (both of the newest backup's, or the newest of each of the two newest backups that read it)
  agree and are in release.V6_QUAL_SETS. A failed newest read counts as unread."""
  reads: list[int] = []
  for e in reversed(store.backups()):
    if "assist_set" not in e:
      continue
    got = e["assist_sets"] if isinstance(e.get("assist_sets"), list) else [e["assist_set"]]
    if not all(isinstance(x, int) for x in got) or not got:
      if not reads:
        return None, f"not read ({e.get('assist_set_why') or 'read failed'})"
      break
    reads += got
    if len(reads) >= 2:
      break
  if len(reads) < 2:
    return None, "read once only: back up again" if reads else "no backup has read it; back up again"
  if reads[0] != reads[1]:
    return None, f"two reads differ ({reads[0]}, {reads[1]})"
  if reads[0] not in R.V6_QUAL_SETS:
    return None, f"set {reads[0]} is not one V6 raises"
  return reads[0], ""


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
    # read twice: V6 raises a set only when it read the same on two reads (qualified_set)
    assist_set, assist_why = read_assist_set(reader)
    again = read_assist_set(reader)[0] if assist_set is not None else None
  except C.Cancelled:
    raise Abort(f"backup stopped (cancelled, or the battery fell below {VOLTAGE_BACKUP_FLOOR_MV / 1000:.1f} V)") from None
  assist_sets = [assist_set, again]
  if assist_set is not None and again != assist_set:
    assist_set, assist_why = None, f"two reads differ ({assist_sets[0]}, {again})"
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
           "f188": ident["f188"], "data": data_name, "data_sha256": sha256(d1), "assist_set": assist_set,
           "assist_sets": assist_sets}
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

def v6_change_outside(old: dict, new: dict, src: bytes, tgt: bytes) -> str | None:
  """Why a V6-to-V6 update writes bytes it may not (D11 K4), else None. A stage change (R -> R) may differ from its
  source only inside V6_STAGE_RANGES, K-S0 -> R-S0 only inside K_TO_R_RANGES; no other V6 pair is an update."""
  pair = (old.get("rom"), new.get("rom"))
  allowed = {("R", "R"): V6_STAGE_RANGES, ("K", "R"): K_TO_R_RANGES}.get(pair)
  if allowed is None:
    return f"a V6 change {pair[0]} -> {pair[1]} is not an update"
  if len(src) != len(tgt):
    return "a V6 change outside its allowed bytes (the images differ in size): refusing"
  # both images with every allowed byte blanked must be equal
  s, t = bytearray(src), bytearray(tgt)
  for a, b in allowed:
    s[a:b] = t[a:b] = bytes(b - a)
  if s == t:
    return None
  bad = next(i for i in range(0, len(s), 0x100) if s[i:i + 0x100] != t[i:i + 0x100])
  bad += next(i for i in range(0x100) if s[bad + i] != t[bad + i])
  return f"a V6 change outside its allowed bytes (0x{bad:05X}): refusing"


def plan_images(ctx: Ctx, direction: str, old_sha: str | None = None, stage: int | None = None,
                target_sha: str | None = None, rom: str | None = None) -> tuple[bytes, bytes, str]:
  """(source, target, what) for direction 'flash' (stock dump -> patched), 'restore' (patched -> own dump) or
  'update' (old release -> new release, both built from the own stock dump; old_sha names the old release).
  target_sha: the image a resumed flash or update was writing (the journal's), used as it is, never picked again.
  stage, rom: the V6 stage and ROM variant asked for (usable_patch). A restore's source is the image the unit holds, named by old_sha
  (identify_full's verified result, or the journal): never a guess among the patches on the device, since V6 images
  differ from the V5 ones in block 0x10000."""
  rs = result_shas(ctx.patches)
  own = ctx.store.restore_entry(rs)
  if own is None:
    raise Abort("no dump of this unit: back up first")
  own_img = ctx.store.read_dump(own)
  hw = getattr(ctx.tr, "hardware", True)
  cand = None
  if direction in ("flash", "update"):
    if own["code_sha256"] != STOCK_SHA256:
      raise Abort("this unit's dump is not the stock image: " + ("no update" if direction == "update" else "never flashed"))
    if target_sha is not None:
      cand = patch_by_result(ctx.patches, target_sha)
      if cand is None:
        raise Abort("the image this flash was writing is no longer on the device: restore stock")
    else:
      cand, why = usable_patch(ctx.patches, STOCK_SHA256, hw, ctx.store, old_sha if direction == "update" else None, stage,
                               rom)
      if cand is None:
        raise Abort(why)
  if direction == "update":
    old = patch_by_result(ctx.patches, old_sha)
    if old is None:
      raise Abort("the EPS holds neither stock nor a known release: no update")
    if target_sha is None and (cand[1]["result_sha256"] == old_sha or not _newer(ctx.patches, cand[1], old_sha)):
      raise Abort("the EPS already holds the newest release")
    try:
      src, tgt = P.apply(old[1], own_img), P.apply(cand[1], own_img)
    except P.PatchError as e:
      raise Abort(str(e)) from e
    if _v6(old[1]) and _v6(cand[1]) and (why := v6_change_outside(old[1], cand[1], src, tgt)) is not None:
      raise Abort(why)
    return src, tgt, f"update {os.path.basename(old[0])} -> {os.path.basename(cand[0])}"
  if direction == "flash":
    path, p = cand
    try:
      tgt = P.apply(p, own_img)
    except P.PatchError as e:
      raise Abort(str(e)) from e
    return own_img, tgt, os.path.basename(path)
  # restore: the unit holds the image old_sha names (or, after a cut, a mix of it and the own dump block by block)
  if old_sha is None:
    raise Abort("which image the EPS holds is not known: not restoring")
  held = patch_by_result(ctx.patches, old_sha)
  if held is None or held[1]["stock_sha256"] != own["code_sha256"]:
    raise Abort("no patch file on the device for the image the EPS holds: the restore source cannot be rebuilt")
  try:
    src = P.apply(held[1], own_img)
  except P.PatchError as e:
    raise Abort(str(e)) from e
  return src, own_img, "own dump " + own["ts"]


def _resume_shas(direction: str, j0: dict) -> tuple[str | None, str | None]:
  """(old_sha, target_sha) for a resume or recovery from the journal: an update finishes the journal's update, an
  install its install; a restore rebuilds the image the unit was going to (flash, update) or coming from (restore)."""
  jd = j0.get("direction")
  if direction == "update":
    if jd != "update":
      raise Abort("no unfinished update to finish")
    return j0.get("source_sha256"), j0.get("target_sha256")
  if direction == "flash":
    return None, j0.get("target_sha256") if jd == "flash" else None
  return (j0.get("target_sha256") if jd in ("flash", "update") else j0.get("source_sha256")), None


def image_guard(ctx: Ctx, tgt: bytes) -> None:
  """block1.problems() against the unit's own stock dump: before any frame that can lead to an erase."""
  own = ctx.store.restore_entry(result_shas(ctx.patches))
  bad = B1.problems(tgt, ctx.store.read_dump(own))
  if bad:
    ctx.status.line("image refused before any erase: " + "; ".join(bad))
    ctx.status.plain("The new firmware failed its checks: nothing changed.")
    raise Abort("the image failed its checks, nothing erased: " + "; ".join(bad))


def run_flash(ctx: Ctx, direction: str, resume: bool = False, recovered: bool = False, stage: int | None = None,
              window=None, rom: str | None = None) -> dict:
  """Install ('flash'), 'update' or 'restore', or with resume finish the journal's one. stage, rom: the V6 stage and
  ROM variant asked for (an explicit command, usable_patch). A refused erase on record (locks.json) that rules out
  this target stops it before identify and before any frame that can lead to an erase (lock_blocks_image). window:
  recovery of a unit that answers nothing (recover_and_resume): a call that catches the boot's start-up window across
  an ignition cycle; it runs after everything is built and checked, right before the flasher, so the boot's 5 s
  session timer is not spent on the device's own work."""
  st = ctx.status
  if direction not in ("flash", "restore", "update"):
    raise Abort(direction)
  _check_gates(ctx, VOLTAGE_ERASE_MV)
  st.steps(flash_steps(direction))
  old_sha = target_sha = None
  carried: list[str] = []
  # no frame before a usable backup exists: Install, Update and Restore all start from this unit's own dump
  own = ctx.store.restore_entry(result_shas(ctx.patches))
  if own is None:
    raise Abort("no dump of this unit: back up first")
  if direction in ("flash", "update") and own["code_sha256"] != STOCK_SHA256:
    raise Abort("this unit's dump is not the stock image: never flashed")
  if direction in ("flash", "update") and not (resume or recovered):
    # V5.3 does not steer while the EPS reads the car's assist set word as invalid: a warning in the log, never a refusal
    cand, _ = usable_patch(ctx.patches, STOCK_SHA256, getattr(ctx.tr, "hardware", True), ctx.store, None, stage, rom)
    warning = v53_set_warning(ctx.store, cand[1] if cand else None)
    if warning is not None:
      st.line(f"warning: {warning}")
  j0 = ctx.store.journal() or {}
  # a refusal still waiting for its Release or Repair is left to the boot check below; one they closed is on record
  pending = bool(j0.get("lock_refusal")) and j0.get("phase") not in ("done", "released")
  if not pending and lock_scope(ctx.store) not in (None, LOCK_BLOCK):
    raise Abort(f"{LOCKED_UNIT}: nothing sent")      # whole-unit lock: no image may be written, whatever it holds
  if resume or recovered:
    old_sha, target_sha = _resume_shas(direction, j0)
    # a resumed restore rewrites every block the journal's VBF wrote too: it may hold either image there
    carried = list(j0.get("blocks") or []) if direction == "restore" else []
  if direction in ("update", "restore"):
    st.step("held", "run")
    if not (resume or recovered):
      # which release the unit holds: all nine entries against each known release (F188 alone is never trusted)
      held = identify_full(ctx)
      if held["where"] != "app" or held.get("verified") is not True:
        raise Abort("the EPS holds neither stock nor a known release: not touching it")
      old_sha = held.get("result_sha256")
    st.step("held", "done")
  st.step("backup", "run")
  src, tgt, what = plan_images(ctx, direction, old_sha, stage, target_sha, rom)
  if not pending:
    # offers() may have been bypassed (a command): the lock record is checked again on the images themselves
    lock = lock_blocks_image(ctx.store, src, tgt)
    if lock is not None:
      st.line(f"not flashing: {lock}")
      raise Abort(f"{lock}: nothing sent")
  st.step("backup", "done")
  st.step("image", "run")
  image_guard(ctx, tgt)
  ident = identify(ctx)
  st.set(identity=ident)
  if ident["where"] == "boot":
    resume, recovered, window = True, False, None     # it answers in its boot: no window needed
    lock = (ctx.store.journal() or {}).get("lock_refusal")
    if lock:
      raise Abort(f"the last stop was a refused erase ({lock}): the same erase would be refused again; use "
                  + ("Release" if lock == "first" else "Repair"), fatal=True)
  elif ident["where"] == "app":
    if resume or window is not None:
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
  blocks = sorted({a for a, _ in V.diff_entries(src, tgt)} | {int(x, 16) for x in carried})
  app_vbf = V.build_app_vbf(src, tgt, blocks=blocks if carried else None)
  drv, guard = drivers()
  tgt_pn = V.part_number(tgt)
  st.step("image", "done")
  st.step("unlock", "run")
  data = [f"0x{a:05X}" for a, _ in V.parse_vbf(app_vbf).erase_list()]
  j = {"direction": direction, "what": what, "source_sha256": sha256(src), "target_sha256": sha256(tgt),
       "target_f188": tgt_pn, "phase": "started", "resume": resume, "blocks": sorted(data),
       "ts": time.strftime("%Y%m%d-%H%M%S")}
  ctx.store.set_journal(j)
  ctx.set_lock(True)
  st.set(step="pre-flight", plan={"direction": direction, "what": what, "to": tgt_pn, "blocks": data})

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
  if window is not None:
    _catch_window(ctx, window, app_vbf, drv, guard, src)
  st.plain("Checking the EPS before erasing.")
  _run_flasher(ctx, f, j, lambda: f.flash(app_vbf, drv, src, src, allow_resume=allow_resume, confirm=confirm,
                                          guard_driver_vbf=guard, recovered=recovered), on_event)
  return _finish(ctx, f, j, tgt, tgt_pn)


def _catch_window(ctx: Ctx, window, app_vbf: bytes, drv: bytes, guard: bytes, src: bytes) -> None:
  """Recovery: everything the flasher computes offline before its first request is computed now (the plan, the
  erased-block CRCs, the marker word tables), then the start-up window is caught. The boot answers 50 02 in its
  programming session, whose 5 s timer only a request restarts: the flasher's first request follows at once."""
  st = ctx.status
  p = U.Plan(app_vbf, drv, src, guard_vbf_bytes=guard)
  for e in V.MEM_TABLE:
    U.erased_crc(e)
  for a in (0xC000, 0x5FFFE):
    U._word_table(a)
  st.line(f"recovery: plan ready ({p.src_pn} -> {p.tgt_pn}); catching the boot's start-up window")
  st.set(window=True, step="switch the ignition off, wait 5 s, switch it on")
  st.plain("Switch the ignition off, wait 5 s, then on.")
  try:
    caught = window()
  finally:
    st.set(window=False)
  if not caught:
    raise Abort("the boot's start-up window was not caught: nothing erased. Try again")
  st.line(f"recovery: {drain(ctx.tr)} late answers drained")
  st.plain("The EPS answered in its boot.")


def drain(tr, quiet_s: float = 0.05, max_s: float = 0.5) -> int:
  """After the window: the 02 10 02 frames sent before the first answer came back are each answered too, and a request
  sent while the boot still handles one of them goes unanswered (rehearsed: 22 F188 lost behind the fifth 50 02). Reads
  until quiet_s of quiet, at most max_s of the boot's 5 s session timer. Returns the frames dropped."""
  end, n = tr.now() + max_s, 0
  while tr.now() < end and tr.recv(quiet_s) is not None:
    n += 1
  return n


def _on_event(ctx: Ctx, j: dict, direction: str = "flash"):
  """The flasher's progress as the page's steps and plain lines. on_event.state["ff00"]: the block whose erase is in
  flight (sent, not yet answered), for _lock_refusal; on_event.part(a): the plain "part n of N" of a block, numbered in
  address order over the plan's blocks (the order they are written)."""
  st = ctx.status
  prog = {"erase": 0, "write": 0, "cur": None, "n_erase": 3, "n_write": 3, "erasing": False, "ff00": None, "parts": {}}

  def planned(plan):
    """Called from confirm(): the real number of erases and writes, before the first erase."""
    prog.update(n_erase=len(plan.erase), n_write=len(plan.vbf.blocks),
                parts={a: i + 1 for i, (a, _) in enumerate(sorted(plan.data))})
    st.resize_steps(flash_steps(direction, prog["n_erase"], prog["n_write"]))

  def part(a):
    n = prog["parts"].get(a)
    return f"part {n} of {len(prog['parts'])}" if n else None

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
      prog["ff00"] = kw["block"]
      st.step(f"erase{prog['erase']}", "run")
      st.set(step=f"erasing 0x{kw['block']:05X}")
      st.block(kw["block"], state="erasing")
      if part(kw["block"]):
        st.plain(f"Erasing {part(kw['block'])}.")
    elif kind == "erased":
      prog["ff00"] = None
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
      if part(kw["block"]):
        st.plain(f"{part(kw['block']).capitalize()} written and checked." if ok else
                 f"{part(kw['block']).capitalize()} failed its check.")
  on_event.planned = planned
  on_event.part = part
  on_event.state = prog
  return on_event


def _lock_refusal(e, f, ff00: int | None = None) -> tuple[str | None, str | None]:
  """('first' | 'later', kind) when the driver refused an erase, else (None, None): NRC 0x72 to 31 01 FF00 (a lock bit,
  or the FCU; kind "nrc72"), or, with ff00 the block whose FF00 was in flight, any other negative answer to 31 (kind
  "nrc") or an error status to it ("FF00 erase:", kind "driver"). A timeout is not a refusal (a power cut: Resume).
  'first' only when nothing was erased in this session (0x50000 refused: Release)."""
  kind = None
  if isinstance(e, U.NegativeResponse) and "NRC 0x72 to SID 0x31" in str(e):
    kind = "nrc72"
  elif ff00 is not None and not isinstance(e, U.Timeout):
    if isinstance(e, U.NegativeResponse) and e.sid == 0x31:
      kind = "nrc"
    elif str(e).startswith("FF00 erase:"):
      kind = "driver"
  if kind is not None:
    return ("later" if f.erased_session else "first"), kind
  return None, None


def _run_flasher(ctx: Ctx, f, j: dict, fn, on_event=None) -> None:
  """Runs fn (an EpsFlasher call that may erase). A stop before any erase: the application comes back by itself
  (S3) and the lock is cleared. A stop after an erase is fatal: journal, power-cycle text, never retried here."""
  st = ctx.status
  ff00 = None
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
    ff00 = getattr(on_event, "state", {}).get("ff00") if on_event is not None else None
    lock, kind = _lock_refusal(e, f, ff00)
    if lock:
      j["lock_refusal"] = lock
      j["refused_block"] = f"0x{ff00:05X}" if ff00 is not None else None
      j["refusal_kind"] = kind
      j["refusal_ts"] = j.get("ts")
      if ff00 is not None and on_event.part(ff00):
        st.plain(f"The EPS refused to erase {on_event.part(ff00)}.")
    ctx.store.set_journal(j)
    if lock:
      # the lock record outlives this journal (D11 K1): written after it, so a crash between the two is migrated
      ctx.store.add_lock({"block": j["refused_block"], "kind": kind, "direction": j.get("direction"),
                          "source_sha256": j.get("source_sha256"), "target_sha256": j.get("target_sha256"),
                          "ts": j["refusal_ts"]})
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
    which = f" of 0x{ff00:05X}" if ff00 is not None else ""
    never = " (block 0x10000 had never been erased on a KSD5 unit: its lock bit was unknown)" if ff00 == 0x10000 else ""
    raise Abort(f"FATAL: {err}. The driver refused the erase{which} after {', '.join(j['erased_blocks'])} had been " +
                f"erased (lock bit?){never}. Nothing is lost. {POWER_CYCLE} and run Restore stock; it rewrites the " +
                "firmware the EPS ran before from what is left.", fatal=True)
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


def expected_crcs(img: bytes) -> dict:
  """{(a, b): CRC-16} of img's nine table entries as FF01 reports them (the cipher of img's own boot block)."""
  img = bytes(img)
  V.use_image(img)
  return {e: V.crc16(V.to_file_form(e[0], img[e[0]:e[1]])) for e in V.MEM_TABLE}


def compare_crcs(unit: dict, img: bytes) -> dict:
  """{(a, b): (unit CRC-16, img CRC-16)} from one read of the unit (crc_entries) against another image."""
  want = expected_crcs(img)
  return {e: (unit[e][0], want[e]) for e in V.MEM_TABLE}


def crc_entries(ctx: Ctx, img: bytes) -> dict:
  """{(a, b): (unit CRC-16, img CRC-16)} for all nine table entries, from the application or the boot, without
  any erase. Needs the boot's programming session and the production driver (FF01). The unit's side does not depend
  on img (only the expected side does): compare_crcs() checks the same read against other images."""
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
    # one programming session reads the unit; every known release is compared with that read (a session per release
    # would reset the EPS once per patch on the device, and V6 alone has four images)
    targets = expected_targets(ctx)
    unit = crc_entries(ctx, targets[0][1]) if targets else {}
    for name, img, p in targets:
      c = compare_crcs(unit, img)
      if all(g == w for g, w in c.values()):
        ctx.status.line(f"all nine entries equal the {name}")
        meta = {**p, **{k: v for k, v in rel.get(p["result_sha256"], {}).items() if v is not None}}
        ident.update(verified=True, image=name, result_sha256=p["result_sha256"])
        for k in ("build", "cal_id", "rom", "stage"):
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
  # the journal's own images: a V6 update's target is the stage it was asked for, never picked again
  src, _, _ = plan_images(ctx, j["direction"], j.get("source_sha256"),
                          target_sha=j.get("target_sha256") if j["direction"] in ("flash", "update") else None)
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


def repair_erasable(j0: dict) -> set[int]:
  """Blocks a repair may rewrite: those that took an erase (in the refused run, or in a cut repair after it), and
  0x50000, which every flash erases first."""
  return {int(a, 16) for a in (j0.get("erased_blocks") or []) + (j0.get("erasable") or [])} | {V.GUARD[0]}


def repair_candidates(patches, own: dict, stock_img: bytes, j0: dict) -> list[tuple[str, bytes]]:
  """(name, image) a repair may complete, the one the unit ran before first: after an update (or a repair that kept the
  old release) the old release, then the own dump; otherwise the own dump, then the release the journal started from
  (a restore's source, whose blocks that took no erase still hold it)."""
  cands = [("own dump " + own["ts"], stock_img)]
  src = j0.get("source_sha256")
  rel = patch_by_result(patches, src) if src and src != own["code_sha256"] else None
  if rel is not None:
    try:
      img = P.apply(rel[1], stock_img)
    except P.PatchError:
      return cands
    before = j0.get("direction") in ("update", "repair_old")
    cands.insert(0 if before else 1, (("old release " if before else "release ") + os.path.basename(rel[0]), img))
  return cands


def repair_pick(cands, unit_of, erasable: set[int], log=lambda line: None):
  """The first candidate the unit can still reach: (name, image, changed entries), or None. unit_of(img) gives
  {entry: (unit CRC, img CRC)}. Only kit blocks may differ, and only ones in erasable."""
  for name, img in cands:
    c = unit_of(img)
    outside = [e for e, (g, w) in c.items() if e not in KIT_BLOCKS and g != w]
    changed = [e for e in KIT_BLOCKS if c[e][0] != c[e][1]]
    if outside or not changed:
      log(f"{name}: " + ("differs outside the kit blocks" if outside else "nothing to rewrite"))
      continue
    if {a for a, _ in changed} <= erasable:
      return name, img, changed
    log(f"{name}: needs {', '.join(f'0x{a:05X}' for a, _ in changed)}, but only " +
        f"{', '.join(f'0x{a:05X}' for a in sorted(erasable))} took an erase")
  return None


def repair_retry(store: Store, j0: dict, cands, unit_of) -> int | None:
  """The refused block whose erase Repair tries once more (D11 K6), or None. Only when the refusal was not NRC 0x72
  (kind "nrc" or "driver": the driver may have started the erase) and left that block differing from every candidate
  (the refused erase changed it, so no image is reachable without it), and only once per refusal (refused_retry)."""
  if j0.get("refused_retry") or not j0.get("refused_block"):
    return None
  kind = j0.get("refusal_kind")
  if kind is None:
    key = j0.get("refusal_ts") or j0.get("ts")
    kind = next((e.get("kind") for e in store.locks() if e.get("ts") == key), None)
  if kind not in ("nrc", "driver"):
    return None
  a = int(j0["refused_block"], 16)
  e = next((e for e in KIT_BLOCKS if e[0] == a), None)
  if e is None:
    return None
  crcs = [unit_of(img)[e] for _, img in cands]
  return a if all(got != want for got, want in crcs) else None


def repair_changed(ctx: Ctx, recovered: bool = False) -> dict:
  """A later erase was refused (lock bit): CRC all nine entries once, then complete an image the unit can still
  reach: only kit blocks (0x10000, 0x30000-0x5FFFF) may differ, and only those that took an erase (this run's, or a
  cut repair's before it) plus 0x50000 are rewritten. Candidates, the one the unit ran before first: after an update
  the old release, then the own dump; after an install the own dump; after a restore the own dump, then the release
  being restored from (its blocks that took no erase still hold it)."""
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
  erasable = repair_erasable(j0)
  cands = repair_candidates(ctx.patches, own, stock_img, j0)
  unit = crc_entries(ctx, stock_img)
  pick = repair_pick(cands, lambda img: compare_crcs(unit, img), erasable, st.line)
  retried = None
  if pick is None:
    retried = repair_retry(ctx.store, j0, cands, lambda img: compare_crcs(unit, img))
    if retried is not None:
      st.line(f"the refused erase changed 0x{retried:05X} ({j0.get('refusal_kind')}): trying its erase once more")
      pick = repair_pick(cands, lambda img: compare_crcs(unit, img), erasable | {retried}, st.line)
  if pick is None:
    raise Abort("no image can be completed without the refused block: send the log (nothing erased)", fatal=True)
  name, dump, changed = pick
  if dump is not stock_img:
    image_guard(ctx, dump)
  st.plain("Rewriting the damaged parts from the backup." if dump is stock_img else
           "Rewriting the damaged parts of the old firmware.")
  st.line(f"rewriting from the {name}: " + ", ".join(f"0x{a:05X}" for a, _ in changed) + " (0x50000 always)")
  app_vbf = V.build_app_vbf(dump, dump, blocks=[a for a, _ in changed])
  drv, guard = drivers()
  tgt_pn = V.part_number(dump)
  # a cut repair is repaired again: the refusal and every block that took an erase so far stay in its journal
  j = {"direction": "restore" if dump is stock_img else "repair_old", "what": "repair from " + name,
       "source_sha256": sha256(dump), "target_sha256": sha256(dump), "target_f188": tgt_pn, "phase": "started",
       "resume": True, "locked": True, "repair": [f"0x{a:05X}" for a, _ in changed], "lock_refusal": "later",
       "refused_block": j0.get("refused_block"), "erasable": [f"0x{a:05X}" for a in sorted(erasable)],
       "refusal_kind": j0.get("refusal_kind"), "refusal_ts": j0.get("refusal_ts") or j0.get("ts"),
       "ts": time.strftime("%Y%m%d-%H%M%S")}
  if retried is not None or j0.get("refused_retry"):
    # once per refusal: the retried block stays out of "erasable", so a Repair after this one never tries it again
    j["refused_retry"] = True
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
                                          guard_driver_vbf=guard, recovered=recovered), on_event)
  return _finish(ctx, f, j, dump, tgt_pn)


def recover_and_resume(ctx: Ctx, direction: str = "restore", window_s: float = 60.0) -> dict:
  """The unit answers nothing after one of our flashes (an application that hangs or resets itself, e.g. a bad seal):
  everything is built and checked first, then 02 10 02 is sent every 2 ms while the driver switches the ignition off
  and on, until the boot answers from its start-up window; then the flash continues as a resume (restore: back to the
  own dump)."""
  return run_flash(ctx, direction, resume=True, recovered=True,
                   window=lambda: U.recover(ctx.tr, timeout_s=window_s, log_sink=ctx.status.line))
