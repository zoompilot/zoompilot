"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > EPS Firmware on the tizi (comma 3X): every state the mici page draws (eps_flash_states.py) shows the same
card and buttons here and fits the panel, an erase waits for its dialog, and the offroad hold lasts exactly as long
as the sub-panel is open, dialogs over it included. Its own module: the big UI is chosen at import.
"""
import os
import time

import pytest

os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")  # a full-size 2160x1080 hidden window aborts on macOS

from openpilot.selfdrive.ui.sunnypilot.tests import helpers
from openpilot.selfdrive.ui.sunnypilot.tests.eps_flash_states import STATES

# the settings panel's content rect on the 3X: 2160 wide less the 500 px sidebar and 50 px margins, 1080 less 50
PANEL_W, PANEL_H = 2160 - 500 - 2 * 50, 1080 - 50


def render(widget):
  helpers.render(widget, PANEL_W, PANEL_H)


def page(st, sent=None):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.eps_flash import EpsFlashLayout
  layout = EpsFlashLayout(lambda: None, status_source=lambda: st, send=(sent.append if sent is not None else lambda _: None))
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
def test_each_state_shows_the_mici_card_and_buttons_and_fits(gui, params, name):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.sunnypilot.system.eps_flash import view
  st = STATES[name]
  sent: list = []
  layout = page(st, sent)
  render(layout)
  assert layout._card == view.card(st)
  assert layout._shown == view.buttons(st)
  for a, enabled in view.buttons(st):
    assert layout._buttons[a].enabled == enabled
  # the text never runs into the button row
  assert layout.content_bottom <= PANEL_H - eps_flash.BUTTON_H - 20, (name, layout.content_bottom)
  assert sent == []


def test_every_card_text_fits_the_panel(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.sunnypilot.system.eps_flash import view
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  head, body, bold = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.NORMAL), gui_app.font(FontWeight.SEMI_BOLD)
  for name, st in STATES.items():
    c = view.card(st)
    assert measure_text_cached(head, eps_flash.cap(c.title), eps_flash.HEADER_FONT).x <= PANEL_W, (name, c.title)
    assert measure_text_cached(body, c.sub, eps_flash.TEXT_FONT).x <= PANEL_W, (name, c.sub)
    assert len(eps_flash.detail_lines(body, c, PANEL_W)) <= eps_flash.DETAIL_LINES, (name, c.detail)
    for label, mark, _ in view.steps_all(st):
      room = PANEL_W - 2 * eps_flash.STEPS_PAD - 40
      assert measure_text_cached(bold, f"{label}{mark}", eps_flash.TEXT_FONT).x <= room, (name, label)
    assert measure_text_cached(body, eps_flash.note_text(st), eps_flash.TEXT_FONT).x <= PANEL_W, name


def test_every_button_label_fits_on_one_line(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.sunnypilot.system.eps_flash import view
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  font = gui_app.font(FontWeight.MEDIUM)
  for name, st in STATES.items():
    shown = view.buttons({**st, "log": st.get("log") or "x"})      # the log button too, at its longest
    bw = eps_flash.button_width(len(shown), PANEL_W)
    for a, _ in shown:
      label = eps_flash.cap(view.log_title(st) if a == "log" else view.TITLES[a])
      assert measure_text_cached(font, label, eps_flash.BUTTON_FONT).x <= bw - 2 * 20, (name, label, bw)


def test_three_buttons_share_the_row(gui, params):
  st = STATES["unfinished"]
  layout = page({**st, "log": "x"})
  render(layout)
  rects = [layout._buttons[a].rect for a, _ in layout._shown]
  assert len(rects) == 3 and rects[-1].x + rects[-1].width <= PANEL_W + 1


def test_opening_reads_and_an_erase_waits_for_its_dialog(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.system.ui.widgets.button import ButtonStyle
  sent: list = []
  layout = page(STATES["stock_backed_up"], sent)
  layout.show_event()
  try:
    assert [c["cmd"] for c in sent] == ["identify"]
    layout._on_action("install")
    dialog = stack.get_active_widget()
    assert isinstance(dialog, eps_flash.ConfirmDialog) and dialog._confirm_button._button_style == ButtonStyle.DANGER
    assert [c["cmd"] for c in sent] == ["identify"], "nothing until confirmed"
    dialog._cancel_button_callback()
    assert [c["cmd"] for c in sent] == ["identify"]
    layout._on_action("install")
    stack.get_active_widget()._confirm_button_callback()
    assert [c["cmd"] for c in sent] == ["identify", "install"]
    layout._on_action("backup")
    assert [c["cmd"] for c in sent] == ["identify", "install", "backup"], "a backup erases nothing: no dialog"
    layout._ctl.status = STATES["unfinished_ask_parked"]
    layout._on_action("restore_stock")
    layout._ctl.status = STATES["unfinished"]
    stack.get_active_widget()._confirm_button_callback()
    assert sent[-1]["parked"] is True and "parked" not in sent[1], "the answer to the question that was on the screen"
  finally:
    layout.hide_event()


@pytest.mark.parametrize("a", ["install", "update", "restore_stock", "finish"])
def test_every_erase_has_a_dialog_and_a_red_button(a):
  from openpilot.sunnypilot.system.eps_flash import view
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.eps_flash import button_style
  from openpilot.system.ui.widgets.button import ButtonStyle
  assert a in view.SLIDER and a in view.CONFIRM
  assert button_style(a, first=True) == ButtonStyle.DANGER
  assert set(view.CONFIRM) == set(view.SLIDER)


def test_the_log_is_text(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  st = STATES["backed_up"]
  html = eps_flash.log_html(st)
  assert "Backed up" in html and "Backup saved." in html and "eps_flash/logs" in html
  assert "<b>" not in eps_flash.log_html({"plain": ["<b>x</b>"]}), "status text is escaped"
  layout = page(st)
  layout._on_action("log")
  assert isinstance(stack.get_active_widget(), eps_flash.HtmlModal)


def _beat(params):
  from openpilot.system.hardware.hardwared import eps_page_holds
  helpers.wait_until(lambda: eps_page_holds(params.get("EpsFlashPage"), time.monotonic()))


def test_the_hold_lasts_while_open_dialogs_included(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import SCREEN_TIMEOUT_S
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.selfdrive.ui.ui_state import device
  layout = page(STATES["stock_backed_up"])
  layout.show_event()
  assert layout._ctl.holding and device.interactive_timeout == SCREEN_TIMEOUT_S
  assert layout._ctl.tick in stack._nav_stack_ticks
  _beat(params)
  # a dialog over settings: the big UI stops drawing the page, the hold stays
  layout._on_action("install")
  layout._drawn -= 60
  layout._ctl.beat = 0.0
  layout._ctl.tick()
  assert layout._ctl.holding
  stack.get_active_widget()._cancel_button_callback()
  # settings closed (or another panel picked): hide_event ends it
  layout.hide_event()
  assert not layout._ctl.holding and device.interactive_timeout != SCREEN_TIMEOUT_S
  assert layout._ctl.tick not in stack._nav_stack_ticks
  helpers.wait_until(lambda: params.get("EpsFlashPage") is None)
  assert eps_flash.LOST_S < 3.0, "under page.FRESH_S, or hardwared could hold a page nobody sees"


def test_the_frame_a_long_dialog_pops_keeps_the_hold(stack, params, monkeypatch):
  # the app runs the nav stack ticks before it draws: on the frame a dialog that was up for minutes pops, the tick
  # must not find the page lost (the heartbeat would vanish for a frame, and hardwared could start going onroad)
  removed = []
  layout = page(STATES["stock_backed_up"])
  layout.show_event()
  try:
    render(layout)
    layout._on_action("install")
    for _ in range(3):
      layout._drawn -= 60       # minutes reading the dialog; the page is not drawn under it
      layout._ctl.tick()
    monkeypatch.setattr(params, "remove", lambda k: removed.append(k))
    stack.get_active_widget()._confirm_button_callback()
    layout._ctl.tick()          # the first frame after the pop, before render
    assert layout._ctl.holding and removed == []
  finally:
    monkeypatch.undo()
    layout.hide_event()


def test_a_dialog_left_after_the_page_closed_sends_nothing(stack, params):
  sent: list = []
  layout = page(STATES["stock_backed_up"], sent)
  layout.show_event()
  layout._on_action("install")
  dialog = stack.get_active_widget()
  layout.hide_event()           # the screen timed out under the dialog: settings closed
  dialog._confirm_button_callback()
  assert [c["cmd"] for c in sent] == ["identify"]


def test_a_missed_hide_still_ends_the_hold(stack, params):
  layout = page(STATES["stock_backed_up"])
  layout.show_event()
  try:
    render(layout)
    layout._ctl.tick()
    assert layout._ctl.holding
    layout._drawn -= 60         # not drawn, nothing over settings
    layout._ctl.tick()
    assert not layout._ctl.holding
    render(layout)              # back on screen: holds again
    assert layout._ctl.holding
  finally:
    layout.hide_event()


def test_a_running_job_restarts_the_screen_timeout(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import SCREEN_TIMEOUT_S
  from openpilot.selfdrive.ui.ui_state import device
  layout = page(STATES["backing_up"])
  layout.show_event()
  try:
    render(layout)
    device._interaction_time = time.monotonic() - 1
    layout._ctl.beat = 0.0
    layout._ctl.tick()
    assert device._interaction_time > time.monotonic() + SCREEN_TIMEOUT_S - 5
  finally:
    layout.hide_event()


@pytest.mark.parametrize("brand,visible", [("mazda", True), ("toyota", False)])
def test_the_developer_panel_opens_and_closes_the_page(stack, params, monkeypatch, brand, visible):
  from opendbc.car.structs import car
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.developer import DeveloperLayoutSP
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.eps_flash import EpsFlashLayout
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(brand=brand))
  monkeypatch.setattr(ui_state, "is_offroad", lambda: True)
  dev = DeveloperLayoutSP()
  assert dev.eps_flash_btn in dev.items and dev.eps_flash_btn.is_visible == visible
  dev.show_event()
  dev._open_eps_flash()
  assert isinstance(dev._eps_flash, EpsFlashLayout) and dev._eps_flash._ctl.holding
  shown = dev._eps_flash
  helpers.render(dev, PANEL_W, PANEL_H)
  assert shown._drawn > 0
  dev.hide_event()             # settings closed
  assert dev._eps_flash is None and not shown._ctl.holding
  dev._open_eps_flash()
  dev.show_event()             # back to Developer: the list, not the page
  assert dev._eps_flash is None


def test_the_page_opens_only_offroad(stack, params, monkeypatch):
  # unlike the mici: the hand-back to offroad sends this UI home, which would close the page and drop its hold
  from opendbc.car.structs import car
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import developer
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(brand="mazda"))
  monkeypatch.setattr(ui_state, "is_offroad", lambda: False)    # onroad, parked or not
  dev = developer.DeveloperLayoutSP()
  assert not dev.eps_flash_btn.action_item.enabled
  dev._open_eps_flash()
  assert dev._eps_flash is None


def test_the_lock_alert_fits_the_drive_screen(gui, params):
  # one line each, never wrapped (AlertRenderer._draw_centered); the sidebar may be open
  from openpilot.selfdrive.selfdrived.events import ET
  from openpilot.selfdrive.ui import UI_BORDER_SIZE
  from openpilot.selfdrive.ui.layouts.sidebar import SIDEBAR_WIDTH
  from openpilot.selfdrive.ui.onroad import alert_renderer as r
  from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EVENTS_ZP, EventNameZP
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  a = EVENTS_ZP[EventNameZP.angleEpsFlashLocked][ET.PERMANENT]
  room = 2160 - SIDEBAR_WIDTH - 2 * (UI_BORDER_SIZE + r.ALERT_MARGIN + r.ALERT_PADDING)
  assert measure_text_cached(gui_app.font(FontWeight.BOLD), a.alert_text_1, r.ALERT_FONT_BIG).x <= room
  assert measure_text_cached(gui_app.font(FontWeight.NORMAL), a.alert_text_2, r.ALERT_FONT_SMALL).x <= room
