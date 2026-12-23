"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# Developer > EPS firmware: every page state renders with nothing cut, shows what the view model says first and only its buttons,
# and a button only writes EpsFlashCommand (erasing actions after a confirmation page).

import os

import pytest

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.selfdrive.ui.sunnypilot.tests import helpers
from openpilot.selfdrive.ui.sunnypilot.tests.eps_flash_states import STATES


def render(widget):
  helpers.render(widget, 536, 240)


def page(st, sent=None):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  layout = EpsFlashLayoutMici(status_source=lambda: st, send=(sent if sent is not None else []).append)
  layout._ctl.last = -1e9
  return layout


def poll(layout):
  layout._ctl.last = -1e9
  render(layout)


@pytest.mark.parametrize("name", list(STATES))
def test_each_state_shows_the_first_thing_first_and_nothing_is_cut(gui, params, monkeypatch, name):
  import raylib_nb as rl
  from openpilot.sunnypilot.system.eps_flash import view
  st, sent = STATES[name], []
  layout = page(st, sent)
  said, want = view.brief(st), dict(view.buttons(st))
  drawn, screen = helpers.Drawn(monkeypatch), (0, 0, 536, 240)
  render(layout)
  assert layout.said == said and sent == []
  if isinstance(said, view.Progress):
    # one screen, with the stop button where stopping is safe and nothing to scroll to
    assert drawn.wrong(lambda: render(layout), [said.title, said.line, said.big], screen) == []
    assert layout._progress.stop.is_visible == want.get("stop", False)
    return
  assert {a: b.enabled for a, b in layout._buttons.items() if b.is_visible} == want
  assert layout._note.is_visible == view.note(st)
  shown = [w for w in layout._scroller.items if w.is_visible]
  first = shown[0]
  assert first is (layout._card if said.tap is None else layout._buttons[said.tap]) and (said.tap is None or want[said.tap])
  assert (first.text, first.get_value()) == (said.title, said.text)
  assert drawn.wrong(lambda: render(layout), [said.title, said.text], screen) == []
  for w in shown[1:]:
    # as a swipe brings it on the screen
    def draw(w=w):
      w.render(rl.Rectangle(20, 30, w.rect.width, w.rect.height))
    draw()                                      # a label measures itself on its first frame
    assert drawn.wrong(draw, [w.text, w.get_value()], screen) == [], w.text


def test_a_run_ends_on_what_to_do_next(gui, params):
  seen = [STATES["v6_offered"]]
  layout = page(None)
  layout._ctl._status_source = lambda: seen[0]
  poll(layout)
  layout._scroller.scroll_panel.set_offset(-300.0)
  seen[0] = STATES["v6_updating"]
  poll(layout)
  assert layout._progress.shown is not None and not layout._back_enabled()
  seen[0] = STATES["v6_updated"]
  poll(layout)
  assert layout._progress.shown is None and layout._back_enabled() and layout._scroller.scroll_panel.get_offset() == 0


def test_the_bar_never_goes_back(gui, params):
  st = {**STATES["v6_updating"], "op_started": 1.0}
  layout = page(st)
  poll(layout)
  far = layout.said.bar
  layout._ctl._status_source = lambda: {**st, "steps": [{**s, "state": "todo"} for s in st["steps"]]}
  poll(layout)
  assert layout.said.bar == far > 0
  layout._ctl._status_source = lambda: {**st, "op_started": 2.0, "steps": [{**s, "state": "todo"} for s in st["steps"]]}
  poll(layout)
  assert layout.said.bar < far, "another operation starts from nothing"


def test_a_backup_asks_before_it_stops_and_an_install_does_not(gui, params, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  from openpilot.system.ui.lib.application import gui_app
  pushed, sent = [], []
  monkeypatch.setattr(gui_app, "push_widget", pushed.append)
  layout = page(STATES["backing_up"], sent)
  poll(layout)
  layout._on_action("stop")
  assert sent == [] and isinstance(pushed[0], eps_flash.BigConfirmationDialog)
  pushed[0]._confirm_callback()
  assert [c["cmd"] for c in sent] == ["stop"]
  layout._ctl.status = STATES["backed_up"]          # it ended while the slider was up
  pushed[0]._confirm_callback()
  assert len(sent) == 1
  layout = page(STATES["installing_check"], sent := [])
  poll(layout)
  layout._on_action("stop")
  assert [c["cmd"] for c in sent] == ["stop"] and len(pushed) == 1


def test_an_ignition_cycle_puts_the_end_of_an_update_behind(gui, params):
  st = STATES["v6_updated"]
  now = [{**st, "car": {**(st.get("car") or {}), "ignition": True}}]
  layout = page(None)
  layout._ctl._status_source = lambda: now[0]
  poll(layout)
  assert layout.said.title == "V6 installed" and "off, then on" in layout.said.text
  now[0] = {**now[0], "car": {**now[0]["car"], "ignition": False}}
  poll(layout)
  assert layout.said.title == "V6 installed"
  now[0] = {**now[0], "car": {**now[0]["car"], "ignition": True}}
  poll(layout)
  assert layout.said.title == "up to date"


def test_out_of_park_the_entry_says_so(gui, params, monkeypatch):
  from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialog
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import developer
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  from openpilot.system.ui.lib.application import gui_app
  pushed = []
  monkeypatch.setattr(gui_app, "push_widget", pushed.append)
  assert developer.DeveloperLayoutMiciSP()._eps_flash_btn.enabled
  for allowed, want in ((False, BigDialog), (True, EpsFlashLayoutMici)):
    monkeypatch.setattr(developer, "page_allowed", lambda allowed=allowed: allowed)
    developer.open_eps_flash()
    assert isinstance(pushed[-1], want)
  drawn = helpers.Drawn(monkeypatch)
  render(pushed[0])
  assert drawn.wrong(lambda: render(pushed[0]), list(developer.PARK_FIRST), (0, 0, 536, 240)) == []


def test_the_home_alerts_fit_and_open_the_page(gui, params, monkeypatch):
  from openpilot.selfdrive.selfdrived.alertmanager import set_offroad_alert
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import offroad_alerts
  opened = []
  monkeypatch.setattr(offroad_alerts, "open_eps_flash", lambda: opened.append(1))
  layout = offroad_alerts.MiciOffroadAlertsSP()
  for key, extra in (("Offroad_EpsUnfinished", "may be"), ("Offroad_EpsUpdate", "V6")):
    set_offroad_alert(key, True, extra)
  layout._refresh({a.key: params.get(a.key) for a in layout.sorted_alerts} | {"UpdateAvailable": False, "UpdaterNewDescription": None})
  items = {i.alert_data.key: i for i in layout.alert_items}
  drawn = helpers.Drawn(monkeypatch)
  import raylib_nb as rl
  for key, says in (("Offroad_EpsUnfinished", "Power steering may be off"), ("Offroad_EpsUpdate", "V6 can be installed")):
    w = items[key]
    assert says in w.alert_data.text and w.is_visible

    def draw(w=w):
      w.render(rl.Rectangle(0, 0, w.rect.width, w.rect.height))
    draw()
    assert drawn.wrong(draw, w.alert_data.text.split(". ", 1), (0, 0, w.rect.width, w.rect.height)) == []
    w._click_callback()
  assert len(opened) == 2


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
    gui_app.push_widget(eps_flash.BigConfirmationDialog("slide", eps_flash.icon(eps_flash.view.WARN), lambda: None, red=True))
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
  assert layout.said.title == want[0].lower() and layout._card.is_visible and not any(b.is_visible for b in layout._buttons.values())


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
    ("low battery", "Battery 11.4 V, needs 11.5 V. Charge the battery.")
  # never held: the update is offered at once, the card advises the rest that gets the EPS ready
  assert view.card(STATES["angle_update_unrested"]) == \
    ("engine off", "Press START once for ignition off. Wait 4 min.")
  assert ("update", True) in view.buttons(STATES["angle_update_unrested"])
  assert view.card(STATES["angle_update_car_off"]) == \
    ("engine off", "3:23 left. Keep the engine off.")
  assert view.card(STATES["angle_update_car_off_low"]).detail == "3:23 left. Charge the battery."
  ready = {**STATES["angle_update_unrested"], "car": {**STATES["angle_update_unrested"]["car"], "rested": True}}
  assert view.card(ready) == ("angle firmware", "About 90 seconds. Stay parked and keep the ignition on.")
  refused = {**STATES["angle_update_unrested"], "state": "failed", "action": "update",
             "result": {"reason": "programming", "hint": "cycle"}}
  assert view.card(refused).title == "EPS not ready"
  off = {**refused, "car": {**refused["car"], "ignition": False, "engine_off_s": 60.0, "rest_s": 240.0}}
  assert view.card(off) == ("EPS not ready", "3:00 left. Keep the engine off.")
  due = {**off, "car": {**off["car"], "engine_off_s": 250.0}}
  assert view.card(due) == ("EPS not ready", "Press START twice, no brake.")
  back = {**refused, "car": {**refused["car"], "rested": True}}
  assert view.card(back) == ("EPS not ready", "Ready now: try again.")
