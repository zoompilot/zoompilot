"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > Radar Race Test on the tizi (comma 3X): every state the mici page draws (race_probe_states.py) shows the
same card and button here, and the offroad hold lasts exactly as long as the sub-panel is open. Its own module: the
big UI is chosen at import.
"""
import os
import time

import pytest

os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")  # a full-size 2160x1080 hidden window aborts on macOS

from openpilot.selfdrive.ui.sunnypilot.tests import helpers
from openpilot.selfdrive.ui.sunnypilot.tests.race_probe_states import STATES

PANEL_W, PANEL_H = 2160 - 500 - 2 * 50, 1080 - 50


def page(st, sent=None):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.race_probe import RaceProbeLayout
  layout = RaceProbeLayout(lambda: None, status_source=lambda: st, send=(sent.append if sent is not None else lambda _: None))
  layout._ctl.last = -1e9
  return layout


@pytest.fixture
def stack(gui):
  """The main layout under settings: the bottom of the navigation stack, which never pops."""
  from openpilot.system.ui.widgets.network import NavButton
  if not gui._nav_stack:
    gui.push_widget(NavButton(""))
  yield gui
  while len(gui._nav_stack) > 1:
    gui.pop_widget()


@pytest.mark.parametrize("name", list(STATES))
def test_each_state_shows_the_mici_card_and_button(gui, params, name):
  from openpilot.sunnypilot.system.race_probe import view
  st = STATES[name]
  sent: list = []
  layout = page(st, sent)
  helpers.render(layout, PANEL_W, PANEL_H)
  assert layout._card == view.card(st)
  assert layout._shown == view.buttons(st)
  for a, enabled in view.buttons(st):
    assert layout._buttons[a].enabled == enabled
  assert sent == []


def test_every_card_text_fits_the_panel(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.sunnypilot.system.race_probe import view
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  from openpilot.system.ui.lib.wrap_text import wrap_text
  head, text = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.NORMAL)
  for st in STATES.values():
    c = view.card(st)
    assert measure_text_cached(head, eps_flash.cap(c.title), eps_flash.HEADER_FONT).x <= PANEL_W
    assert len(wrap_text(text, c.detail, eps_flash.TEXT_FONT, PANEL_W) if c.detail else []) <= eps_flash.DETAIL_LINES


def test_the_buttons_write_the_command(gui, params):
  sent: list = []
  layout = page(STATES["idle"], sent)
  layout._buttons["start"]._click_callback()
  layout._buttons["stop"]._click_callback()
  assert [c["cmd"] for c in sent] == ["start", "stop"]


def test_the_hold_lasts_while_the_sub_panel_is_open(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.race_probe_page import SCREEN_TIMEOUT_S, RaceProbeController
  PAGE = RaceProbeController.PAGE
  from openpilot.selfdrive.ui.ui_state import device
  from openpilot.system.hardware.hardwared import eps_page_holds
  layout = page(STATES["running"])
  layout.show_event()
  assert layout._ctl.holding and device.interactive_timeout == SCREEN_TIMEOUT_S
  helpers.wait_until(lambda: eps_page_holds(params.get(PAGE), time.monotonic()))
  layout.hide_event()
  assert not layout._ctl.holding and device.interactive_timeout != SCREEN_TIMEOUT_S
  helpers.wait_until(lambda: params.get(PAGE) is None)


def test_a_missed_hide_still_ends_the_hold(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  layout = page(STATES["idle"])
  layout.show_event()
  layout._drawn -= eps_flash.LOST_S + 1
  layout._ctl.tick()
  assert not layout._ctl.holding


@pytest.mark.parametrize("brand,long,visible", [("mazda", True, True), ("mazda", False, False), ("toyota", True, False)])
def test_the_developer_panel_opens_and_closes_the_page(stack, params, monkeypatch, brand, long, visible):
  from opendbc.car.structs import car
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.developer import DeveloperLayoutSP
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.race_probe import RaceProbeLayout
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(brand=brand, openpilotLongitudinalControl=long))
  monkeypatch.setattr(ui_state, "is_offroad", lambda: True)
  dev = DeveloperLayoutSP()
  assert dev.race_probe_btn in dev.items and dev.race_probe_btn.is_visible == visible
  dev.show_event()
  dev._open_race_probe()
  assert isinstance(dev._eps_flash, RaceProbeLayout) and dev._eps_flash._ctl.holding
  shown = dev._eps_flash
  helpers.render(dev, PANEL_W, PANEL_H)
  assert shown._drawn > 0
  dev.hide_event()             # settings closed
  assert dev._eps_flash is None and not shown._ctl.holding


def test_the_page_opens_only_offroad(stack, params, monkeypatch):
  from opendbc.car.structs import car
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import developer
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(brand="mazda", openpilotLongitudinalControl=True))
  monkeypatch.setattr(ui_state, "is_offroad", lambda: False)
  dev = developer.DeveloperLayoutSP()
  assert not dev.race_probe_btn.action_item.enabled
  dev._open_race_probe()
  assert dev._eps_flash is None


def test_the_page_closes_itself_when_the_car_leaves_park(stack):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.race_probe import RaceProbeLayout
  closed = []
  st = {"t": time.monotonic(), "state": "idle", "drive": True}
  layout = RaceProbeLayout(lambda: closed.append(1), status_source=lambda: st, send=lambda _: None)
  layout._ctl.open()
  layout._ctl.last = -1e9
  layout._ctl.poll()
  layout._ctl.last = -1e9
  layout._ctl.poll()
  assert closed == [1], "once"
  layout._ctl.hold(False)
  st = {"t": time.monotonic(), "state": "running", "drive": True}
  closed.clear()
  layout._ctl.open()
  layout._ctl.last = -1e9
  layout._ctl.poll()
  assert closed == [], "a run ends itself first"
  layout._ctl.hold(False)
