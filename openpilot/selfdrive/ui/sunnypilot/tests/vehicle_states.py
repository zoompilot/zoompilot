"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A car's rows and what card sends for them, one per thing the vehicle page can show. Shared by the mici and the tizi
page tests, which each check that a state's text is drawn in full.
"""
import time
from collections import defaultdict
from types import SimpleNamespace
from unittest import mock

import pytest

from opendbc.sunnypilot.car.vehicle_info import PSI, Unit, VehicleInfoItem
from openpilot.selfdrive.ui.sunnypilot.tests.helpers import touch

WHEELS = ("FL", "FR", "RL", "RR")


def row(key, label, unit, **fields):
  return VehicleInfoItem(key, label, unit, -1e9, 1e9, **fields)


TIRES = [row(f"tirePressure{w}", f"{w} pressure", Unit.kpa, reference=35 * PSI) for w in WHEELS]
TIRE_TEMPS = [row(f"tireTemp{w}", f"{w} temperature", Unit.celsius) for w in WHEELS]
TILES = [
  row("coolantTemp", "Coolant", Unit.celsius),
  row("gear", "Gear", Unit.gear, states={0: "P/N", 6: "6"}),
  row("odometer", "Odometer", Unit.km),
]
ROWS = TIRES + TIRE_TEMPS + TILES

PRESSURES = {f"tirePressure{w}": psi * PSI for w, psi in zip(WHEELS, (35, 34, 36, 33), strict=True)}
TEMPS = {f"tireTemp{w}": c for w, c in zip(WHEELS, (28, 27, 29, 30), strict=True)}
READINGS = {**PRESSURES, **TEMPS, "coolantTemp": 88, "gear": 6, "odometer": 184312}
COLD = {**READINGS, **{f"tireTemp{w}": -23 for w in WHEELS}}

# name: (rows, readings, metric, what the tire card says, what the tiles say)
STATES: dict[str, tuple] = {
  "imperial": (ROWS, READINGS, False, ["35psi", "82 °F", "34psi", "81 °F", "36psi", "84 °F", "33psi", "86 °F", "ecommended 35 psi"],
               ["oolant", "190°F", "ear", "6", "dometer", "114526mi"]),
  # a placard's kPa are in tens
  "metric": (ROWS, READINGS, True, ["241kPa", "28 °C", "234kPa", "27 °C", "248kPa", "29 °C", "228kPa", "30 °C", "ecommended 240 kPa"],
             ["88°C", "184312km"]),
  "cold": (ROWS, COLD, True, ["241kPa", "–23 °C"], []),
  "no temperatures": (TIRES + TILES, READINGS, False, ["35psi", "34psi", "36psi", "33psi", "ecommended 35 psi"], ["190°F"]),
  "no tires": (TILES, READINGS, False, [], ["190°F", "6", "114526mi"]),
}


class SM(dict):
  """The UI's SubMaster with one message of readings just in."""

  def __init__(self, rows, readings):
    values = [SimpleNamespace(key=r.key, value=readings.get(r.key, 0.0), valid=r.key in readings) for r in rows]
    super().__init__(customReserved18=SimpleNamespace(values=values))
    self.updated = defaultdict(lambda: True)
    self.alive = defaultdict(lambda: True)


@pytest.fixture
def send(params, monkeypatch):
  """What the UI has of the car: its rows, and card's last message."""
  from openpilot.selfdrive.ui.ui_state import ui_state

  def put(rows, readings, metric=False, started=True):
    if rows != ui_state.vehicle_info:
      monkeypatch.setattr(ui_state, "vehicle_info", list(rows))
    monkeypatch.setattr(ui_state, "started", started)
    monkeypatch.setattr(ui_state, "is_metric", metric)
    monkeypatch.setattr(ui_state, "sm", SM(rows, readings))
  return put


@pytest.fixture
def tire_order(params, monkeypatch):
  """The saved tire order: on file when put returns, and gone after the test."""
  put = params.put
  monkeypatch.setattr(params, "put", lambda key, value: put(key, value, block=True))
  yield lambda: params.get("VehicleTireOrder")
  params.remove("VehicleTireOrder")


class Finger:
  """One finger on the tire card. draw renders the page for one frame."""

  def __init__(self, card, draw):
    self.card, self.draw = card, draw

  def at(self, corner):
    r = self.card.rect
    return r.x + r.width * (0.8 if corner % 2 else 0.2), r.y + r.height * (0.75 if corner > 1 else 0.25)

  def tap(self, corner, ago=0.0):
    touch(self.draw, *self.at(corner), pressed=True, ago=ago)
    touch(self.draw, *self.at(corner), released=True)

  def hold(self, corner):
    self.tap(corner, ago=1.0)

  def swipe(self, corner, dx, dy, slow=False):
    """In 0.08 s; slow, the finger is still down a second later."""
    x, y = self.at(corner)
    touch(self.draw, x, y, pressed=True, ago=0.08)
    for n in range(1, 9):
      touch(self.draw, x + dx * n / 8, y + dy * n / 8, ago=0.01 * (8 - n))
    if slow:
      later = time.monotonic() + 1
      with mock.patch.object(time, "monotonic", lambda: later):
        self.draw()
    touch(self.draw, x + dx, y + dy, released=True)


def said(drawn, draw) -> str:
  """The text one frame draws, without its spaces."""
  drawn.texts.clear()
  draw()
  return "".join("".join(t.split()) for t, *_ in drawn.texts)
