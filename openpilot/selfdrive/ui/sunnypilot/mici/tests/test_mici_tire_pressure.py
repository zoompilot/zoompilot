"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The comma 4's tire pressure page and driving alert: every state draws, the color page stores a tap,
the settings entry follows the car, and an openpilot alert always wins the screen.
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


class TestTimer:
  def run(self, timer, s, seconds, alert_up=False):
    for _ in range(round(seconds * 20)):
      self.now += 0.05
      timer.update(s, alert_up, self.now)
    return timer.banner, timer.corner

  def setup_method(self):
    from openpilot.selfdrive.ui.sunnypilot.onroad.tire_alert import LowTireTimer
    self.now, self.timer = 100.0, LowTireTimer()

  def test_banner_then_corner(self):
    assert self.run(self.timer, state(35, 35, 35, 35), 1) == (False, False)
    assert self.run(self.timer, state(35, 35, 28, 35), 5) == (True, False)
    assert self.run(self.timer, state(35, 35, 28, 35), 2) == (False, True)

  def test_a_tire_sitting_on_the_mark_is_announced_once(self):
    self.run(self.timer, state(35, 35, 28, 35), 7)
    assert self.run(self.timer, state(35, 35, 29, 35, pressures_kpa=tuple(p / KPA_TO_PSI for p in (31, 31, 29, 31))), 1) == (False, False)
    assert self.run(self.timer, state(35, 35, 28, 35), 1) == (False, True)
    assert self.run(self.timer, state(35, 27, 28, 35), 1) == (True, False), "a second tire is news"

  def test_an_alert_hides_it_and_does_not_use_up_the_banner(self):
    low = state(35, 35, 28, 35)
    assert self.run(self.timer, low, 30, alert_up=True) == (False, False)
    assert self.run(self.timer, low, 3) == (True, False)
    assert self.run(self.timer, low, 30, alert_up=True) == (False, False)
    assert self.run(self.timer, low, 2) == (True, False)
    assert self.run(self.timer, low, 2) == (False, True)

  def test_the_pressure_folds_away_and_comes_back_when_it_drops(self):
    def after(pressure, seconds, **kw):
      self.run(self.timer, state(35, 35, pressure, 35), seconds, **kw)
      return self.timer.corner, self.timer.expanded

    after(28, 6)
    assert after(28, 9) == (True, True)
    assert after(28, 2) == (True, False)
    assert after(27, 1) == (True, True), "one psi down opens it"
    assert after(27, 11) == (True, False)
    assert after(28, 1) == (True, False) and after(27, 1) == (True, False), "flickering between two does not"
    assert after(26, 5, alert_up=True)[0] is False
    assert after(26, 9) == (True, True), "a drop behind an alert still gets its time"
    assert after(26, 2) == (True, False)

  def test_it_starts_over_once_filled(self):
    self.run(self.timer, state(35, 35, 26, 35), 20)
    self.run(self.timer, state(35, 35, 35, 35), 1)
    self.run(self.timer, state(35, 35, 28, 35), 1)
    assert self.timer.corner and self.timer.expanded

  def test_the_next_drive_announces_again(self):
    self.run(self.timer, state(35, 35, 28, 35), 7)
    self.run(self.timer, TireState(), 1)
    assert self.run(self.timer, state(35, 35, 28, 35), 1) == (True, False)


@pytest.mark.parametrize(("s", "lines"), [
  (state(36, 36, 28, 35), (("", "Rear left", " tire is low"), "28 psi")),
  (state(36, 36, 28, 35, placed=False), (("", "One tire", " is low"), "28 psi")),
  (state(27, 36, 28, 36), (("", "2 tires", " are low"), "27 psi")),
  (state(27, 27, 27, 27), (("", "4 tires", " are low"), "27 psi")),
])
def test_banner_words(gui, s, lines):
  from openpilot.selfdrive.ui.sunnypilot.onroad.tire_alert import banner_lines
  assert banner_lines(s, metric=False) == lines


@pytest.mark.parametrize("placed", [True, False])
def test_the_alert_draws_and_clears_for_openpilot(tires, placed):
  import raylib_nb as rl
  from openpilot.selfdrive.ui.sunnypilot.onroad.tire_alert import TireAlertMici
  tires.state = state(36, 36, 28, 35, placed=placed)
  alert, rect = TireAlertMici(), rl.Rectangle(72, 0, 464, 240)
  for _ in range(30):
    alert.update(alert_up=False)
    alert.render(rect)
  assert alert.banner_up
  alert.update(alert_up=True)
  assert not alert.banner_up and alert._corner_alpha.x == 0


def test_a_banner_title_clears_the_car(gui):
  from openpilot.selfdrive.ui.sunnypilot import tire_card
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  car_left = 464 - 14 - tire_card.car_width(196)
  widest = max(measure_text_cached(gui_app.font(FontWeight.DISPLAY), f"{n.lower()} tire", 50).x for n in tire_card.WHEEL_NAMES)
  assert 20 + widest < car_left
  # the line under it, at its widest in kPa
  pressure = measure_text_cached(gui_app.font(FontWeight.DISPLAY), "193 kPa", 30).x
  assert 22 + pressure + measure_text_cached(gui_app.font(FontWeight.ROMAN), ", inflate soon", 28).x < car_left


def test_the_status_line_and_the_car_share_the_height(gui):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts import tire_pressure as page
  assert page.STATUS_Y + page.STATUS_FONT / 2 < page.CAR_TOP
  assert page.CAR_TOP + page.CAR_H <= page.CARD_H - 12, "clear of the scroll indicator"
