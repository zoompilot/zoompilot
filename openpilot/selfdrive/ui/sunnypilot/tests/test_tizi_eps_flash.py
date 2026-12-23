"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > EPS Firmware on the tizi (comma 3X): every state (eps_flash_states.py) renders its rows and its full screen with
nothing cut, an erase waits for its dialog, and the offroad hold lasts exactly as long as the sub-panel is open, dialogs and
the job screen over it included. Its own module: the big UI is chosen at import.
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


def poll(layout, st=None):
  if st is not None:
    layout._ctl._status_source = lambda: st
  layout._ctl.last = -1e9
  render(layout)


@pytest.mark.parametrize("name", list(STATES))
def test_each_state_renders_with_nothing_cut(stack, params, monkeypatch, name):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.sunnypilot.system.eps_flash import view
  st, sent = STATES[name], []
  layout = page(st, sent)
  layout.show_event()
  drawn = helpers.Drawn(monkeypatch)
  try:
    poll(layout)
    render(layout)                              # a row takes its height from its text on the frame before
    r = view.rows(st)
    want = ["Installed", r.installed, "EPS Firmware", r.available, r.label.upper(), r.text]
    want += ["Restore Stock", "RESTORE"] if r.restore is not None else []
    want += ["Last Operation", "LOG"] if st.get("log") else []
    assert layout.rows == r and drawn.wrong(lambda: render(layout), want, (0, 0, PANEL_W, PANEL_H)) == []
    assert layout.firmware.action_item.enabled == r.enabled and layout.restore.is_visible == (r.restore is not None)
    assert layout.restore.action_item.enabled == bool(r.restore)
    # everything on one screen: nothing to scroll to
    assert sum(i.rect.height for i in layout._list._items if i.is_visible) <= PANEL_H - 160
    going, prompt = view.progress(st), view.prompt(st)
    over = stack.get_active_widget()
    assert (over is layout._job) == (going is not None or prompt is not None)
    if over is layout._job:
      if going is not None:
        want = [eps_flash.cap(going.title), going.text] + (["Stop"] if ("stop", True) in view.buttons(st) else [])
      else:
        want = [prompt.title, prompt.text] + (["Back"] if prompt.leave else []) + ([prompt.label] if prompt.leave and prompt.action else [])
      helpers.render(over, 2160, 1080)
      assert drawn.wrong(lambda: helpers.render(over, 2160, 1080), want, (0, 0, 2160, 1080)) == []
    assert [c["cmd"] for c in sent] == ["identify"]
  finally:
    layout.hide_event()
  assert stack.get_active_widget() is not layout._job, "it goes with the page"


def test_every_dialog_fits(stack, params, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.sunnypilot.system.eps_flash import view
  drawn = helpers.Drawn(monkeypatch)
  for name, st in STATES.items():
    for a in [a for a, on in view.buttons(st) if on and a in view.CONFIRM and (a != "stop" or st["action"] == "backup")]:
      d = eps_flash.ConfirmDialog(view.confirm(a, st), eps_flash.cap(view.TITLES[a]))
      helpers.render(d, 2160, 1080)
      bad = drawn.wrong(lambda d=d: helpers.render(d, 2160, 1080), [view.confirm(a, st), eps_flash.cap(view.TITLES[a])], (0, 0, 2160, 1080))
      assert bad == [], (name, a)


def test_opening_reads_and_an_erase_waits_for_its_dialog(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  from openpilot.system.ui.widgets.button import ButtonStyle
  sent: list = []
  layout = page(STATES["stock_backed_up"], sent)
  layout.show_event()
  try:
    assert [c["cmd"] for c in sent] == ["identify"]
    layout.act("install")
    dialog = stack.get_active_widget()
    assert isinstance(dialog, eps_flash.ConfirmDialog) and dialog._confirm_button._button_style == ButtonStyle.PRIMARY
    assert [c["cmd"] for c in sent] == ["identify"], "nothing until confirmed"
    dialog._cancel_button_callback()
    assert [c["cmd"] for c in sent] == ["identify"]
    layout.act("install")
    stack.get_active_widget()._confirm_button_callback()
    assert [c["cmd"] for c in sent] == ["identify", "install"]
    layout.act("backup")
    assert [c["cmd"] for c in sent] == ["identify", "install", "backup"], "a backup erases nothing: no dialog"
    layout._ctl.status = STATES["unfinished_ask_parked"]
    layout.act("restore_stock")
    layout._ctl.status = STATES["unfinished"]
    stack.get_active_widget()._confirm_button_callback()
    assert sent[-1]["parked"] is True and "parked" not in sent[1], "the answer to the question that was on the screen"
    # red only where a part refused before
    layout._ctl.status = STATES["angle_marked"]
    layout.act("update")
    assert stack.get_active_widget()._confirm_button._button_style == ButtonStyle.DANGER
  finally:
    layout.hide_event()


def test_a_run_from_the_row_to_the_end(stack, params):
  sent: list = []
  layout = page(STATES["v6_offered"], sent)
  layout.show_event()
  try:
    poll(layout)
    assert stack.get_active_widget() is not layout._job
    layout.act(layout.rows.action)
    stack.get_active_widget()._confirm_button_callback()
    assert (sent[-1]["cmd"], sent[-1]["rom"]) == ("update", "R")
    poll(layout, STATES["v6_updating"])
    assert stack.get_active_widget() is layout._job and layout.going is not None and layout._ctl._in_view()
    layout._drawn -= 60                         # the job screen covers the page for minutes
    layout._ctl.tick()
    assert layout._ctl.holding
    layout._ctl._status_source = lambda: STATES["v6_updated"]
    layout._ctl.last = -1e9
    helpers.render(layout._job, 2160, 1080)     # the job screen reads the status itself
    assert layout.going is None and layout.prompt.title == "V6 Installed"
    layout.leave_end()
    assert stack.get_active_widget() is not layout._job and layout.rows.installed == "V6"
    poll(layout)
    assert layout.prompt is None, "read once"
  finally:
    layout.hide_event()


def test_a_backup_asks_before_it_stops(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  sent: list = []
  layout = page(STATES["backing_up"], sent)
  layout.show_event()
  try:
    poll(layout)
    layout.act("stop")
    dialog = stack.get_active_widget()
    assert isinstance(dialog, eps_flash.ConfirmDialog) and [c["cmd"] for c in sent] == ["identify"]
    dialog._confirm_button_callback()
    assert [c["cmd"] for c in sent] == ["identify", "stop"] and stack.get_active_widget() is layout._job
    layout.act("stop")
    poll(layout, STATES["backed_up"])           # it ended under the question
    assert stack.get_active_widget() not in (layout._job, dialog)
  finally:
    layout.hide_event()


def test_the_log_is_text(stack, params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import eps_flash
  st = STATES["backed_up"]
  html = eps_flash.log_html(st)
  assert "Backed up" in html and "Backup saved." in html and "eps_flash/logs" in html
  assert "<b>" not in eps_flash.log_html({"plain": ["<b>x</b>"]}), "status text is escaped"
  layout = page(st)
  layout.act("log")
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
  layout.act("install")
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
    layout.act("install")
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
  layout.act("install")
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


@pytest.mark.parametrize("allowed", [False, True])
def test_onroad_the_page_opens_parked_and_says_so_otherwise(stack, params, monkeypatch, allowed):
  from opendbc.car.structs import car
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import developer
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(brand="mazda"))
  monkeypatch.setattr(ui_state, "is_offroad", lambda: False)
  monkeypatch.setattr(developer, "page_allowed", lambda: allowed)
  under = stack.get_active_widget()
  dev = developer.DeveloperLayoutSP()
  assert dev.eps_flash_btn.action_item.enabled
  dev.show_event()
  dev._open_eps_flash()
  assert (dev._eps_flash is not None) == allowed and (stack.get_active_widget() is under) == allowed
  dev.hide_event()


@pytest.mark.parametrize("holds", [False, True])
def test_going_offroad_leaves_an_open_page_alone(gui, params, monkeypatch, holds):
  from types import SimpleNamespace
  from openpilot.selfdrive.ui.layouts import main
  monkeypatch.setattr(main, "offroad_page_holds", lambda *_: holds)
  for started in (False, True):
    went = []
    monkeypatch.setattr(main.ui_state, "started", started)
    main.MainLayout._handle_onroad_transition(SimpleNamespace(_prev_onroad=not started, _set_mode_for_state=lambda went=went: went.append(1)))
    assert bool(went) == (started or not holds), "going onroad always shows the road"
