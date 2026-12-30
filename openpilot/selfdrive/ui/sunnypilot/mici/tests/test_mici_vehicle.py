"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Settings > vehicle on the mici: every state (vehicle_states.py) draws its readings in full in the driver's units, a
value that is not there is a dash or no tile, never a number, and card is asked for readings only while the page shows.
"""
import os

import pytest

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.selfdrive.ui.sunnypilot.tests.helpers import Drawn, render, wait_until
from openpilot.selfdrive.ui.sunnypilot.tests.vehicle_states import PRESSURES, READINGS, ROWS, STATES, TILES, TIRES, Finger, said
from openpilot.selfdrive.ui.sunnypilot.tests.vehicle_states import send as send
from openpilot.selfdrive.ui.sunnypilot.tests.vehicle_states import tire_order as tire_order

SCREEN = (0, 0, 536, 240)


@pytest.fixture
def page(send):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.vehicle import VehicleLayoutMici
  return VehicleLayoutMici()


def frame(page):
  render(page, 536, 240)


@pytest.mark.parametrize("name", list(STATES))
def test_each_state_is_drawn_in_full(page, send, monkeypatch, name):
  rows, readings, metric, tires, tiles = STATES[name]
  send(rows, readings, metric)
  frame(page)
  drawn = Drawn(monkeypatch)
  assert page._tires.is_visible == bool(tires)
  if tires:
    # the tire card is the first screen
    assert drawn.wrong(page._tires.render, tires, SCREEN) == []
  shown = [t for t in page._tiles if t.is_visible]
  assert [t.item.key for t in shown] == [r.key for r in TILES]
  text = ""
  for tile in shown:
    x, y, w, h = tile.rect.x, tile.rect.y, tile.rect.width, tile.rect.height
    assert drawn.wrong(tile.render, [], (x, y, x + w, y + h)) == []
    text += said(drawn, tile.render)
  assert [t for t in tiles if t.replace(" ", "") not in text] == []


def test_a_value_shows_once_read_and_is_a_dash_when_it_stops(page, send, monkeypatch):
  drawn = Drawn(monkeypatch)

  def tiles():
    frame(page)
    return {t.item.key: said(drawn, t.render) for t in page._tiles if t.is_visible}
  send(ROWS, {"gear": 0})
  assert tiles() == {"gear": "gearP/N"}
  send(ROWS, {})
  assert tiles() == {"gear": "gear–"}


def test_readings_go_when_card_stops_sending(page, send, monkeypatch):
  from openpilot.selfdrive.ui.ui_state import ui_state
  drawn = Drawn(monkeypatch)
  send(ROWS, READINGS)
  assert "35psi82" in said(drawn, lambda: frame(page))
  ui_state.sm.updated["customReserved18"] = ui_state.sm.alive["customReserved18"] = False
  assert "35psi82" not in said(drawn, lambda: frame(page))


def test_with_the_car_off_one_line_says_what_to_do(page, send, monkeypatch):
  drawn = Drawn(monkeypatch)
  send(ROWS, READINGS)
  frame(page)
  send(ROWS, READINGS, started=False)
  frame(page)
  assert drawn.wrong(lambda: frame(page), ["start the car to see live values"], SCREEN) == []
  assert "".join(t for t, *_ in drawn.texts) == "start the car to see live values"
  assert not any(t.is_visible for t in page._tiles)


def test_a_car_that_sends_none_of_its_rows_is_waited_for(page, send, monkeypatch):
  drawn = Drawn(monkeypatch)
  send(TILES, {})
  assert said(drawn, lambda: frame(page)) == "waitingforthecar"


@pytest.fixture
def finger(page, send, tire_order):
  send(ROWS, READINGS)
  frame(page)
  return Finger(page._tires, lambda: frame(page))


# the card's text: the pressure and temperature at each corner, then the line under the car
AS_READ, REARS_SWAPPED = "35psi82°F34psi81°F36psi84°F33psi86°F", "35psi82°F34psi81°F33psi86°F36psi84°F"
NOTE = "recommended35psi"


def test_holding_a_tire_and_tapping_another_swaps_them(page, finger, monkeypatch):
  drawn = Drawn(monkeypatch)

  def card():
    # every line it shows is drawn in full
    assert drawn.wrong(page._tires.render, [], SCREEN) == []
    return said(drawn, page._tires.render)
  assert card() == AS_READ + NOTE
  finger.tap(2)
  assert card() == AS_READ + "holdatiretoswapit"
  finger.hold(2)
  assert card() == AS_READ + "tapthetiretoswapwith"
  finger.tap(3)
  assert card() == REARS_SWAPPED + "swapped"
  page._tires._hint_end = 0
  assert card() == REARS_SWAPPED + NOTE
  finger.hold(3)
  finger.tap(2)
  assert card() == AS_READ + "swapped"


@pytest.mark.parametrize("cancel", ["same tire", "sideways", "wait", "leave"])
def test_a_held_tire_is_let_go(page, finger, tire_order, cancel):
  finger.hold(2)
  assert page._tires._held == 2
  if cancel == "same tire":
    finger.tap(2)
  elif cancel == "sideways":
    finger.swipe(1, -150, 0)
  elif cancel == "wait":
    page._tires._hint_end = 0
    frame(page)
  else:
    page.hide_event()
  assert page._tires._held is None
  finger.tap(3)
  assert tire_order() is None


def test_the_cards_still_swipe(page, finger, tire_order):
  finger.swipe(1, -150, 0)
  assert page._scroller.scroll_panel.get_offset() < -100
  assert page._tires._held is None and page._tires._hint == "" and tire_order() is None


def test_a_slow_swipe_down_is_not_a_hold(page, finger):
  # shorter than the page takes for its own
  finger.swipe(0, 0, 35, slow=True)
  assert page._tires._held is None and page._tires._hint == ""


def test_the_tire_order_is_kept_for_each_car(finger, params, mazda_car, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.vehicle_page import VehicleInfo
  from openpilot.selfdrive.ui.ui_state import ui_state

  def order(platform):
    mazda_car(platform=platform)
    info = VehicleInfo()
    info.update()
    return info.order

  def swap(platform, *corners):
    mazda_car(platform=platform)
    monkeypatch.setattr(ui_state, "vehicle_info", list(ROWS))   # as the params pass does for another car
    finger.draw()
    finger.hold(corners[0])
    finger.tap(corners[1])
  swap("MAZDA_CX5_2022", 0, 3)
  assert order("MAZDA_CX5_2022") == ["RR", "FR", "RL", "FL"]
  assert order("MAZDA_CX9_2021") == ["FL", "FR", "RL", "RR"]
  swap("MAZDA_CX9_2021", 2, 3)
  assert order("MAZDA_CX9_2021") == ["FL", "FR", "RR", "RL"]
  assert order("MAZDA_CX5_2022") == ["RR", "FR", "RL", "FL"]
  for bad in (["FL", "FL", "RL", "RR"], ["FL"], "FLFR", None):
    params.put("VehicleTireOrder", {"MAZDA_CX5_2022": bad})
    assert order("MAZDA_CX5_2022") == ["FL", "FR", "RL", "RR"]


def test_a_pressure_is_shown_the_same_whatever_it_is(page, send, monkeypatch):
  """No alert: a flat tire has the words, the colors and the places of a full one."""
  import raylib_nb as rl
  looks: list = []
  real = rl.draw_text_ex

  def draw(font, text, pos, size, spacing, color):
    c = (color.r, color.g, color.b, color.a) if hasattr(color, "r") else tuple(color)
    looks.append(("digit" if text.isdigit() else text, size, round(pos.y), c))
    real(font, text, pos, size, spacing, color)
  monkeypatch.setattr(rl, "draw_text_ex", draw)

  def look(psi):
    send(TIRES, dict.fromkeys(PRESSURES, psi / 35 * PRESSURES["tirePressureFL"]))
    looks.clear()
    frame(page)
    return list(looks)
  assert look(35) == look(12) == look(60)


def test_digits_stand_still_as_the_number_changes(gui, params):
  from openpilot.selfdrive.ui.sunnypilot.vehicle_page import Value
  value = Value()

  def places(text):
    value.set(text, "psi", 56, 25, 500)
    return value.width, value._unit[1]
  assert places("11") == places("34") == places("48")


@pytest.mark.parametrize(("key", "value", "metric", "want"), [
  ("tirePressureFL", 35 * 6.894757, False, ("35", "psi")),
  ("tirePressureFL", 241.3, True, ("241", "kPa")),
  ("coolantTemp", -40.0, False, ("–40", "°F")),
  ("coolantTemp", -0.2, True, ("0", "°C")),
  ("odometer", 100.0, False, ("62", "mi")),
  ("gear", 0.0, True, ("P/N", "")),
  ("gear", 12.0, True, ("12", "")),
])
def test_values_are_in_the_drivers_units(gui, key, value, metric, want):
  from openpilot.selfdrive.ui.sunnypilot.vehicle_page import display_value
  assert display_value(next(r for r in ROWS if r.key == key), value, metric) == want


def test_card_is_asked_only_while_the_page_shows(gui, page, send, params, monkeypatch):
  from openpilot.system.ui.widgets.network import NavButton
  drawn = Drawn(monkeypatch)
  if not gui._nav_stack:
    gui.push_widget(NavButton(""))     # the bottom of the stack never pops
  send(ROWS, READINGS)
  gui.push_widget(page)
  wait_until(lambda: params.get_bool("VehicleInfoActive"))
  frame(page)
  gui.pop_widget()
  wait_until(lambda: not params.get_bool("VehicleInfoActive"))

  # opened again, it does not show what was read before
  from openpilot.selfdrive.ui.ui_state import ui_state
  ui_state.sm.updated["customReserved18"] = False
  gui.push_widget(page)
  try:
    assert "35psi82" not in said(drawn, lambda: frame(page))
  finally:
    gui.pop_widget()
  wait_until(lambda: not params.get_bool("VehicleInfoActive"))


def test_settings_offers_the_page_to_a_car_with_rows(gui, send):
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.settings import SettingsLayoutSP
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.vehicle import VehicleLayoutMici
  button = next(b for b in SettingsLayoutSP()._scroller.items if getattr(b, "text", "") == "vehicle")
  send([], {})
  assert not button.is_visible
  send(ROWS, {}, started=False)
  assert button.is_visible
  pushed: list = []
  with pytest.MonkeyPatch.context() as m:
    m.setattr(gui, "push_widget", pushed.append)
    button._click_callback()
  assert type(pushed[0]) is VehicleLayoutMici


def test_the_rows_follow_the_car_on_file(params, monkeypatch):
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.sunnypilot.selfdrive.car.tests.fakes import mazda_cp
  asked: list = []
  monkeypatch.setattr("openpilot.selfdrive.ui.sunnypilot.ui_state_zp.get_vehicle_info_items",
                      lambda CP: asked.append(CP.carFingerprint) or TIRES[:1])
  for name in ("CP", "vehicle_info", "_vehicle_info_car"):
    monkeypatch.setattr(ui_state, name, None)
  try:
    for platform in ("MAZDA_CX5_2022", "MAZDA_CX5_2022", "MAZDA_CX9_2021"):
      params.put("CarParamsPersistent", mazda_cp(platform).to_bytes(), block=True)
      ui_state.update_params()
    # the lookup reads DBCs: once per car, not per pass
    assert asked == ["MAZDA_CX5_2022", "MAZDA_CX9_2021"] and ui_state.vehicle_info == TIRES[:1]
  finally:
    params.remove("CarParamsPersistent")


def test_a_long_label_keeps_its_words_whole(send, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot import vehicle_page
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.vehicle import VehicleLayoutMici
  monkeypatch.setattr(vehicle_page, "tr", lambda s: {"Coolant": "Kühlmitteltemperatur"}.get(s, s))
  page = VehicleLayoutMici()
  send(ROWS, READINGS)
  frame(page)
  tile = page._tiles[0]
  tile.render()
  drawn = Drawn(monkeypatch)
  tile.render()
  assert "kühlmitteltemperatur" in [t for t, *_ in drawn.texts]
