"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The Vehicle panel's live values on the tizi (comma 3X): every state the mici page draws (vehicle_states.py) is drawn in
full here too, below the car selector, and card is asked for readings only while the panel shows. Its own module: the
big UI is chosen at import.
"""
import os

import pytest

os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")  # a full-size 2160x1080 hidden window aborts on macOS

from openpilot.selfdrive.ui.sunnypilot.tests.helpers import Drawn, render, wait_until
from openpilot.selfdrive.ui.sunnypilot.tests.vehicle_states import PRESSURES, READINGS, ROWS, STATES, TILES, TIRES, Finger, said
from openpilot.selfdrive.ui.sunnypilot.tests.vehicle_states import send as send
from openpilot.selfdrive.ui.sunnypilot.tests.vehicle_states import tire_order as tire_order

PANEL_W, PANEL_H = 2160 - 500 - 2 * 50, 1080 - 50


@pytest.fixture
def panel(send):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.vehicle import VehicleLayout
  send([], {})
  return VehicleLayout()


def frame(panel):
  render(panel, PANEL_W, PANEL_H)


def box(widget):
  r = widget.rect
  return r.x, r.y, r.x + r.width, r.y + r.height


@pytest.mark.parametrize("name", list(STATES))
def test_each_state_is_drawn_in_full(panel, send, monkeypatch, name):
  rows, readings, metric, tires, tiles = STATES[name]
  send(rows, readings, metric)
  frame(panel)
  live = panel._live_values
  assert live.is_visible
  drawn = Drawn(monkeypatch)
  assert drawn.wrong(live.render, tires + tiles, box(live)) == []
  # the card and the tiles keep to their own places
  boxes = [box(t) for t, _, _ in live._placed] + ([box(live._tires)] if tires else [])
  assert len(boxes) == len(TILES) + bool(tires)
  for n, a in enumerate(boxes):
    assert a[0] >= live.rect.x and a[2] <= live.rect.x + live.rect.width and a[3] <= live.rect.y + live.rect.height
    assert not any(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3] for b in boxes[:n])


def test_the_tire_card_shows_without_scrolling(panel, send):
  send(ROWS, READINGS)
  frame(panel)
  card = box(panel._live_values._tires)
  assert card[1] > panel._legend_widget.rect.y and card[3] <= PANEL_H


def test_values_not_read_are_dashes_or_no_tile(panel, send, monkeypatch):
  drawn = Drawn(monkeypatch)
  live = panel._live_values

  def text(readings):
    send(ROWS, readings)
    frame(panel)
    return said(drawn, live.render)
  assert text({}) == "––––Recommended35psi"
  three = text({k: v for k, v in PRESSURES.items() if not k.endswith("RR")})
  assert "35psi34psi36psi–" in three and "0psi" not in three
  assert text({"gear": 0}).endswith("GearP/N")
  assert text({}).endswith("Gear–")


@pytest.fixture
def finger(panel, send, tire_order):
  send(ROWS, READINGS)
  frame(panel)
  return Finger(panel._live_values._tires, lambda: frame(panel))


def test_holding_a_tire_and_tapping_another_swaps_them(panel, finger, monkeypatch):
  drawn = Drawn(monkeypatch)
  live = panel._live_values
  finger.hold(2)
  assert drawn.wrong(live.render, ["Tap the tire to swap with"], box(live)) == []
  finger.tap(3)
  assert said(drawn, live._tires.render) == "35psi82°F34psi81°F33psi86°F36psi84°FSwapped"
  finger.hold(2)
  live.hide_event()
  assert live._tires._held is None


def test_a_finger_sliding_sideways_is_neither_a_hold_nor_a_tap(panel, finger, tire_order):
  """The panel scrolls up and down, so its scroller lets a sideways slide through."""
  finger.swipe(0, 300, 0, slow=True)
  assert panel._live_values._tires._held is None
  finger.hold(0)
  finger.swipe(2, 300, 0)
  assert tire_order() is None


def test_with_the_car_off_one_line_says_what_to_do(panel, send, monkeypatch):
  drawn = Drawn(monkeypatch)
  live = panel._live_values
  send(ROWS, READINGS)
  frame(panel)
  tall = live.rect.height
  send(ROWS, READINGS, started=False)
  frame(panel)
  assert drawn.wrong(live.render, ["Start the car to see live values"], box(live)) == []
  assert said(drawn, live.render) == "Startthecartoseelivevalues" and live.rect.height < tall


def test_a_car_with_no_rows_shows_nothing(panel, send):
  send([], {})
  frame(panel)
  assert not panel._live_values.is_visible


def test_the_values_stay_when_the_brands_settings_are_swapped_in(panel, send, monkeypatch):
  brands = iter(["mazda", "hyundai", "toyota"])
  for brand in brands:
    monkeypatch.setattr(panel, "get_brand", lambda b=brand: b)
    send(TIRES, READINGS)
    frame(panel)
    assert panel._scroller._items[2] is panel._live_values and panel._live_values.is_visible


def test_card_is_asked_only_while_the_panel_shows(params, send):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.settings import PanelType, SettingsLayoutSP
  settings = SettingsLayoutSP()

  def asked(want):
    wait_until(lambda: params.get_bool("VehicleInfoActive") == want)
  send(ROWS, READINGS)
  settings.set_current_panel(PanelType.VEHICLE)
  asked(True)
  settings.set_current_panel(PanelType.TRIPS)
  asked(False)
  settings.set_current_panel(PanelType.VEHICLE)
  asked(True)
  # the settings close, by hand or by the timeout, on the panel
  settings.hide_event()
  asked(False)
  settings.show_event()
  asked(True)
  settings.hide_event()
  asked(False)
