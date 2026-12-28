"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What V6 adds to the kit's record of refused erases (D17f, D17g). The record is the journal, as for every release; session.py
calls these. Nothing here changes a flash between stock and the releases before V6.

1. start_problem: V6 starts over a release only from a journal with a good origin and no mark, over stock only where no flash was left
   unfinished, and always with an intact MEMORY.
2. MEMORY (v6_refusals.json): every refused erase on V6's way, in a file only added to. A refusal of block 0x10000 in it
   closes V6 on this unit. Another kit's journal cannot lose it, and the erase counts give away a lost file.
3. refused_answer: on the way to V6 and back every negative answer to an erase is a refusal, not only the driver's 0x72.
4. restore_given_up: a unit on V6 whose block 0x10000 refused twice is not offered Restore stock on the page any more.
After a refusal the unit ends on V6 only when no other image needs as few refused blocks (session.pick_image, `last`), with what V6
was written over always a candidate (BEFORE: stock, or a release from before V6), and angle mode then stays locked (HOLD).
On V6's way the journal names each block in erased_blocks before its erase is sent, and keeps the name until the unit runs a
proven image: a comma that dies at any moment leaves a journal that names every block that may have changed.
"""
import json
import os
import re
import time

BLOCK_10000 = "0x10000"          # the block no release before V6 writes: only going to V6 and back erases it
MEMORY, READBACKS = "v6_refusals.json", "v6_readbacks.json"
BEFORE, HOLD, CLEAN, ERASED = "before_v6_sha256", "v6_hold", "clean_before", "erased_blocks"
SHAS = ("source_sha256", "target_sha256", "prior_sha256", "held_sha256")
GIVE_UP = 2


# ------------------------------------------------------------------ the files

def _write(path: str, obj) -> None:
  with open(path + ".tmp", "w") as f:
    json.dump(obj, f, indent=1)
    f.flush()
    os.fsync(f.fileno())
  os.replace(path + ".tmp", path)


def _read(path: str):
  """The file's content; None when there is none; raises ValueError when it cannot be read."""
  try:
    with open(path) as f:
      return json.load(f)
  except FileNotFoundError:
    return None
  except OSError as e:
    raise ValueError(str(e)) from e


def memory(store) -> list[dict] | None:
  """MEMORY's entries, or None without the file. ValueError when it is not a list of entries that name their block."""
  path = os.path.join(store.unit_dir, MEMORY)
  got = _read(path)
  if got is None and not os.path.exists(path):
    return None
  if not (isinstance(got, list) and all(isinstance(e, dict) and isinstance(e.get("block"), str) for e in got)):
    raise ValueError("not a list of refusals")
  return got


def create_memory(store) -> None:
  """Before a V6 update's journal: a disk that refuses the file stops the update with nothing erased (OSError)."""
  if memory(store) is None:
    _write(os.path.join(store.unit_dir, MEMORY), [])


def first_erase(store, blocks) -> str | None:
  """Before a flash that erases block 0x10000 for the first time on this unit, V6's or not (a restore puts that block back too when it is
  not stock's): without the file, memory_problem would take the erase count for a lost record and close V6 for good. No reason to stop a
  restore: returns why it could not."""
  try:
    if int(BLOCK_10000, 16) in blocks and not store.cycles().get(BLOCK_10000, 0):
      create_memory(store)
  except (OSError, ValueError) as e:
    return str(e) or type(e).__name__
  return None


def remember(store, j: dict, block: str, answer: str) -> str | None:
  """Adds a refusal, before the journal says it. Returns why it could not. An unreadable file stays as it is: it closes V6."""
  try:
    had = memory(store) or []
    _write(os.path.join(store.unit_dir, MEMORY), [*had, {
      "block": block, "answer": answer, "direction": j.get("direction"), "image": j.get("target_sha256"), "ts": time.strftime("%Y%m%d-%H%M%S")}])
  except (OSError, ValueError) as e:
    return str(e) or type(e).__name__
  return None


def add_readback(store, entry: dict) -> None:
  """A backup read of a unit that runs V6: a record, never in the backup list, where an older kit would take it for an image it
  knows and Restore stock for this unit's own."""
  path = os.path.join(store.unit_dir, READBACKS)
  try:
    had = _read(path)
  except ValueError:
    had = None
  _write(path, [*(had if isinstance(had, list) else []), entry])


# ------------------------------------------------------------------ line 1: may V6 start

def stock_mark(j) -> bool:
  """The journal, any kit's, names block 0x10000 as refused, and MEMORY may not know it."""
  return isinstance(j, dict) and BLOCK_10000 in [*(j.get("refused") or []), *(j.get("stuck") or [])]


def origin_problem(j, held: str | None, stock: bool = False) -> str | None:
  """Whether journal j vouches for `held`, the image the unit runs: the flash that wrote it finished without a refusal, by any
  kit; or this kit checked it, read it or stopped before an erase, over a journal that vouched for it (CLEAN).
  stock: the unit runs its stock image. No flash has to vouch for that, so only one left unfinished stands in the way, or a refusal of
  block 0x10000 (one of another block may be tried again, as for every install: session.closed)."""
  if stock:
    j = j if isinstance(j, dict) else {}
    if stock_mark(j):
      return "block 0x10000 of this EPS refused an erase before"
    ended = j.get("phase") in ("done", "released")            # read whole since (a release leaves the name of a refused erase)
    return "the last flash did not end" if not ended and (j.get("open") or j.get("erasing") or j.get(ERASED)) else None
  if not isinstance(j, dict):
    return "the journal of this EPS is missing or not readable"
  if held is None:
    return "it is not known what the EPS holds"
  if j.get("refused") or j.get("locked"):
    return "a block of this EPS refused its last erase"
  d, phase = j.get("direction"), j.get("phase")
  if j.get("open") or j.get("erasing") or (phase != "done" and j.get(ERASED)):
    return "the last flash did not end"
  if d in ("flash", "update") and phase == "done" and j.get("target_sha256") == held:
    return None
  vouched = (phase == "done" and d in ("check", "backup") and j.get("target_sha256") == held) or \
    (phase == "aborted before erase" and j.get("source_sha256") == held)
  if vouched and j.get(CLEAN) is True:
    return None
  return "no finished install of what the EPS holds is on record: restore stock, then install V6"


def memory_problem(store) -> str | None:
  try:
    m = memory(store)
  except ValueError:
    return f"{MEMORY} cannot be read"
  if m is None:
    return f"block 0x10000 was erased before and {MEMORY} is gone" if store.cycles().get(BLOCK_10000, 0) else None
  if any(e["block"] == BLOCK_10000 for e in m):
    return "block 0x10000 of this EPS refused an erase before: no V6 on it again"
  return None


def old_record_problem(store) -> str | None:
  """locks.json, the record of V6's first kit: anything in it is a mark."""
  try:
    old = _read(os.path.join(store.unit_dir, "locks.json"))
  except ValueError:
    old = True
  return "an earlier flash recorded a refused erase (locks.json)" if old else None


def journal(store):
  """The journal as it is on the disk, None when missing or unreadable."""
  try:
    return _read(store.journal_path)
  except ValueError:
    return None


def start_problem(store, held: str | None, stock: bool = False) -> str | None:
  """Why V6 may not be written on this unit, or None. held: the sha of the image it runs; stock: that is its stock image."""
  return old_record_problem(store) or memory_problem(store) or origin_problem(journal(store), held, stock)


def clean(store, held: str | None) -> dict:
  """For the journal that is about to replace the present one."""
  return {CLEAN: True} if origin_problem(journal(store), held) is None else {}


# ------------------------------------------------------------------ evidence from a journal an older kit put aside

def names_v6(j: dict, v6_shas) -> bool:
  return any(isinstance(j.get(k), str) and j[k] in v6_shas for k in SHAS)


def is_v6s(j, v6_shas) -> bool:
  return isinstance(j, dict) and bool(j.get(BEFORE) or j.get(HOLD) or names_v6(j, v6_shas))


def tidy(j: dict, base_sha: str | None) -> dict:
  """A journal's V6 fields with the types this module relies on. An odd BEFORE still says that V6 was involved: base_sha."""
  out = dict(j)
  if out.get(BEFORE) and not (isinstance(out[BEFORE], str) and re.fullmatch(r"[0-9a-f]{64}", out[BEFORE])):
    out[BEFORE] = base_sha
  for k in ("open", ERASED):
    out[k] = [a for a in out[k] if isinstance(a, str)] if isinstance(out.get(k), list) else []
  if "cycles" in out:
    c = out["cycles"]
    out["cycles"] = {a: n for a, n in c.items() if isinstance(n, int)} if isinstance(c, dict) else None
  return out


def evidence(store, v6_shas, base_sha: str | None) -> dict:
  """V6's journal as an older kit kept it (journal.foreign.<n>.json, the newest that is V6's), or {}: for a journal that is
  missing or theirs. It only says what may be on the unit; which image it holds is for the CRCs. One from an earlier flash
  says nothing: it is taken only while the journal beside it finished no flash and no block was erased since it was kept (its
  copy of the counts; one without counts only while that journal erased nothing)."""
  now = store.journal() or {}
  if is_v6s(now, v6_shas) or now.get("phase") in ("done", "released"):
    return {}
  names = [(int(m.group(1)), n) for n in os.listdir(store.unit_dir) if (m := re.fullmatch(r"journal\.foreign\.(\d+)\.json", n))]
  for _, n in sorted(names, reverse=True):
    try:
      f = _read(os.path.join(store.unit_dir, n))
    except ValueError:
      continue
    if not is_v6s(f, v6_shas):
      continue
    f = tidy(f, base_sha)
    counts = f.get("cycles")
    if isinstance(counts, dict):
      return f if all(counts.get(a, 0) >= k for a, k in store.cycles().items()) else {}
    return f if not now or now.get("phase") == "aborted before erase" else {}
  return {}


# ------------------------------------------------------------------ what the journals keep

def fields(j0: dict | None, v6_involved: bool, base_sha: str, resume: bool = False, seen: dict | None = None, over: str | None = None) -> dict:
  """What the next journal keeps while V6 is on the unit or being written or removed. over: the image a new flash writes V6 over. Else
  what the journals say it was, and where none does, base_sha (stock, which the own dump always gives back). seen: evidence()."""
  j0, seen = j0 or {}, seen or {}
  if not (v6_involved or (resume and (j0.get(BEFORE) or seen))):
    return {}
  out = {BEFORE: over or j0.get(BEFORE) or seen.get(BEFORE) or base_sha}
  if j0.get(HOLD) or seen.get(HOLD):
    out[HOLD] = True
  if resume:
    out[ERASED] = sorted({*(j0.get(ERASED) or []), *(seen.get(ERASED) or []), *(seen.get("open") or [])})
  return out


def announce(j: dict, block: str) -> None:
  """Before the journal is saved and the erase is sent."""
  if j.get(BEFORE):
    j[ERASED] = sorted({*(j.get(ERASED) or []), block})


def refused_answer(e, driver_role: str | None, j: dict) -> bool:
  """On V6's way, and back: any negative answer while an erase was asked for. j["erasing"] names the block from just before
  the request until its positive answer; with the guard driver running, the reads after its erase are not one. A timeout is
  a cut: neither test takes it."""
  if not (j.get(BEFORE) and j.get("erasing")) or driver_role == "guard":
    return False
  return getattr(e, "sid", None) == 0x31 or str(e).startswith(("FF00 erase:", "0301 driver init:"))


def holds_angle(j: dict | None, is_v6: bool) -> bool:
  """V6 that a recovery completed or released, or with a mark: it has power steering, angle mode stays locked."""
  j = j or {}
  return is_v6 and bool(j.get(HOLD) or j.get("refused") or j.get("repair") or j.get("lock_refusal"))


def hold_lost(store, j0) -> bool:
  """For a check of a running V6 whose journal is not V6's own (missing, unreadable, another kit's): what kept angle mode
  locked would have been in it. MEMORY tells: with any refusal in it, or unreadable, the lock stays."""
  if isinstance(j0, dict) and j0.get(BEFORE):
    return False
  try:
    return bool(memory(store))
  except ValueError:
    return True


def settled(store, j: dict, is_v6: bool) -> bool:
  """At the proven end of a flash, a release or a check: writes what the journal keeps, and returns whether angle mode stays
  locked. On stock or an older release a mark of 0x10000 moves to MEMORY: no release of theirs erases that block, and an older kit would
  take a journal that names it for a newer kit's."""
  hold = holds_angle(j, is_v6)
  if hold:
    j[HOLD] = True
  else:
    j.pop(HOLD, None)
  if j.get(BEFORE):
    j.pop(ERASED, None)
  if not is_v6:
    j.pop(BEFORE, None)
    if BLOCK_10000 in (j.get("refused") or {}):
      try:
        known = any(e["block"] == BLOCK_10000 for e in memory(store) or [])
      except ValueError:
        known = True                      # the unreadable file closes V6 by itself
      if known or remember(store, j, BLOCK_10000, "carried from the journal") is None:
        j["refused"] = {a: n for a, n in j["refused"].items() if a != BLOCK_10000}
        j["locked"] = any(int(a, 16) != 0x50000 for a in j["refused"])
  return hold


def restore_given_up(j: dict | None) -> bool:
  """On a unit that runs V6 the count is of refusals that left the block as it was: an erase that took clears it, and V6
  does not run with that block damaged."""
  return ((j or {}).get("refused") or {}).get(BLOCK_10000, 0) >= GIVE_UP
