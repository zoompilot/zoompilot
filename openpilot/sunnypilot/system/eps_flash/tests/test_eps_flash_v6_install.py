"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

V6 from stock (Install) and over every older release (Update), as the page and cmd.py ask for it: what it needs, what is said where it
is not offered, and that a flash cut at any state is finished as V6 or ends on stock. The assist set of the car decides nothing.
"""
import ast
import inspect
import itertools
import os

import pytest

from openpilot.sunnypilot.system.eps_flash import checksums, epsflashd, patch as P, session as S, v6_refusals as V6R, view
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import patched
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import V6Car

BLOCKS = (0x10000, 0x30000, 0x40000, 0x50000)
STARTS = ("stock", "older", "old", "new")               # "older", "old", "new": releases from before V6


@pytest.fixture
def car(tmp_path, monkeypatch):
  n = itertools.count()

  def make(start="new"):
    d = tmp_path / str(next(n))
    d.mkdir()
    return V6Car(d, monkeypatch, start)
  return make


def act(start):
  return "install" if start == "stock" else "update"


def look(c):
  """(V6 is offered, the reason instead, the card's line)."""
  (_, line), buttons = c.page()
  o = c.d.snapshot()["offers"]
  assert (act("stock" if c.held() == "stock" else "") in buttons) == bool(o["flash"] or o["update"])
  return bool(o["flash"] or o["update"]), o.get("v6_why"), line


@pytest.mark.parametrize("sets", [*([n, n] for n in range(1, 11)), [None, None], [5, 8]])
@pytest.mark.parametrize("start", STARTS)
def test_one_tap_to_v6_on_every_assist_set(car, start, sets):
  c = car(start)
  st = c.d.store()
  S._write_json(st.backup_path, [{**e, "assist_sets": sets, "assist_set": sets[0] if sets[0] == sets[1] else None} for e in st.backups()])
  (_, line), buttons = c.page()
  assert buttons == (["install"] if start == "stock" else ["update", "restore_stock"]) and (start == "stock" or line.endswith("update to V6"))
  assert c.tap(act(start)) and c.held() == "v6" and not c.locked, c.d.result
  assert not c.eps.ccp.cros                                  # the set is not read again: nothing but the backup asks for it
  assert c.page()[1] == ["restore_stock"]
  assert c.tap("restore_stock") and c.held() == "stock" and c.tap("install") and c.held() == "v6"


@pytest.mark.parametrize("start", STARTS)
def test_the_same_by_command(car, start):
  c = car(start)
  c.page()
  c.d.handle({"cmd": act(start)})
  c.d.worker.join()
  assert c.d.result["ok"] and c.held() == "v6"


@pytest.mark.parametrize("extra", [{"rom": "R"}, {"rom": "K"}, {"build": 0x14}, {"build": 0x16}, {"stage": 1}])
@pytest.mark.parametrize("action", ["install", "update", "restore_stock", "finish"])
def test_a_command_of_an_older_kit_is_refused_before_any_frame(car, action, extra):
  """It could ask for another image by build or rom: there is one image now."""
  c = car("stock" if action == "install" else "new")
  c.d.transport_factory = lambda: pytest.fail("a frame")
  c.d.handle({"cmd": action, **extra})
  if c.d.worker is not None:
    c.d.worker.join()
  assert not c.d.result["ok"] and "nothing sent" in c.d.result["msg"] and not c.eps.tried


def test_v6_itself_gets_no_update(car):
  c = car("v6")
  assert look(c)[:2] == (False, None) and c.page()[1] == ["restore_stock"]
  assert not c.start_v6() and not c.eps.tried


def test_an_earlier_v6_gets_the_new_image_by_command_alone(car):
  c = car("v6")
  c.correct()
  assert look(c)[0] is False
  assert c.start_v6() and c.held() == "v6b"


@pytest.mark.parametrize("start", ["stock", "new"])
def test_unknown_firmware_gets_neither(car, start):
  c = car(start)
  c.eps.flash[:] = checksums.fix(patched(c.img[start], [(0x4C000, b"some one else"), (0x37ED7, b"+")]))
  os.path.exists(c.d.store().journal_path) and os.remove(c.d.store().journal_path)
  assert look(c)[0] is False
  c.d._run(act(start))
  assert not c.d.result["ok"] and not c.eps.tried


def test_a_lock_puts_the_check_first(car):
  c = car()
  c.d.params.put_bool(epsflashd.LOCK, True)
  assert c.page()[1][0] == "check"


# ------------------------------------------------------------------ what it needs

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
  elif why == "lost memory":
    st.set_cycles({0x10000: 1})
  elif why == "record":
    st.set_journal({"direction": "flash", "phase": "written", "source_sha256": c.sha["stock"], "target_sha256": c.sha["new"], "open": ["0x40000"]})
  elif why == "twice":
    st.set_journal({"direction": "restore", "phase": "done", "source_sha256": c.sha["old"], "target_sha256": c.sha["stock"],
                    "refused": {"0x40000": 2}, "locked": True})
  elif why == "worn":
    st.set_cycles({0x40000: S.MAX_CYCLES})
  elif why == "another V6":
    monkeypatch.setattr(S, "V6_RESULT_SHA256", "ab" * 32)
  else:
    os.unlink(os.path.join(c.tmp_path, "patches", "16.json"))


@pytest.mark.parametrize("why,word", [("backup", "backup"), ("refused", "refused"), ("locks.json", "refused"), ("memory", "memory"),
                                      ("lost memory", "memory"), ("record", "record"), ("twice", "record"), ("worn", "worn"), ("image", "image"),
                                      ("another V6", "image")])
@pytest.mark.parametrize("start", ["stock", "new"])
def test_each_condition_alone_stops_it(car, monkeypatch, start, why, word):
  c = car(start)
  assert look(c)[:2] == (True, None)
  spoil(c, monkeypatch, why)
  there, said, line = look(c)
  assert not there and line, (said, line)
  assert said == word or (start == "stock" and word == "backup") or (start == "new" and said is None), (said, line)
  before = bytes(c.eps.flash)            # and asked for all the same: the button decides nothing
  c.d._run(act(start))
  assert not c.d.result["ok"] and bytes(c.eps.flash) == before and not c.eps.tried


def test_one_refused_block_may_be_tried_again_from_stock_alone(car):
  for start in ("stock", "new"):
    c = car(start)
    c.d.store().set_journal({"direction": "flash" if start == "new" else "restore", "phase": "done", "source_sha256": c.sha["old"],
                             "target_sha256": c.sha[start], "target_f188": c.d.store().journal() and c.journal()["target_f188"],
                             "refused": {"0x40000": 1}, "locked": True})
    assert look(c)[0] is (start == "stock")
    assert "power steering" in c.page()[0][1]                # what it may cost is said


def test_a_release_without_a_finished_install_on_record(car):
  c = car()
  c.d.store().set_journal({**c.journal(), "direction": "check", "phase": "done"})       # recognised, but nothing vouches for it
  there, said, line = look(c)
  assert (there, said) == (False, "record") and view.V6_WHY["record"] in line
  assert c.tap("restore_stock") and c.tap("install") and c.held() == "v6"               # and the way it names


def test_every_reason_has_its_text_and_each_is_used():
  said = {n.value for n in ast.walk(ast.parse(inspect.getsource(S.v6_problem))) if isinstance(n, ast.Constant) and n.value in view.V6_WHY}
  assert said == set(view.V6_WHY)


@pytest.mark.parametrize("start", ["stock", "new"])
def test_gone_while_busy_and_grey_behind_the_gates(car, start):
  c = car(start)
  c.page()
  st = c.d.snapshot()
  assert not any(a == act(start) for a, _ in view.buttons({**st, "busy": True}))
  assert (act(start), False) in view.buttons({**st, "gates_erase": ["ignition off"]})


@pytest.mark.parametrize("start", ["stock", "new"])
def test_a_gate_that_is_not_met_comes_before_any_erase(car, start):
  c = car(start)
  c.page()
  asked = []
  c.d.gates = lambda mv, **kw: asked.append(mv) or (["battery"] if mv == S.VOLTAGE_ERASE_MV else [])
  c.d._run(act(start))
  assert not c.d.result["ok"] and c.d.result["reason"] == "gate" and not c.eps.tried and S.VOLTAGE_ERASE_MV in asked


def test_an_image_without_our_sign_is_refused(car, monkeypatch):
  for start in ("stock", "new"):
    c = car(start)
    img = checksums.fix(patched(c.img["v6"], [(0x37ED7, b"-")]))
    p = P.make(c.img["stock"], img, "V6", for_car=True, build=0x16, cal_id=0x6222, rom="R")
    monkeypatch.setattr(S, "load_patches", lambda dirs=None, p=p, c=c: [*((q["name"], q) for q in c.patches if q["build"] != 0x16), ("16.json", p)])
    monkeypatch.setattr(S, "V6_RESULT_SHA256", P.sha256(img))
    c.page()
    c.d._run(act(start))
    assert not c.d.result["ok"] and not c.eps.tried and c.held() == start


# ------------------------------------------------------------------ cut

@pytest.mark.parametrize("comma", [False, True])
@pytest.mark.parametrize("kind", ["announced", "erased", "half", "written", "saved"])
@pytest.mark.parametrize("block", BLOCKS)
@pytest.mark.parametrize("start", ["stock", "older"])
def test_a_cut_one_is_finished_as_v6_or_ends_on_stock(car, start, block, kind, comma):
  for then, want in (("finish", "v6"), ("restore_stock", "stock")):
    c = car(start)
    c.page()
    c.cut_at(kind, block, comma)
    c.run(act(start))
    c.eps.on_request = lambda req: None
    for _ in range(3):
      title, buttons = c.page()
      if c.eps.where == "app":
        break
      assert then in buttons, (title, buttons)
      c.tap(then)
    if c.held() == start and (kind, block) == ("announced", 0x50000):
      continue                            # nothing was erased yet
    assert c.held() == want and not c.locked, (then, c.held(), c.d.result)


def test_an_older_kits_cut_install_is_finished_as_what_it_was_and_then_updated(car):
  c = car("stock")
  c.eps.flash[:] = c.img["old"][:0x50000] + b"\xFF" * 0x10000
  c.eps.writ = True
  c.d.store().set_journal({"direction": "flash", "phase": "erased", "source_sha256": c.sha["stock"], "target_sha256": c.sha["old"],
                           "open": ["0x50000"]})
  c.boot_comma()
  assert c.tap("finish") and c.held() == "old" and c.page()[1] == ["update", "restore_stock"]
  assert c.tap("update") and c.held() == "v6"
