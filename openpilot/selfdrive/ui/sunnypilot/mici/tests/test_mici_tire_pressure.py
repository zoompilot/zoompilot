"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The comma 4's tire pressure page: every state draws, the color page stores a tap and the settings
entry follows the car.
"""
import os
from types import SimpleNamespace

import pytest

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.selfdrive.ui.sunnypilot.tests.helpers import render, wait_until
from openpilot.selfdrive.ui.sunnypilot.tires import CAR_COLORS, KPA_TO_PSI, LINE_DRAWING, TireState

T = (18., 18., 17., 17.)


def state(*psi, placed=True, **kw):
  return TireState(**{"car_on": True, "complete": True, "placed": placed, "pressures_kpa": tuple(p / KPA_TO_PSI for p in psi),
                      "temps_c": T if placed else None, "age_s": 4.0, **kw})


STATES = {
  "off": (TireState(), "Turn the car on to read the tires"),
  "first read": (TireState(car_on=True), "Reading the tires..."),
  "ok": (state(36, 36, 35, 35), "Updated 4 s ago"),
  "low": (state(36, 36, 28, 35), "Updated 4 s ago"),
  "old": (state(36, 36, 35, 35, age_s=181.), "Last read 3 min ago"),
  "silent": (state(36, 0, 35, 35), "Front right sensor is silent"),
  "two silent": (state(36, 0, 0, 35), "2 sensors are silent"),
  "asleep": (state(0, 0, 0, 0, placed=False), "Waiting for the tire sensors"),
  "unmatched": (state(36, 36, 28, 35, placed=False), "Wheel positions not matched yet"),
}


@pytest.fixture
def tires(params, monkeypatch):
  from openpilot.selfdrive.ui.ui_state import ui_state
  monkeypatch.setattr(ui_state, "tire_car_color", 0)
  return ui_state.tires


@pytest.mark.parametrize("name", STATES)
@pytest.mark.parametrize("metric", [False, True])
def test_every_state_draws(tires, monkeypatch, name, metric):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.tire_pressure import TirePressureLayoutMici, status_line
  from openpilot.selfdrive.ui.ui_state import ui_state
  tires.state, text = STATES[name]
  monkeypatch.setattr(ui_state, "is_metric", metric)
  assert status_line(tires.state)[0] == text
  render(TirePressureLayoutMici(), 536, 240)


def test_every_car_has_its_picture(gui):
  from openpilot.selfdrive.ui.sunnypilot import tire_card
  for i in range(len(CAR_COLORS)):
    tire_card.draw_car(0, 0, 184, i, (tire_card.WHITE,) * 4)
    texture = gui.texture(f"{tire_card.ASSETS}/{CAR_COLORS[i].asset}.png", round(tire_card.car_width(184)), 184)
    # the size draw_car lays the tires out for, give or take the rounding
    assert abs(texture.width - tire_card.car_width(184)) <= 1 and texture.height == 184


def test_a_tap_on_a_swatch_is_stored(tires, params):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.tire_pressure import CarColorLayoutMici
  from openpilot.selfdrive.ui.ui_state import ui_state
  page = CarColorLayoutMici()
  render(page, 536, 240)
  for i in range(len(CAR_COLORS)):
    c = page._grid.cell(i)
    assert c.x >= 0 and c.x + c.width <= 536 and c.y + c.height <= 240
    page._handle_mouse_release(SimpleNamespace(x=c.x + c.width / 2, y=c.y + c.height / 2))
    assert ui_state.tire_car_color == i
  wait_until(lambda: params.get("TireCarColor") == LINE_DRAWING)


def test_the_entry_waits_for_a_real_pressure(tires, params, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.settings import SettingsLayoutSP
  from openpilot.selfdrive.ui.ui_state import ui_state

  def shown(car):
    monkeypatch.setattr(ui_state, "CP", car)
    ui_state._update_tires_page()
    return [i.is_visible for i in layout._scroller._items if getattr(i, "text", "") == "tires"]

  layout = SettingsLayoutSP()
  mine = SimpleNamespace(carVin="JM3KFBCM2N0600001", carFingerprint="MAZDA_CX5_2022")
  other = SimpleNamespace(carVin="0" * 17, carFingerprint="MAZDA_3")
  params.remove("TireSensorsCar")
  tires.state = state(0, 0, 0, 0, placed=False)
  assert shown(mine) == [False]
  tires.state = state(36, 0, 0, 0, placed=False)
  assert shown(mine) == [True]
  tires.state = TireState()
  assert shown(mine) == [True], "remembered with the car off"
  assert shown(other) == [False] and shown(None) == [False]
  tires.state = state(36, 36, 35, 35, placed=False)
  assert shown(other) == [True], "by platform when there is no VIN"


def test_the_status_line_and_the_car_share_the_height(gui):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import tire_pressure as page
  assert page.STATUS_Y + page.STATUS_FONT / 2 < page.CAR_TOP
  assert page.CAR_TOP + page.CAR_H <= page.CARD_H - 12, "clear of the scroll indicator"
