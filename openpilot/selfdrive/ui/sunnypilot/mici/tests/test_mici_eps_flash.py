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

APP_STOCK = {"where": "app", "f188": "KSD5-3210X-C-00", "modified": False}
APP_M1 = {"where": "app", "f188": "KSD5+3210X+C+00", "modified": True, "verified": True, "image": "m1.json",
          "build": 9, "cal_id": 0x0101}
BOOT = {"where": "boot", "f188": "KJ01-3210X-A-00", "d100": 1}
GATES_OK = {"gates_erase": [], "gates_backup": [], "battery_v": 13.62}
BACKUP = {"backup": {"ts": "20261206-120000", "code_is": "stock", "code_ok": True, "data_unstable_blocks": []}}

STATES = {
  "idle": {},
  "engine_off": {"identity": APP_STOCK, "gates_erase": ["battery 12.12 V, need 12.5 V (engine running or a charger)"],
                 "gates_backup": [], "battery_v": 12.12, "offers": {"backup": True}},
  "stock_no_backup": {"identity": APP_STOCK, **GATES_OK, "offers": {"backup": True, "why": {"flash": "back up first"}}},
  "stock_backed_up": {"identity": APP_STOCK, **GATES_OK, **BACKUP, "offers": {"backup": True, "flash": True}},
  "backing_up": {"busy": True, "state": "running", "action": "backup", "step": "code pass 1", "log": "/data/x.log",
                 "progress": {"what": "code pass 1", "done": 120 * 1024, "total": 384 * 1024},
                 "lines": ["12:00:01 CCP connected, version 2.1"]},
  "await_confirm": {"busy": True, "state": "await_confirm", "action": "flash",
                    "confirm": {"from": "KSD5-3210X-C-00", "to": "KSD5+3210X+C+00",
                                "erase": ["0x50000", "0x30000", "0x40000"], "cycles": {"0x50000": 1}}},
  "flashing": {"busy": True, "state": "running", "action": "flash", "step": "writing 0x40000", "lock": True,
               "progress": {"what": "0x40000", "done": 40960, "total": 65536},
               "blocks": {"0x30000": {"state": "written", "crc": "15DF", "want": "15DF", "cycles": 1},
                          "0x40000": {"state": "writing", "cycles": 1}, "0x50000": {"state": "erased", "cycles": 1}},
               "lines": ["12:10:00 block 0x30000: ECU CRC-16 15DF, expected 15DF"]},
  "flashed": {"state": "done", "action": "flash", "log": "/data/x.log", "identity": APP_M1, **GATES_OK, **BACKUP, "offers": {"backup": True, "restore": True},
              "result": {"ok": True, "msg": "flash done: KSD5+3210X+C+00"}},
  "cut_in_boot": {"state": "fatal", "identity": BOOT, **GATES_OK, **BACKUP, "lock": True, "interrupted": True,
                  "journal": {"direction": "flash", "phase": "aborted after erase"},
                  "offers": {"resume": True, "restore": True},
                  "result": {"ok": False, "fatal": True, "msg": "FATAL: stopped after an erase: ..."}},
  "stopped": {"state": "failed", "action": "flash", "identity": APP_STOCK, **GATES_OK, **BACKUP, "log": "/data/x.log",
              "offers": {"backup": True, "flash": True},
              "result": {"ok": False, "msg": "stopped, nothing erased: 0x20000-0x2FFFF holds unexpected content"}},
  "interrupted_at_start": {"identity": None, "interrupted": True, "lock": True, **GATES_OK, **BACKUP,
                           "journal": {"direction": "flash", "phase": "erased"}, "offers": {"resume": True, "restore": True}},
  "lock_first": {"state": "fatal", "identity": BOOT, "lock": True, "interrupted": True, **GATES_OK, **BACKUP,
                 "offers": {"release": True}},
  "lock_later": {"state": "fatal", "identity": BOOT, "lock": True, "interrupted": True, **GATES_OK, **BACKUP,
                 "offers": {"repair": True}},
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
  assert [a for a, b in layout._buttons.items() if b.is_visible] == sorted((a for a, _, _ in want), key=list(view.ACTIONS).index)
  for a, enabled, line in want:
    assert layout._buttons[a].enabled == enabled and layout._buttons[a].value == line
  cards = [(c.text, c.value) for c in layout._cards if c.is_visible]
  assert cards == view.cards(st)
  assert sent == []
  shots = os.environ.get("EPS_FLASH_SHOTS")
  if shots:
    import pyray as rl
    os.makedirs(shots, exist_ok=True)
    rl.take_screenshot(os.path.join(shots, f"eps_flash_{name}.png"))


def test_read_sends_a_command_and_erasing_actions_open_a_confirmation(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import eps_flash
  from openpilot.system.ui.lib.application import gui_app
  sent = []
  layout = eps_flash.EpsFlashLayoutMici(status_source=lambda: STATES["stock_backed_up"], send=sent.append)
  layout._on_action("identify")
  assert [c["cmd"] for c in sent] == ["identify"]
  pushed = []
  orig = gui_app.push_widget
  gui_app.push_widget = pushed.append
  try:
    layout._on_action("flash")
  finally:
    gui_app.push_widget = orig
  assert len(pushed) == 1 and isinstance(pushed[0], eps_flash.ActionConfirmPage)
  assert [c["cmd"] for c in sent] == ["identify"], "nothing sent before the slider"


def test_the_developer_page_carries_the_entry_for_a_mazda(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.developer import DeveloperLayoutMiciSP
  layout = DeveloperLayoutMiciSP()
  assert layout._eps_flash_btn in layout._scroller.items
