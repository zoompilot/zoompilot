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
  journal.foreign.*  journals that are not ours or cannot be read, kept as they were before ours was written; never touched again
  blocked.json       why the last press in the boot wrote nothing, for the page
  marker_writes.json how often the boot rewrote its "Writ" marker (data flash): once per erase request, once to clear it
  logs/              one log per session, named by its start time

What is offered (offers()):
- Back up: the application answers (CCP is the application's).
- Flash: only with a backup whose code is the stock image a patch applies to, an application that
  reports the stock F188, and exactly one usable patch. Never on a unit whose dump is not stock.
- Restore: the application reports a modified F188, or the unit sits in its boot; the image is the
  unit's own first stock dump.
- Finish: the unit sits in its boot after a cut install or update of ours; continues it. Only on a journal that is ours,
  whole, and names images we have (ours, finishable), and never after a refused erase.
In the boot, Restore stock is always offered while a stock dump can be read (recover). It reads the CRC of all nine entries in one
session first and writes nothing, the journal included, until those nine have decided:
- a part this kit never writes differs from the dump: it stops with the reason (_outside). The reason is kept in blocked.json for the
  page, with the CRCs and the known images it rests on; the button stays, and a press reads again.
- no erase was ever refused: the dump goes back, all three kit blocks (a unit that is stock whole already is only released).
- one was refused (NRC 0x72; the boot sends that for every driver error, so only the block's CRC says whether it is locked and
  unchanged or failed half-way): the image pick_image chose, released without an erase when the unit holds it whole, else only
  the blocks that differ, 0x50000 always. Images: the own dump, those the journal names (the release that ran before, the one
  being written), and any that the CRCs prove was held. A refused block is erased again only when no image can be completed
  without it: one try per ignition cycle, each tapped by the driver and counted. After MAX_REFUSALS the message is final.
A journal that is not ours or cannot be read is never written over before it is kept as journal.foreign.<n>.json (Store). What it says
of our three blocks (refusals, blocks left open, erase counts) still counts; nothing else it says decides anything.
The erase counts are written before each erase, to erase_cycles.json and into the journal.
On a unit that runs again a block that refused stays marked ("refused", "locked") until it was erased, written and
checked: one more Install or Update is offered, with a warning, then only Restore (closed).
The journal carries what a recovery needs through every resume, restore and repair: prior_sha256 (the image that ran
before the first erase), refused (refusals per block), lock_refusal, and open (blocks whose erase or write was begun
and not finished: a cell cut half-way can read right and still be weak, so a recovery rewrites them).
- Check: a modified application whose image is not known, or that angle mode is locked for though it runs (the comma died,
  or the power went, at the very start or end of a flash): all nine CRCs, no erase (check_running).
A unit reporting a modified F188 is never trusted on F188 alone: identify_full() CRCs all nine entries
against the expected patch result, and a flash or restore only ends (lock cleared) when all nine equal its
target. Any stop after an erase is fatal: power-cycle, then Resume; nothing is retried in place.
"""
import contextlib
import errno
import functools
import hashlib
import json
import os
import re
import threading
import time
from typing import NamedTuple

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import block1 as B1
from openpilot.sunnypilot.system.eps_flash import ccp as C
from openpilot.sunnypilot.system.eps_flash import checksums
from openpilot.sunnypilot.system.eps_flash import patch as P
from openpilot.sunnypilot.system.eps_flash import release as R
from openpilot.sunnypilot.system.eps_flash import uds_flash as U
from openpilot.sunnypilot.system.eps_flash import v6_layout as L
from openpilot.sunnypilot.system.eps_flash import v6_refusals as V6R
from openpilot.sunnypilot.system.eps_flash import vbf as V

ROOT = "/data/eps_flash"
DRIVERS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "drivers")
RELEASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "releases.json")
# The V5.3 image's result sha256 (cal_target_r9g): the V5.3 freeze's (INTERFACE_CHANGES.md FROZEN; the for-car build must
# reproduce it), with its patch patches/angle_15_r9g.json and its releases.json line "V5.3" (test_v53_release_is_frozen).
# It is offered only once release.V53_RELEASED.
V53_RESULT_SHA256: str | None = "6b75894084ad94cfb778c15d91d2b1eefb87f61a268bf37838f1bd99355d4bdb"
V53_BUILD = A.V53_BUILD
# The way back after V6 (D17i): V5.2 from stock, by command only (cmd.py install --build 0x14), also once V5.3 is what the page installs.
V52_RESULT_SHA256 = "64d140e769d595c1991e520d1a063f478a13791507255e8553277e94d1accd09"
V52_BUILD = 0x14
BY_COMMAND = "by_command"                 # in the journal of such an install: Finish writes its own target, never the newest release
HOLD_UPDATE = "v52_hold.json"             # and the page then offers no update over it, until update --build 0x15
# The one image V6 is ever written over (COORD-563, 2026-12-22): V5.2, which the owner's car runs. V5.3 and every other are refused.
V6_BASE_SHA256 = V52_RESULT_SHA256
V6_BASE = "V5.2"
# The one V6 image for a car (the final raised image, D17a), pinned the same way: the only V6 image the kit ever writes.
# With None no V6 update is possible. Its patch: patches/angle_16_r1.json, its line in releases.json: "V6".
V6_RESULT_SHA256: str | None = "19393dc82d1a317326345b8faa19387c25295dc0de23da93e0667cd013ee8c08"
# V6 images that were pinned here before the present one, for a repair of a unit that holds one. A correction moves the old pin here.
V6_EARLIER_SHA256: tuple[str, ...] = ()

# The EPS's active assist set, read over CCP during the backup (reads only) and kept in the backup's metadata for support,
# checked as V5.3's G item checks it (spec30 stage_v53): no config learn pending (0xFFF8A45A), the configuration word not
# erased, the set decode run, the set 1..10 and its table offsets consistent. V5.3 steers every valid set
# (A.V53_ALLOWED_SETS); an unread or invalid one is a warning in the install log, never a refusal (v53_set_warning).
ASSIST_LEARN = 0xFFF8A45A        # u8 != 0: config learn pending or an invalid configuration
ASSIST_BLOCK = (0xFFF8A47C, 0x18)  # u32 config word, u32 set, u8 mode (bit 0: decoded), u32 (set-1) x 0x300 at +0x0C,
                                   # u32 (set-1) x 0x80 at +0x14
CONFIG_ERASED = 0xFFFFFF
STOPPED = "stopped while reading the assist set: nothing erased"
SET_READS = "assist_reads.json"  # what each V6 update read of the set (raised_set). Only the page's V6 button looks at it (_read_other)
PATCH_DIRS = (os.path.join(os.path.dirname(os.path.abspath(__file__)), "patches"), os.path.join(ROOT, "patches"))

STOCK_SHA256 = "a7cb3861d8477bf17005695272feeb0a875b9ddba7be82d2e68b6358f7d6528c"   # KSD5-3210X-C-00 / KJ01-3210X-A-00
STOCK_REST_SHA256 = "c4341c009b6a55b876bebbb9adceda5398d8de96283571bcb439afbba15def3b"   # its first 0x30000 bytes: all but the kit's three blocks
STOCK_F188 = "KSD5-3210X-C-00"
ANGLE_F188, V6_F188 = "KSD5+3210X+C+00", "KSD5+3210X+D+00"     # openpilot steers V6 by its own: opendbc values.V6_EPS_FW
STOCK_NUMBER = r"KSD5-[0-9A-Z]{5}-[A-Z]-[0-9]{2}"
BOOT_F188 = "KJ01-3210X-A-00"
MAX_CYCLES = 90
# The owner's policy (2026-12-21) for a unit that runs again after a refused erase: one more Install or Update per block,
# behind a warning (closed()). False: none until a restore erased, wrote and checked the block.
RETRY_MARKED = True
MAX_FOREIGN = 50        # journal.foreign.<n>.json files; later ones share one file
MAX_REFUSALS = 3        # refusals of a block no image can do without; after them the page's message is final

# Car battery as pandaStates.voltage reads it, minimum over the last 10 s. This car's segment starts in
# device_data (40 segments, 32 starting with the engine off, read 2026-12-06): engine off, ignition on reads
# 11.84-12.45 V before cranking (median 12.12 V), cranking dips to 8.8-10.2 V, and with the engine running the
# segment medians are 12.56-13.79 V (Mazda's variable-voltage alternator).
# Engine state (epsflashd, ENGINE_DATA 0x202): an erase needs the engine off, because a tester's EPS refused the
# programming session (NRC 0x22 to 10 02) with the engine running, and ours accepted it parked with the engine off.
# A read-only backup needs the engine running or a charger (CHARGER_MV with the engine off; it takes 10-20 min and a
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



V5_BLOCKS = ((0x30000, 0x40000), (0x40000, 0x50000), (0x50000, 0x60000))      # what every release writes
OTHER_BLOCK = (0x10000, 0x20000)          # what V6 writes too: only going to V6 and back erases it, or a damage of it in the boot
KIT_BLOCKS = (OTHER_BLOCK, *V5_BLOCKS)
# What an update to V6 may write (D17 K12): v6_layout's lists. V5.2 -> V6 only inside BASE_TO_V6_RANGES, and the 64 KB blocks that differ
# are exactly BASE_TO_V6_BLOCKS. A corrected image over an earlier V6 (another V6_RESULT_SHA256): only the calibration blocks and the sum.
V6_CAL_RANGES, V6_BASE_RANGES, V6_BASE_BLOCKS = L.CAL_RANGES, L.BASE_TO_V6_RANGES, L.BASE_TO_V6_BLOCKS
KIT_NAMES = {f"0x{a:05X}" for a, _ in KIT_BLOCKS}
PART = {a: i + 1 for i, (a, _) in enumerate((*V5_BLOCKS, OTHER_BLOCK))}     # the page's "part n": V5.3's numbers, 0x10000 last
POWER_CYCLE = ("The EPS stays in its boot (no power steering). Switch the ignition off, wait 10 s, switch it on, " +
               "then come back here")


class Abort(Exception):
  """Stops the session with a message for the page. fatal: an erase had started; the unit sits in its boot and
  the only way on is a power cycle, then Finish or Restore. reason: a word the page has a text for (view.REASONS); the
  message is for the log, and nothing is ever decided on it. gates: the unmet conditions, for "gate"."""

  def __init__(self, msg, fatal=False, reason=None, gates=None):
    super().__init__(msg)
    self.fatal, self.reason, self.gates = fatal, reason, gates


def sha256(b: bytes) -> str:
  return hashlib.sha256(bytes(b)).hexdigest()


def _write_json(path: str, obj) -> None:
  tmp = path + ".tmp"
  with open(tmp, "w") as f:
    json.dump(obj, f, indent=1)
    f.flush()
    os.fsync(f.fileno())
  os.replace(tmp, path)


UNREADABLE = (OSError, ValueError, RecursionError)      # what a file that is damaged, or is no file, raises when it is read as JSON

# What the disk refused, by path: the newest content, kept until it takes it (Store.flush). After the first erase no file
# may stop a flash: the EPS is left in its boot then, and finishing is what helps.
_UNSAVED: dict = {}

# Key refusals that are over, but whose file the disk would not let go of: not counted again while this process runs.
_KEY_OVER: set[str] = set()


def _keep_json(path: str, obj) -> str | None:
  """_write_json, but a refusal of the disk is returned as text and the content kept in memory."""
  try:
    _write_json(path, obj)
  except OSError as e:
    _UNSAVED[path] = json.loads(json.dumps(obj))
    return str(e) or type(e).__name__
  _UNSAVED.pop(path, None)
  return None


def _read_json(path: str, default):
  if path in _UNSAVED:
    return json.loads(json.dumps(_UNSAVED[path]))
  try:
    with open(path) as f:
      return json.load(f)
  except UNREADABLE:
    return default


def unit_key(vin: str | None, dongle_id: str | None = None) -> str:
  """Where this car's backups are filed: its VIN, or, for a car that never answers the VIN request (a fingerprint
  read, carVin all zeros: a tester's car, 2026-12-17), the comma's dongle id. "unknown-vin" when neither is known."""
  vin = (vin or "").strip()
  if vin and vin.isalnum() and vin != "0" * len(vin):
    return vin
  dongle_id = (dongle_id or "").strip()
  return f"dongle-{dongle_id}" if dongle_id.isalnum() else "unknown-vin"


def dump_kind(sha: str | None, patches=()) -> str:
  """The one answer to what a dump, or an image a journal names, is: "stock" (the one stock image our releases are built on),
  "release" (what one of ours makes of it) or "other" (another project's, a newer kit's, a damaged read)."""
  return "stock" if sha == STOCK_SHA256 else "release" if sha in result_shas(patches) else "other"


_PATCHES: list = []       # the images ours() knows; load_patches keeps it


def ours(j: dict | None, patches=None) -> bool:
  """A journal of this kit or an older one: every image and block it names is one of ours. By what a flash did, never by its marks
  (refused, locked, stuck): those are history that a journal of ours may carry for a newer kit."""
  if not isinstance(j, dict):
    return False
  shas = [j[k] for k in ("source_sha256", "target_sha256", "prior_sha256", "held_sha256") if j.get(k) is not None]
  blocks = [a for k in ("erased_blocks", "open", "repair") for a in j.get(k) or []] + [j[k] for k in ("erasing",) if j.get(k)]
  return all(isinstance(x, str) and dump_kind(x, _PATCHES if patches is None else patches) != "other" for x in shas) and \
    all(isinstance(a, str) and a in KIT_NAMES for a in blocks)


def unfinished(j: dict | None, patches) -> bool:
  """A cut install or update of ours, whole (it says what it was writing, and from what), and nothing it met since rules it out."""
  return ours(j, patches) and j.get("direction") in ("flash", "update") and bool(j.get("source_sha256")) and \
    j.get("target_sha256") not in (None, j["source_sha256"]) and not j.get("no_resume") and refusal(j) is None


def finishable(j: dict | None, patches, hardware: bool = True) -> bool:
  """Finish writes the newest release offered here (plan_images): there must be one, and newer than what the update began from.
  Not so after a step back to a version that does not offer the release being written: then only the restore is left."""
  if not unfinished(j, patches) or closed(j):
    return False
  if j.get(BY_COMMAND):
    return j["direction"] == "flash" and j["target_sha256"] == V52_RESULT_SHA256 and patch_by_result(patches, V52_RESULT_SHA256) is not None
  if is_v6(patches, j["target_sha256"]):
    # never offered, only asked for by command: its own cut update is finished, by the pinned image's exact sha
    return j["direction"] == "update" and j["target_sha256"] == v6_pin()
  if V6R.BLOCK_10000 in [*(j.get("open") or []), j.get("erasing")]:
    return False                          # only V6's own flash writes that block: Finish would leave it as the cut left it
  cand, _ = usable_patch(patches, STOCK_SHA256, hardware)
  return cand is not None and (j["direction"] == "flash" or (cand[1]["result_sha256"] != j["source_sha256"] and
                                                             _newer(patches, cand[1], j["source_sha256"])))


def finish_target(j: dict, patches, hardware: bool = True) -> str | None:
  """The release Finish writes: its own for V6's cut update and for V5.2 by command (finishable), else the newest one offered."""
  if j.get(BY_COMMAND) or is_v6(patches, j["target_sha256"]):
    return j["target_sha256"]
  cand, _ = usable_patch(patches, STOCK_SHA256, hardware)
  return cand[1]["result_sha256"] if cand else None


def _read_bytes(path: str) -> bytes | None:
  try:
    with open(path, "rb") as f:
      return f.read()
  except OSError:
    return None


def _clean_journal(j) -> dict | None:
  """What a journal says, with the types the kit relies on; None when it is no journal at all."""
  if not isinstance(j, dict):
    return None                                      # unreadable is no journal
  out = dict(j)
  for k in ("refused", "cycles"):       # {block: count}
    if k in j:
      out[k] = {a: n for a, n in j[k].items() if isinstance(n, int)} if isinstance(j[k], dict) else {}
  for k in ("open", "erased_blocks", "repair", "stuck", "newer_open"):      # names; an odd one is no block of ours
    if k in j:
      out[k] = [a if isinstance(a, str) else "?" for a in j[k]] if isinstance(j[k], list) else []
  if V6R.BEFORE in out:
    out[V6R.BEFORE] = V6R.tidy(out, V6_BASE_SHA256)[V6R.BEFORE]
  return out


@functools.lru_cache(maxsize=64)
def _file_sha(path: str, size: int, mtime: float) -> str:
  with open(path, "rb") as f:
    return sha256(f.read())


_LOGGED: dict[str, tuple[int, dict]] = {}


def _logged_cycles(logs: str) -> dict[str, int]:
  """The highest "P/E cycles: 0x50000 erase #4" of every flash log in the unit's directory."""
  try:
    names = sorted(os.listdir(logs))
    if logs in _LOGGED and _LOGGED[logs][0] == len(names):
      return _LOGGED[logs][1]
    out: dict[str, int] = {}
    for n in names:
      with open(os.path.join(logs, n), errors="replace") as f:
        for a, k in re.findall(r"P/E cycles: (0x[0-9A-F]{5}) erase #(\d+)", f.read()):
          out[a] = max(out.get(a, 0), int(k))
  except OSError:
    return {}
  _LOGGED[logs] = (len(names), out)
  return out


class Store:
  def __init__(self, root: str = ROOT, unit: str = "unknown-vin"):
    self.root = root
    self.unit_dir = os.path.join(root, unit)
    self.dumps = os.path.join(self.unit_dir, "dumps")
    self.logs = os.path.join(self.unit_dir, "logs")
    for d in (self.dumps, self.logs):
      with contextlib.suppress(OSError):        # the daemon opens this on every pass: what needs the folder fails by itself, and says so
        os.makedirs(d, exist_ok=True)
    self.backup_path = os.path.join(self.unit_dir, "backup.json")
    self.journal_path = os.path.join(self.unit_dir, "journal.json")
    self.cycles_path = os.path.join(self.unit_dir, "erase_cycles.json")
    self.blocked_path = os.path.join(self.unit_dir, "blocked.json")
    self.marker_path = os.path.join(self.unit_dir, "marker_writes.json")
    self.key_refusal_path = os.path.join(self.unit_dir, "key_refused.json")

  # The EPS refused a security key (NRC 0x35/0x36/0x37 to 27): each try costs an attempt, and on the owner's car two
  # wrong keys left it refusing programming for a long time. No key is sent again until the car has been off.
  def key_refusal(self) -> dict | None:
    if self.key_refusal_path in _KEY_OVER:
      return None
    got = _read_json(self.key_refusal_path, None)
    if got is None and os.path.exists(self.key_refusal_path):
      # one was written and cannot be read: a key was refused, at the file's time
      try:
        got = {"nrc": None, "wall": os.path.getmtime(self.key_refusal_path)}
      except OSError:
        got = {"nrc": None, "wall": time.time()}  # noqa: TID251 its age cannot be read: only the car being off ends it
    return got if isinstance(got, dict) and isinstance(got.get("wall"), (int, float)) else None

  def set_key_refusal(self, entry: dict) -> None:
    _KEY_OVER.discard(self.key_refusal_path)
    _keep_json(self.key_refusal_path, entry)

  def clear_key_refusal(self) -> str:
    """The wait is over, whatever the disk says: the file goes, or what is there instead of one (a folder) goes out of the way, or it
    stays and is not counted again in this run. How, for the log."""
    path = self.key_refusal_path
    _UNSAVED.pop(path, None)
    try:
      os.remove(path)
      return "removed"
    except FileNotFoundError:
      return "removed"
    except OSError as e:
      try:
        os.rename(path, next(p for k in range(1, 1000) if not os.path.lexists(p := f"{path}.old{k}")))
        return "moved away"
      except (OSError, StopIteration):
        _KEY_OVER.add(path)
        return f"the disk keeps it ({e}), not counted again in this run"

  def backups(self) -> list[dict]:
    """The records of the dumps, as far as they can be read. Which one counts: restore_entry."""
    got = _read_json(self.backup_path, None)
    return [e for e in got if isinstance(e, dict) and isinstance(e.get("code"), str) and isinstance(e.get("code_sha256"), str)] \
      if isinstance(got, list) else []

  def add_backup(self, entry: dict) -> None:
    _write_json(self.backup_path, self.backups() + [entry])

  def update_held(self, held_sha: str | None) -> bool:
    """V5.2 put on by command (HOLD_UPDATE): the page offers no update over it."""
    return held_sha == V52_RESULT_SHA256 and os.path.exists(os.path.join(self.unit_dir, HOLD_UPDATE))

  def lift_hold(self) -> None:
    try:
      os.remove(os.path.join(self.unit_dir, HOLD_UPDATE))
    except FileNotFoundError:
      pass

  def journal(self) -> dict | None:
    return _clean_journal(_read_json(self.journal_path, None))

  def _keep_foreign(self) -> None:
    """The one place a journal is about to be replaced: one that is not ours, or cannot be read, first goes byte for byte to
    the next free journal.foreign.<n>.json, once per content. Never overwritten, never deleted; past MAX_FOREIGN files the
    next ones are added to journal.foreign.more. A copy is there whole or not at all: when the disk refuses it this raises,
    and journal.json, still the only copy, stays (ours waits in memory)."""
    kept = [n for n in os.listdir(self.unit_dir) if re.fullmatch(r"journal\.foreign\.\d+\.json", n)]
    free = os.path.join(self.unit_dir, f"journal.foreign.{max([int(n.split('.')[2]) for n in kept] or [0]) + 1}.json")
    try:
      with open(self.journal_path, "rb") as f:
        raw = f.read()
    except FileNotFoundError:
      return
    except OSError:
      # it cannot be read (rights, a bad sector, a folder of that name), so not copied either: moved out of the way as it is
      with contextlib.suppress(OSError):
        os.rename(self.journal_path, free)
      return
    try:
      j = _clean_journal(json.loads(raw))
    except UNREADABLE:
      j = None
    if not raw or ours(j):
      return
    more = os.path.join(self.unit_dir, "journal.foreign.more")
    if any(_read_bytes(os.path.join(self.unit_dir, n)) == raw for n in kept):      # one that cannot be read is not this one
      return
    before = _read_bytes(more) if os.path.lexists(more) else b""
    if before is not None and raw + b"\n" in before:
      return
    path = free
    if len(kept) >= MAX_FOREIGN and before is not None:         # else one more number: what cannot be read is not written over
      path, raw = more, before + raw + b"\n"
    # whatever has the name already (a folder, a file without rights) must not bar the copy, and with it the restore
    tmp = next(p for k in range(1000) if not os.path.isdir(p := os.path.join(self.unit_dir, f"journal.foreign.tmp{k or ''}")))
    with contextlib.suppress(OSError):
      os.remove(tmp)
    try:
      with open(tmp, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
      os.replace(tmp, path)
    except OSError:
      with contextlib.suppress(OSError):
        os.remove(tmp)
      raise

  def any_journal(self) -> bool:
    """Whether this comma has, or had, a journal of this unit: ours or not, readable or not."""
    return self.journal_path in _UNSAVED or any(n.startswith("journal") for n in os.listdir(self.unit_dir))

  def blocked(self) -> dict | None:
    got = _read_json(self.blocked_path, None)
    return got if isinstance(got, dict) and isinstance(got.get("why"), str) else None

  def set_blocked(self, b: dict | None) -> None:
    """Only what the page says: a disk that refuses it costs nothing."""
    if b is not None:
      _keep_json(self.blocked_path, b)
      return
    _UNSAVED.pop(self.blocked_path, None)
    try:
      os.remove(self.blocked_path)
    except OSError:
      pass

  def writable(self) -> bool:
    """A real write, as the journal's: the disk takes files (what else is wrong with one of them is no reason to stop)."""
    path = os.path.join(self.unit_dir, "write_test.json")
    try:
      _write_json(path, {})
      os.remove(path)
      return True
    except OSError:
      return False

  def set_journal(self, j: dict) -> str | None:
    """For a run that has erased nothing. Raises when the disk takes no writes. When only the journal's own place is unusable it
    waits in memory, and why is returned: that must not keep a unit in its boot."""
    self._keep_foreign()
    try:
      self._write_journal(j)
      return None
    except OSError as e:
      if not self.writable():
        raise
      _UNSAVED[self.journal_path] = json.loads(json.dumps({**j, "cycles": self._merged(j.get("cycles"), self.cycles())}))
      return str(e) or type(e).__name__

  def _write_journal(self, j: dict) -> None:
    _write_json(self.journal_path, {**j, "cycles": self._merged(j.get("cycles"), self.cycles())})
    _UNSAVED.pop(self.journal_path, None)

  def keep_journal(self, j: dict) -> str | None:
    """After an erase, or where nothing depends on it: what the disk refuses waits in memory, a foreign journal stays."""
    try:
      self._keep_foreign()
    except OSError as e:
      _UNSAVED[self.journal_path] = json.loads(json.dumps({**j, "cycles": self._merged(j.get("cycles"), self.cycles())}))
      return str(e) or type(e).__name__
    return _keep_json(self.journal_path, {**j, "cycles": self._merged(j.get("cycles"), self.cycles())})

  def cycles(self) -> dict[str, int]:
    return self._merged((self.journal() or {}).get("cycles"))

  def _merged(self, *more) -> dict[str, int]:
    """The erase counts: the highest of the counter file, the journal's copy and, when the file is there but cannot be
    read (an older kit left it empty on a full disk), the log of every flash. A count never goes down."""
    out: dict[str, int] = {}
    for d in (self._counter(), *more, _logged_cycles(self.logs) if self.counter_lost() else None):
      for a, n in (d if isinstance(d, dict) else {}).items():
        if isinstance(n, int) and re.fullmatch(r"0x[0-9A-F]{5}", str(a)):
          out[a] = max(out.get(a, 0), n)
    return out

  def _counter(self) -> dict | None:
    got = _read_json(self.cycles_path, None)
    got = got.get("erase_cycles") if isinstance(got, dict) else None
    return got if isinstance(got, dict) and all(isinstance(n, int) for n in got.values()) else None

  def counter_lost(self) -> bool:
    return self._counter() is None and os.path.exists(self.cycles_path)

  def set_cycles(self, cycles: dict[int, int]) -> str | None:
    return _keep_json(self.cycles_path, {"erase_cycles": {f"0x{a:05X}": n for a, n in sorted(cycles.items())},
                                         "note": "erase count per block of this unit, counted before each erase is sent"})

  def count_marker(self) -> int:
    got = _read_json(self.marker_path, None)
    n = (got.get("writes") if isinstance(got, dict) and isinstance(got.get("writes"), int) else 0) + 1
    _keep_json(self.marker_path, {"writes": n})
    return n

  def flush(self) -> None:
    """Writes what the disk refused earlier. Only while no session runs: it writes the same files."""
    for path in [p for p in _UNSAVED if p.startswith(self.unit_dir + os.sep)]:
      if path == self.journal_path:
        j = _UNSAVED.pop(path)            # so that a foreign journal under it is seen, and kept first
        self.keep_journal(j)
      else:
        _keep_json(path, _UNSAVED[path])

  def free_mb(self) -> float:
    st = os.statvfs(self.unit_dir)
    return st.f_bavail * st.f_frsize / 1e6

  def read_dump(self, entry: dict) -> bytes:
    with open(os.path.join(self.dumps, entry["code"]), "rb") as f:
      b = f.read()
    if sha256(b) != entry["code_sha256"]:
      raise Abort(f"dump {entry['code']} no longer has its recorded sha256")
    return b

  def restore_entry(self) -> dict | None:
    """What Restore writes back and every release is built on: the newest stock dump (dump_kind) whose file reads back as it
    was recorded; else any other file in dumps/ that is the stock image byte for byte, which proves itself, listed or not.
    Dumps of anything else stay, and are never written."""
    for e in reversed(self.backups()):
      if e.get("code_ok") and dump_kind(e["code_sha256"]) == "stock" and self._reads_back(e):
        return e
    for n in sorted(self._dump_files(), reverse=True):
      e = {"ts": n[:15], "code": n, "code_sha256": STOCK_SHA256, "code_ok": True, "code_is": "stock", "code_proof": "known stock image"}
      if self._reads_back(e):
        return e
    return None

  def _dump_files(self) -> list[str]:
    try:
      return [n for n in os.listdir(self.dumps) if os.stat(os.path.join(self.dumps, n)).st_size == P.SIZE]
    except OSError:
      return []

  def _reads_back(self, e: dict) -> bool:
    try:
      path = os.path.join(self.dumps, e["code"])
      st = os.stat(path)
      return st.st_size == P.SIZE and _file_sha(path, st.st_size, st.st_mtime) == e["code_sha256"]
    except OSError:
      return False


_PATCH_CACHE: dict[str, tuple[float, int, dict]] = {}


def load_patches(dirs=PATCH_DIRS) -> list[tuple[str, dict]]:
  """Every readable patch in dirs. The daemon asks twice a second: a file is parsed again only when it changed."""
  out = []
  for d in dirs:
    if not os.path.isdir(d):
      continue
    try:
      names = sorted(os.listdir(d))
    except OSError:
      continue
    for n in names:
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
  _PATCHES[:] = out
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
    self.log_error: str | None = None
    try:
      self._f = open(log_path, "a") if log_path else None
    except OSError as e:
      self._f, self.log_error = None, str(e)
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
      try:
        self._f.write(f"{stamp} {msg}\n")
        self._f.flush()
        self.log_error = None         # the lines before it were still in the file's buffer
      except (OSError, ValueError) as e:
        if self.log_error is None:
          with self.lock:
            self.d["lines"] = (self.d["lines"] + [f"{stamp} the log cannot be written: {e}"])[-self.keep_lines:]
        self.log_error = str(e)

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
          if state == "run" and s["state"] != "run":
            s["at"] = time.monotonic()        # the page's bar moves inside a step too (view.progress)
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
      try:
        self._f.close()
      except OSError as e:
        self.log_error = str(e)
      self._f = None


NO_ENGINE = "no engine signal yet"      # a gate: ENGINE_DATA (engine speed and vehicle speed) not on the bus


class Ctx:
  """What an action needs. gates(min_mv) -> list of unmet conditions; standstill() -> None, "moving" or "absent", read
  from the car's bus as it is called (_stand); parked: the driver confirmed on the page that the car is parked with the
  engine off (asked only for a unit in its boot without ENGINE_DATA, _gates); confirm(summary) -> bool (blocks up
  the daemon answers True: the page slider was the confirmation); cancelled() -> bool; set_lock(bool) persists the angle-mode lockout."""

  def __init__(self, transport, store: Store, status: Status, patches: list, gates, confirm, cancelled, set_lock,
               clock_sleep=None, standstill=None, parked=False, was_locked=False):
    self.tr = transport
    self.store = store
    self.status = status
    self.patches = patches
    self.gates = gates
    self.confirm = confirm
    self.cancelled = cancelled
    self.set_lock = set_lock
    self.sleep = clock_sleep or transport.sleep
    self.standstill = standstill or (lambda: None)
    self.parked = parked
    self.was_locked = was_locked  # the angle lock as the operation found it
    self.in_boot = False          # what this operation's last identify() read, never the journal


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


def v6_pin() -> str | None:
  """The V6 image to write. None while V6 has placeholders, whatever is filled in: every way to a V6 image asks here or in v6_pinned."""
  return None if R.V6_PLACEHOLDERS else V6_RESULT_SHA256


def v6_pinned(sha: str | None) -> bool:
  """A V6 image this code names. The patch file's own checksum says only that the file is whole, not that it is ours."""
  return sha is not None and not R.V6_PLACEHOLDERS and sha in (V6_RESULT_SHA256, *V6_EARLIER_SHA256)


def usable_patch(patches, stock_sha: str, hardware: bool, held_sha: str | None = None,
                 rom: str | None = None, build: int | None = None, set_id: int | None = None):
  """The newest patch for this stock image (highest build): what Install and Update write. Test-only patches never
  go to a hardware transport, and a release not yet released (release.offered) is never offered. Two patches with the
  same newest build are refused. Never V6 unless the command named its ROM (rom "R"): then the one V6 image, for a unit it may
  go on (_v6_target: held_sha, the release the unit holds; set_id, its calibration set as this update read it), and never an older build in
  its place.
  build: V5.2, when the command named it: that one image, by its sha."""
  if build == V52_BUILD:
    cand = patch_by_result(patches, V52_RESULT_SHA256)
    if cand is None or cand[1]["stock_sha256"] != stock_sha or _build(cand[1]) != V52_BUILD or (hardware and cand[1]["test_only"]):
      return None, "V5.2 is not on this device"
    return cand, None
  if rom is not None:
    if rom != "R":
      return None, "V6 has only the raised ROM table (rom R)"
    if (why := R.v6_refusal(V6_RESULT_SHA256)) is not None:
      return None, why
    return _v6_target(patches, stock_sha, hardware, held_sha, set_id)
  cands = [(path, p) for path, p in patches if p["stock_sha256"] == stock_sha and not _v6(p) and R.offered(_build(p))]
  if hardware:
    cands = [(path, p) for path, p in cands if not p["test_only"] and _build(p) >= 0]      # one without a build is no release
  if not cands:
    return None, "no patch for this image"
  top = max(_build(p) for _, p in cands)
  newest = [c for c in cands if _build(c[1]) == top]
  if len(newest) != 1:
    return None, f"{len(newest)} patches for this image: keep one"
  return newest[0], None


def _v6_target(patches, stock_sha: str, hardware: bool, held_sha: str | None, set_id: int | None):
  """The pinned V6 image (V6_RESULT_SHA256) for this unit, else (None, why) (D17a A5). From V5.2 only (V6_BASE_SHA256), by its sha: a
  refusal at block 0x10000 then leaves V5.2, which steers; never from stock or another release. From an earlier V6 image
  too, a calibration correction (v6_change_outside). Only on a calibration set V6 raises (raised_set). Back to V5.2 is
  Restore stock, then Install."""
  held = patch_by_result(patches, held_sha)
  if held is None or not (_v6(held[1]) or held_sha == V6_BASE_SHA256):
    return None, f"V6 starts from {V6_BASE}: install {V6_BASE} first"
  if set_id not in R.V6_QUAL_SETS:
    return None, f"V6 is not offered for this car (assist set {set_id or 'not read'})"
  cand = patch_by_result(patches, v6_pin())
  if cand is None or cand[1]["stock_sha256"] != stock_sha or not _v6(cand[1]) or cand[1].get("rom") != "R" or \
     (hardware and cand[1]["test_only"]):
    return None, "the final V6 image is not on this device"
  return cand, None


def _newer(patches, cand: dict, held_sha: str | None) -> bool:
  """An update only ever goes to a higher build: a unit on a release not yet offered (release.V53_RELEASED) is never
  offered the older one as an update. Within V6 (one build) another image is a correction, asked for by rom: allowed."""
  held = patch_by_result(patches, held_sha)
  if held is not None and _v6(cand) and _build(cand) == _build(held[1]):
    return cand["result_sha256"] != held_sha
  return held is None or _build(cand) > _build(held[1])


def patch_by_result(patches, result_sha: str | None):
  return next(((path, p) for path, p in patches if p["result_sha256"] == result_sha), None) if result_sha else None


# ------------------------------------------------------------------ identity

def identify(ctx: Ctx, listen_s: float = 0.0) -> dict:
  """F188 (and F111 in the app, D100 in the boot) over UDS; optionally the angle image's 0x6B3 IDENT page."""
  out = _identify(ctx, listen_s)
  ctx.in_boot = sits_in_boot(out)
  return out


def sits_in_boot(ident: dict | None) -> bool:
  """Read from the unit: its boot, in the session a reset leaves (D100 = 1). The application does not run, so there is
  no assist to lose. False for the page's assumption after a cut (offers) and for a boot in a programming session."""
  return (ident or {}).get("where") == "boot" and (ident or {}).get("d100") == 1


def _identify(ctx: Ctx, listen_s: float) -> dict:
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
  is recognized by this unit's own journal (journal_image): a released image whose F188 the unit reports now. An IDENT
  that names no release of ours wins over the journal: others' images reuse our build numbers, with their own cal_id."""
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
      held = journal_image(ctx.store.journal(), ident.get("f188")) if ident.get("build") is None and not blocked_now(ctx.store, ident, ctx.patches) else None
      r = next((r for r in releases if held is not None and r.get("result_sha256") == held), None)
      if r is not None and r.get("result_f188") == ident.get("f188"):
        ident.update(recognized=True, recognized_by="journal", image=r.get("name"), result_sha256=r.get("result_sha256"),
                     build=r.get("build"), cal_id=r.get("cal_id"))
  return ident


def journal_image(j: dict | None, f188: str | None) -> str | None:
  """The image a modified application is, going by the journal: only one whose nine entries were all checked and that
  nothing was erased from since. None for a flash that never got that far."""
  j = j or {}
  phase = j.get("phase")
  if phase in ("releasing", "released"):
    return j.get("held_sha256") or j.get("source_sha256")
  if phase == "aborted before erase" and not j.get("erased_blocks"):
    return j.get("source_sha256")
  if phase == "done" and j.get("direction") != "restore":
    return j.get("target_sha256") if j.get("target_f188") == f188 else None
  return None


def needs_its_backup(root: str = ROOT) -> bool:
  """An EPS that this comma flashed does not hold its stock image, as far as the records say, and the only stock backup of it is
  here: an uninstall would delete it (the software page asks first)."""
  try:
    units = [d for d in os.listdir(root) if os.path.isfile(os.path.join(root, d, "journal.json"))]
  except OSError:
    return False
  for unit in units:
    store = Store(root, unit)
    j = store.journal() or {}
    restored = j.get("phase") == "done" and j.get("direction") == "restore"
    stock = not j or restored or journal_image(j, j.get("target_f188")) == STOCK_SHA256
    if not stock and store.restore_entry() is not None:
      return True
  return False


def trusted(identity: dict | None) -> bool:
  """A modified application the page may offer update or restore for: checked (verified) or recognized."""
  i = identity or {}
  return i.get("verified") is True or i.get("recognized") is True


KEY_NRCS = (0x35, 0x36, 0x37)


STORAGE_ERRNOS = (errno.ENOSPC, errno.EROFS, errno.EIO, errno.EDQUOT, errno.EACCES, errno.EPERM)


def reason_of(e: BaseException | None) -> str | None:
  """Why something stopped, from the exception itself or what caused it: "key" (the EPS refused a security key: each try
  costs an attempt), "programming" (it refused the programming session, conditions not correct), "storage" (the comma's
  disk took no write), or an Abort's own word."""
  while e is not None:
    if isinstance(e, Abort) and e.reason is not None:
      return e.reason
    if isinstance(e, U.NegativeResponse):
      return "key" if e.sid == 0x27 and e.nrc in KEY_NRCS else "programming" if e.sid == 0x10 and e.nrc == 0x22 else None
    if isinstance(e, OSError) and e.errno in STORAGE_ERRNOS:
      return "storage"
    e = e.__cause__
  return None


# ------------------------------------------------------------------ offers

def worn(store: Store) -> set[int]:
  """The kit's blocks that have reached its erase limit (the part guarantees 100)."""
  cycles = store.cycles()
  return {a for a, _ in KIT_BLOCKS if cycles.get(f"0x{a:05X}", 0) >= MAX_CYCLES}


def _worn_out(ctx: Ctx, blocks) -> None:
  """Before the journal and the first erase: a plan that needs a worn block is not begun."""
  at = sorted(worn(ctx.store) & {*blocks})
  if at:
    raise Abort(f"part {' and '.join(str(PART[a]) for a in at)} of the EPS has reached its erase limit ({MAX_CYCLES}): send the log", reason="worn")


def is_v6(patches, sha: str | None) -> bool:
  p = patch_by_result(patches, sha)
  return p is not None and _v6(p[1])


def v6_shas(patches) -> set[str]:
  return {s for s in result_shas(patches) if is_v6(patches, s)}


def counted(j: dict | None) -> set[str]:
  """The blocks whose refusals count for what the unit is offered: 0x10000 only while V6 is on it, or on its way there or back. A mark V5.3's
  kit carried along says nothing about an install or an update that never writes the block (V6 itself stays closed: start_problem)."""
  return KIT_NAMES if (j or {}).get(V6R.BEFORE) else KIT_NAMES - {V6R.BLOCK_10000}


_CHANGES: dict[tuple[str, int], dict[int, int]] = {}


def _changes(p: dict, block: tuple[int, int]) -> dict[int, int]:
  """What a patch makes of stock in one block: {address: byte}."""
  k = (p["result_sha256"], block[0])
  if k not in _CHANGES:
    at = [(int(a, 16), bytes.fromhex(d)) for a, d in p["runs"]]
    _CHANGES[k] = {a + i: x for a, d in at for i, x in enumerate(d) if block[0] <= a + i < block[1]}
  return _CHANGES[k]


def update_blocks(patches, held: str | None, new: str | None) -> set[int]:
  """What an update from one release to another erases: the blocks they differ in, by their patches of the same stock image, and
  0x50000 (always the first erase). Every block where one of them has no patch here."""
  p = {x["result_sha256"]: x for _, x in patches if x["stock_sha256"] == STOCK_SHA256}
  if held not in p or new not in p:
    return set(PART)
  return {b[0] for b in KIT_BLOCKS if b == V.GUARD or _changes(p[held], b) != _changes(p[new], b)}


def closed(j: dict | None) -> bool:
  """No Install or Update: a block refused twice since its last good erase. A block refused again without a change leaves
  the image that runs whole but for blocks this run erased, and the recovery puts those back (TestRefusedErase)."""
  marks = refusal_marks(j)
  return any(n >= 2 for a, n in marks.get("refused", {}).items() if a in counted(j)) if RETRY_MARKED else bool(marks.get("locked"))


def v6_on_page(identity: dict) -> bool:
  """Whether the page speaks of V6: the unit runs V5.2, and V6 is released (or the owner's file names the very image this software pins)."""
  return trusted(identity) and identity.get("result_sha256") == V6_BASE_SHA256 and R.v6_refusal(V6_RESULT_SHA256) is None


def v6_problem(held: str, store: Store, patches: list, hardware: bool) -> str | None:
  """What run_flash would refuse a V6 update for, as far as it is known without the EPS: a word for the page (view.V6_WHY), or None.
  Only the button: run_flash asks all of it again."""
  if store.restore_entry() is None:
    return "backup"
  if (why := V6R.old_record_problem(store) or V6R.memory_problem(store)) is not None:
    return "refused" if "refused" in why else "memory"
  if V6R.start_problem(store, held) is not None or closed(store.journal()):
    return "record"
  if worn(store) & update_blocks(patches, held, v6_pin()):
    return "worn"
  # a set the backups do not speak against (none on record is fine): the update reads the unit's own (raised_set)
  set_id = next((s for s in R.V6_QUAL_SETS if not _recorded_other(store, s) and not _read_other(store, s)), None)
  if set_id is None:
    return "set"
  return None if usable_patch(patches, STOCK_SHA256, hardware, held, "R", set_id=set_id)[0] is not None else "image"


def offers(identity: dict | None, store: Store, patches: list, hardware: bool, locked_out: bool = False) -> dict:
  """Which actions the page offers, and why the others are not. Pure: no CAN. locked_out: angle mode is locked."""
  out = {"backup": False, "flash": False, "update": False, "restore": False, "resume": False, "check": False, "why": {}}
  restore_e = store.restore_entry()
  out["no_dump"] = restore_e is None
  where = (identity or {}).get("where", "none")
  gone = worn(store)
  out["worn"] = sorted(gone)
  out["blocked"] = blocked_now(store, identity, patches)
  if where == "app":
    out["backup"] = True
  else:
    out["why"]["backup"] = "the EPS application must answer (CCP backup)"
  if where == "boot":
    # no journal and no text takes this button away: the nine CRCs decide, when it is pressed (recover)
    out["restore"] = restore_e is not None
    j = store.journal()
    out["no_finish"] = unfinished(j, patches) and not finishable(j, patches, hardware)
    out["resume"] = restore_e is not None and finishable(j, patches, hardware)
    if out["resume"] and gone:
      out["resume"] = not gone & (update_blocks(patches, j["source_sha256"], finish_target(j, patches, hardware)) if j["direction"] == "update"
                                  else set(PART))
    out["why"]["flash"] = "the unit is in its boot: only Finish or Restore"
    if restore_e is None:
      out["why"]["restore"] = out["why"]["resume"] = "no stock dump of this unit"
    return out
  if where != "app":
    out["why"]["flash"] = out["why"]["restore"] = "the EPS does not answer"
    out["recover"] = where == "none" and recoverable(store.journal()) and restore_e is not None
    return out
  if identity.get("modified"):
    out["restore"] = restore_e is not None and trusted(identity) and not gone
    j = store.journal()
    out["v6_hold"] = trusted(identity) and V6R.holds_angle(j, is_v6(patches, identity.get("result_sha256")))
    out["check"] = restore_e is not None and not out["v6_hold"] and (locked_out or not trusted(identity))
    out["restore_given_up"] = out["restore"] and out["v6_hold"] and V6R.restore_given_up(j)
    out["restore"] = out["restore"] and not out["restore_given_up"]
    # a comma that came from another car, or lost its records: the full read of a backup says what this unit runs
    out["backup_first"] = restore_e is None and (locked_out or not trusted(identity))
    if restore_e is None:
      out["why"]["restore"] = "no dump of this unit taken before it was modified"
    elif not out["restore"]:
      out["why"]["restore"] = "its nine entries do not equal a known patch result (read EPS checks them)"
    out["why"]["flash"] = "the EPS already runs a modified image"
    # update: a known older release -> the newest patch, built from the unit's own stock backup (never patch on patch)
    cand, why = usable_patch(patches, STOCK_SHA256, hardware)
    need = update_blocks(patches, identity.get("result_sha256"), cand[1]["result_sha256"] if cand else None)
    if gone & need:
      out["why"]["update"] = "a part has reached its erase limit"
    elif closed(store.journal()):
      out["why"]["update"] = "a block refused its erase: no update until a restore of stock erased and wrote it"
    elif not trusted(identity):
      out["why"]["update"] = "the EPS holds neither stock nor a known release"
    elif restore_e is None:
      out["why"]["update"] = "no verified stock backup of this unit"
    elif cand is None:
      out["why"]["update"] = why
    elif cand[1]["result_sha256"] == identity.get("result_sha256") or not _newer(patches, cand[1], identity.get("result_sha256")):
      out["why"]["update"] = "already the newest release"
    elif store.update_held(identity.get("result_sha256")):
      out["update_held"] = True
      out["why"]["update"] = "V5.2 was put on by command: update --build 0x15 lifts it"
    else:
      out["update"] = True
      out["update_erases"] = [f"0x{a:05X}" for a in sorted(need)]
      out["update_to"] = cand[1].get("build")
      out["patch"] = {k: cand[1].get(k) for k in ("name", "build", "cal_id", "result_sha256", "result_f188", "test_only")}
    if v6_on_page(identity) and not out["check"] and out["blocked"] is None:
      out["v6_why"] = v6_problem(identity["result_sha256"], store, patches, hardware)
      out["v6"] = out["v6_why"] is None
    return out
  if identity.get("f188") != STOCK_F188:
    # another application of this EPS: its number alone says that no image of ours is on it, so there is nothing to compare
    out["why"]["flash"] = out["why"]["restore"] = f"F188 {identity.get('f188')} is not {STOCK_F188}"
    return out
  out["check"] = locked_out and restore_e is not None
  out["why"]["restore"] = "the EPS runs its stock image"
  if restore_e is None:
    out["why"]["flash"] = "no stock dump of this unit: back up first"
  elif out["blocked"] is not None:
    # its number is stock's, but the last read was not: an install would stop before its first erase. A backup reads it anew
    out["why"]["flash"] = "the last read found another image than the stock one our releases are built on"
  elif gone:
    out["why"]["flash"] = "a part has reached its erase limit"
  elif closed(store.journal()):
    out["why"]["flash"] = "a block refused its erase: no install"
  else:
    cand, why = usable_patch(patches, STOCK_SHA256, hardware)
    if cand is None:
      out["why"]["flash"] = why
      out["no_release"] = True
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


def _gates(ctx: Ctx, min_mv: int) -> list[str]:
  """ctx.gates, less NO_ENGINE for a unit in its boot when the driver confirmed the car is parked with the engine off: no
  assist is left to lose, and a silent engine computer must not bar the way out. A frame that is there is obeyed."""
  bad = ctx.gates(min_mv)
  if NO_ENGINE in bad and ctx.parked and ctx.in_boot:
    bad = [g for g in bad if g != NO_ENGINE]
    ctx.status.line("no engine signal, the EPS is in its boot: the driver confirmed parked, engine off")
  return bad


def _check_gates(ctx: Ctx, min_mv: int) -> None:
  bad = _gates(ctx, min_mv)
  if bad == [NO_ENGINE] and ctx.parked:
    identify(ctx)                 # every other gate is met: is it in its boot, now?
    bad = _gates(ctx, min_mv)
  if bad:
    raise Abort("not now: " + "; ".join(bad), reason="gate", gates=bad)


def _stand(ctx: Ctx) -> None:
  """Right before the EPS leaves its application: the assist is off while its boot runs, and a car can roll with the
  engine off. Speed 0, in a frame that came after this was asked. For a unit in its boot a missing frame is the driver's
  word (_gates), a frame that says moving still stops it. Only before the first erase: after it, finishing is what helps."""
  problem = ctx.standstill()
  if problem == "absent" and ctx.parked and ctx.in_boot:
    ctx.status.line("no speed signal, the EPS is in its boot: the driver confirmed parked, engine off")
    return
  if problem == "moving":
    raise Abort("the car is moving: stop it, then try again", reason="moving")
  if problem is not None:
    raise Abort("no speed on the car's bus with the ignition on: not going on without it", reason="speed")


def _stand_first(ctx: Ctx, f):
  """f, asking _stand each time right before it enters programming."""
  enter = f.enter_programming

  def guarded():
    _stand(ctx)
    enter()
  f.enter_programming = guarded
  return f


def run_backup(ctx: Ctx) -> dict:
  st = ctx.status
  _check_gates(ctx, VOLTAGE_BACKUP_MV)
  ident = identify(ctx)
  st.set(identity=ident)
  if ident["where"] != "app":
    raise Abort("the EPS application does not answer: CCP backup needs it running", reason="silent")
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


def _two_reads(reads: list[int]) -> tuple[int | None, str]:
  if reads[0] != reads[1]:
    return None, f"two reads differ ({reads[0]}, {reads[1]})"
  if reads[0] not in R.V6_QUAL_SETS:
    return None, f"set {reads[0]} is not one V6 raises"
  return reads[0], ""


def read_set_twice(reader) -> tuple[list[int | None], str | None]:
  """(both reads, None) when they agree, else (them, why)."""
  first, why = read_assist_set(reader)
  if first is None:
    return [None, None], why
  again = read_assist_set(reader)[0]
  return [first, again], None if again == first else f"two reads differ ({first}, {again})"


def raised_set(ctx: Ctx) -> tuple[int | None, Abort | None]:
  """The unit's calibration set, read twice from its running application by every new V6 update, whatever a backup recorded: a backup
  older than the field has none, and one that has it says what was true then. (None, the refusal) unless both reads are valid and the
  same, the set is in release.V6_QUAL_SETS and no backup recorded another. The caller raises the refusal after the full compare, which
  locks angle steering on firmware we do not know, the likeliest reason for a set that does not read. Only Stop, or an application that
  does not answer, ends it here. Reads only, under the erase's own gates (engine off, VOLTAGE_ERASE_MV): a few dozen short frames, not a
  backup's ten minutes. Before the first programming session, so the application has settled since its start, and a unit that minds an
  ended CCP session says so there, with nothing erased."""
  st = ctx.status
  if identify(ctx)["where"] != "app":
    raise Abort("no V6 update: the EPS application does not answer, its assist set cannot be read", reason="silent")
  st.set(step="reading assist set")
  reader = C.CcpReader(ctx.tr, log=st.line, cancelled=ctx.cancelled)
  try:
    reader.connect()
    reads, why = read_set_twice(reader)
  except C.Cancelled:
    reads, why = [None, None], STOPPED
  except Exception as e:
    reads, why = [None, None], f"read failed: {e}"
  finally:
    ended = reader.disconnect()
  off = "" if ended else ". The read did not end cleanly: switch the ignition off, wait 10 s, switch it on, then try again"
  if off:
    st.line("CCP DISCONNECT not acknowledged: power the car fully off before driving")
    st.plain("Turn the car fully off before driving.")
  if why == STOPPED:
    raise Abort(STOPPED + off, reason="session" if off else None)
  if why is None:
    why = _two_reads(reads)[1] or _recorded_other(ctx.store, reads[0])
  why = why + off if why else off[2:]
  st.line(f"assist set read twice before the V6 update: {reads[0]}, {reads[1]}" + (f" ({why})" if why else ""))
  path = os.path.join(ctx.store.unit_dir, SET_READS)
  had = _read_json(path, [])
  try:
    _write_json(path, [*(had if isinstance(had, list) else []), {"ts": time.strftime("%Y%m%d-%H%M%S"), "sets": reads, "why": why or None}])
  except OSError as e:
    if not why:
      return None, Abort(f"the comma cannot save the assist set: {e}", reason="storage")
  if why:
    return None, Abort(f"no V6 update: assist set: {why}", reason="session" if off else "v6")
  return reads[0], None


def _read_other(store: Store, set_id: int) -> bool:
  """Whether the last V6 update read another set here, twice the same, and no backup has read one since: the page then stops
  offering V6 to a car it is not made for. The update itself never asks this, it reads the set anew."""
  reads = _read_json(os.path.join(store.unit_dir, SET_READS), [])
  last = reads[-1] if isinstance(reads, list) and reads and isinstance(reads[-1], dict) else {}
  sets = last.get("sets")
  if not (isinstance(sets, list) and len(sets) == 2 and isinstance(sets[0], int) and sets[0] == sets[1] != set_id):
    return False
  return not any(isinstance(e.get("assist_set"), int) and str(e.get("ts")) > str(last.get("ts")) for e in store.backups())


def _recorded_other(store: Store, set_id: int) -> str:
  """Why the newest backup that read a set speaks against this one, or ""."""
  for e in reversed(store.backups()):
    got = e["assist_sets"] if isinstance(e.get("assist_sets"), list) else [e.get("assist_set")]
    if any(isinstance(x, int) for x in got):
      other = [x for x in got if isinstance(x, int) and x != set_id]
      return f"it reads {set_id} now and the backup of {e.get('ts')} recorded {other[0]}: back up again" if other else ""
  return ""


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
    # read twice: V6 raises a set only when it read the same on two reads, and not against a backup's (raised_set)
    assist_sets, assist_why = read_set_twice(reader)
  except C.Cancelled:
    raise Abort(f"backup stopped (cancelled, or the battery fell below {VOLTAGE_BACKUP_FLOOR_MV / 1000:.1f} V)") from None
  assist_set = assist_sets[0] if assist_why is None else None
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
      proven = journal_image(ctx.store.journal(), ident["f188"])
      # one bad transfer costs a proven release nothing: the other read is that image, byte for byte. Anything else is angle
      # firmware without a read to trust
      doubt = bool(ident.get("modified")) and (proven is None or proven not in (sha256(c1), sha256(c2)))
      if doubt:
        st.line("angle firmware, and neither read is the image the journal names: angle mode locked")
        ctx.set_lock(True)
        ctx.store.set_blocked({"why": "reads", "crcs": {}, "images": images_key(ctx.patches), "where": "app", "f188": ident["f188"]})
      st.plain("The two reads differ: no backup saved.")
      raise Abort("the two code passes differ: dumps kept, nothing recorded as a backup", reason="reads" if doubt else None)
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
  # two equal reads, and no image of ours: whose it is cannot be told. Angle firmware, or what may be, is locked, before the disk
  # is asked for anything
  angle = lock_unknown(ctx, ident, img=c1) if kind == "unknown image" else False
  if is_v6(ctx.patches, code_sha):
    V6R.add_readback(ctx.store, entry)
    st.line(f"a read of V6, kept in {V6R.READBACKS}, not in the backup list: sha256 {code_sha}")
  else:
    ctx.store.add_backup(entry)
  if code_ok and (kind == "patch result" or (kind == "stock" and ctx.store.journal() is not None)):
    _proven(ctx, code_sha, ident["f188"], kind)
  elif code_ok and kind == "stock":
    ctx.set_lock(False)           # a lock from another car, on a unit this comma never flashed
    ctx.store.set_blocked(None)
  else:
    # a stock version we do not know, whole, on a unit this comma has no journal of: a lock that is on came from another car
    free = not angle and code_ok and re.fullmatch(STOCK_NUMBER, ident["f188"] or "") is not None and not ctx.store.any_journal()
    if free and ctx.was_locked:
      st.line("a stock version, never flashed here: the angle lock came from another car, cleared")
      ctx.set_lock(False)
    why = "part" if code_ok and ident.get("modified") else "unlisted" if angle or (ctx.was_locked and not free) else "other"
    ctx.store.set_blocked({"why": why, "crcs": {}, "images": images_key(ctx.patches), "where": "app", "f188": ident["f188"]})
  st.step("stock", "done" if kind == "stock" and code_ok else "fail")
  msg = f"backup done: code {kind} ({code_sha[:16]}), checks {'pass' if code_ok else 'FAIL: ' + ', '.join(bad)}"
  st.line(msg)
  st.line(f"copy {ctx.store.dumps} off the device and keep it")
  st.plain("Backup saved." if code_ok else "Backup saved, but its checks fail.")
  st.plain("Copy /data/eps_flash off the device.")
  return entry


def lock_unknown(ctx: Ctx, ident: dict, img: bytes | None = None, outside: str | None = "unknown", sign: str | None = None) -> bool:
  """The one place that decides on the angle lock after a full read of the firmware that is no image we know: Check, Back up, the
  compare before a restore or an update, and the end checks of a flash and a release. Locks when the EPS is or may be angle
  firmware: a "+" part number, its bytes (img: every byte was read), our stock with other blocks (outside None: nine CRCs), what we just
  wrote (sign), or its page on the bus. Never otherwise: the lock stops all of openpilot's steering."""
  sign = sign or ("its part number" if ident.get("modified") else may_be_angle(img, ctx.patches) if img is not None else
                  "our stock with other blocks" if outside is None else None) or ("the angle page" if _sends_angle(ctx) else None)
  if sign:
    ctx.status.line(f"unknown image, angle mode locked: {sign}")
    ctx.set_lock(True)
  return bool(sign)


def caves() -> tuple[tuple[tuple[int, int], ...], tuple[int, ...]]:
  """Where our code is (blank in stock), and the words elsewhere that lead there. Written out, not taken from the patches: V6's also
  changes tables and calibration over stock's own bytes, and those say nothing about an unknown stock version."""
  return B1.CAVE, B1.HOOKS


def may_be_angle(img: bytes, patches) -> str | None:
  """Why an image we do not know may steer by angle, from its bytes, or None. The angle lock stops all of openpilot's steering, so a
  stock version we do not know must not get it for a backup its owner made: it has no "+", no cave and no way into one, and differs
  from our stock everywhere."""
  where, words = caves()
  if img[V.SEP_AT] == ord("+") and img[V.SEP_AT - 1] == 0xE2:
    return "its part number"
  if any(img[lo:hi].strip(b"\xff") for lo, hi in where):
    return "code where stock is blank"
  if any(lo <= int.from_bytes(img[a:a + 4], "big") < hi for a in words for lo, hi in where):
    return "a call into blank flash"
  if sha256(img[:0x30000]) == STOCK_REST_SHA256 and sha256(img) != STOCK_SHA256:
    return "our stock with changed blocks"
  return None


def _sends_angle(ctx: Ctx) -> bool:
  """The angle image's own page on the bus. A parked EPS does not send it: only ever one more reason to lock."""
  return identify(ctx, 1.0).get("build") is not None


def _low_battery(ctx: Ctx) -> bool:
  return bool(ctx.gates(VOLTAGE_BACKUP_FLOOR_MV, voltage_only=True))


# ------------------------------------------------------------------ flash / restore / resume

def _flasher(ctx: Ctx, on_event=None):
  """The kit's flasher, with its erase counts in the Store. The count is written before the erase is sent: if the disk
  refuses the first one nothing is erased, later ones are kept in memory (_UNSAVED) and the flash goes on."""
  f = U.EpsFlasher(ctx.tr, log_sink=None, manifest_path=None, max_cycles=MAX_CYCLES,
                   on_event=on_event or (lambda kind, **kw: ctx.status.line(kw["msg"]) if kind == "log" else None))
  if on_event is None:
    return f                      # it reads, it never erases
  f.seen, read = {}, f.range_crc

  def range_crc(a, b):
    crc = read(a, b)
    if (a, b) in V.MEM_TABLE:
      f.seen[(a, b)] = crc        # _unfit
    return crc
  f.range_crc = range_crc
  # _worn_out stops at the limit before the first erase; the one over it is for the guard driver's erase of 0x50000
  f.max_cycles = MAX_CYCLES + 1
  f.cycles = {int(a, 16): n for a, n in ctx.store.cycles().items()}
  if ctx.store.counter_lost():
    ctx.status.line(f"the erase counter file cannot be read; from the logs and the journal: {ctx.store.cycles() or 'unknown, counting from 0'}")
  count = f.count_erase

  def counted(a):
    count(a)
    err = ctx.store.set_cycles(f.cycles)
    if err is not None and not on_event.begun and not ctx.store.writable():
      _UNSAVED.pop(ctx.store.cycles_path, None)         # not sent, not counted
      raise Abort(f"the comma's storage takes no more files ({err})", reason="storage")
    if err is not None:
      ctx.status.line(f"erase count of 0x{a:05X} (#{f.cycles[a]}) not saved: {err}; kept until the disk takes it")
    on_event.begun = True
    ctx.status.set(erased=True)   # the erase is sent next, by FF00 or by the guard driver's start: from here any error is fatal
  f.count_erase = counted
  return f



def v6_change_outside(old: dict, new: dict, src: bytes, tgt: bytes) -> str | None:
  """Why an update to V6 writes bytes it may not (D17 K12), else None. V5.2 -> V6 may differ from its source only inside
  V6_BASE_RANGES and in exactly V6_BASE_BLOCKS, a correction (V6 -> V6) only inside V6_CAL_RANGES; no other pair is an
  update."""
  if _v6(old) and _v6(new):
    allowed = V6_CAL_RANGES
  elif old.get("result_sha256") == V6_BASE_SHA256 and _v6(new):
    allowed = V6_BASE_RANGES
    blocks = tuple(a for a in range(0, len(src), 0x10000) if src[a:a + 0x10000] != tgt[a:a + 0x10000])
    if blocks != V6_BASE_BLOCKS:
      return "a V6 change in blocks " + ", ".join(f"0x{a:05X}" for a in blocks) + f", not those {V6_BASE} -> V6 writes: refusing"
  else:
    return f"a V6 change {old.get('name')} -> {new.get('name')} is not an update"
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


def plan_images(ctx: Ctx, direction: str, old_sha: str | None = None, target_sha: str | None = None,
                rom: str | None = None, build: int | None = None, set_id: int | None = None) -> tuple[bytes, bytes, str]:
  """(source, target, what) for direction 'flash' (stock dump -> patched), 'restore' (patched -> own dump) or
  'update' (old release -> newest release, both built from the own stock dump; old_sha names the old release). target_sha: the V6
  image a resumed update was writing, used as it is. rom, set_id: V6, when the command asked for it (usable_patch)."""
  own = ctx.store.restore_entry()
  if own is None:
    raise Abort("no dump of this unit: back up first", reason="backup")
  own_img = ctx.store.read_dump(own)
  hw = getattr(ctx.tr, "hardware", True)
  if direction == "update":
    old = patch_by_result(ctx.patches, old_sha)
    if old is None:
      raise Abort("the EPS holds neither stock nor a known release: no update", reason="unknown")
    if target_sha is not None:
      cand, why = patch_by_result(ctx.patches, target_sha), "the image this update was writing is no longer on the device"
    else:
      cand, why = usable_patch(ctx.patches, STOCK_SHA256, hw, old_sha, rom, set_id=set_id)
    if cand is None:
      raise Abort(why, reason="no_release")
    if cand[1]["result_sha256"] == old_sha or not _newer(ctx.patches, cand[1], old_sha):
      raise Abort("the EPS already holds the newest release", reason="changed")
    try:
      src, tgt = P.apply(old[1], own_img), P.apply(cand[1], own_img)
    except P.PatchError as e:
      raise Abort(str(e)) from e
    # not again for a resume (target_sha): the update was checked when it started, and a unit in its boot must not be left there
    # because a kit update moved these ranges in between
    if target_sha is None and _v6(cand[1]) and (why := v6_change_outside(old[1], cand[1], src, tgt)) is not None:
      raise Abort(why, reason="image")
    return src, tgt, f"update {os.path.basename(old[0])} -> {os.path.basename(cand[0])}"
  if direction == "flash":
    cand, why = usable_patch(ctx.patches, STOCK_SHA256, hw, build=build)
    if cand is None:
      raise Abort(why, reason="no_release")
    path, p = cand
    try:
      tgt = P.apply(p, own_img)
    except P.PatchError as e:
      raise Abort(str(e)) from e
    return own_img, tgt, os.path.basename(path)
  # restore: the unit holds a patch result (or a mix of it and stock). The source names the image whose blocks are outside the
  # rewritten ones; every patch changes only 0x30000-0x5FFFF, so any of them does, and without one the dump itself.
  cands = [(path, p) for path, p in ctx.patches if p["stock_sha256"] == own["code_sha256"]]
  j = ctx.store.journal() or {}
  cands.sort(key=lambda c: c[1]["result_sha256"] != (old_sha or j.get("target_sha256")))
  try:
    src = P.apply(cands[0][1], own_img) if cands else own_img
  except P.PatchError:
    src = own_img
  return src, own_img, "own dump " + own["ts"]


def run_flash(ctx: Ctx, direction: str, resume: bool = False, recovered: bool = False, dump_blocks: list[int] | None = None,
              rom: str | None = None, window=None, build: int | None = None) -> dict:
  """dump_blocks: from recover(), the blocks the own dump goes back into; which image was there does not matter then. rom: V6,
  when the command asked for it (usable_patch). window: recovery of a unit that answers nothing (recover_and_resume): a call that
  catches the boot's start-up window across an ignition cycle; it runs after everything is built and checked, right before the
  flasher, so the boot's 5 s session timer is not spent on the device's own work."""
  st = ctx.status
  if direction not in ("flash", "restore", "update"):
    raise Abort(direction)
  if rom is not None and v6_pin() is None:
    raise Abort("this software has no released V6 image yet: nothing changed", reason="v6")
  _check_gates(ctx, VOLTAGE_ERASE_MV)
  if build is not None and (direction, build) not in COMMANDED:
    raise Abort(f"no EPS image for build 0x{build:02X} with {direction}", reason="image")
  if (resume or recovered) and direction == "flash" and (ctx.store.journal() or {}).get(BY_COMMAND):
    build = V52_BUILD                     # its own cut install: finished with what it was writing
  st.steps(flash_steps(direction))
  old_sha = set_id = refused = None
  marks = refusal_marks(ctx.store.journal(), ctx.patches)
  if closed(ctx.store.journal()) and direction != "restore":
    raise Abort("a part of the EPS refused its erase: no install or update until a restore of stock wrote it", reason="refused")
  # no frame before a usable backup exists: Install, Update and Restore all start from this unit's own dump
  own = ctx.store.restore_entry()
  if own is None:
    raise Abort("no dump of this unit: back up first", reason="backup")
  if direction in ("flash", "update") and rom is None and not (resume or recovered):
    # V5.3 does not steer while the EPS reads the car's assist set word as invalid: a warning in the log, never a refusal.
    # V6 reads the set itself and refuses (raised_set)
    cand = usable_patch(ctx.patches, STOCK_SHA256, getattr(ctx.tr, "hardware", True))[0]
    warning = v53_set_warning(ctx.store, cand[1] if cand else None)
    if warning is not None:
      st.line(f"warning: {warning}")
  if (resume or recovered) and direction != "restore" and not finishable(ctx.store.journal(), ctx.patches, getattr(ctx.tr, "hardware", True)):
    raise Abort("no unfinished install of ours to finish", reason="finish")
  if direction in ("update", "restore"):
    st.step("held", "run")
    j0 = known_part(ctx.store.journal(), ctx.patches)
    if resume or recovered:
      # resuming an update rebuilds its old release; restoring after any stop rebuilds what was being written
      # (a restore's own source names that)
      old_sha = j0.get("source_sha256") if direction == "update" or j0.get("direction") == "restore" else j0.get("target_sha256")
    else:
      if rom is not None:
        if (why := R.v6_refusal(V6_RESULT_SHA256)) is not None:
          raise Abort(why, reason="no_release")
        set_id, refused = raised_set(ctx)
      # which release the unit holds: all nine entries against each known release (F188 alone is never trusted)
      held = identify_full(ctx)
      _not_ours(ctx, held)
      if held["where"] != "app" or held.get("verified") is not True:
        raise Abort("the EPS holds neither stock nor a known release: not touching it",
                    reason=blocked_now(ctx.store, held, ctx.patches) or ("unknown" if held.get("read") else "changed"))
      if refused is not None:
        raise refused
      old_sha = held.get("result_sha256")
      if direction == "update" and rom is None and build is None and ctx.store.update_held(old_sha):
        raise Abort("V5.2 was put on by command: its update needs update --build 0x15", reason="held")
    st.step("held", "done")
  st.step("backup", "run")
  if dump_blocks is None:
    going_to = (ctx.store.journal() or {}).get("target_sha256") if (resume or recovered) and direction == "update" else None
    src, tgt, what = plan_images(ctx, direction, old_sha, going_to if is_v6(ctx.patches, going_to) else None, rom, build, set_id)
  else:
    src = tgt = ctx.store.read_dump(own)
    what = "own dump " + own["ts"]
  image_guard(ctx, tgt, ctx.store.read_dump(own))
  to_v6 = is_v6(ctx.patches, sha256(tgt))
  if to_v6 and not (resume or recovered):
    held_sha = sha256(src)
    why = V6R.start_problem(ctx.store, held_sha) if held_sha in {V6_BASE_SHA256, *v6_shas(ctx.patches)} else f"V6 starts from {V6_BASE}"
    if why is not None:
      raise Abort("no V6 update: " + why, reason="v6")
    V6R.create_memory(ctx.store)
  elif to_v6 and (ctx.store.journal() or {}).get("target_sha256") != sha256(tgt):
    raise Abort("no unfinished V6 update to finish", reason="finish")       # a resume accepts what differs: only for its own cut flash
  st.step("backup", "done")
  st.step("image", "run")
  ident = identify(ctx)
  st.set(identity=ident)
  if ident["where"] == "boot":
    resume, recovered, window = True, False, None     # it answers in its boot: no window needed
  elif ident["where"] == "app":
    if resume or window is not None:
      raise Abort("the EPS application is running: nothing to resume", reason="changed")
    if direction == "flash" and ident["f188"] != STOCK_F188:
      raise Abort(f"the EPS reports {ident['f188']}, not {STOCK_F188}", reason="changed")
    if direction == "update" and not ident.get("modified"):
      raise Abort("the EPS reports its stock F188: install, not update", reason="changed")
    if direction == "restore" and not ident.get("modified"):
      raise Abort("the EPS reports its stock F188: nothing to restore", reason="changed")
  elif not recovered:
    raise Abort("the EPS does not answer", reason="silent")
  if resume and not recovered and ident.get("d100") not in (1, None):
    raise Abort("the EPS is still in an earlier programming session: switch the ignition off, wait 10 s, " +
                "switch it on again, then try again", reason="session")
  allow_resume = resume or direction == "restore"
  kit = dump_blocks or ([a for a, _ in V5_BLOCKS] if src == tgt else None)
  blocks = [a for a, _ in V.plan(src, tgt, blocks=kit)[0]]
  _worn_out(ctx, blocks)
  app_vbf = V.build_app_vbf(src, tgt, blocks=kit)
  drv, guard = drivers()
  tgt_pn = V.part_number(tgt)
  st.step("image", "done")
  st.step("unlock", "run")
  seen = V6R.evidence(ctx.store, v6_shas(ctx.patches), V6_BASE_SHA256) if resume else None
  j = {"direction": direction, "what": what, "source_sha256": sha256(src) if dump_blocks is None else old_sha, "target_sha256": sha256(tgt),
       "target_f188": tgt_pn, "phase": "started", "resume": resume, "ts": time.strftime("%Y%m%d-%H%M%S"),
       "prior_sha256": prior_sha(known_part(ctx.store.journal(), ctx.patches)) if resume else sha256(src), **marks,
       **V6R.fields(ctx.store.journal(), to_v6 or is_v6(ctx.patches, old_sha), V6_BASE_SHA256, resume, seen),
       **({} if resume else V6R.clean(ctx.store, sha256(src)))}
  if direction == "flash" and build == V52_BUILD:
    j[BY_COMMAND] = True                  # and the hold, before any frame that erases
    _write_json(os.path.join(ctx.store.unit_dir, HOLD_UPDATE), {"build": build, "ts": j["ts"]})
  if resume:
    j["open"] = known_part(ctx.store.journal(), ctx.patches).get("open") or []
  if (why := ctx.store.set_journal(j)) is not None:
    st.line(f"the journal's file cannot be used ({why}): going on with the journal in memory")
  ctx.set_lock(True)
  st.plain("Checking the EPS before erasing.")
  st.set(step="pre-flight", plan={"direction": direction, "what": what, "to": tgt_pn,
                                  "blocks": [f"0x{a:05X}" for a in blocks]})

  on_event = _on_event(ctx, j, direction)

  def confirm(plan):
    on_event.planned(plan)
    bad = _gates(ctx, VOLTAGE_ERASE_MV)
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

  f = _stand_first(ctx, _flasher(ctx, on_event)) if window is None else _flasher(ctx, on_event)
  if window is not None:
    _stand(ctx)                           # before the window: nothing may wait between it and the flasher's first request
    _catch_window(ctx, window, app_vbf, drv, guard, src)
  _run_flasher(ctx, f, j, lambda: f.flash(app_vbf, drv, src, src, allow_resume=allow_resume, confirm=confirm,
                                          guard_driver_vbf=guard, recovered=recovered), src, blocks)
  j = _finish(ctx, f, j, tgt, tgt_pn)
  if direction == "update" and build is not None:
    ctx.store.lift_hold()
  return j


COMMANDED = (("flash", V52_BUILD), ("update", V53_BUILD))      # what a command may name by its build


def label_problems(p: dict | None, img: bytes) -> list[str]:
  """What a patch says about its image, against the image: a build at all, the CAL_ID in the bytes, and a pair of the two that openpilot or
  the list of releases knows. The build itself stands only in the image's code, at no fixed place: the CAL_ID tells what can be told.
  Not seen: V5.3's code with V5.2's calibration, named V5.2 (older than V6; V6's code is told by block1.v6_code)."""
  if p is None or _build(p) < 0:
    return ["its patch names no build"]
  cal, pair = B1.cal_id_of(img), (_build(p), p.get("cal_id"))
  if cal != pair[1]:
    return [f"its patch says CAL_ID {pair[1]}, the image has {cal}"]
  if pair not in A.FIRMWARES and pair not in {(r.get("build"), r.get("cal_id")) for r in load_releases()}:
    return [f"nothing here knows build 0x{pair[0]:02X} with CAL_ID 0x{cal:04X}"]
  return []


def image_guard(ctx: Ctx, tgt: bytes, own_img: bytes, repair: bool = False) -> None:
  """Before any frame that can lead to an erase: what is wrong with the image about to be written, by its bytes, whatever its file is
  called. An image with our code must say so in its F188 (openpilot tells an angle EPS by it); a V6 image is a pinned one, on every
  way here, and passes block1.problems(). V6 is told by its patch, by block 0x10000, which only V6 changes, or by its code (block1.v6_code): one
  with stock's limits under another build's name is a V6 image too. It answers V6_F188 and no
  other image does: under the angle image's number openpilot could steer it by torque.
  repair: the image was on this unit before, and no newer rule may leave the unit in its boot."""
  if tgt == own_img:
    return
  bad = B1.unnamed(tgt)
  v6 = is_v6(ctx.patches, sha256(tgt)) or tgt[slice(*B1.BLOCK1)] != own_img[slice(*B1.BLOCK1)] or B1.v6_code(tgt)
  if not bad and (V.part_number(tgt) == V6_F188) != v6:
    bad.append(f"it answers F188 {V.part_number(tgt)}, " + (f"V6 has {V6_F188}" if v6 else "which only V6 has"))
  if v6 and not v6_pinned(sha256(tgt)):
    bad.append(f"a V6 image this software does not name ({sha256(tgt)[:12]})")
  if is_v6(ctx.patches, sha256(tgt)) and not repair:
    bad += B1.problems(tgt, own_img)
  if getattr(ctx.tr, "hardware", True) and not repair:
    p = patch_by_result(ctx.patches, sha256(tgt))
    bad += label_problems(p[1] if p else None, tgt)
  if bad:
    ctx.status.line("image refused before any erase: " + "; ".join(bad))
    ctx.status.plain("The new firmware failed its checks: nothing changed.")
    raise Abort("the image failed its checks, nothing erased: " + "; ".join(bad), reason="image")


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
  st = ctx.status
  prog = {"erase": 0, "write": 0, "cur": None, "n_erase": 3, "n_write": 3, "erasing": False, "parts": len(V5_BLOCKS)}

  def planned(plan):
    """Called from confirm(): the real number of erases and writes, before the first erase."""
    prog.update(n_erase=len(plan.erase), n_write=len(plan.vbf.blocks), parts=len(KIT_BLOCKS if OTHER_BLOCK in plan.erase else V5_BLOCKS))
    st.resize_steps(flash_steps(direction, prog["n_erase"], prog["n_write"]))

  def note():
    """The journal: a disk that refuses it stops the run only before the first erase (on_event.begun)."""
    if not on_event.begun:
      ctx.store.set_journal(j)
      return
    err = ctx.store.keep_journal(j)
    if err is not None:
      st.line(f"journal not saved: {err}; kept until the disk takes it")

  def on_event(kind, **kw):
    if kind == "log":
      st.line(kw["msg"])
    elif kind == "erase_count":
      j["erasing"] = f"0x{kw['block']:05X}"       # also the erase the guard driver's start does
      j["open"] = sorted({*(j.get("open") or []), j["erasing"]})
      V6R.announce(j, j["erasing"])
      j["cycles"] = {**(j.get("cycles") or {}), j["erasing"]: kw["n"]}
      note()              # before the erase is sent: a cut must leave its name
      st.block(kw["block"], cycles=kw["n"])
    elif kind == "erase":
      if not prog["erasing"]:
        prog["erasing"] = True
        st.step("check", "done")
      prog["erase"] += 1
      st.step(f"erase{prog['erase']}", "run")
      st.line(f"boot marker rewrite #{ctx.store.count_marker()}")
      st.set(step=f"erasing 0x{kw['block']:05X}")
      st.block(kw["block"], state="erasing")
      if kw["block"] in PART:
        st.plain(f"Erasing part {PART[kw['block']]} of {prog['parts']}.")
    elif kind == "erased":
      st.step(f"erase{prog['erase']}", "done")
      st.block(kw["block"], state="erased")
      j["phase"] = "erased"
      j.pop("erasing", None)
      note()
    elif kind == "download" and kw["block"] == V.DRIVER_ADDR:
      j.pop("erasing", None)                      # a driver load: its start may fail without any erase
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
      if ok:
        j["open"] = [a for a in j.get("open") or [] if a != f"0x{kw['block']:05X}"]
        note()
      st.step(f"write{prog['write']}", "done")
      st.step(f"verify{prog['write']}", "done" if ok else "fail")
      if ok and prog["write"] >= prog["n_write"]:
        st.step("whole", "run")
      if kw["block"] in PART:
        st.plain(f"Part {PART[kw['block']]} of {prog['parts']} " + ("written and checked." if ok else "failed its check."))
  on_event.planned = planned
  on_event.begun = False
  on_event.open_before = tuple(j.get("open") or ())
  on_event.named_before = tuple(j.get("erased_blocks") or ())
  return on_event


def _refused_erase(e, f, j: dict) -> str | None:
  """The block whose erase the driver refused: NRC 0x72 to 31 01 FF00 (any driver error: a lock bit, a timeout, cells
  not blank), or NRC 0x22 to the start of the guard driver, which erases 0x50000. None for any other stop."""
  if f.erased and V6R.refused_answer(e, f.driver_role, j):
    return j["erasing"]
  if not (isinstance(e, U.NegativeResponse) and e.sid == 0x31 and f.erased):
    return None
  return j.get("erasing") if e.nrc == {None: 0x22, "guard": None}.get(f.driver_role, 0x72) else None


def _outside(got: dict, own: bytes) -> str | None:
  """What the nine CRCs of one session say about the parts this kit never writes. None: they are the dump's, and whatever our three
  blocks hold can be rewritten. "part": only 0x10000 differs, which newer versions write too; "unknown": another project's."""
  want = image_crcs(own)
  bad = [e[0] for e in V.MEM_TABLE if e not in KIT_BLOCKS and got[e] != want[e]]
  return None if not bad else "part" if bad == [0x10000] else "unknown"


def _block(ctx: Ctx, why: str, got: dict, ident: dict) -> None:
  """A press that wrote nothing: why, for the page (blocked_now)."""
  ctx.status.plain({"part": NEWER, "unknown": FOREIGN, "unlisted": UNLISTED, "other": OTHER}.get(
    why, "A part of the EPS has reached its erase limit. Send the log."))
  ctx.store.set_blocked({"why": why, "crcs": {f"0x{a:05X}": c for (a, _), c in got.items()}, "images": images_key(ctx.patches),
                         "where": ident["where"], "f188": ident.get("f188")})


def _unfit(f, src: bytes, blocks: list[int], resume: bool) -> str | None:
  """Why the flash's own pre-flight stopped, by the nine CRCs it read: _outside's words, "finish" (a kit block this plan leaves
  alone holds something else: a restore writes it too) or "content" (a running unit is not the image its F188 names)."""
  if len(f.seen) < len(V.MEM_TABLE):
    return None
  want = image_crcs(src)
  if (why := _outside(f.seen, src)) is not None:
    return why
  bad = [e[0] for e in KIT_BLOCKS if f.seen[e] != want[e]]
  return "finish" if any(a not in blocks for a in bad) else "content" if bad and not resume else None


def _run_flasher(ctx: Ctx, f, j: dict, fn, src: bytes, blocks: list[int]) -> None:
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
    named = (j.get("erased_blocks") or [] if erased else f.on_event.named_before) if j.get(V6R.BEFORE) else []
    j["erased_blocks"] = sorted({f"0x{a:05X}" for a in f.erased_session} | {*named})
    reason, gates = reason_of(e), getattr(e, "gates", None)
    if not erased:
      j["open"] = list(f.on_event.open_before)
      j.pop("erasing", None)
      reason = reason or _unfit(f, src, blocks, j.get("resume") is True or j.get("direction") == "restore")
      if reason in ("part", "unknown"):
        _block(ctx, reason, f.seen, {"where": "boot" if j.get("resume") else "app", "f188": BOOT_F188 if j.get("resume") else V.part_number(src)})
      elif reason == "finish":
        j["no_resume"] = True
    block = _refused_erase(e, f, j)
    lock = None
    if block is not None:
      lock = j["lock_refusal"] = "first" if int(block, 16) == V.GUARD[0] else "later"
      if block not in f.on_event.open_before:
        j["open"] = [a for a in j.get("open") or [] if a != block]        # refused, not begun
      if j.get(V6R.BEFORE) and (lost := V6R.remember(ctx.store, j, block, err)) is not None:
        st.line(f"refusal not saved in {V6R.MEMORY}: {lost}")
      n = j.setdefault("refused", {})[block] = j.get("refused", {}).get(block, 0) + 1
      if j.get("repair") and n >= MAX_REFUSALS:
        j["stuck"] = [block]                # the recovery had no image without it
    if (failed := ctx.store.keep_journal(j)) is not None:
      st.line(f"journal not saved: {failed}; kept until the disk takes it")
  if not erased:
    # no "Writ": after S3 (5 s without requests) the boot restarts the unchanged application
    ctx.sleep(6.0)
    back = identify(ctx)
    st.set(identity=back)
    if back["where"] == "app":
      ctx.set_lock(ctx.was_locked)          # nothing was proven either: a lock that was on stays
    raise Abort(f"stopped, nothing erased: {err}", reason=reason, gates=gates)
  if lock == "first":
    raise Abort(f"FATAL: {err}. The driver refused the FIRST erase (0x50000: locked, or the erase failed), and the " +
                f"boot has set \"Writ\". {POWER_CYCLE} and restore stock.", fatal=True)
  if lock == "later":
    raise Abort(f"FATAL: {err}. The driver refused the erase of {block} after {', '.join(j['erased_blocks'])} had been " +
                f"erased (locked, or the erase failed). {POWER_CYCLE} and restore stock.", fatal=True)
  raise Abort(f"FATAL: stopped after an erase: {err}. {POWER_CYCLE} and finish or restore.", fatal=True)


def _finish(ctx: Ctx, f, j: dict, tgt: bytes, tgt_pn: str) -> dict:
  """After the last 0304 / 11 01: the application must report tgt_pn AND all nine entries must equal tgt
  (F188 alone is never trusted). Only then the journal is done and the lock cleared."""
  st = ctx.status
  j["phase"] = "written"
  save = ctx.store.keep_journal       # the EPS is written: nothing the disk does may end this
  j.pop("open", None)
  if j.get("refused"):
    # erased, written, and all nine entries read back right (EpsFlasher.flash): the only proof that clears a refusal
    j["refused"] = {a: n for a, n in j["refused"].items() if int(a, 16) not in f.erased_session}
    j["locked"] = still_locked(j)
  save(j)
  ctx.store.count_marker()          # cleared before the restart
  st.step("whole", "done")
  st.step("restart", "run")
  st.set(step="waiting for the application")
  ok = f.check_after(tgt_pn, wait_s=30.0)
  back = identify(ctx)
  st.set(identity=back)
  if not (ok and back["where"] == "app" and back["f188"] == tgt_pn):
    j["phase"] = "written, application not confirmed"
    save(j)
    raise Abort(f"written, but the application did not report {tgt_pn}: angle mode stays locked", fatal=True)
  st.plain("The EPS restarted.")
  st.step("restart", "done")
  st.step("final", "run")
  st.set(step="CRC of all nine entries against the target")
  if not _may_read_again(ctx):
    return j
  bad = verify_image(ctx, tgt, "target")
  if bad:
    lock_unknown(ctx, back, sign="written by this kit, and not what was written")
    j["phase"] = "written, entries differ"
    save(j)
    raise Abort(f"the application reports {tgt_pn} but {', '.join(bad)} differ from the target: angle mode stays " +
                "locked; send the log", fatal=True)
  j["phase"] = "done"
  hold = V6R.settled(ctx.store, j, is_v6(ctx.patches, sha256(tgt)))
  save(j)
  ctx.set_lock(hold)
  back = identify(ctx)
  st.set(identity={**back, "verified": True})
  st.line(f"done: the EPS application reports {tgt_pn} and all nine entries equal the target")
  st.plain({"restore": "All checks match the backup.", "repair_old": "All checks match the angle firmware."}.get(
    j.get("direction"), "All checks match the new firmware."))
  st.step("final", "done")
  return j


def _may_read_again(ctx: Ctx) -> bool:
  """The EPS runs again, and the check at the end would stop the assist once more: not in a car that rolls or whose speed
  is not known. Every entry was read back before the restart, so the work is done; the angle lock waits for check_running."""
  problem = ctx.standstill()
  if problem is None:
    return True
  ctx.status.line(f"no second read of the EPS ({problem}): angle mode stays locked until the check")
  ctx.status.plain("The EPS runs. One check is left, with the car parked.")
  return False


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
  f = _flasher(ctx)
  where, _ = f.identify()
  if where != "app" and f.read_did(0xD100) != b"\x01":
    raise Abort("the boot is still in an earlier programming session: power-cycle first (nothing erased)",
                fatal=True, reason="session")
  _stand(ctx)              # before the try: its end restarts the EPS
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
  own = ctx.store.restore_entry()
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
    targets = expected_targets(ctx)
    # one read for all of them: each programming session stops the assist for a few seconds and costs a key
    got = {e: g for e, (g, _) in crc_entries(ctx, targets[0][1]).items()} if targets else {}
    ident["read"] = bool(got)
    if got:
      ident["crcs"], ident["outside"] = got, _outside(got, ctx.store.read_dump(ctx.store.restore_entry()))
    for name, img, p in targets:
      if image_crcs(img) == got:
        ctx.status.line(f"all nine entries equal the {name}")
        meta = {**p, **{k: v for k, v in rel.get(p["result_sha256"], {}).items() if v is not None}}
        ident.update(verified=True, image=name, result_sha256=p["result_sha256"])
        for k in ("build", "cal_id"):
          if meta.get(k) is not None:
            ident[k] = meta[k]
        break
    back = identify(ctx)
    ident["where"] = back["where"]
  return ident


NEWER = "This EPS holds a part this version cannot write. If a newer version started this flash, put that version back."
NEWER_OPEN = "A newer version left its own flash open here. Put that version back to finish it."
UNLISTED = "This EPS runs firmware we do not know: openpilot will not steer with it. Send us the log."
OTHER = "This EPS runs a stock version we do not know: no release fits it. Send us the log."
FOREIGN = "This EPS runs another project's firmware. Restore stock with that project's software first, then come back."


def images_key(patches) -> str:
  return sha256(",".join(sorted(result_shas(patches))).encode())[:16]


def blocked_now(store: Store, identity: dict | None, patches) -> str | None:
  """Why the last press wrote nothing, while it still holds: the same known images, and the unit as it was then. Only text: the button
  stays, and a press reads the CRCs again."""
  b, i = store.blocked(), identity or {}
  same = b is not None and b.get("images") == images_key(patches) and b.get("where") == i.get("where") and b.get("f188") == i.get("f188")
  return b["why"] if same else None


def _proven(ctx: Ctx, sha: str, f188: str | None, name: str) -> None:
  """The application is this image, read whole (nine CRCs, or every byte in a backup): the journal and the lock follow."""
  j0, v6 = ctx.store.journal(), is_v6(ctx.patches, sha)
  j = {"direction": "check", "what": "check: " + name, "source_sha256": sha, "target_sha256": sha,
       "target_f188": f188, "phase": "done", "ts": time.strftime("%Y%m%d-%H%M%S"),
       **refusal_marks(j0, ctx.patches), **V6R.fields(j0, v6, V6_BASE_SHA256), **V6R.clean(ctx.store, sha)}
  if V6R.holds_angle(j0, v6) or (v6 and V6R.hold_lost(ctx.store, j0)):
    j[V6R.HOLD] = True
  hold = V6R.settled(ctx.store, j, v6)
  ctx.store.keep_journal(j)
  ctx.store.set_blocked(None)
  ctx.set_lock(hold)


def _not_ours(ctx: Ctx, ident: dict) -> None:
  """All nine entries of a running unit read, and equal to no release and no dump. Locked, whoever's journal it is, when the EPS is or
  may be angle firmware: a "+" part number, our stock with other blocks, or its page on the bus. Any other unit (a stock version we do
  not know) keeps the lock as it was. The journal stays as it is; the page says what was found."""
  if ident["where"] == "app" and ident.get("read") and not ident["verified"]:
    plus = ident.get("modified")
    angle = lock_unknown(ctx, ident, outside=ident["outside"])
    foreign = ctx.store.journal() is not None and not ours(ctx.store.journal(), ctx.patches)
    why = ident["outside"] or ("part" if foreign else "unknown")
    _block(ctx, why if plus else "unlisted" if angle or ctx.was_locked else "other", ident["crcs"], ident)


def check_running(ctx: Ctx) -> dict:
  """An application whose image or whose angle lock is in doubt: all nine CRCs against every release for this unit (its
  own dump for a stock F188: a restore whose end was cut), then the journal and the lock say what was proven. Nothing is
  erased and "Writ" is not touched, so a power cut on the way starts the same application again; the assist is off for
  the seconds the boot runs, and one key is sent."""
  _check_gates(ctx, VOLTAGE_ERASE_MV)
  st = ctx.status
  st.steps([("check", "Check EPS"), ("restart", "Restart EPS")])
  st.step("check", "run")
  ident = identify_full(ctx)
  if ident["where"] == "app" and not ident.get("modified"):
    own = ctx.store.restore_entry()
    if own is None:
      raise Abort("no dump of this unit to check against", reason="backup")
    img = ctx.store.read_dump(own)
    got = {e: g for e, (g, _) in crc_entries(ctx, img).items()}
    ident.update(verified=got == image_crcs(img), read=True, image="own dump", result_sha256=own["code_sha256"], crcs=got,
                 outside=_outside(got, img))
    ident["where"] = identify(ctx)["where"]
  st.set(identity={k: v for k, v in ident.items() if k != "crcs"})
  if ident["where"] != "app":
    raise Abort("the EPS did not answer after the check: switch the ignition off and on, then read it again", reason="session")
  st.step("check", "done")
  st.step("restart", "done")
  _not_ours(ctx, ident)
  if not ident.get("read"):
    raise Abort("no stock dump of this unit, so no known release can be compared: nothing done", reason="backup")
  if not ident["verified"]:
    raise Abort("the EPS holds no known release", reason=blocked_now(ctx.store, ident, ctx.patches) or "unknown")
  sha = ident["result_sha256"]
  _proven(ctx, sha, ident["f188"], ident["image"])
  st.plain("The EPS holds a known release.")
  return ident


# ------------------------------------------------------------------ recovery after a refused erase

def refusal(j: dict | None) -> str | None:
  """"first" (0x50000) or "later" while a refused erase holds the unit in its boot, else None. It stays through the
  repair's own journal, so a repair that was cut is repaired again: a resume would erase the refused block. (A repair
  journal from before 2026-12-21 names no refusal, only the blocks it rewrote.)"""
  j = j or {}
  return j.get("lock_refusal") or ("later" if j.get("repair") else None)


def known_part(j: dict | None, patches) -> dict:
  """The journal, or of one that is not ours only what it says about our three blocks: refusals, blocks begun and not finished,
  erase counts, and the ignition a refusal was in. What ran, what was written and how far it got are that kit's words."""
  if j is None or ours(j, patches):
    return j or {}
  out = {k: j[k] for k in ("refused", "cycles", "refused_on", "newer_open") if k in j}
  begun = [a for a in [*(j.get("open") or []), j.get("erasing")] if isinstance(a, str)]
  begun += [V6R.BLOCK_10000] if V6R.BLOCK_10000 in (j.get("erased_blocks") or []) else []      # named before its erase, never proven since
  out["open"] = sorted(a for a in begun if a in KIT_NAMES)
  if j.get("lock_refusal") == "first" and "0x50000" not in (out.get("refused") or {}):
    out["refused"] = {**(out.get("refused") or {}), "0x50000": 1}      # a refusal without a count: the first erase is always 0x50000
  mine = KIT_NAMES & {*(out.get("refused") or {})}
  if mine:
    out["lock_refusal"] = "first" if mine == {"0x50000"} else "later"
  # begun and not known to be finished: equal CRCs do not prove a block that was cut half-way, and this kit cannot rewrite it
  far = {a for a in (*begun, *(j.get("erased_blocks") or [])) if isinstance(a, str) and re.fullmatch(r"0x[0-9A-F]{5}", a)} - KIT_NAMES
  if far:
    out["newer_open"] = sorted(far)
  return out


def prior_sha(j: dict | None) -> str | None:
  """The image that ran before the first erase, from the journal of a stopped run. Journals from before 2026-12-21 do
  not carry it: their source is that image, except after a restore from the boot (its source is what was being written)."""
  j = j or {}
  if j.get("phase") == "done":
    return j.get("target_sha256")
  if j.get("held_sha256"):
    return j["held_sha256"]               # released: that image ran
  if "prior_sha256" in j:
    return j["prior_sha256"]
  d = j.get("direction")
  if d in ("flash", "update") or (d == "restore" and not j.get("resume")):
    return j.get("source_sha256")
  return j.get("target_sha256") if d == "repair_old" else None


def known_images(ctx: Ctx, own: dict, stock_img: bytes) -> dict[str, tuple[str, bytes, int]]:
  """{sha256: (name, image, build)}: the unit's own dump (build -1), then every release for it, the newest first. Of V6 only what
  this code pins: a repair writes what it finds here."""
  out = {own["code_sha256"]: ("own dump " + own["ts"], stock_img, -1)}
  for path, p in sorted(ctx.patches, key=lambda c: -_build(c[1])):
    if p["stock_sha256"] == own["code_sha256"] and (not _v6(p) or v6_pinned(p["result_sha256"])):
      try:
        out.setdefault(p["result_sha256"], (os.path.basename(path), P.apply(p, stock_img), _build(p)))
      except P.PatchError:
        continue
  return out


def refused_blocks(j: dict, images: dict) -> dict[int, int]:
  """{block: refusals}. A journal from before 2026-12-21 has no count: one refusal, of the first block in the erase
  order that did not take its erase, and of every block an old repair left alone."""
  if "refused" in j:
    return {int(a, 16): n for a, n in j["refused"].items() if a in KIT_NAMES}
  redo = [int(a, 16) for a in j.get("repair") or []]
  out = {a: 1 for a, _ in V5_BLOCKS if redo and a not in redo}
  if j.get("lock_refusal") == "first":
    out[V.GUARD[0]] = 1
  elif j.get("lock_refusal"):
    src, tgt = images.get(j.get("source_sha256")), images.get(j.get("target_sha256"))
    plan = redo or ([a for a, b in KIT_BLOCKS if src[1][a:b] != tgt[1][a:b]] if src and tgt else [a for a, _ in V5_BLOCKS])
    took = {int(a, 16) for a in j.get("erased_blocks") or []}
    out.update(dict.fromkeys([a for a in sorted(plan) if a != V.GUARD[0] and a not in took][:1], 1))
  return out


def still_locked(j: dict) -> bool:
  """A block after 0x50000 refused its last erase: no install or update until it was erased, written and checked."""
  return any(a in KIT_NAMES and int(a, 16) != V.GUARD[0] for a in j.get("refused") or {})


def refusal_marks(j: dict | None, patches=None) -> dict:
  """What a new journal keeps of the old one's marks. Those on blocks this kit never writes go along unchanged for the kit that
  does; nothing here looks at them."""
  j = known_part(j, _PATCHES if patches is None else patches)
  far = {a: n for a, n in (j.get("refused") or {}).items() if a not in KIT_NAMES}
  marks = {"refused": {**{f"0x{a:05X}": n for a, n in sorted(refused_blocks(j, {}).items())}, **far}}
  if j.get("newer_open"):
    marks["newer_open"] = j["newer_open"]
  marks["locked"] = still_locked(marks) or (bool(j.get("locked")) and "refused" not in j)
  return marks if marks["refused"] or marks["locked"] or "newer_open" in marks else {}


def image_crcs(img: bytes) -> dict:
  return {e: V.crc16(V.to_file_form(e[0], img[e[0]:e[1]])) for e in V.MEM_TABLE}


class Pick(NamedTuple):
  sha: str
  changed: list          # the entries to rewrite
  refusals: int          # of the blocks that needs erased


def pick_image(got: dict, images: dict[str, tuple[dict, int]], named: list, refused: dict[int, int],
               weak=frozenset(), no_write=frozenset(), last=frozenset()) -> Pick | None:
  """The image to complete, by CRC only. Pure. None: no image fits.
  got: {entry: the unit's CRC}; images: {sha: (its CRCs, build)}; named: the shas the journal names, the own dump first,
  None among them when it lost the release that ran; weak: blocks to rewrite even where they read right; no_write: images
  that may only be released (test-only ones, on hardware); last: images completed only where every other one needs more
  refused blocks erased (V6, D17f f2). Nothing to rewrite: the unit holds that image whole.
  An image counts when the journal names it (the driver started it, or it ran), or when a block only it has shows that
  the unit held it. Only where the journal lost what ran, an offered release that shares a block with the unit does too.
  The first of: held whole; the fewest refusals of the blocks to erase; not one of `last`; named or held, else the lowest build that shares
  and that openpilot still drives, else the lowest that shares; the fewest intact blocks erased; the order given."""
  holds = {e: {s for s, (crcs, _) in images.items() if crcs[e] == got[e]} for e in KIT_BLOCKS}
  order = [s for s in dict.fromkeys(named) if s in images]
  best = None
  for sha in order + [s for s in images if s not in order]:
    crcs, build = images[sha]
    changed = [e for e in KIT_BLOCKS if got[e] != crcs[e] or e[0] in weak]
    if any(got[e] != crcs[e] for e in got if e not in KIT_BLOCKS) or (changed and sha in no_write):
      continue
    if sha in order or not changed or any(holds[e] == {sha} for e in V5_BLOCKS):
      guess = (False, 0)
    elif None in named and R.offered(build) and any(sha in holds[e] for e in V5_BLOCKS):
      guess = (build not in A.BUILDS, build)
    else:
      continue
    refusals = sum(refused.get(a, 0) for a, _ in ({*changed, V.GUARD} if changed else ()))
    intact = sum(bool(holds[e]) and e[0] not in weak for e in changed if e != V.GUARD)
    cost = (bool(changed), refusals, sha in last, guess, intact)
    if best is None or cost < best[0]:
      best = (cost, Pick(sha, changed, refusals))
  return best[1] if best else None


def _release(ctx: Ctx, j: dict, sha: str, img: bytes, name: str) -> dict:
  """All nine entries equal img: clear "Writ" without an erase (review L5) and let the unit start it."""
  st = ctx.status
  j.update(phase="releasing", held_sha256=sha)      # the image starts by itself: a comma that dies now must know it
  ctx.store.keep_journal(j)
  st.resize_steps([("check", "Check EPS"), ("restart", "Restart EPS"), ("final", "Check firmware")])
  st.plain("Nothing is damaged: starting the EPS as it is.")
  ctx.store.count_marker()
  f = _flasher(ctx)
  try:
    f.release_writ_unchanged(drivers()[0], img)
  except U.FlashError as e:
    raise Abort(f"not released: {e}", fatal=True) from e
  st.step("check", "done")
  st.step("restart", "run")
  ctx.sleep(3.0)
  back = identify(ctx)
  st.set(identity=back)
  st.step("restart", "done" if back["where"] == "app" else "fail")
  if back["where"] != "app" or back.get("f188") != V.part_number(img):
    raise Abort(f"released, but the EPS reports {back.get('f188')} ({back['where']})")
  if back.get("modified") and not _may_read_again(ctx):
    return j
  if back.get("modified") and verify_image(ctx, img, name):
    lock_unknown(ctx, back, sign="released by this kit, and not that image")
    raise Abort(f"released, but its entries differ from {name}: angle mode stays locked; send the log")
  j["phase"] = "released"
  j.pop("open", None)
  hold = V6R.settled(ctx.store, j, is_v6(ctx.patches, sha))
  ctx.store.keep_journal(j)
  st.step("final", "done")
  ctx.set_lock(hold)
  st.set(identity={**identify(ctx), "verified": True, "result_sha256": sha})
  return j


def recover(ctx: Ctx, recovered: bool = False) -> dict:
  """Restore stock on a unit in its boot, whatever left it there. Reads the CRC of all nine entries in one session and writes
  nothing before those have decided (the header says what)."""
  _check_gates(ctx, VOLTAGE_ERASE_MV)
  st = ctx.status
  ident = identify(ctx)
  st.set(identity=ident)
  if ident["where"] != "boot":
    raise Abort("the EPS is not in its boot", reason="silent" if ident["where"] == "none" else "changed")
  own = ctx.store.restore_entry()
  if own is None:
    raise Abort("no stock dump of this unit", reason="backup")
  stock_img = ctx.store.read_dump(own)
  j0 = known_part(ctx.store.journal(), ctx.patches)
  images = known_images(ctx, own, stock_img)
  refused, prior = refused_blocks(j0, images), prior_sha(j0)
  # what later journals must still know, whatever stops this recovery
  keep = {**refusal_marks(j0, ctx.patches), "prior_sha256": prior, "open": j0.get("open") or []}
  if refusal(j0):
    far = {a: n for a, n in (keep.get("refused") or {}).items() if a not in KIT_NAMES}
    keep.update(lock_refusal=refusal(j0), refused={**{f"0x{a:05X}": n for a, n in sorted(refused.items())}, **far})
    keep["locked"] = still_locked(keep)
  st.steps([("check", "Check EPS")])
  st.step("check", "run")
  st.plain("Checking what the EPS still holds.")
  try:
    got = {e: g for e, (g, _) in crc_entries(ctx, stock_img).items()}
  except U.FlashError as e:               # a timeout or a refusal on the way: no decision on part of an answer
    raise Abort(f"the CRCs could not be read: {e}", reason=reason_of(e) or "read") from e
  if (why := _outside(got, stock_img)) is not None:
    ctx.set_lock(True)
    _block(ctx, why, got, ident)
    raise Abort("a part this kit never writes is not the dump's: nothing written", reason=why)
  v6 = frozenset(v6_shas(ctx.patches))
  way = V6R.fields(j0, V6R.names_v6(j0, v6), V6_BASE_SHA256, resume=True, seen=V6R.evidence(ctx.store, v6, V6_BASE_SHA256))
  keep |= way
  gone = worn(ctx.store)
  # a block cut half-way is written again even where it reads right, but not where no erase is left: then it is released
  whole = got == image_crcs(stock_img) and (gone or not keep["open"])
  if not refusal(j0) and not whole:
    if gone:
      ctx.set_lock(True)
      _block(ctx, "worn", got, ident)
      _worn_out(ctx, PART)
    ctx.store.set_blocked(None)
    # 0x10000 only where it is not the dump's, or a flash of it was begun
    far = got[OTHER_BLOCK] != image_crcs(stock_img)[OTHER_BLOCK] or V6R.BLOCK_10000 in {*keep["open"], *(way.get(V6R.ERASED) or [])}
    return run_flash(ctx, "restore", resume=True, recovered=recovered, dump_blocks=[a for a, _ in (KIT_BLOCKS if far else V5_BLOCKS)])
  named = [own["code_sha256"], prior, *([way[V6R.BEFORE]] if way else [])]
  if not (j0.get("direction") == "restore" and prior is None):      # an old resumed restore's source is a guess
    named += [j0.get("source_sha256"), j0.get("target_sha256")]
  test_only = {p["result_sha256"] for _, p in ctx.patches if p["test_only"]} if getattr(ctx.tr, "hardware", True) else ()
  crcs = {s: (image_crcs(img), build) for s, (_, img, build) in images.items()}
  weak = {int(a, 16) for a in keep["open"]} - {*refused}
  refused_or_worn = {**refused, **{a: refused.get(a, 0) + 1000 for a in gone}}       # the last to be asked for again
  pick = pick_image(got, crcs, named, refused_or_worn, no_write=test_only, last=v6)
  if weak:
    # a block cut half-way is rewritten even where it reads right, unless that costs a refused block or the only image
    sure = pick_image(got, crcs, named, refused_or_worn, weak, test_only, v6)
    if sure is not None and sure.refusals <= pick.refusals:
      pick = sure
    st.line(f"cut half-way: {', '.join(keep['open'])}; " + ("rewriting" if pick is sure else "it reads right and stays"))
  assert pick is not None                 # the own dump always counts, and its other parts are the unit's
  sha, changed, _ = pick
  name, dump, _ = images[sha]
  if changed:
    image_guard(ctx, dump, stock_img, repair=True)
  if changed and gone & {a for a, _ in {*changed, V.GUARD}}:
    ctx.set_lock(True)
    _block(ctx, "worn", got, ident)
    _worn_out(ctx, [a for a, _ in {*changed, V.GUARD}])
  ctx.store.set_blocked(None)
  if not changed:
    return _release(ctx, {k: v for k, v in j0.items() if k != "stuck"} | keep, sha, dump, name)
  st.plain("Rewriting the damaged parts from the backup." if dump is stock_img else
           "Rewriting the damaged parts of the angle firmware.")
  st.line(f"rewriting from {name}: " + ", ".join(f"0x{a:05X}" for a, _ in changed) + " (0x50000 always)")
  again = {f"0x{a:05X}": refused[a] for a, _ in {*changed, V.GUARD} if a in refused}
  if again:
    st.line("no image without erasing a refused block again; refusals so far: " + json.dumps(again))
  app_vbf = V.build_app_vbf(dump, dump, blocks=[a for a, _ in changed])
  drv, guard = drivers()
  tgt_pn = V.part_number(dump)
  j = {"direction": "restore" if dump is stock_img else "repair_old", "what": "repair from " + name,
       "source_sha256": sha256(dump), "target_sha256": sha256(dump), "target_f188": tgt_pn, "phase": "started",
       "resume": True, "repair": [f"0x{a:05X}" for a, _ in changed], "ts": time.strftime("%Y%m%d-%H%M%S"), "lock_refusal": "later", **keep}
  if (why := ctx.store.set_journal(j)) is not None:
    st.line(f"the journal's file cannot be used ({why}): going on with the journal in memory")
  ctx.set_lock(True)
  st.steps(flash_steps("restore"))
  for k in ("held", "backup", "image"):
    st.step(k, "done")
  st.step("unlock", "run")
  on_event = _on_event(ctx, j, "restore")

  def confirm(plan):
    on_event.planned(plan)
    bad = _gates(ctx, VOLTAGE_ERASE_MV)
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
  f = _stand_first(ctx, _flasher(ctx, on_event))
  _run_flasher(ctx, f, j, lambda: f.flash(app_vbf, drv, dump, dump, allow_resume=True, confirm=confirm,
                                          guard_driver_vbf=guard, recovered=recovered), dump, [a for a, _ in {*changed, V.GUARD}])
  return _finish(ctx, f, j, dump, tgt_pn)


def recoverable(j: dict | None) -> bool:
  """A flash, update or restore of ours that did not end: if the unit then answers nothing (its application hangs or resets itself,
  e.g. a bad seal), it is recovered through the boot's start-up window. A refused erase leaves it answering in its boot."""
  j = j or {}
  return j.get("direction") in ("flash", "update", "restore", "repair_old") and not j.get("lock_refusal") and \
    j.get("phase") not in (None, "done", "released", "aborted before erase")


def recover_and_resume(ctx: Ctx, window_s: float = 60.0) -> dict:
  """The unit answers nothing after one of our flashes (recoverable): everything is built and checked first, then 02 10 02 is sent
  every 2 ms while the driver switches the ignition off and on, until the boot answers from its start-up window; then the own
  dump goes back into the kit's blocks. The flasher's pre-flight reads the nine CRCs and stops if another part differs."""
  j = ctx.store.journal() or {}
  v6 = bool(j.get(V6R.BEFORE)) or any(is_v6(ctx.patches, j.get(k)) for k in V6R.SHAS)
  return run_flash(ctx, "restore", resume=True, recovered=True, dump_blocks=[a for a, _ in (KIT_BLOCKS if v6 else V5_BLOCKS)],
                   window=lambda: U.recover(ctx.tr, timeout_s=window_s, log_sink=ctx.status.line))
