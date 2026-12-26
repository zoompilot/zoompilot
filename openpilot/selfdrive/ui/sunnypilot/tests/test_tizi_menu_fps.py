"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The big UI's frame rate: MENU_FPS on every screen but the camera views, which keep the stock rate. And the settings
paint the whole screen without a clear, which is what lets them hold it.
Its own module, as the big UI is chosen at import.
"""
import os

import pytest

os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")  # a full-size 2160x1080 hidden window aborts on macOS

CAMERA_FPS = 20


@pytest.fixture
def layout(gui, params):
  from openpilot.common.version import terms_version, terms_version_sp, sunnylink_consent_version, training_version
  from openpilot.selfdrive.ui.layouts.main import MainLayout
  for key, value in (("HasAcceptedTerms", terms_version), ("HasAcceptedTermsSP", terms_version_sp),
                     ("CompletedTrainingVersion", training_version), ("CompletedSunnylinkConsentVersion", sunnylink_consent_version)):
    params.put(key, value, block=True)
  gui.set_target_fps(CAMERA_FPS)  # as init_window leaves it on tizi
  main = MainLayout()
  yield main
  gui.remove_nav_stack_tick(main._update_fps)
  gui._nav_stack.clear()


def test_rate_follows_the_screen(gui, layout):
  from openpilot.selfdrive.ui.layouts.main import MainState
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.system.ui.sunnypilot.lib.application import MENU_FPS

  assert MENU_FPS == 60
  assert gui.target_fps == MENU_FPS
  layout._set_current_layout(MainState.ONROAD)
  assert gui.target_fps == CAMERA_FPS
  layout.open_settings(PanelType.DEVICE)  # also during a drive
  assert gui.target_fps == MENU_FPS
  layout._set_current_layout(MainState.ONROAD)
  assert gui.target_fps == CAMERA_FPS


def test_onroad_timers_count_at_the_camera_rate(gui, layout, monkeypatch):
  """show_event sets the dimming timer in frames, so the rate has to change before it."""
  from openpilot.selfdrive.ui.layouts.main import MainState
  rates = []
  monkeypatch.setattr(layout._layouts[MainState.ONROAD], "show_event", lambda: rates.append(gui.target_fps))
  layout._set_current_layout(MainState.ONROAD)
  assert rates == [CAMERA_FPS]


def test_cabin_camera_preview_keeps_the_camera_rate(gui, layout, monkeypatch):
  from openpilot.selfdrive.ui.onroad.cabin_camera_dialog import CabinCameraDialog
  from openpilot.system.ui.sunnypilot.lib.application import MENU_FPS
  preview = CabinCameraDialog()
  monkeypatch.setattr(gui, "get_active_widget", lambda: preview)
  layout._update_fps()
  assert gui.target_fps == CAMERA_FPS
  monkeypatch.undo()
  layout._update_fps()
  assert gui.target_fps == MENU_FPS


def test_animations_run_at_the_rate_they_draw_at(layout):
  from openpilot.selfdrive.ui.layouts.main import MainState
  from openpilot.system.ui.sunnypilot.lib.application import MENU_FPS
  onroad = layout._layouts[MainState.ONROAD]
  signal = onroad._hud_renderer.turn_signal_controller._left_signal
  assert signal._turn_signal_alpha_filter.dt == pytest.approx(1 / CAMERA_FPS)
  settings = layout._settings_layout
  assert settings._sidebar_scroller.scroll_panel._velocity_filter_y.dt == pytest.approx(1 / MENU_FPS)


def test_backlight_fades_at_the_same_speed_at_any_rate(gui, params, monkeypatch):
  from openpilot.selfdrive.ui.ui_state import device

  def after_one_second(fps):
    gui.set_target_fps(fps)
    device._brightness_filter.x = 0.
    for _ in range(fps):
      device._update_brightness()
    return device._brightness_filter.x
  assert after_one_second(60) == pytest.approx(after_one_second(20), rel=0.01)


def test_no_faster_than_stock_with_the_screen_off(gui, monkeypatch):
  from openpilot.system.ui.lib import application
  gui.set_target_fps(60)
  monkeypatch.setattr(application, "_DEFAULT_FPS", 20)
  monkeypatch.setattr(gui, "_should_render", False)
  naps = []
  monkeypatch.setattr(application.time, "sleep", naps.append)
  next(gui.render())
  assert naps == [pytest.approx(1 / 20)]


def _frame_over(gui, layout, color):
  """A frame drawn over a screen filled with color, as over the last frame in a buffer."""
  import raylib_nb as rl
  rl.begin_drawing()
  rl.clear_background(color)
  rl.rl_push_matrix()
  rl.rl_scalef(gui._scale, gui._scale, 1.0)
  layout.render(rl.Rectangle(0, 0, gui.width, gui.height))
  screen = rl.cpu.screen().copy()
  rl.rl_pop_matrix()
  rl.end_drawing()
  return screen


def test_nothing_of_the_last_frame_shows(gui, layout, monkeypatch):
  import raylib_nb as rl
  from openpilot.selfdrive.ui.layouts.main import MainState
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "always_offroad", False, raising=False)
  for mode in (MainState.HOME, MainState.SETTINGS):
    layout._set_current_layout(mode)
    layout._sidebar.set_visible(mode == MainState.HOME)
    _frame_over(gui, layout, rl.BLACK)  # settle
    assert (_frame_over(gui, layout, rl.MAGENTA) == _frame_over(gui, layout, rl.BLACK)).all(), mode


def test_settings_are_drawn_without_a_clear(gui, layout, monkeypatch):
  import raylib_nb as rl
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "always_offroad", False, raising=False)
  clears = []
  real = rl.clear_background
  monkeypatch.setattr(rl, "clear_background", lambda color: (clears.append(color), real(color)))
  next(gui.render())
  assert clears, "home is cleared"
  layout.open_settings(PanelType.DEVICE)
  clears.clear()
  next(gui.render())
  assert not clears
