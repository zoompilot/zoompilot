"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The page's "update to V6": when it is there, when a reason is there instead, and when the page is as it is without V6. The tap, the
slider and the whole update from the page: test_mici_eps_flash_v6.py.
"""
import os

import pytest

from openpilot.sunnypilot.system.eps_flash import checksums, epsflashd, release as R, session as S, v6_refusals as V6R, view
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import patched
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import V6Car


@pytest.fixture
def car(tmp_path, monkeypatch):
  return lambda start="new": V6Car(tmp_path, monkeypatch, start)


def look(c):
  """(the V6 button is there, the reason instead, the card's line)."""
  c.eps.reset()
  c.d._run("identify")
  st = c.d.snapshot()
  there = ("update_v6", True) in view.buttons(st)
  assert there == bool(st["offers"].get("v6")) == (view.offered_name(st) == "V6")
  return there, st["offers"].get("v6_why"), view.status(st)[1]


def as_without_v6(c):
  st = c.d.snapshot()
  if os.path.isfile(R.V6_TEST_FILE):
    os.remove(R.V6_TEST_FILE)
  off = c.d.snapshot()
  assert (view.buttons(st), view.card(st), view.status(st)) == (view.buttons(off), view.card(off), view.status(off))
  assert not any(a == "update_v6" for a, _ in view.buttons(st)) and "V6" not in view.status(st)[1].replace("V6,", "")


def test_it_is_there_on_v52_with_everything_right(car):
  c = car()
  assert look(c)[:2] == (True, None)
  assert [a for a, _ in view.buttons(c.d.snapshot())][:2] == ["update_v6", "restore_stock"]


@pytest.mark.parametrize("said", [None, "", "yes", "ab" * 32, "stock", "new", "short", "a folder"])
def test_unreleased_and_without_the_very_images_sha_the_page_is_as_it_was(car, monkeypatch, said):
  monkeypatch.setattr(R, "V6_RELEASED", False)
  c = car()
  os.remove(R.V6_TEST_FILE)
  if said == "a folder":
    os.mkdir(R.V6_TEST_FILE)
  elif said is not None:
    with open(R.V6_TEST_FILE, "w") as f:
      f.write(c.sha.get(said) or (c.sha["v6"][:12] if said == "short" else said))
  assert look(c)[:2] == (False, None)
  as_without_v6(c)


@pytest.mark.parametrize("start", ["stock", "older", "old", "v6"])
def test_only_on_v52(car, start):
  c = car(start)
  assert look(c)[:2] == (False, None)
  as_without_v6(c)


def test_unknown_firmware_gets_neither(car):
  c = car()
  os.remove(c.d.store().journal_path)
  c.eps.flash[:] = checksums.fix(patched(c.img["new"], [(0x4C000, b"some one else")]))
  assert look(c)[:2] == (False, None)
  as_without_v6(c)


def test_a_lock_puts_the_check_first(car):
  c = car()
  c.d.params.put_bool(epsflashd.LOCK, True)
  assert look(c)[:2] == (False, None) and view.buttons(c.d.snapshot())[0][0] == "check"


def test_a_sha_that_nothing_vouches_for_is_not_v52(car):
  car()
  v52 = {"where": "app", "modified": True, "result_sha256": S.V6_BASE_SHA256}
  assert S.v6_on_page({**v52, "recognized": True}) and S.v6_on_page({**v52, "verified": True})
  assert not S.v6_on_page(v52) and not S.v6_on_page({**v52, "verified": False})


def test_a_read_that_found_something_else_gets_neither(car, monkeypatch):
  c = car()
  v52 = {"where": "app", "modified": True, "recognized": True, "result_sha256": S.V6_BASE_SHA256}
  offer = lambda: S.offers(v52, c.d.store(), S.load_patches(c.d.patch_dirs), hardware=True)  # noqa: E731
  assert offer()["v6"]
  monkeypatch.setattr(S, "blocked_now", lambda *a: "part")
  assert "v6" not in offer() and "v6_why" not in offer()


def test_released_it_needs_no_file(car):
  c = car()
  os.remove(R.V6_TEST_FILE)
  assert R.V6_RELEASED and look(c)[:2] == (True, None)


def test_a_stock_unit_installs_v52_first(car):
  c = car("stock")
  os.remove(R.V6_TEST_FILE)
  assert look(c)[:2] == (False, None)
  assert c.tap("install") and c.held() == "new"


@pytest.mark.parametrize("sets,backup_ts,word", [([8, 8], None, "set"), ([5, 5], None, None), ([8, 5], None, None), ([None, None], None, None),
                                                 ([8, 8], "20261225-000000", None)])
def test_a_set_the_update_refused_takes_the_button_away(car, sets, backup_ts, word):
  """Until a later backup reads another one."""
  c = car()
  st = c.d.store()
  backups = [{k: v for k, v in e.items() if not k.startswith("assist")} for e in st.backups()]
  if backup_ts:
    backups[-1] = {**backups[-1], "ts": backup_ts, "assist_sets": [5, 5], "assist_set": 5}
  S._write_json(st.backup_path, backups)
  S._write_json(os.path.join(st.unit_dir, S.SET_READS), [{"ts": "20261224-120000", "sets": sets, "why": "x"}])
  assert look(c)[:2] == (word is None, word)


@pytest.mark.parametrize("junk", [{}, [], ["x"], [{"sets": 8}], [{"sets": [8]}], [{}]])
def test_a_damaged_record_of_set_reads_changes_nothing(car, junk):
  c = car()
  S._write_json(os.path.join(c.d.store().unit_dir, S.SET_READS), junk)
  assert look(c)[:2] == (True, None)


def spoil(c, monkeypatch, why):
  st = c.d.store()
  if why == "backup":
    for n in os.listdir(st.dumps):
      os.unlink(os.path.join(st.dumps, n))
  elif why == "refused":
    S._write_json(os.path.join(st.unit_dir, V6R.MEMORY), [{"block": "0x10000", "kind": "nrc72", "ts": "x"}])
  elif why == "locks.json":
    S._write_json(os.path.join(st.unit_dir, "locks.json"), {"a": 1})
  elif why == "memory":
    with open(os.path.join(st.unit_dir, V6R.MEMORY), "w") as f:
      f.write("{")
  elif why == "record":
    st.set_journal({**st.journal(), "phase": "written"})
  elif why == "worn":
    st.set_cycles({0x40000: S.MAX_CYCLES})
  elif why == "set":
    S._write_json(st.backup_path, [{**e, "assist_sets": [8, 8], "assist_set": 8} for e in st.backups()])
  elif why == "no set":
    S._write_json(st.backup_path, [{k: v for k, v in e.items() if not k.startswith("assist")} for e in st.backups()])
  else:
    os.unlink(os.path.join(c.tmp_path, "patches", "16.json"))


@pytest.mark.parametrize("why,word", [("backup", "backup"), ("refused", "refused"), ("locks.json", "refused"), ("memory", "memory"), ("worn", "worn"),
                                      ("set", "set"), ("image", "image")])
def test_each_condition_alone_shows_its_reason_instead(car, monkeypatch, why, word):
  c = car()
  assert look(c)[0]
  spoil(c, monkeypatch, why)
  there, said, line = look(c)
  assert not there and said == word, (said, line)
  assert view.V6_WHY[word] in line or word in ("backup", "worn"), line      # those two: the page says already why nothing goes on
  assert "backup" in line or word != "backup"
  # and the command itself still refuses: the button decides nothing
  before = bytes(c.eps.flash)
  assert not c.start_v6() and bytes(c.eps.flash) == before and not c.eps.tried


def test_a_backup_without_the_set_leaves_it_to_the_update(car, monkeypatch):
  c = car()
  spoil(c, monkeypatch, "no set")
  assert look(c)[:2] == (True, None)
  assert c.start_v6() and c.held() == "v6"


def test_a_v52_without_a_finished_install_on_record(car):
  c = car()
  j = c.d.store().journal()
  c.d.store().set_journal({**j, "direction": "check", "phase": "done"})       # recognised, but nothing vouches for it
  there, said, line = look(c)
  assert (there, said) == (False, "record") and view.V6_WHY["record"] in line


def test_every_reason_has_its_text_and_each_is_used():
  import ast
  import inspect
  said = {n.value for n in ast.walk(ast.parse(inspect.getsource(S.v6_problem))) if isinstance(n, ast.Constant) and n.value in view.V6_WHY}
  assert said == set(view.V6_WHY)


def test_gone_while_busy_and_grey_behind_the_gates(car):
  c = car()
  look(c)
  st = c.d.snapshot()
  assert not any(a == "update_v6" for a, _ in view.buttons({**st, "busy": True}))
  assert ("update_v6", False) in view.buttons({**st, "gates_erase": ["ignition off"]})
