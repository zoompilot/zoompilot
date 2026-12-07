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
BACKUP = {"backup": {"ts": "20261206-120000", "code_is": "stock", "code_ok": True, "data_unstable_blocks": []}}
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
APP_0A = {**APP_M1, "build": 0x0A}
UPDATE_OFFERS = {"backup": True, "restore": True, "update": True, "update_to": 0x0B}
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
                 "steps": steps(BACKUP_STEPS, "code2", pct=24)},
  "backup_compare_failed": {"state": "failed", "action": "backup", "identity": APP_STOCK, **GATES_OK, "log": LOG,
                            "offers": {"backup": True}, "steps": steps(BACKUP_STEPS, "compare", "fail"),
                            "plain": ["Read firmware 1 of 2.", "Read firmware 2 of 2.", "The two reads differ: no backup saved."]},
  "backed_up": {"state": "done", "action": "backup", "identity": APP_STOCK, **GATES_OK, **BACKUP, "log": LOG,
                "offers": {"backup": True, "flash": True},
                "plain": ["Read firmware 1 of 2.", "Read firmware 2 of 2.", "Read settings 1 of 2.", "Read settings 2 of 2.",
                          "Backup saved.", "Copy /data/eps_flash off the device."]},
  "stock_backed_up": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True}},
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
  "angle_update_available": {"identity": APP_0A, **GATES_OK, **BACKUP, "offers": UPDATE_OFFERS},
  "angle_update_engine_off": {"identity": APP_0A, "gates_erase": ENGINE_OFF, "gates_backup": [], **BACKUP,
                              "offers": UPDATE_OFFERS},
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
  "update_kept_old": {"state": "done", "action": "restore_stock", "log": LOG, "identity": APP_0A, **GATES_OK, **BACKUP,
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
  assert (layout._card.text, layout._card.value) == view.status(st)
  assert layout._steps.is_visible == (view.steps(st) is not None)
  assert sent == []
  shots = os.environ.get("EPS_FLASH_SHOTS")
  if shots:
    import pyray as rl
    os.makedirs(shots, exist_ok=True)
    rl.take_screenshot(os.path.join(shots, f"eps_flash_{name}.png"))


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


@pytest.mark.parametrize("name", list(STATES))
def test_the_angle_mode_toggle_shows_only_on_angle_firmware(gui, params, name):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  from openpilot.sunnypilot.system.eps_flash import view
  st = STATES[name]
  layout = EpsFlashLayoutMici(status_source=lambda: st, send=lambda _: None)
  layout._last = -1e9
  render(layout)
  want = view.firmware(st) == "angle" and not view.busy(st)
  assert layout._angle_mode.is_visible == want
  assert (layout._angle_mode in layout._scroller.items) and layout._scroller.items[-1] is layout._angle_mode


def test_the_angle_mode_toggle_is_the_param_and_offroad_only(gui, params):
  from unittest import mock
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  params.put_bool("MazdaEpsAngleMode", True, block=True)    # the declared default, written at boot
  layout = eps_flash.EpsFlashLayoutMici(status_source=lambda: STATES["angle_firmware"], send=lambda _: None)
  layout._last = -1e9
  render(layout)
  assert layout._angle_mode.param == "MazdaEpsAngleMode" and layout._angle_mode._checked
  params.put_bool("MazdaEpsAngleMode", False, block=True)
  layout._last = -1e9
  render(layout)
  assert not layout._angle_mode._checked
  with mock.patch.object(eps_flash.ui_state, "is_offroad", return_value=False):
    assert not layout._angle_mode.enabled
  with mock.patch.object(eps_flash.ui_state, "is_offroad", return_value=True):
    assert layout._angle_mode.enabled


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


@pytest.mark.parametrize("st,want", [(None, ("Flasher not running", "restart the comma")),
                                     ({"t": 0.0, "state": "idle"}, ("Flasher not running", "restart the comma"))])
def test_a_dead_flasher_is_named(gui, params, st, want):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  layout = EpsFlashLayoutMici(status_source=lambda: st, send=lambda _: None)
  layout._opened -= 60
  layout._last = -1e9
  render(layout)
  assert (layout._card.text, layout._card.value) == want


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
