"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Cruise > Stop Signs on the comma 3X: the screen builds, updates and renders with the
feature on and off, with and without openpilot longitudinal. A missing widget method here
crashed the comma four's UI the moment Cruise was opened.
"""
import os
os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")
import pytest

@pytest.mark.parametrize("has_long", [True, False])
@pytest.mark.parametrize("on", [True, False])
def test_tizi_cruise_frame(params, monkeypatch, has_long, on):
  import raylib_nb as rl
  from openpilot.system.ui.lib.application import gui_app
  # image assets are LFS objects a fresh checkout may lack: stand in a blank image of the asked size
  monkeypatch.setattr(type(gui_app), "_load_image_from_path",
                      lambda self, path, width=None, height=None, *a, **k: rl.gen_image_color(int(width or 8), int(height or 8), rl.BLANK))
  from openpilot.selfdrive.ui.sunnypilot.tests.helpers import render
  from opendbc.car.structs import car
  from openpilot.cereal import custom
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.cruise import CruiseLayout
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(openpilotLongitudinalControl=has_long))
  monkeypatch.setattr(ui_state, "CP_SP", custom.CarParamsSP.new_message())
  monkeypatch.setattr(ui_state, "has_longitudinal_control", has_long)
  params.put_bool("StopSignAssist", on, block=True)
  params.put("StopSignDistance", 3, block=True)
  cruise = CruiseLayout()
  cruise.show_event()
  for _ in range(3):
    render(cruise, 2160, 1080)


def test_tizi_cruise_follows_a_toggle_changed_elsewhere(params, monkeypatch):
  # turned off in sunnylink (or on the other device) while Cruise is built: the comma 3X shows it without a restart
  import raylib_nb as rl
  from openpilot.system.ui.lib.application import gui_app
  monkeypatch.setattr(type(gui_app), "_load_image_from_path",
                      lambda self, path, width=None, height=None, *a, **k: rl.gen_image_color(int(width or 8), int(height or 8), rl.BLANK))
  from opendbc.car.structs import car
  from openpilot.cereal import custom
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.cruise import CruiseLayout
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.system.ui.sunnypilot.lib.switch import SWITCH_VALUE
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(openpilotLongitudinalControl=True))
  monkeypatch.setattr(ui_state, "CP_SP", custom.CarParamsSP.new_message())
  monkeypatch.setattr(ui_state, "has_longitudinal_control", True)
  params.put_bool("StopSignAssist", True, block=True)
  params.put("StopSignDistance", 3, block=True)
  cruise = CruiseLayout()
  cruise.show_event()
  control = cruise.stop_sign_control.action_item
  cruise._update_state()
  assert control.get_value() == 3
  params.put_bool("StopSignAssist", False, block=True)
  cruise._update_state()
  assert control.get_value() == SWITCH_VALUE
  params.put_bool("StopSignAssist", True, block=True)
  cruise._update_state()
  assert control.get_value() == 3


@pytest.mark.parametrize("v_ego,unlocked", [(0.0, True), (5.0, False)])
def test_tizi_queue_gap_changes_only_when_stopped(params, monkeypatch, v_ego, unlocked):
  import raylib_nb as rl
  from types import SimpleNamespace
  from openpilot.system.ui.lib.application import gui_app
  monkeypatch.setattr(type(gui_app), "_load_image_from_path",
                      lambda self, path, width=None, height=None, *a, **k: rl.gen_image_color(int(width or 8), int(height or 8), rl.BLANK))
  from openpilot.selfdrive.ui.sunnypilot.tests.helpers import render
  from opendbc.car.structs import car
  from openpilot.cereal import custom
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.cruise import CruiseLayout
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "CP", car.CarParams.new_message(openpilotLongitudinalControl=True))
  monkeypatch.setattr(ui_state, "CP_SP", custom.CarParamsSP.new_message())
  monkeypatch.setattr(ui_state, "has_longitudinal_control", True)
  monkeypatch.setattr(ui_state, "is_offroad", lambda: False)
  monkeypatch.setattr(ui_state, "sm", {"carState": SimpleNamespace(vEgo=v_ego)}, raising=False)
  params.put_bool("StopSignAssist", True, block=True)
  cruise = CruiseLayout()
  cruise.show_event()
  render(cruise, 2160, 1080)
  assert cruise.queue_gap_toggle.action_item.enabled == unlocked
