"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

"update to V6" on the comma 4's page: what it sends, and the whole update through it on the simulated unit.
"""
import os

import pytest

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.selfdrive.ui.sunnypilot.tests import helpers
from openpilot.selfdrive.ui.sunnypilot.tests.eps_flash_states import STATES
from openpilot.sunnypilot.system.eps_flash import cmd as cmdline, epsflashd, view
from openpilot.sunnypilot.system.eps_flash.tests.v6_car import V6Car


class Page:
  """The page over the simulated daemon: a tap is the button and its slider, the command goes in as the daemon's loop takes it."""

  def __init__(self, tmp_path, monkeypatch, status=None):
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
    from openpilot.system.ui.lib.application import gui_app
    self.gui, self.dialog = gui_app, eps_flash.BigConfirmationDialog
    self.sent: list[dict] = []
    self.pushed: list = []
    self.n = 0
    self.c = None
    if status is None:
      self.c = V6Car(tmp_path, monkeypatch)
      self.c.plain = True                     # the command says rom R, or nobody does
    monkeypatch.setattr(gui_app, "push_widget", self.pushed.append)
    self.layout = eps_flash.EpsFlashLayoutMici(status_source=lambda: self.seen if status is None else status, send=self.sent.append)
    if self.c:
      self.open()

  def look(self):
    self.layout._ctl.last = -1e9
    helpers.render(self.layout, 536, 240)

  def open(self):
    self.c.eps.reset()
    self.c.d._run("identify")
    self.seen = self.c.d.snapshot()
    self.look()

  def shown(self) -> list[str]:
    return [a for a, b in self.layout._buttons.items() if b.is_visible and a != "log"]

  def confirm(self, a: str):
    self.layout._on_action(a)
    d = self.pushed.pop()
    assert isinstance(d, self.dialog)
    d._confirm_callback()

  def take(self) -> bool:
    """The daemon takes the newest command, as step() does."""
    c = self.sent[-1]
    assert epsflashd.stale_command(c) is None
    self.c.d.handle(c)
    self.c.d.worker.join()
    self.seen = self.c.d.snapshot()
    self.look()
    return self.c.d.result["ok"]

  def tap(self, a: str) -> bool:
    assert a in self.shown() and self.layout._buttons[a].enabled
    self.confirm(a)
    return self.take()

  def card(self):
    return self.layout._card.card


def test_it_sends_what_the_command_sends(gui, params, tmp_path, monkeypatch):
  p = Page(tmp_path, monkeypatch, STATES["v6_offered"])
  p.look()
  p.layout._on_action("update_v6")
  assert p.sent == [] and len(p.pushed) == 1, "nothing goes out before the slider"
  p.pushed.pop()._confirm_callback()
  want = cmdline.command(cmdline.parse(["update", "--rom", "R"]), 1)
  (got,) = p.sent
  assert {**got, "id": 0, "at": 0} == {**want, "id": 0, "at": 0} and type(got["id"]) is type(want["id"]) and got["at"] >= 0


def test_other_buttons_name_no_rom(gui, params, tmp_path, monkeypatch):
  p = Page(tmp_path, monkeypatch, STATES["v6_offered"])
  for a in ("update", "restore_stock", "install", "finish"):
    p.confirm(a)
    assert p.sent[-1]["cmd"] == a and "rom" not in p.sent[-1]


def test_what_to_know_is_on_the_way_to_the_button(gui, params, tmp_path, monkeypatch):
  p = Page(tmp_path, monkeypatch, STATES["v6_offered"])
  p.look()
  items = [w for w in p.layout._scroller.items if w.is_visible]
  at = items.index(p.layout._buttons["update_v6"])
  assert [items.index(w) for w in p.layout._v6] == [at - 2, at - 1]
  assert all(w.rect.height <= 240 for w in p.layout._v6)
  p = Page(tmp_path, monkeypatch, STATES["angle_firmware"])
  p.look()
  assert not any(w.is_visible for w in p.layout._v6)


def test_a_double_tap_is_one_slider_and_one_command(gui, params, tmp_path, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  sent = []
  d = eps_flash.BigConfirmationDialog("x", eps_flash._warning_icon(), lambda: sent.append(1), red=True)
  ended = []
  monkeypatch.setattr(d, "dismiss", ended.append)
  d._on_confirm()
  assert len(ended) == 1 and sent == []                      # it goes out as the slider leaves, once
  # two commands all the same: the daemon runs one, and the button is gone after it
  p = Page(tmp_path, monkeypatch)
  p.confirm("update_v6")
  p.confirm("update_v6")
  runs, real = [], p.c.d._run
  p.c.d._run = lambda a: (runs.append(a), p.c.d.handle(p.sent[1]), real(a))
  p.c.d.handle(p.sent[0])
  p.c.d.worker.join()
  assert runs == ["update"] and p.c.held() == "v6"
  p.seen = p.c.d.snapshot()
  p.look()
  assert "update_v6" not in p.shown()


def test_the_whole_update_from_the_page(gui, params, tmp_path, monkeypatch):
  p = Page(tmp_path, monkeypatch)
  assert p.shown() == ["update_v6", "restore_stock"]
  busy = []

  def during(req):
    st = {**p.c.d.snapshot(), "busy": True}
    busy.append((view.card(st).title, [a for a, _ in view.buttons(st)]))
  p.c.eps.on_request = during
  assert p.tap("update_v6") and p.c.held() == "v6" and p.c.eps.tried and not p.c.locked
  assert {t for t, _ in busy} == {"updating"} and not any("update_v6" in b for _, b in busy)
  assert p.card().title == "updated" and p.card().detail == view.RESTART and p.shown() == ["restore_stock"]
  p.c.eps.on_request = lambda req: None
  p.open()                                                   # after ignition off and on
  assert p.seen["identity"]["result_sha256"] == p.c.sha["v6"] and "update to" not in p.card().detail and p.shown() == ["restore_stock"]
  assert p.tap("restore_stock") and p.c.held() == "stock"


def test_a_refusal_of_block_0x10000_and_the_way_back(gui, params, tmp_path, monkeypatch):
  p = Page(tmp_path, monkeypatch)
  p.c.eps.erases[0x10000] = ["locked"]
  assert not p.tap("update_v6") and p.card().title == "stopped" and "update_v6" not in p.shown()
  p.open()
  assert p.shown() == ["restore_stock"] and p.tap("restore_stock") and p.c.held() == "new"
  p.open()
  assert "update_v6" not in p.shown() and p.c.eps.runs()     # no second try at V6


@pytest.mark.parametrize("way", ["finish", "restore_stock"])
def test_a_cut_and_the_way_on_and_back(gui, params, tmp_path, monkeypatch, way):
  p = Page(tmp_path, monkeypatch)
  p.c.cut_at("half", 0x10000)
  assert not p.tap("update_v6") and not p.c.eps.runs()
  p.open()
  assert p.shown() == ["finish", "restore_stock"] and p.card().title == "flash unfinished"
  assert p.tap(way) and p.c.held() == ("v6" if way == "finish" else "stock")
  p.open()
  assert "update_v6" not in p.shown()


def test_a_refusal_before_the_erase_from_the_page(gui, params, tmp_path, monkeypatch):
  """The file goes between the look and the slider: the daemon asks again."""
  from openpilot.sunnypilot.system.eps_flash import release
  p = Page(tmp_path, monkeypatch)
  os.remove(release.V6_TEST_FILE)
  assert not p.tap("update_v6") and not p.c.eps.tried and p.c.held() == "new"
  assert "update_v6" not in p.shown()
