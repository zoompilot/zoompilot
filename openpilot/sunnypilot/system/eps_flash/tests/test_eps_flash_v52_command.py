"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

V5.2 from stock by command (cmd.py install --build 0x14), the step after V6 has come off, while the page installs V5.3: what it needs,
that a cut one is finished as V5.2, and that the page then offers no update until a command lifts it. "old" stands for V5.2.
"""
import itertools
import os

import pytest

from openpilot.sunnypilot.system.eps_flash import checksums, cmd, patch as P, session as S, view
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import patched
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import V6Car

BLOCKS = (0x30000, 0x40000, 0x50000)


@pytest.fixture
def car(tmp_path, monkeypatch):
  n = itertools.count()

  def make(start="stock"):
    d = tmp_path / str(next(n))
    d.mkdir()
    c = V6Car(d, monkeypatch, start)
    monkeypatch.setattr(S, "V52_RESULT_SHA256", c.sha["old"])
    return c
  return make


def ask(c, action, build=None) -> dict:
  """What cmd.py sends, through the daemon's own handle()."""
  c.page()
  c.plain = True
  c.d.handle({"cmd": action, **({} if build is None else {"build": build})})
  c.d.worker.join()
  c.plain = False
  return c.d.result


def offers(c):
  c.page()
  return c.d.snapshot()["offers"]


def test_from_stock_by_command_and_never_on_the_page(car):
  c = car()
  assert offers(c)["patch"]["name"] == "new" and "V5.2" not in str(c.page())
  assert ask(c, "install", 0x14)["ok"], c.d.result
  assert c.held() == "old" and not c.locked and 0x10000 not in c.eps.tried


def test_after_v6_came_off(car):
  c = car("v6")
  assert c.tap("restore_stock") and c.held() == "stock"
  assert ask(c, "install", 0x14)["ok"] and c.held() == "old"


@pytest.mark.parametrize("start", ["new", "v6", "older"])
def test_only_from_stock(car, start):
  c = car(start)
  r = ask(c, "install", 0x14)
  assert not r["ok"] and c.held() == start and not c.eps.tried


@pytest.mark.parametrize("action,build", [("install", 0x15), ("install", 0x13), ("install", 0x16), ("update", 0x14), ("restore_stock", 0x14), ("finish", 0x14),
                                          ("install", "0x14"), ("install", True), ("install", [0x14])])
def test_no_other_build_and_no_other_action(car, action, build):
  c = car()
  c.d.transport_factory = lambda: pytest.fail("a frame")
  c.d.rom = None
  c.d.handle({"cmd": action, "build": build})
  c.d.worker.join()
  assert not c.d.result["ok"] and "nothing sent" in c.d.result["msg"]


@pytest.mark.parametrize("but", ["no dump", "a refused block", "erase limit", "another V5.2", "V5.2 without its +", "unknown stock"])
def test_the_guards(car, monkeypatch, but):
  c = car()
  st = c.d.store()
  if but == "no dump":
    os.remove(st.backup_path)
    os.remove(os.path.join(st.dumps, "c1.bin"))
  elif but == "a refused block":
    st.set_journal({"direction": "restore", "phase": "done", "source_sha256": c.sha["old"], "target_sha256": c.sha["stock"],
                    "refused": {"0x40000": 2}, "locked": True})
  elif but == "erase limit":
    st.set_cycles({0x40000: S.MAX_CYCLES})
  elif but == "another V5.2":
    monkeypatch.setattr(S, "V52_RESULT_SHA256", "ab" * 32)
  elif but == "V5.2 without its +":
    img = checksums.fix(patched(c.img["old"], [(0x37ED7, b"-")]))
    p = P.make(c.img["stock"], img, "old", for_car=True, build=0x14, cal_id=0xFA90)
    monkeypatch.setattr(S, "load_patches", lambda dirs=None: [("14.json", p)])
    monkeypatch.setattr(S, "V52_RESULT_SHA256", P.sha256(img))
  else:
    c.eps.flash[:] = checksums.fix(patched(c.img["stock"], [(0x20100, b"another")]))
    c.eps.reset()
  before = bytes(c.eps.flash)
  assert not ask(c, "install", 0x14)["ok"]
  assert bytes(c.eps.flash) == before and not c.eps.tried, c.d.result


@pytest.mark.parametrize("comma", [False, True])
@pytest.mark.parametrize("kind", ["announced", "erased", "half", "written", "saved"])
@pytest.mark.parametrize("block", BLOCKS)
def test_a_cut_one_is_finished_as_v52(car, block, kind, comma):
  for then, want in (("finish", "old"), ("restore_stock", "stock")):
    c = car()
    c.page()
    c.cut_at(kind, block, comma)
    try:
      c.d.rom, c.d.build = None, 0x14
      S.run_flash(c.ctx(), "flash", build=0x14)
      cut = False
    except BaseException:                 # the comma's death too
      cut = True
    c.eps.on_request = lambda req: None
    if comma:
      c.boot_comma()
    c.d.build = None
    if not cut:
      pytest.skip("this erase is not asked for in this order")
    for _ in range(3):
      title, buttons = c.page()
      if c.eps.where == "app":
        break
      assert then in buttons, (title, buttons)
      c.tap(then)
    if c.held() == "stock" and then == "finish":
      continue                            # nothing was erased yet
    assert c.held() == want, (then, c.held(), c.d.result)


def test_an_install_from_the_page_is_finished_with_the_newest(car):
  c = car()
  c.page()
  c.cut_at("written", 0x40000)
  c.d._run("install")
  assert c.tap("finish") and c.held() == "new"


def test_the_update_is_held_until_a_command(car):
  c = car()
  assert ask(c, "install", 0x14)["ok"]
  for _ in range(2):
    (title, line), buttons = c.page()
    o = c.d.snapshot()["offers"]
    assert buttons == ["restore_stock"] and not o["update"] and o["update_held"] and "held back" in line and title == "Angle firmware"
    c.boot_comma()                        # a restart of the comma does not lift it
  r = ask(c, "update")
  assert not r["ok"] and r["reason"] == "held" and c.held() == "old"
  assert view.status(c.d.snapshot())[0] == "Update held"
  c.tap("check") if "check" in c.page()[1] else S.check_running(c.ctx())
  assert not offers(c)["update"]          # nor does a check, whose journal replaces the install's
  assert ask(c, "update", 0x15)["ok"], c.d.result
  assert c.held() == "new" and not os.path.exists(os.path.join(c.d.store().unit_dir, S.HOLD_UPDATE))


def test_v52_from_the_page_is_updated_as_before(car):
  c = car("old")
  assert offers(c)["update"] and ask(c, "update")["ok"] and c.held() == "new"


def test_the_command():
  assert cmd.command(cmd.parse(["install", "--build", "0x14"]), 1)["build"] == 0x14
  assert cmd.command(cmd.parse(["update", "--build", "0x15"]), 1)["build"] == 0x15
  for bad in (["install", "--build", "0x15"], ["update", "--build", "0x14"], ["restore_stock", "--build", "0x14"], ["update", "--rom", "R", "--build", "0x15"]):
    with pytest.raises(SystemExit):
      cmd.parse(bad)


def test_the_shipped_v52_is_the_one_pinned():
  shipped = [p for _, p in S.load_patches((os.path.join(os.path.dirname(S.__file__), "patches"),)) if p.get("build") == S.V52_BUILD]
  assert [p["result_sha256"] for p in shipped] == [S.V52_RESULT_SHA256]
