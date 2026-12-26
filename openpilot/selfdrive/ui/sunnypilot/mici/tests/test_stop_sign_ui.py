"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Cruise > Stop Signs on the comma four: the screen builds, updates and renders with the
feature on and off, with and without openpilot longitudinal. A missing widget method here
crashed the comma four's UI the moment Cruise was opened.
"""
import os
os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")
import time

import pytest

@pytest.mark.parametrize("has_long", [True, False])
@pytest.mark.parametrize("on", [True, False])
def test_mici_cruise_frame(params, monkeypatch, has_long, on):
  import raylib_nb as rl
  from openpilot.system.ui.lib.application import gui_app
  # image assets are LFS objects a fresh checkout may lack: stand in a blank image of the asked size
  monkeypatch.setattr(type(gui_app), "_load_image_from_path",
                      lambda self, path, width=None, height=None, *a, **k: rl.gen_image_color(int(width or 8), int(height or 8), rl.BLANK))
  from opendbc.car.structs import car
  from openpilot.cereal import custom
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
  from openpilot.selfdrive.ui.sunnypilot.tests.helpers import render
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(openpilotLongitudinalControl=has_long))
  monkeypatch.setattr(ui_state, "CP_SP", custom.CarParamsSP.new_message())
  monkeypatch.setattr(ui_state, "has_longitudinal_control", has_long)
  params.put_bool("StopSignAssist", on, block=True)
  params.put("StopSignDistance", 3, block=True)
  cruise = CruiseLayoutMici()
  cruise.show_event()
  for _ in range(3):
    render(cruise)


@pytest.mark.parametrize("on", [True, False])
def test_mici_cruise_render_and_picker(params, monkeypatch, on):
  import raylib_nb as rl
  from openpilot.system.ui.lib.application import gui_app
  monkeypatch.setattr(type(gui_app), "_load_image_from_path",
                      lambda self, path, width=None, height=None, *a, **k: rl.gen_image_color(int(width or 8), int(height or 8), rl.BLANK))
  from opendbc.car.structs import car
  from openpilot.cereal import custom
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
  from openpilot.selfdrive.ui.sunnypilot.tests.helpers import render
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.system.ui.sunnypilot.lib.switch import SWITCH_VALUE
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(openpilotLongitudinalControl=True))
  monkeypatch.setattr(ui_state, "CP_SP", custom.CarParamsSP.new_message())
  monkeypatch.setattr(ui_state, "has_longitudinal_control", True)
  params.put_bool("StopSignAssist", on, block=True)
  params.put("StopSignDistance", -3, block=True)
  cruise = CruiseLayoutMici()
  cruise.show_event()
  for _ in range(3):
    render(cruise)
  picker = cruise._stop_sign.create_picker_screen()
  for _ in range(3):
    render(picker)
  # every step is labeled as the settings show it, and choosing it stores it: off turns the feature off, a
  # position turns it on at that position
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import stop_distance_label
  picker.show_event()
  items = {item.raw_value: item for item in picker._picker_items}
  assert set(items) == {SWITCH_VALUE, *range(-3, 6)}
  for value in (SWITCH_VALUE, -3, 0, 5):
    assert items[value].display_label == ("off" if value == SWITCH_VALUE else stop_distance_label(value))
    picker._scroll_to_index(list(items).index(value))
    render(picker)
    picker._commit_value()
    want_on = value != SWITCH_VALUE
    for _ in range(200):  # (params writes land asynchronously)
      if params.get_bool("StopSignAssist") == want_on and (not want_on or params.get("StopSignDistance") == value):
        break
      time.sleep(0.01)
    assert params.get_bool("StopSignAssist") == want_on
    if want_on:
      assert params.get("StopSignDistance") == value
  cruise._stop_sign.refresh()
  render(cruise)
