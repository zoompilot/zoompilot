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

from openpilot.sunnypilot.system.eps_flash.session import BACKUP_STEPS, flash_steps

APP_STOCK = {"where": "app", "f188": "KSD5-3210X-C-00", "modified": False}
APP_M1 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "verified": True, "image": "m1.json",
          "build": 0x0A, "cal_id": 0x0101}
BOOT = {"where": "boot", "f188": "KJ01-3210X-A-00", "d100": 1}
GATES_OK = {"gates_erase": [], "gates_backup": [], "battery_v": 13.62}
ENGINE_OFF = ["battery 12.12 V, need 12.5 V (engine running or a charger)"]
BACKUP = {"backup": {"ts": "20261206-120000", "code_is": "stock", "code_ok": True}}


def car(**kw):
  """epsflashd's car watch: ignition on after a rest, engine never ran."""
  return {"car": {"ignition": True, "off_s": None, "bus": "unknown", "rested": True, "engine_off_s": 300.0,
                  "engine_ran": False, "rest_s": 240.0, **kw}}
LOG = "/data/eps_flash/JM3TEST/logs/20261207-101500_install.log"


def steps(seq, upto, state="run", pct=None):
  """seq with every step before key `upto` done and `upto` in `state`."""
  out, seen = [], False
  for k, label in seq:
    if k == upto:
      out.append({"k": k, "label": label, "state": state, "pct": pct if state == "run" else None})
      seen = True
    else:
      out.append({"k": k, "label": label, "state": "todo" if seen else "done", "pct": None})
  return out


INSTALL = flash_steps("flash")
UPDATE = flash_steps("update", n_erase=2, n_write=2)
# the releases as shipped: a V5 unit (build 0x12) with V5.1 (0x13) offered
APP_V5 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "recognized": True, "build": 0x12,
          "result_sha256": "24c06ac3a230df0dc0bae04d8a3a9d646e0a591a7581f057142e5b1497a1595c"}
UPDATE_OFFERS = {"backup": True, "restore": True, "update": True, "update_to": 0x13,
                 "patch": {"result_sha256": "cedbe5c7e45751ba2728418f7c1aca81946921bae673f5edb8c6c5b306616df1"}}
RESTORE = flash_steps("restore")
PLAIN = ["Checking the EPS before erasing.", "Checks passed, erasing.", "Part 1 of 3 written and checked."]

STATES = {
  "reading": {"busy": True, "state": "running", "action": "identify"},
  "ignition_off": {"identity": None, "gates_erase": ["onroad: turn on Force Offroad first", "ignition off"],
                   "gates_backup": ["onroad: turn on Force Offroad first", "ignition off"]},
  "stock_no_backup": {"identity": APP_STOCK, **GATES_OK, "offers": {"backup": True}},
  "stock_no_backup_parked_off": {"identity": APP_STOCK, "gates_erase": ["ignition off"], "gates_backup": ["ignition off"],
                                 "offers": {"backup": True}},
  "backing_up": {"busy": True, "state": "running", "action": "backup", "pct": 31, "log": LOG,
                 "eta_s": 690, "steps": steps(BACKUP_STEPS, "code1", pct=24)},
  "backup_compare_failed": {"state": "failed", "action": "backup", "identity": APP_STOCK, **GATES_OK, "log": LOG,
                            "op": "backup", "op_started": 1_796_638_500.0,
                            "offers": {"backup": True}, "steps": steps(BACKUP_STEPS, "compare", "fail"),
                            "plain": ["Read firmware 1 of 2.", "Read firmware 2 of 2.", "The two reads differ: no backup saved."]},
  "backed_up": {"state": "done", "action": "backup", "identity": APP_STOCK, **GATES_OK, **BACKUP, "log": LOG,
                "op": "backup", "op_started": 1_796_638_500.0, "steps": steps(BACKUP_STEPS, "", "done"),
                "offers": {"backup": True, "flash": True},
                "plain": ["Read firmware 1 of 2.", "Read firmware 2 of 2.", "Read settings 1 of 2.", "Read settings 2 of 2.",
                          "Backup saved.", "Copy /data/eps_flash off the device."]},
  "stock_backed_up": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True}},
  "guide_engine_running": {"identity": APP_STOCK, **BACKUP, "gates_backup": [], "engine": True,
                           "gates_erase": ["engine running: switch it off, then 4 min"],
                           "offers": {"backup": True, "flash": True},
                           **car(rested=False, engine_off_s=None, engine_ran=True)},
  "guide_car_off_countdown": {"identity": APP_STOCK, **BACKUP, "gates_backup": ["ignition off"],
                              "gates_erase": ["ignition off"], "offers": {"backup": True, "flash": True},
                              **car(ignition=False, off_s=37.0, bus="awake", rested=False, engine_off_s=37.0)},
  "guide_ignition_on_countdown": {"identity": APP_STOCK, **BACKUP, "gates_backup": [],
                                  "gates_erase": [], "battery_v": 11.6,
                                  "offers": {"backup": True, "flash": True}, **car(rested=False, engine_off_s=50.0)},
  "guide_ignition_on": {"identity": APP_STOCK, **BACKUP, "gates_backup": ["ignition off"], "gates_erase": ["ignition off"],
                        "offers": {"backup": True, "flash": True},
                        **car(ignition=False, off_s=130.0, engine_off_s=130.0)},
  "guide_install": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True}, **car()},
  "stock_engine_off": {"identity": APP_STOCK, "gates_erase": ENGINE_OFF, "gates_backup": [], **BACKUP,
                       "offers": {"backup": True, "flash": True}},
  "installing_check": {"busy": True, "state": "running", "action": "install", "pct": 0, "log": LOG,
                       "steps": steps(INSTALL, "check")},
  "installing_erase": {"busy": True, "state": "running", "action": "install", "pct": 0, "erasing_started": True,
                       "log": LOG, "steps": steps(INSTALL, "erase2")},
  "installing_write": {"busy": True, "state": "running", "action": "install", "pct": 62, "erasing_started": True,
                       "log": LOG, "steps": steps(INSTALL, "write2", pct=86)},
  "installing_restart": {"busy": True, "state": "running", "action": "install", "pct": 99, "erasing_started": True,
                         "log": LOG, "steps": steps(INSTALL, "restart")},
  "installed": {"state": "done", "action": "install", "log": LOG, "identity": APP_M1, **GATES_OK, **BACKUP,
                "offers": {"backup": True, "restore": True}, "steps": steps(INSTALL, "final", "done"), "plain": PLAIN},
  "angle_firmware": {"identity": APP_M1, **GATES_OK, **BACKUP, "offers": {"backup": True, "restore": True}},
  "stopped_before_erase": {"state": "failed", "action": "install", "identity": APP_STOCK, **GATES_OK, **BACKUP,
                           "log": LOG, "offers": {"backup": True, "flash": True}, "steps": steps(INSTALL, "check", "fail"),
                           "plain": ["Checking the EPS before erasing.", "Stopped: nothing changed."]},
  "stopped_after_erase": {"state": "fatal", "action": "install", "identity": BOOT, **GATES_OK, **BACKUP, "log": LOG,
                          "interrupted": True, "journal": {"direction": "flash", "phase": "aborted after erase"},
                          "offers": {"resume": True, "restore": True}, "steps": steps(INSTALL, "write2", "fail"),
                          "plain": PLAIN + ["Stopped after an erase."]},
  "unfinished": {"identity": BOOT, **GATES_OK, **BACKUP, "lock": True, "interrupted": True,
                 "journal": {"direction": "flash", "phase": "aborted after erase"}, "offers": {"resume": True, "restore": True}},
  "unfinished_engine_off": {"identity": BOOT, "gates_erase": ENGINE_OFF, "gates_backup": [], **BACKUP, "interrupted": True,
                            "journal": {"direction": "flash", "phase": "aborted after erase"},
                            "offers": {"resume": True, "restore": True}},
  "unfinished_lock_refused": {"identity": BOOT, **GATES_OK, **BACKUP, "interrupted": True,
                              "journal": {"direction": "flash", "phase": "aborted after erase", "lock_refusal": "later"},
                              "offers": {"repair": True}},
  "restoring": {"busy": True, "state": "running", "action": "restore_stock", "pct": 40, "erasing_started": True,
                "log": LOG, "steps": steps(RESTORE, "write2", pct=20)},
  "restored": {"state": "done", "action": "restore_stock", "identity": APP_STOCK, **GATES_OK, **BACKUP, "log": LOG,
               "offers": {"backup": True, "flash": True}},
  "angle_update_available": {"identity": APP_V5, **GATES_OK, **BACKUP, "offers": UPDATE_OFFERS},
  "angle_update_engine_off": {"identity": APP_V5, "gates_erase": ENGINE_OFF, "gates_backup": [], **BACKUP,
                              "offers": UPDATE_OFFERS},
  # the owner's screen, 2026-12-15: angle unit, an update offered, the battery low and the rest not seen
  "angle_update_low_unrested": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                                "gates_erase": ["battery 11.40 V, need 11.5 V (charger on)"],
                                **car(rested=False, engine_off_s=20.0)},
  "angle_update_unrested": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                            "gates_erase": [], "battery_v": 12.4,
                            **car(rested=False, engine_off_s=20.0)},
  # the comma restarted (an update) with the car parked and the ignition already on: the button at once
  "angle_update_parked_unknown": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                                  "gates_erase": [], "battery_v": 12.4, **car(rested=False, rest="unknown")},
  "stock_install_parked_unknown": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True},
                                   **car(rested=False, rest="unknown")},
  "angle_update_car_off": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                           "gates_erase": ["ignition off"], **car(ignition=False, off_s=37.0, rested=False, engine_off_s=37.0)},
  "angle_update_car_off_low": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                               "battery_v": 11.7, "gates_erase": ["ignition off"],
                               **car(ignition=False, off_s=37.0, rested=False, engine_off_s=37.0)},
  "angle_update_refused": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS, "gates_erase": [],
                           "state": "failed", "action": "update", "result": {"reason": "programming", "hint": "cycle"},
                           **car(rested=False, engine_off_s=160.0)},
  "angle_update_key_refused": {"identity": APP_V5, "gates_backup": [], **BACKUP, "offers": UPDATE_OFFERS,
                               "key_refused": True,
                               "gates_erase": ["key refused: ignition off 10 min first",
                                               "battery 11.40 V, need 11.5 V (charger on)",
                                               ]},
  "updating_read": {"busy": True, "state": "running", "action": "update", "pct": 0, "log": LOG,
                    "steps": steps(UPDATE, "held")},
  "updating_erase": {"busy": True, "state": "running", "action": "update", "pct": 0, "erasing_started": True,
                     "log": LOG, "steps": steps(UPDATE, "erase2")},
  "updating_write": {"busy": True, "state": "running", "action": "update", "pct": 70, "erasing_started": True,
                     "log": LOG, "steps": steps(UPDATE, "write2", pct=40)},
  "updated": {"state": "done", "action": "update", "log": LOG, "identity": {**APP_M1, "build": 0x0B}, **GATES_OK,
              **BACKUP, "offers": {"backup": True, "restore": True}, "steps": steps(UPDATE, "final", "done"),
              "plain": ["Checking the EPS before erasing.", "Checks passed, erasing.", "Part 2 of 3 written and checked.",
                        "Part 3 of 3 written and checked.", "The EPS restarted.", "All checks match the new firmware."]},
  "update_stopped_after_erase": {"state": "fatal", "action": "update", "identity": BOOT, **GATES_OK, **BACKUP,
                                 "log": LOG, "interrupted": True,
                                 "journal": {"direction": "update", "phase": "aborted after erase"},
                                 "offers": {"resume": True, "restore": True}, "steps": steps(UPDATE, "write1", "fail")},
  "update_unfinished": {"identity": BOOT, **GATES_OK, **BACKUP, "interrupted": True,
                        "journal": {"direction": "update", "phase": "aborted after erase"},
                        "offers": {"resume": True, "restore": True}},
  "update_kept_old": {"state": "done", "action": "restore_stock", "log": LOG, "identity": APP_V5, **GATES_OK, **BACKUP,
                      "journal": {"direction": "repair_old", "phase": "done", "locked": True},
                      "offers": {"backup": True}},
  "unknown_firmware": {"identity": {**APP_M1, "verified": False}, **GATES_OK, **BACKUP, "offers": {"backup": True}},
}


def render(widget):
  helpers.render(widget, 536, 240)


@pytest.mark.parametrize("name", list(STATES))
def test_each_state_renders_its_cards_and_buttons(gui, params, name):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  from openpilot.sunnypilot.system.eps_flash import view
  st = STATES[name]
  sent = []
  layout = EpsFlashLayoutMici(status_source=lambda: st, send=sent.append)
  layout._last = -1e9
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
    assert device.interactive_timeout == eps_flash.SCREEN_TIMEOUT_S
    params.put("EpsFlashPage", time.monotonic(), block=True)     # the tick's own put is non-blocking
    layout._beat = 0.0
    layout._tick()
    deadline = time.monotonic() + 2
    while not eps_page_holds(params.get("EpsFlashPage"), time.monotonic()) and time.monotonic() < deadline:
      time.sleep(0.01)
    assert eps_page_holds(params.get("EpsFlashPage"), time.monotonic())
    # a slider over the page keeps the hold: the page is still on the stack
    gui_app.push_widget(eps_flash.BigConfirmationDialog("slide", eps_flash._warning_icon(), lambda: None, red=True))
    layout._tick()
    assert layout._holding and device.interactive_timeout == eps_flash.SCREEN_TIMEOUT_S
    gui_app.pop_widget()
  finally:
    gui_app.pop_widget()
  layout._tick()
  assert not layout._holding and device.interactive_timeout != eps_flash.SCREEN_TIMEOUT_S
  deadline = time.monotonic() + 2
  while params.get("EpsFlashPage") is not None and time.monotonic() < deadline:
    time.sleep(0.01)
  assert params.get("EpsFlashPage") is None


def test_the_hold_needs_a_fresh_heartbeat():
  from openpilot.system.hardware.hardwared import eps_page_holds
  assert eps_page_holds(100.0, 101.0)
  assert not eps_page_holds(100.0, 103.5) and not eps_page_holds(None, 1.0) and not eps_page_holds(105.0, 100.0)


@pytest.mark.parametrize("st,want", [(None, ("Flasher not running", "Restart the comma.")),
                                     ({"t": 0.0, "state": "idle"}, ("Flasher not running", "Restart the comma."))])
def test_a_dead_flasher_is_named(gui, params, st, want):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  layout = EpsFlashLayoutMici(status_source=lambda: st, send=lambda _: None)
  layout._opened -= 60
  layout._last = -1e9
  render(layout)
  assert (layout._card.card.title, layout._card.card.detail) == (want[0].lower(), want[1])


def test_the_entry_opens_offroad_or_parked(gui, params):
  from types import SimpleNamespace
  from unittest import mock
  from opendbc.car.structs import car
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import developer
  P, D = car.CarState.GearShifter.park, car.CarState.GearShifter.drive
  for offroad, standstill, gear, want in ((True, False, D, True), (False, True, P, True), (False, True, D, False),
                                          (False, False, P, False)):
    sm = {"carState": SimpleNamespace(standstill=standstill, gearShifter=gear)}
    with mock.patch.object(developer.ui_state, "is_offroad", return_value=offroad), \
         mock.patch.object(developer.ui_state, "sm", sm):
      assert developer._eps_page_allowed() is want


def test_a_running_job_restarts_the_screen_timeout(gui, params):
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
    layout._status = st
    device._interaction_time = time.monotonic() - 1      # as if the page had been open past the timeout
    layout._beat = 0.0
    layout._tick()
    assert device._interaction_time > time.monotonic() + eps_flash.SCREEN_TIMEOUT_S - 5
    # idle: the tick leaves the timer alone
    layout._status = {**st, "busy": False, "state": "done"}
    device._interaction_time = time.monotonic() + 10
    layout._beat = 0.0
    layout._tick()
    assert device._interaction_time < time.monotonic() + 11
  finally:
    gui_app.pop_widget()
  layout._tick()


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
  layout._last = -1e9
  render(layout)
  render(layout)
  card = layout._card
  for label in (card.header, card.sub, card.detail):
    assert label.rect.height > 0 and label.rect.width > 0, label.text
