"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# Developer > EPS firmware: every page state renders, shows the view model's cards and only its buttons, and a
# button only writes EpsFlashCommand (erasing actions after a confirmation page). Set EPS_FLASH_SHOTS=<dir> to
# save one screenshot per state there (never into the tree: no new tracked PNGs).

import os

import pytest

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.selfdrive.ui.sunnypilot.tests import helpers
from openpilot.selfdrive.ui.sunnypilot.tests.eps_flash_states import STATES


def render(widget):
  helpers.render(widget, 536, 240)


@pytest.mark.parametrize("name", list(STATES))
def test_each_state_renders_its_cards_and_buttons(gui, params, name):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  from openpilot.sunnypilot.system.eps_flash import view
  st = STATES[name]
  sent = []
  layout = EpsFlashLayoutMici(status_source=lambda: st, send=sent.append)
  layout._ctl.last = -1e9
  render(layout)
  want = view.buttons(st)
  assert [a for a, b in layout._buttons.items() if b.is_visible] == sorted((a for a, _ in want), key=list(view.ACTIONS).index)
  for a, enabled in want:
    assert layout._buttons[a].enabled == enabled
  assert layout._card.card == view.card(st)
  assert layout._note.is_visible == (view.note(st) is not None)
  assert layout._steps.is_visible == (view.steps(st) is not None)
  assert sent == []
  shots = os.environ.get("EPS_FLASH_SHOTS")
  if shots:
    import pyray as rl
    os.makedirs(shots, exist_ok=True)
    rl.take_screenshot(os.path.join(shots, f"eps_flash_{name}.png"))


@pytest.mark.parametrize("name", ["backup_compare_failed", "backed_up"])
def test_the_log_page_is_text_not_buttons(gui, params, name):
  from openpilot.selfdrive.ui.mici.widgets.button import BigButton
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import GuideCard, LogPage
  from openpilot.sunnypilot.system.eps_flash import view
  st = STATES[name]
  page = LogPage(st)
  render(page)
  items = page._scroller.items
  assert isinstance(items[0], GuideCard) and items[0].card == view.log_card(st)
  assert not any(isinstance(w, BigButton) for w in items)


def test_opening_reads_and_erasing_actions_open_the_slider(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  from openpilot.system.ui.lib.application import gui_app
  sent = []
  layout = eps_flash.EpsFlashLayoutMici(status_source=lambda: STATES["stock_backed_up"], send=sent.append)
  layout.show_event()
  assert [c["cmd"] for c in sent] == ["identify"]
  pushed = []
  orig = gui_app.push_widget
  gui_app.push_widget = pushed.append
  try:
    layout._on_action("install")
    layout._on_action("backup")
  finally:
    gui_app.push_widget = orig
  assert len(pushed) == 1 and isinstance(pushed[0], eps_flash.BigConfirmationDialog)
  assert [c["cmd"] for c in sent] == ["identify", "backup"], "install waits for the slider; a backup needs none"


def test_the_drivers_word_that_the_car_is_parked_goes_with_the_command_it_was_asked_for(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  from openpilot.system.ui.lib.application import gui_app
  sent, pushed = [], []
  layout = eps_flash.EpsFlashLayoutMici(status_source=lambda: None, send=sent.append)
  layout.show_event()
  orig = gui_app.push_widget
  gui_app.push_widget = pushed.append
  try:
    layout._ctl.status = STATES["unfinished_ask_parked"]
    layout._on_action("restore_stock")
    layout._ctl.status = STATES["unfinished"]        # the signal is back: nothing is asked
    layout._on_action("restore_stock")
  finally:
    gui_app.push_widget = orig
  for d in pushed:
    d._confirm_callback()
  assert [c.get("parked") for c in sent if c["cmd"] == "restore_stock"] == [True, None]
  # each line of its label is clear of the slider's handle (520 px, the handle 180)
  from openpilot.system.ui.lib.application import FontWeight
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  label = eps_flash.view.slider("restore_stock", STATES["unfinished_ask_parked"])
  assert all(measure_text_cached(gui_app.font(FontWeight.DISPLAY), t, 48).x <= 520 - 180 for t in label.split("\n"))


def test_the_developer_page_carries_the_entry_for_a_mazda(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.developer import DeveloperLayoutMiciSP
  layout = DeveloperLayoutMiciSP()
  assert layout._eps_flash_btn in layout._scroller.items


def test_the_page_carries_no_angle_mode_toggle(gui, params):
  # it is a Steering setting (test_mici_angle_mode_toggle.py): the page holds the device offroad
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  layout = EpsFlashLayoutMici(status_source=lambda: STATES["angle_firmware"], send=lambda _: None)
  assert not hasattr(layout, "_angle_mode")


def test_the_car_setup_reads_the_angle_mode():
  from openpilot.sunnypilot.selfdrive.car.interfaces import initialize_params

  class P:
    def get(self, k, return_default=False):
      return False if k == "MazdaEpsAngleMode" else None
  assert {"MazdaEpsAngleMode": False} in initialize_params(P())


def test_the_page_holds_offroad_and_the_screen_while_on_the_stack(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import SCREEN_TIMEOUT_S
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  from openpilot.selfdrive.ui.ui_state import device
  from openpilot.system.ui.lib.application import gui_app
  from openpilot.system.hardware.hardwared import eps_page_holds
  import time
  if not gui_app._nav_stack:
    gui_app.push_widget(eps_flash.GreyBigButton("", ""))   # the home layout under the page; the bottom of the stack never pops
  layout = eps_flash.EpsFlashLayoutMici(status_source=lambda: STATES["stock_backed_up"], send=lambda _: None)
  gui_app.push_widget(layout)
  try:
    assert device.interactive_timeout == SCREEN_TIMEOUT_S
    params.put("EpsFlashPage", time.monotonic(), block=True)     # the tick's own put is non-blocking
    layout._ctl.beat = 0.0
    layout._ctl.tick()
    deadline = time.monotonic() + 2
    while not eps_page_holds(params.get("EpsFlashPage"), time.monotonic()) and time.monotonic() < deadline:
      time.sleep(0.01)
    assert eps_page_holds(params.get("EpsFlashPage"), time.monotonic())
    # a slider over the page keeps the hold: the page is still on the stack
    gui_app.push_widget(eps_flash.BigConfirmationDialog("slide", eps_flash._warning_icon(), lambda: None, red=True))
    layout._ctl.tick()
    assert layout._ctl.holding and device.interactive_timeout == SCREEN_TIMEOUT_S
    gui_app.pop_widget()
  finally:
    gui_app.pop_widget()
  layout._ctl.tick()
  assert not layout._ctl.holding and device.interactive_timeout != SCREEN_TIMEOUT_S
  deadline = time.monotonic() + 2
  while params.get("EpsFlashPage") is not None and time.monotonic() < deadline:
    time.sleep(0.01)
  assert params.get("EpsFlashPage") is None


def test_the_hold_needs_a_fresh_heartbeat():
  from openpilot.system.hardware.hardwared import eps_page_holds
  from openpilot.sunnypilot.system.eps_flash.page import FRESH_S
  assert eps_page_holds(100.0, 101.0) and eps_page_holds(100.0, 100.0 + FRESH_S - 0.5)
  assert not eps_page_holds(100.0, 100.0 + FRESH_S + 0.5) and not eps_page_holds(None, 1.0) and not eps_page_holds(105.0, 100.0)


@pytest.mark.parametrize("st,want", [(None, ("Flasher not running", "Restart the comma.")),
                                     ({"t": 0.0, "state": "idle"}, ("Flasher not running", "Restart the comma."))])
def test_a_dead_flasher_is_named(gui, params, st, want):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  layout = EpsFlashLayoutMici(status_source=lambda: st, send=lambda _: None)
  layout._ctl.opened -= 60
  layout._ctl.last = -1e9
  render(layout)
  assert (layout._card.card.title, layout._card.card.detail) == (want[0].lower(), want[1])


def test_the_entry_opens_offroad_or_parked(gui, params):
  from types import SimpleNamespace
  from unittest import mock
  from opendbc.car.structs import car
  from openpilot.selfdrive.ui.sunnypilot import eps_flash_page as page
  P, D = car.CarState.GearShifter.park, car.CarState.GearShifter.drive
  for offroad, standstill, gear, want in ((True, False, D, True), (False, True, P, True), (False, True, D, False),
                                          (False, False, P, False)):
    sm = {"carState": SimpleNamespace(standstill=standstill, gearShifter=gear)}
    with mock.patch.object(page.ui_state, "is_offroad", return_value=offroad), \
         mock.patch.object(page.ui_state, "sm", sm):
      assert page.page_allowed() is want


def test_a_running_job_restarts_the_screen_timeout(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import SCREEN_TIMEOUT_S
  # a backup takes 30-60 min: while it runs, the timeout counts from now, not from when the page opened
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  from openpilot.selfdrive.ui.ui_state import device
  from openpilot.system.ui.lib.application import gui_app
  import time
  if not gui_app._nav_stack:
    gui_app.push_widget(eps_flash.GreyBigButton("", ""))
  st = {"identity": {"where": "app", "f188": "KSD5-3210X-C-00"}, "busy": True, "state": "running", "action": "backup",
        "pct": 40, "eta_s": 1500}
  layout = eps_flash.EpsFlashLayoutMici(status_source=lambda: st, send=lambda _: None)
  gui_app.push_widget(layout)
  try:
    layout._ctl.status = st
    device._interaction_time = time.monotonic() - 1      # as if the page had been open past the timeout
    layout._ctl.beat = 0.0
    layout._ctl.tick()
    assert device._interaction_time > time.monotonic() + SCREEN_TIMEOUT_S - 5
    # idle: the tick leaves the timer alone
    layout._ctl.status = {**st, "busy": False, "state": "done"}
    device._interaction_time = time.monotonic() + 10
    layout._ctl.beat = 0.0
    layout._ctl.tick()
    assert device._interaction_time < time.monotonic() + 11
  finally:
    gui_app.pop_widget()
  layout._ctl.tick()


def test_every_card_text_fits_the_card(gui, params):
  # the owner's rule: every text fits on the mici, nothing scrolls or is cut. The header and the step line are one
  # line each; the detail is a sentence that wraps into what is left of the card (detail_lines)
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  from openpilot.sunnypilot.system.eps_flash import view
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  from openpilot.system.ui.lib.wrap_text import wrap_text
  room = eps_flash.CARD_W - 2 * eps_flash.GuideCard.PAD_X
  head, body = gui_app.font(FontWeight.DISPLAY), gui_app.font(FontWeight.ROMAN)
  for name, st in STATES.items():
    c = view.card(st)
    assert measure_text_cached(head, c.title, eps_flash.HEADER_FONT).x <= room, (name, c.title)
    assert measure_text_cached(body, c.sub, eps_flash.TEXT_FONT).x <= room, (name, c.sub)
    lines = wrap_text(body, c.detail, eps_flash.TEXT_FONT, room) if c.detail else []
    assert len(lines) <= eps_flash.detail_lines(c), (name, lines)


def test_the_lock_alert_fits_the_drive_screen(gui, params):
  from openpilot.selfdrive.selfdrived.events import ET
  from openpilot.selfdrive.ui.mici.onroad import SIDE_PANEL_WIDTH
  from openpilot.selfdrive.ui.mici.onroad.alert_renderer import ALERT_MARGIN, Alert, AlertRenderer
  from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EVENTS_ZP, EventNameZP
  a = EVENTS_ZP[EventNameZP.angleEpsFlashLocked][ET.PERMANENT]
  r = AlertRenderer(alert_source=lambda: Alert(a.alert_text_1, a.alert_text_2, a.alert_size, a.alert_status))
  w = 536 - SIDE_PANEL_WIDTH
  helpers.render(r, w, 240)
  assert r._alert_text2_label.rect.y + r._alert_text2_label.get_content_height(int(w - 2 * ALERT_MARGIN)) <= 240


def test_the_owners_screen_reads_as_sentences(gui, params):
  from openpilot.sunnypilot.system.eps_flash import view
  assert view.card(STATES["angle_update_low_unrested"]) == \
    view.Card("low battery", "V5, update to V5.1", None, "Battery 11.4 V, needs 11.5 V. Charge the battery.", "warn")
  # never held: the update is offered at once, the card advises the rest that gets the EPS ready
  assert view.card(STATES["angle_update_unrested"]) == \
    view.Card("engine off", "V5, update to V5.1", None, "Press START once for ignition off. Wait 4 min.")
  assert ("update", True) in view.buttons(STATES["angle_update_unrested"])
  assert view.card(STATES["angle_update_car_off"]) == \
    view.Card("engine off", "V5, update to V5.1", 37 / 240, "3:23 left. Keep the engine off.", "busy")
  assert view.card(STATES["angle_update_car_off_low"]).detail == "3:23 left. Charge the battery."
  ready = {**STATES["angle_update_unrested"], "car": {**STATES["angle_update_unrested"]["car"], "rested": True}}
  assert view.card(ready) == view.Card("angle firmware", "V5, update to V5.1", None, "Tap update. About 1 min.")
  refused = {**STATES["angle_update_unrested"], "state": "failed", "action": "update",
             "result": {"reason": "programming", "hint": "cycle"}}
  assert view.card(refused).title == "eps not ready"
  off = {**refused, "car": {**refused["car"], "ignition": False, "engine_off_s": 60.0, "rest_s": 240.0}}
  assert view.card(off) == view.Card("eps not ready", "", 0.25, "3:00 left. Keep the engine off.", "busy")
  due = {**off, "car": {**off["car"], "engine_off_s": 250.0}}
  assert view.card(due) == view.Card("eps not ready", "", None, "Press START twice, no brake.")
  back = {**refused, "car": {**refused["car"], "rested": True}}
  assert view.card(back) == view.Card("eps not ready", "", None, "Ready now: try again.")


def test_the_card_labels_get_room_to_draw(gui, params):
  # the labels start empty, and a label sizes itself from its text when made: without a rect at render they
  # stayed 0 px tall and the card showed only its bar (seen in the app 2026-12-15, every test still green)
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  layout = EpsFlashLayoutMici(status_source=lambda: STATES["guide_install"], send=lambda _: None)
  layout._ctl.last = -1e9
  render(layout)
  render(layout)
  card = layout._card
  for label in (card.header, card.sub, card.detail):
    assert label.rect.height > 0 and label.rect.width > 0, label.text
