"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A refused erase on the way to V6 and back (v6_refusals.py, D17f, D17g): when V6 may start, what counts as a refusal, the table
of what each refusal ends on, and a journal that names every block that may have changed, whenever the comma dies.
"""
import itertools
import json
import os

import pytest

from opendbc.car.mazda import angle as A
from openpilot.sunnypilot.system.eps_flash import checksums, epsflashd, session as S, v6_refusals as V6R, vbf as V
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import Crash, patched
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import V6Car

V6_BLOCKS = (0x10000, 0x30000, 0x40000, 0x50000)
ODD = {"another NRC": b"\x7F\x31\x31", "general reject": b"\x7F\x31\x10", "a driver error": b"\x71\x01\xFF\x00\x22"}


@pytest.fixture
def car(tmp_path, monkeypatch):
  n = itertools.count()

  def make(start="new"):
    d = tmp_path / str(next(n))
    d.mkdir()
    return V6Car(d, monkeypatch, start)
  return make


def remembered(c) -> list[str]:
  return [e["block"] for e in V6R.memory(c.d.store()) or []]


def ends_on(c, name, lock):
  assert c.recover() == name and c.locked is lock, (c.held(), c.locked, json.dumps(c.journal()))


# ------------------------------------------------------------------ D17f f2's table

def test_an_update_without_a_refusal(car):
  c = car()
  assert c.start_v6() and c.held() == "v6" and not c.locked and c.eps.tried == [0x50000, 0x10000, 0x30000, 0x40000]
  assert c.journal()[V6R.BEFORE] == c.sha["new"] and V6R.HOLD not in c.journal()
  assert remembered(c) == [] and V6R.ERASED not in c.journal()


@pytest.mark.parametrize("how", ["locked", "half"])
@pytest.mark.parametrize("block", V6_BLOCKS)
def test_a_refusal_on_the_way_to_v6_ends_on_v53(car, block, how):
  # but on stock once 0x40000 is damaged: by then V6 is in 0x10000 and 0x30000, V5.3 needs as many erases as stock, and stock goes first
  c = car()
  c.eps.erases = {block: [how, "ok"]}
  assert not c.start_v6()
  ends_on(c, "stock" if (block, how) == (0x40000, "half") else "new", False)
  assert c.eps.tried.count(block) == (1 if how == "locked" else 3 if block == 0x50000 else 2)
  assert remembered(c) == [f"0x{block:05X}"] and "0x10000" not in (c.journal().get("refused") or {})


def test_a_refusal_during_the_finish(car):
  # V6 already in the other three, then 0x50000 refuses: every image needs it, so V6 loses, and stock goes before V5.3
  c = car()
  c.cut_after_write("update", 0x40000)
  assert c.page()[1] == ["finish", "restore_stock"]
  c.eps.erases = {0x50000: ["locked", "ok"]}
  assert not c.tap("finish")
  ends_on(c, "stock", False)


def test_v6_is_completed_only_when_every_other_image_needs_the_refused_block(car):
  c = car()
  c.cut_after_write("update", 0x40000)
  c.eps.erases = {0x10000: ["locked"]}
  assert not c.tap("finish")
  ends_on(c, "v6", True)
  assert c.eps.tried.count(0x10000) == 2


@pytest.mark.parametrize("block,ends", [(0x50000, "v6"), (0x10000, "v6"), (0x40000, "v6"), (0x30000, "v6")])
def test_a_refusal_on_the_way_back(car, block, ends):
  # V6 is the one image that does not need the refused block: completed, and angle mode stays locked until the restore
  c = car("v6")
  c.eps.erases = {block: ["locked"]}
  assert not c.tap("restore_stock")
  ends_on(c, ends, ends == "v6")
  assert c.eps.tried.count(block) == 1
  if ends == "v6":
    assert c.page() == (("Angle locked", "The EPS works. Restore stock."), ["restore_stock"])
    c.eps.erases = {}
    assert c.tap("restore_stock") and c.held() == "stock" and not c.locked
    assert V6R.HOLD not in c.journal() and V6R.BEFORE not in c.journal()
    assert remembered(c) and "0x10000" not in (c.journal().get("refused") or {})


@pytest.mark.parametrize("block", V6_BLOCKS)
def test_a_plain_cut_finishes_to_v6(car, block):
  c = car()
  c.eps.erases = {block: ["cut", "ok"]}
  assert not c.start_v6()
  assert c.page()[1] == ["finish", "restore_stock"]
  assert c.tap("finish") and c.held() == "v6" and not c.locked


def test_v53_is_a_candidate_in_another_kits_journal(car):
  # journals of V5.3's kit do not carry BEFORE. 0x30000 refused on the way to V6: V5.3 is still in it, stock and V6 are not
  c = car()
  c.eps.erases = {0x30000: ["locked"]}
  assert not c.start_v6()
  j = c.journal()
  c.d.store().set_journal({k: v for k, v in j.items() if k != V6R.BEFORE})
  ends_on(c, "new", False)


# ------------------------------------------------------------------ line 1: when V6 may start

def gate_stop(c, direction="update"):
  """A run that its last check stops right before the first erase."""
  ctx = c.ctx()
  ctx.confirm = lambda s: False
  with pytest.raises(S.Abort):
    S.run_flash(ctx, direction, **({"rom": "R"} if direction == "update" else {}))
  assert not c.eps.tried and c.journal()["phase"] == "aborted before erase"
  c.eps.reset()                           # S3: the application is back


def test_which_journal_vouches_for_the_image():
  a, b = "a" * 64, "b" * 64
  ok = lambda **j: V6R.origin_problem(j, a) is None  # noqa: E731
  for d in ("flash", "update"):
    good = {"direction": d, "phase": "done", "target_sha256": a, "source_sha256": b}
    assert ok(**good) and ok(**good, refused={}, open=[], locked=False)
    for bad in ({"refused": {"0x50000": 1}, "locked": False}, {"locked": True}, {"open": ["0x40000"]}, {"erasing": "0x50000"}, {"target_sha256": b},
                {"phase": "written"}, {"phase": "started"}, {"phase": "released", "held_sha256": a}, {"phase": None}, {"direction": "restore"},
                {"direction": "repair_old", "repair": ["0x40000"]}, {"direction": None}):
      assert not ok(**{**good, **bad}), bad
  for d in ("check", "backup"):
    j = {"direction": d, "phase": "done", "target_sha256": a}
    assert ok(**j, clean_before=True) and not ok(**j) and not ok(**j, clean_before="yes")
    assert not ok(**{**j, "target_sha256": b}, clean_before=True)
  stop = {"direction": "update", "phase": "aborted before erase", "source_sha256": a, "target_sha256": b, "erased_blocks": [], "clean_before": True}
  assert ok(**stop) and ok(**{**stop, "direction": "restore"})
  for bad in ({"clean_before": False}, {"erased_blocks": ["0x50000"]}, {"open": ["0x50000"]}, {"erasing": "0x50000"}, {"source_sha256": b}):
    assert not ok(**{**stop, **bad}), bad
  assert all(V6R.origin_problem(j, a) for j in (None, [], "x", {})) and V6R.origin_problem({"direction": "flash", "phase": "done"}, None)


@pytest.mark.parametrize("before", ["update", "restore", "check"])
def test_a_harmless_stop_or_a_check_does_not_close_v6(car, before):
  c = car()
  for _ in range(2):                      # and it stays so, over its own journal
    if before == "check":
      S.check_running(c.ctx())
    else:
      gate_stop(c, before)
  assert c.start_v6() and c.held() == "v6"


@pytest.mark.parametrize("text", [None, "", "{", "[]", "null"])
@pytest.mark.parametrize("then", [None, "check", "restore"])
def test_a_lost_journal_closes_v6_whatever_is_written_over_it(car, text, then):
  c = car()
  path = c.d.store().journal_path
  if text is None:
    os.remove(path)
  else:
    with open(path, "w") as f:
      f.write(text)
  if then == "check":
    S.check_running(c.ctx())
  elif then == "restore":
    gate_stop(c, "restore")
  with pytest.raises(S.Abort, match="no V6 update"):
    S.run_flash(c.ctx(), "update", rom="R")
  assert not c.eps.tried and c.held() == "new"


def test_the_way_out_is_a_finished_restore_and_install(car):
  c = car()
  os.remove(c.d.store().journal_path)
  S.check_running(c.ctx())
  assert c.tap("restore_stock") and c.held() == "stock"
  v6 = c.patches.pop()                    # Install writes the release offered to users: V5.3
  (c.tmp_path / "patches" / "16.json").rename(c.tmp_path / "16.json")
  assert c.tap("install") and c.held() == "new"
  c.patches.append(v6)
  (c.tmp_path / "16.json").rename(c.tmp_path / "patches" / "16.json")
  assert c.start_v6() and c.held() == "v6"


@pytest.mark.parametrize("text,ok", [("[]", True), ("{}", True), ("{", False), ('[{"block": "0x50000"}]', False)])
def test_the_first_v6_kits_record_counts(car, text, ok):
  c = car()
  with open(os.path.join(c.d.store().unit_dir, "locks.json"), "w") as f:
    f.write(text)
  assert c.start_v6() is ok and bool(c.eps.tried) is ok


def test_a_released_first_erase_is_a_mark(car):
  # `locked` leaves 0x50000 out on purpose; V6 asks for an empty `refused`
  c = car()
  c.eps.erases = {0x50000: ["locked", "ok"]}
  assert not c.start_v6()
  ends_on(c, "new", False)
  assert c.journal()["refused"] == {"0x50000": 1} and not c.journal().get("locked")
  assert not c.start_v6() and c.held() == "new" and c.eps.tried == [0x50000]


def test_a_resume_never_starts_v6(car):
  # a resume accepts blocks that differ, so it is only for V6's own cut flash
  c = car()
  c.cut_after_write("update", 0x40000)
  c.d.store().set_journal({**c.journal(), "target_sha256": c.sha["old"]})
  c.page()
  n = len(c.eps.tried)
  with pytest.raises(S.Abort, match="no unfinished"):
    S.run_flash(c.ctx(), "update", resume=True)
  assert len(c.eps.tried) == n


# ------------------------------------------------------------------ line 2: the memory of block 0x10000

@pytest.mark.parametrize("block,again", [(0x10000, False), (0x30000, True)])
def test_a_refusal_that_was_cleared(car, block, again):
  # half erased, then erased and written on the way back to V5.3: no mark is left. V5.3 installed anew has a good origin
  c = car()
  c.eps.erases = {block: ["half", "ok"]}
  assert not c.start_v6()
  ends_on(c, "new", False)
  assert not c.journal().get("refused") and not c.journal().get("locked")
  c.d.store().set_journal({"direction": "flash", "phase": "done", "source_sha256": c.sha["stock"], "target_sha256": c.sha["new"],
                           "target_f188": V.part_number(c.img["new"])})
  n = len(c.eps.tried)
  assert c.start_v6() is again and c.held() == ("v6" if again else "new") and (len(c.eps.tried) > n) is again
  if not again:
    assert "0x10000" in c.d.result["msg"]


@pytest.mark.parametrize("how", ["gone", "empty", "broken", "a dict", "no blocks"])
def test_a_lost_memory_closes_v6(car, how):
  # V6 and back leaves an erase count of 0x10000, which every kit keeps
  c = car()
  assert c.start_v6()
  c.eps.reset()
  c.d._run("identify")
  c.d._run("restore_stock")
  assert c.held() == "stock"
  c.eps.flash[:] = c.img["new"]
  c.eps.reset()
  st = c.d.store()
  st.set_journal({"direction": "flash", "phase": "done", "source_sha256": c.sha["stock"], "target_sha256": c.sha["new"]})
  assert V6R.start_problem(st, c.sha["new"]) is None
  path = os.path.join(st.unit_dir, V6R.MEMORY)
  if how == "gone":
    os.remove(path)
  else:
    with open(path, "w") as f:
      f.write({"empty": "", "broken": "[", "a dict": "{}", "no blocks": '[{"ts": 1}]'}[how])
  assert V6R.MEMORY in V6R.start_problem(st, c.sha["new"])
  before = None if how == "gone" else open(path).read()
  V6R.remember(st, {}, "0x10000", "x")    # an unreadable one is never written over
  assert how == "gone" or open(path).read() == before


def test_no_erase_without_the_memory_file(car, monkeypatch):
  c = car()
  def full(*a):
    raise OSError(28, "No space left on device")
  monkeypatch.setattr(V6R, "_write", full)
  assert not c.start_v6() and not c.eps.tried and c.held() == "new"


def test_a_mark_of_0x10000_leaves_the_journal_only_when_the_memory_has_it(car, monkeypatch):
  st = car().d.store()
  j = {"refused": {"0x10000": 2, "0x40000": 1}, "locked": True, V6R.BEFORE: "x"}
  a = dict(j)
  V6R.settled(st, a, True)
  assert a["refused"] == j["refused"]                                  # on V6 it stays
  def full(*a):
    raise OSError(28, "No space left on device")
  monkeypatch.setattr(V6R, "_write", full)
  a = dict(j)
  V6R.settled(st, a, False)
  assert a["refused"] == j["refused"]                                  # nowhere else to keep it
  monkeypatch.undo()
  a = dict(j)
  V6R.settled(st, a, False)
  assert a["refused"] == {"0x40000": 1} and a["locked"] and [e["block"] for e in V6R.memory(st)] == ["0x10000"]


# ------------------------------------------------------------------ what a dead comma leaves behind

def named(j) -> set[int]:
  j = j or {}
  return {int(a, 16) for a in [*(j.get(V6R.ERASED) or []), *(j.get("open") or []), *([j["erasing"]] if j.get("erasing") else [])]}


@pytest.mark.parametrize("when", ["before", "after"])
@pytest.mark.parametrize("start", ["new", "v6"])
def test_the_comma_dies_between_any_two_writes(car, monkeypatch, start, when):
  replace, k = os.replace, 0
  while True:
    c = car(start)
    n = 0

    def dying(a, b, k=k, c=c):
      nonlocal n
      n += 1
      if when == "after":
        replace(a, b)
      if n == k + 1:
        raise Crash
      if when == "before":
        replace(a, b)
    before = bytes(c.eps.flash)
    c.page()
    monkeypatch.setattr(os, "replace", dying)
    died = False
    try:
      c.d._run("update" if start == "new" else "restore_stock")
    except Crash:
      died = True
    monkeypatch.setattr(os, "replace", replace)
    if not died:
      assert k > 12
      break
    changed = {a for a, b in V.MEM_TABLE if c.eps.flash[a:b] != before[a:b]}
    if c.journal().get("phase") != "done":
      assert changed <= named(c.journal()), (k, c.journal())
    c.boot_comma()
    c.eps.reset()
    if c.eps.where == "boot":
      assert c.recover() in ("stock", "new"), (k, c.journal())
    k += 1


@pytest.mark.parametrize("start", ["new", "v6"])
def test_the_comma_dies_at_any_request(car, start):
  k = 0
  while True:
    c = car(start)
    before, n = bytes(c.eps.flash), 0
    c.page()

    def die(req, k=k):
      nonlocal n
      n += 1
      if n == k + 1:
        raise Crash
    c.eps.on_request = die
    try:
      c.d._run("update" if start == "new" else "restore_stock")
      break
    except Crash:
      pass
    c.eps.on_request = lambda req: None
    changed = {a for a, b in V.MEM_TABLE if c.eps.flash[a:b] != before[a:b]}
    assert c.journal().get("phase") == "done" or changed <= named(c.journal()), (k, c.journal())
    k += 5


def test_a_resume_keeps_the_names(car):
  c = car()
  c.cut_after_write("update", 0x40000)
  assert named(c.journal()) >= {0x10000, 0x40000, 0x50000}
  c.page()
  ctx = c.ctx()
  ctx.confirm = lambda s: False
  with pytest.raises(S.Abort):
    S.run_flash(ctx, "restore", resume=True)
  assert set(c.journal()[V6R.ERASED]) >= {"0x10000", "0x40000", "0x50000"}


# ------------------------------------------------------------------ a journal V5.3's kit put aside, and V6's read-back

def foreign(c, n, j):
  with open(os.path.join(c.d.store().unit_dir, f"journal.foreign.{n}.json"), "w") as f:
    f.write(j if isinstance(j, str) else json.dumps(j))


def test_evidence_is_the_newest_of_v6s_and_only_a_current_one(car):
  c = car()
  st, v6 = c.d.store(), {c.sha["v6"]}
  v6j = {"direction": "update", "phase": "erased", "source_sha256": c.sha["new"], "target_sha256": c.sha["v6"], "open": ["0x50000"]}
  theirs = {"direction": "restore", "phase": "aborted before erase", "target_sha256": c.sha["stock"]}
  st.set_journal(theirs)
  assert V6R.evidence(st, v6, c.sha["new"]) == {}
  foreign(c, 2, v6j)
  foreign(c, 9, {**v6j, "ts": "newer"})
  foreign(c, 10, {"direction": "flash", "target_sha256": "f" * 64})     # another project's
  foreign(c, 11, "{")
  assert V6R.evidence(st, v6, c.sha["new"])["ts"] == "newer"
  os.remove(st.journal_path)
  assert V6R.evidence(st, v6, c.sha["new"])["ts"] == "newer"
  for j in ({**theirs, "phase": "done"}, {**theirs, "phase": "erased"}, v6j):
    st.set_journal(j)                     # a flash finished since; their restore erased something; the journal is V6's own
    assert V6R.evidence(st, v6, c.sha["new"]) == {}, j
  st.set_journal(theirs)
  with open(st.cycles_path, "w") as f:
    json.dump({"erase_cycles": {"0x50000": 7, "0x10000": 1}}, f)
  foreign(c, 12, {**v6j, "cycles": {"0x50000": 7, "0x10000": 1}})
  assert V6R.evidence(st, v6, c.sha["new"])["cycles"]
  foreign(c, 12, {**v6j, "cycles": {"0x50000": 6, "0x10000": 1}})       # 0x50000 was erased once more since
  assert V6R.evidence(st, v6, c.sha["new"]) == {}


@pytest.mark.parametrize("journal", ["gone", "theirs"])
def test_a_cut_v6_flash_whose_journal_was_put_aside(car, journal):
  c = car()
  c.cut_after_write("update", 0x40000)
  st, j = c.d.store(), c.journal()
  foreign(c, 1, j)
  if journal == "gone":
    os.remove(st.journal_path)
  else:
    st.set_journal({"direction": "restore", "phase": "aborted before erase", "source_sha256": c.sha["new"], "target_sha256": c.sha["stock"]})
  assert c.page()[1] == ["restore_stock"]                              # never on to V6 on another kit's word
  c.eps.odd = {0x40000: ODD["a driver error"]}                         # still V6's way: this counts as a refusal
  assert not c.tap("restore_stock")
  assert c.journal()["refused"] == {"0x40000": 1} and c.journal()[V6R.BEFORE] == c.sha["new"]
  ends_on(c, "v6", True)                  # its 0x40000 is V6's and stays: only V6 can do without that erase


def test_a_read_of_v6_stays_out_of_the_backup_list(car):
  c = car("v6")
  st = c.d.store()
  n = len(st.backups())
  V6R.add_readback(st, {"ts": "1", "code_sha256": c.sha["v6"]})
  V6R.add_readback(st, {"ts": "2", "code_sha256": c.sha["v6"]})
  with open(os.path.join(st.unit_dir, V6R.READBACKS)) as f:
    assert [e["ts"] for e in json.load(f)] == ["1", "2"]
  assert len(st.backups()) == n and st.restore_entry()["code_sha256"] == c.sha["stock"]


# ------------------------------------------------------------------ line 3: what counts as a refusal

@pytest.mark.parametrize("answer", ODD.values(), ids=ODD)
@pytest.mark.parametrize("start,block", [("new", b) for b in V6_BLOCKS] + [("v6", b) for b in (0x10000, 0x30000, 0x40000, 0x50000)])
def test_any_negative_answer_counts_on_v6s_way(car, start, block, answer):
  c = car(start)
  c.eps.odd = {block: answer}
  assert not (c.start_v6() if start == "new" else c.tap("restore_stock"))
  assert c.journal()["refused"] == {f"0x{block:05X}": 1} and c.page()[1] == ["restore_stock"]     # no "finish" toward V6
  assert c.recover() == ("new" if start == "new" else "v6")


@pytest.mark.parametrize("answer", ODD.values(), ids=ODD)
def test_between_the_other_releases_nothing_changes(car, answer):
  c = car()
  c.eps.odd = {0x40000: answer}
  assert not c.tap("restore_stock") and not c.journal().get("refused") and V6R.BEFORE not in c.journal()


def test_a_read_that_fails_is_no_refusal():
  class E(Exception):
    sid = 0x31
  j = {V6R.BEFORE: "x", "erasing": "0x50000"}
  assert V6R.refused_answer(E(), "production", j) and V6R.refused_answer(E(), None, j)
  assert not V6R.refused_answer(E(), "guard", j) and not V6R.refused_answer(E(), "production", {V6R.BEFORE: "x"})
  assert not V6R.refused_answer(TimeoutError("no response"), "production", j)
  assert not V6R.refused_answer(E(), "production", {"erasing": "0x50000"})


# ------------------------------------------------------------------ line 4, and the angle lock

def test_restore_stock_leaves_the_page_after_two_unchanged_refusals(car):
  c = car("v6")
  c.eps.erases = {0x10000: ["locked"]}
  for n in (1, 2):
    assert c.page()[1] == ["restore_stock"]
    assert not c.tap("restore_stock")
    ends_on(c, "v6", True)
    assert c.journal()["refused"] == {"0x10000": n}
  title, buttons = c.page()
  assert title[0] == "Angle locked" and title[1].endswith("Send us the log.") and buttons == []
  c.eps.erases = {}
  S.run_flash(c.ctx(), "restore")                 # the explicit command
  assert c.held() == "stock"


def held_v6(c):
  c.eps.erases = {0x40000: ["locked", "ok"]}
  assert not c.tap("restore_stock")
  ends_on(c, "v6", True)


def test_a_held_v6_stays_locked(car):
  c = car("v6")
  held_v6(c)
  locks = []
  S.check_running(c.ctx(locks.append))
  assert locks[-1] is True and c.journal()[V6R.HOLD] and c.journal()["refused"] and c.journal()[V6R.BEFORE] == c.sha["new"]
  c.d.params.put_bool(epsflashd.LOCK, False)      # the params were reset
  c.boot_comma()
  assert c.locked


@pytest.mark.parametrize("lost", ["gone", "broken", "another kit's"])
@pytest.mark.parametrize("held", [False, True])
def test_a_check_over_a_lost_journal(car, lost, held):
  # what held angle mode was in the journal; the memory of refusals still tells. A healthy V6 is not locked for good
  c = car("v6")
  V6R.create_memory(c.d.store())
  if held:
    held_v6(c)
  path = c.d.store().journal_path
  if lost == "gone":
    os.remove(path)
  else:
    with open(path, "w") as f:
      f.write("{" if lost == "broken" else json.dumps({"direction": "flash", "phase": "done", "target_sha256": c.sha["new"]}))
  for _ in range(2):
    locks = []
    c.eps.reset()
    S.check_running(c.ctx(locks.append))
    assert locks[-1] is held


JOURNALS = ("none", "broken", "V5.3 install", "V6 update", "V6 held")


@pytest.mark.parametrize("was", [False, True])
@pytest.mark.parametrize("kind", JOURNALS)
@pytest.mark.parametrize("runs", ["new", "v6", "stock"])
def test_an_unknown_image_is_always_locked(car, runs, kind, was):
  """A damaged image that still starts still reports a pair the panda lists. Whoever's journal is there: Check locks it, a lock
  that was on stays, and a second Check changes nothing."""
  c = car("v6" if kind == "V6 held" else "new")
  if kind == "V6 held":
    held_v6(c)
  up = {"direction": "update", "phase": "done", "source_sha256": c.sha["new"], "target_sha256": c.sha["v6"], V6R.BEFORE: c.sha["new"]}
  j = {"none": None, "broken": "{", "V5.3 install": c.journal(), "V6 update": up, "V6 held": c.journal()}[kind]
  path = c.d.store().journal_path
  if j is None:
    os.remove(path)
  else:
    with open(path, "w") as f:
      f.write(j if isinstance(j, str) else json.dumps(j))
  c.eps.flash[:] = checksums.fix(patched(c.img[runs], [(0x4C100, b"\x12\x34\x56\x78")]))
  c.d.params.put_bool(epsflashd.LOCK, was)
  for _ in range(2):
    c.eps.reset()
    assert c.eps.where == "app"
    with pytest.raises(S.Abort):
      S.check_running(c.ctx(lambda on: c.d.params.put_bool(epsflashd.LOCK, on)))
    assert c.locked


@pytest.mark.parametrize("start", ["new", "v6"])
@pytest.mark.parametrize("block", [0x10000, 0x30000, 0x40000, 0x50000])
@pytest.mark.parametrize("how", ["locked", "half", *ODD])
def test_every_journal_after_a_refusal_says_refused(car, monkeypatch, start, block, how):
  """V5.3's kit reads {block: count} in "refused", and nothing else, to know that a whole unit is only to be released. So every
  journal written from the refusal on has it, until the block took an erase or, for 0x10000, the unit runs stock or V5.3."""
  c = car(start)
  seen = []
  for name in ("set_journal", "keep_journal"):
    if hasattr(S.Store, name):
      real = getattr(S.Store, name)
      monkeypatch.setattr(S.Store, name, lambda self, j, real=real: (seen.append((json.loads(json.dumps(j)), set(c.eps.standing))), real(self, j))[1])
  if how in ODD:
    c.eps.odd = {block: ODD[how]}
  else:
    c.eps.erases = {block: [how, "ok"]}
  c.page()
  c.d._run("update" if start == "new" else "restore_stock")
  assert c.eps.refusals
  c.recover()
  after = [(j, standing) for j, standing in seen if standing]
  assert after
  for j, standing in after:
    moved = {0x10000} if j.get("phase") in ("done", "released") and V6R.BEFORE not in j else set()
    for b in standing - moved:
      n = j["refused"][f"0x{b:05X}"]
      assert isinstance(n, int) and n >= 1, (j, standing)


def test_a_restore_stopped_before_its_first_erase_does_not_unlock_it(car):
  c = car("v6")
  held_v6(c)
  tried = len(c.eps.tried)
  locks = []
  ctx = c.ctx(locks.append)
  ctx.confirm = lambda s: False
  with pytest.raises(S.Abort):
    S.run_flash(ctx, "restore")
  assert locks[-1] is True and len(c.eps.tried) == tried and c.held() == "v6"


def test_v6_last_and_only_among_equals():
  crc = dict.fromkeys(V.MEM_TABLE, 0)
  a, b, g = (0x10000, 0x20000), (0x40000, 0x50000), V.GUARD
  v53, v6 = {**crc, b: 53, g: 53}, {**crc, a: 6, b: 6, g: 6}
  images, named = {"v53": (v53, 0x15), "v6": (v6, 0x16)}, ["v53", "v6"]
  pick = lambda got, refused, **kw: S.pick_image({**crc, **got}, images, named, refused, **kw)  # noqa: E731
  half_done = {a: 6, b: 6, g: 0xFF}
  assert pick(half_done, {g[0]: 1}).sha == "v6"                              # V5.3's own order: fewest blocks erased
  assert pick(half_done, {g[0]: 1}, last={"v6"}).sha == "v53"
  assert pick(half_done, {g[0]: 1, a[0]: 1}, last={"v6"}).sha == "v6"        # V5.3 needs one refused block more
  assert pick(v6, {g[0]: 1, a[0]: 1}, last={"v6"}) == ("v6", [], 0)          # held whole


def test_v6_stays_behind_a_release_openpilot_no_longer_drives(monkeypatch):
  """V5.3's kit puts releases that openpilot still drives first among those a block points to. V6 is one, and still comes after them all."""
  crc = dict.fromkeys(V.MEM_TABLE, 0)
  a, b, g = (0x10000, 0x20000), (0x40000, 0x50000), V.GUARD
  gone, v53, v6 = {**crc, b: 11, g: 11}, {**crc, b: 11, g: 53}, {**crc, a: 6, b: 6, g: 6}
  images = {"gone": (gone, 0x11), "later": ({**gone, g: 12}, 0x12), "v53": (v53, 0x15), "v6": (v6, 0x16)}      # one block, three releases
  monkeypatch.setattr(S.R, "offered", lambda build, v6=False: build != 0x16 or v6)
  assert not {0x11, 0x12} & {*A.BUILDS} and {0x15, 0x16} <= {*A.BUILDS, A.V6_BUILD}
  got = {**crc, b: 11, g: 0xFF}
  pick = lambda images, last: S.pick_image(got, images, [None, "v6"], {}, last=last).sha  # noqa: E731
  assert pick(images, {"v6"}) == "v53"                                       # their rule holds among the others
  two = {k: images[k] for k in ("gone", "later", "v6")}
  assert pick(two, {"v6"}) == "gone"
  assert pick(two, frozenset()) == "v6"                                      # the planted error: without `last` V6 comes first


@pytest.mark.parametrize("shares", [False, True])
def test_v6s_own_block_does_not_name_it(shares):
  """The unit has V6's 0x10000, the journal lost what ran, and V6 is not released: V6 is not guessed from that block. The other side: a
  block of its own among V5.3's three does name it."""
  crc = dict.fromkeys(V.MEM_TABLE, 0)
  a, b, g = (0x10000, 0x20000), (0x40000, 0x50000), V.GUARD
  images = {"own": (crc, -1), "v53": ({**crc, b: 53, g: 53}, 0x15), "v6": ({**crc, a: 6, b: 6, g: 6}, 0x16)}
  got = {**crc, a: 6, b: 6 if shares else 0xFF, g: 0xFF}
  pick = lambda refused: S.pick_image(got, images, ["own", None], refused, last={"v6"})  # noqa: E731
  assert not S.R.offered(0x16)
  assert pick({}).sha == "own" and a in pick({}).changed                     # stock, and V6's block goes back too
  assert pick({a[0]: 1}).sha == ("v6" if shares else "own")                  # refused once: only V6 needs no erase of it
