"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# Developer > Radar race test on the mici: every state renders the view model's card and only its button, a button
# only writes RaceProbeCommand, and the page holds the device offroad while it is on the navigation stack.

import os
import time

import pytest

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.selfdrive.ui.sunnypilot.tests import helpers
from openpilot.selfdrive.ui.sunnypilot.tests.race_probe_states import STATES


def page(st, sent=None):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.race_probe import RaceProbeLayoutMici
  layout = RaceProbeLayoutMici(status_source=lambda: st, send=(sent.append if sent is not None else lambda _: None))
  layout._ctl.last = -1e9
  return layout


@pytest.mark.parametrize("name", list(STATES))
def test_each_state_renders_its_card_and_button(gui, params, name):
  from openpilot.sunnypilot.system.race_probe import view
  st = STATES[name]
  sent: list = []
  layout = page(st, sent)
  helpers.render(layout, 536, 240)
  want = view.buttons(st)
  assert [a for a, b in layout._buttons.items() if b.is_visible] == [a for a, _ in want]
  for a, enabled in want:
    assert layout._buttons[a].enabled == enabled
  assert layout._card.card == view.card(st)
  assert sent == []


def test_every_card_fits_the_mici_card(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  from openpilot.sunnypilot.system.race_probe import view
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  from openpilot.system.ui.lib.wrap_text import wrap_text
  head, text = gui_app.font(FontWeight.DISPLAY), gui_app.font(FontWeight.ROMAN)
  blockers = [{"state": "waiting", "blocker": b} for b in view.WAITING]
  ends = [{"state": "idle", "end": "interrupted", "why": w} for w in view.INTERRUPTED]
  ends += [{"state": "idle", "end": "error", "why": w} for w in view.ERRORS]
  ends += [{"state": "idle", "end": "done", "result": {"outcome": "inconclusive", "why": w}} for w in view.INCONCLUSIVE]
  cards = [view.card(st) for st in [*STATES.values(), *blockers, *ends]] + [view.card(None, True), view.card(None)]
  for c in cards:
    assert measure_text_cached(head, c.title, eps_flash.HEADER_FONT).x <= eps_flash.TEXT_W, c.title
    assert measure_text_cached(text, c.sub, eps_flash.TEXT_FONT).x <= eps_flash.TEXT_W, c.sub
    lines = wrap_text(text, c.detail, eps_flash.TEXT_FONT, eps_flash.TEXT_W) if c.detail else []
    assert len(lines) <= eps_flash.detail_lines(c), (c.title, c.detail, lines)


def test_the_buttons_write_the_command(gui, params):
  sent: list = []
  layout = page(STATES["idle"], sent)
  helpers.render(layout, 536, 240)
  layout._buttons["start"]._click_callback()
  assert [c["cmd"] for c in sent] == ["start"] and abs(sent[0]["t"] - time.monotonic()) < 1.0
  layout = page(STATES["running"], sent)
  helpers.render(layout, 536, 240)
  layout._buttons["stop"]._click_callback()
  assert [c["cmd"] for c in sent] == ["start", "stop"] and sent[0]["id"] != sent[1]["id"]


def test_the_page_holds_offroad_while_on_the_stack(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.race_probe_page import SCREEN_TIMEOUT_S, RaceProbeController
  PAGE = RaceProbeController.PAGE
  from openpilot.selfdrive.ui.ui_state import device
  from openpilot.system.hardware.hardwared import eps_page_holds
  from openpilot.system.ui.widgets.network import NavButton
  layout = page(STATES["idle"])
  if not gui._nav_stack:
    gui.push_widget(NavButton(""))     # the bottom of the stack never pops
  gui.push_widget(layout)
  try:
    assert layout._ctl.holding and device.interactive_timeout == SCREEN_TIMEOUT_S
    helpers.wait_until(lambda: eps_page_holds(params.get(PAGE), time.monotonic()))
  finally:
    gui.pop_widget()
  layout._ctl.tick()
  assert not layout._ctl.holding and device.interactive_timeout != SCREEN_TIMEOUT_S
  helpers.wait_until(lambda: params.get(PAGE) is None)


@pytest.mark.parametrize("brand,long,visible", [("mazda", True, True), ("mazda", False, False), ("toyota", True, False)])
def test_the_developer_page_offers_it_to_a_mazda_with_openpilot_long(gui, params, monkeypatch, brand, long, visible):
  from opendbc.car.structs import car
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.developer import DeveloperLayoutMiciSP
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(brand=brand, openpilotLongitudinalControl=long))
  layout = DeveloperLayoutMiciSP()
  assert layout._race_probe_btn in layout._scroller.items
  assert layout._race_probe_btn.is_visible == visible
