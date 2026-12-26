"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The comma 3X's Tires panel and driving alert: what the summary says in each state, that it draws, that
the color swatches store a tap, and that the alert keeps to the corner away from the driver monitor.
"""
import os
from types import SimpleNamespace

import pytest

os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")  # a full-size 2160x1080 hidden window aborts on macOS

from openpilot.selfdrive.ui.sunnypilot.tests.helpers import render, wait_until
from openpilot.selfdrive.ui.sunnypilot.tires import CAR_COLORS, KPA_TO_PSI, LINE_DRAWING, TireState

W, H = 1560, 1030  # the settings panel's content rect


def state(*psi, placed=True, **kw):
  return TireState(**{"car_on": True, "complete": True, "placed": placed, "pressures_kpa": tuple(p / KPA_TO_PSI for p in psi),
                      "temps_c": (18., 18., 17., 17.) if placed else None, "age_s": 4.0, **kw})


CASES = [
  (TireState(), "Car is off", False),
  (TireState(car_on=True), "Reading the tires", False),
  (state(36, 36, 35, 35), "All four look even", False),
  (state(38, 36, 34, 34), "None are low", False),
  (state(36, 0, 35, 35), "None are low", False),
  (state(0, 0, 0, 0), "Waiting for the tires", False),
  (state(36, 36, 28, 35), "Rear left is low", True),
  (state(27, 36, 28, 35), "2 tires are low", True),
  (state(36, 36, 28, 35, placed=False), "One tire is low", True),
]


@pytest.mark.parametrize(("s", "title", "warn"), CASES)
@pytest.mark.parametrize("metric", [False, True])
def test_the_summary_says_what_the_numbers_do(params, monkeypatch, s, title, warn, metric):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.tire_pressure import TirePressureLayout, headline
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "is_metric", metric)
  ui_state.tires.state = s
  got = headline(s, metric)
  assert (got[0], got[2]) == (title, warn)
  render(TirePressureLayout(), W, H)


def test_a_tap_on_a_swatch_is_stored(params):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.tire_pressure import TirePressureLayout
  from openpilot.selfdrive.ui.ui_state import ui_state
  panel = TirePressureLayout()
  render(panel, W, H)
  panel._handle_mouse_release(SimpleNamespace(x=W - 200, y=300))
  assert ui_state.tire_car_color == 0, "the swatches take no taps while they are hidden"
  panel._toggle_picker()
  render(panel, W, H)
  for i in range(len(CAR_COLORS)):
    c = panel._grid.cell(i)
    assert c.x + c.width <= W and c.y + c.height < panel._button.rect.y
    panel._handle_mouse_release(SimpleNamespace(x=c.x + c.width / 2, y=c.y + c.height / 2))
    assert ui_state.tire_car_color == i
  wait_until(lambda: params.get("TireCarColor") == LINE_DRAWING)


def test_the_panel_sits_between_vehicle_and_developer_once_the_car_has_sensors(params, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import settings
  from openpilot.selfdrive.ui.ui_state import ui_state
  layout = settings.SettingsLayoutSP()
  assert list(layout._panels)[-3:] == [settings.PanelType.VEHICLE, settings.PanelType.TIRES, settings.PanelType.DEVELOPER]
  for shown in (False, True, False):
    monkeypatch.setattr(ui_state, "tires_page", shown)
    render(layout, 2160, 1080)
    assert [i.is_visible for i in layout._nav_items if i.panel_type == settings.PanelType.TIRES] == [shown]


@pytest.mark.parametrize("rhd", [False, True])
def test_the_alert_stays_clear_of_the_driver_monitor(params, monkeypatch, rhd):
  import raylib_nb as rl
  from openpilot.selfdrive.ui.sunnypilot.onroad.driver_state import driver_monitor_rect
  from openpilot.selfdrive.ui.sunnypilot.onroad import tire_alert
  from openpilot.selfdrive.ui.ui_state import ui_state

  monkeypatch.setattr(ui_state, "sm", {"driverMonitoringState": SimpleNamespace(isRHD=rhd)})
  monkeypatch.setattr(ui_state, "developer_ui", 0)
  ui_state.tires.state = state(36, 36, 28, 35)
  boxes = []
  draw = rl.draw_rectangle_rounded
  monkeypatch.setattr(tire_alert.rl, "draw_rectangle_rounded", lambda rec, *a: (boxes.append(rec), draw(rec, *a)))

  rect = rl.Rectangle(30, 30, 2100, 1020)
  alert = tire_alert.TireAlertTizi()
  alert._draw_corner(rect, ui_state.tires.state, 1.0)
  corner = boxes[0]
  boxes.clear()
  alert._draw_banner(rect, ui_state.tires.state, 1.0)
  monitor = driver_monitor_rect(rect, rhd)
  for box in (corner, boxes[0]):
    assert not rl.check_collision_recs(box, monitor)
    assert rect.x <= box.x and box.x + box.width <= rect.x + rect.width and box.y + box.height <= rect.y + rect.height
