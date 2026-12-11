"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# Until openpilot longitudinal owns the stock ECU it stands in for, the onroad UI is the lateral-only
# one: the speed dial instead of the car and distance bars, no lead chevron. No brand takes over
# today, so the takeover cases run on a stand-in brand.

import inspect
from types import SimpleNamespace

import numpy as np
import pytest

import openpilot.cereal.messaging as messaging
from opendbc.car import structs
from opendbc.car.mazda.values import MazdaFlags
from opendbc.sunnypilot.car import stock_ecu
from opendbc.sunnypilot.car.stock_ecu import StockEcuState
from openpilot.selfdrive.ui.mici.onroad import model_renderer as mici_model_renderer
from openpilot.selfdrive.ui.mici.onroad.model_renderer import ModelRenderer as MiciModelRenderer
from openpilot.selfdrive.ui.onroad import model_renderer
from openpilot.selfdrive.ui.ui_state import ui_state

TAKEOVER = "takeover"


@pytest.fixture(autouse=True)
def takeover_brand(monkeypatch):
  monkeypatch.setattr(stock_ecu, 'TAKEOVER_BRANDS', frozenset({TAKEOVER}))


def _set(monkeypatch, *, state="notNeeded", has_long=True, started=True, received=True, brand=TAKEOVER):
  monkeypatch.setattr(ui_state, 'CP', structs.CarParams(brand=brand))
  cs_sp = messaging.new_message('carStateSP').carStateSP
  cs_sp.zoompilot.stockEcu = state
  monkeypatch.setattr(ui_state, 'has_longitudinal_control', has_long)
  monkeypatch.setattr(ui_state, 'started', started)
  monkeypatch.setattr(ui_state, 'sm', {'carStateSP': cs_sp})
  monkeypatch.setattr(ui_state, 'received_since_started', lambda service: received)


# the one written-out table of the contract's OWNED set
OWNED_TABLE = {
  "notNeeded": True, "ready": True,
  "starting": False, "parkToTakeOver": False, "stockCruiseOn": False,
  "restoring": False, "restored": False, "failed": False,
}


def test_every_state_is_in_the_table():
  assert set(OWNED_TABLE) == set(StockEcuState)


@pytest.mark.parametrize("state, ready", OWNED_TABLE.items())
def test_long_ready_follows_the_stock_ecu(monkeypatch, state, ready):
  _set(monkeypatch, state=state)
  assert ui_state.long_ready == ready


@pytest.mark.parametrize("state", OWNED_TABLE)
def test_only_the_cars_own_cruise_lights_the_dial_before_the_takeover(monkeypatch, state):
  _set(monkeypatch, state=state)
  assert ui_state.stock_cruise_on == (state == "stockCruiseOn")
  _set(monkeypatch, state=state, received=False)
  assert not ui_state.stock_cruise_on


@pytest.mark.parametrize("started", [False, True])
def test_a_takeover_car_is_lateral_only_offroad_and_until_cards_first_report(monkeypatch, started):
  _set(monkeypatch, started=started, received=False)
  assert not ui_state.long_ready


@pytest.mark.parametrize("brand", ["toyota", "mazda"])
@pytest.mark.parametrize("started", [False, True])
def test_other_cars_keep_longitudinal_through_ignition(monkeypatch, started, brand):
  # upstream's indicator holds from offroad into the drive; no dial in between
  _set(monkeypatch, started=started, received=False, brand=brand)
  assert ui_state.long_ready
  _set(monkeypatch, started=started, received=False, brand=brand, has_long=False)
  assert not ui_state.long_ready


def test_mazda_takes_nothing_over():
  # the radar race leaves Mazda's radar in charge of engagement: nothing to wait for
  assert "mazda" not in stock_ecu.TAKEOVER_BRANDS
  assert not stock_ecu.takes_over_every_drive(structs.CarParams(brand="mazda", openpilotLongitudinalControl=True))


def test_mazda_radar_teardown_takes_over_every_drive(monkeypatch):
  # the driver's alternative silences the radar on every drive: offroad, longitudinal is not yet ready
  CP = structs.CarParams(brand="mazda", openpilotLongitudinalControl=True, flags=int(MazdaFlags.RADAR_TEARDOWN))
  assert stock_ecu.takes_over_every_drive(CP)
  _set(monkeypatch, started=False, received=False, brand="mazda")
  monkeypatch.setattr(ui_state, 'CP', CP)
  assert not ui_state.long_ready


def test_quick_toggle_waits_for_the_takeover(monkeypatch):
  switched = []
  monkeypatch.setattr(ui_state, 'set_speed_assist', switched.append)
  monkeypatch.setattr(ui_state, 'speed_assist', False)
  _set(monkeypatch, state="starting")
  ui_state.toggle_speed_assist()
  assert switched == []
  _set(monkeypatch, state="ready")
  ui_state.toggle_speed_assist()
  assert switched == [True]


def test_quick_toggle_is_a_setting_offroad(monkeypatch):
  switched = []
  monkeypatch.setattr(ui_state, 'set_speed_assist', switched.append)
  monkeypatch.setattr(ui_state, 'speed_assist', False)
  _set(monkeypatch, started=False, received=False)
  assert not ui_state.long_ready  # the indicator is the dial
  ui_state.toggle_speed_assist()
  assert switched == [True]
  _set(monkeypatch, started=False, received=False, has_long=False)
  ui_state.toggle_speed_assist()
  assert switched == [True]


@pytest.mark.parametrize("cls", [model_renderer.ModelRenderer, MiciModelRenderer])
def test_model_renderers_read_long_ready(cls):
  # upstream's renderers read ui_state.has_longitudinal_control; ours read long_ready, which also waits
  # for a stock ECU takeover. A new upstream read would drop that gate without a conflict.
  src = inspect.getsource(cls)
  assert "has_longitudinal_control" not in src
  assert "ui_state.long_ready" in src


def test_mici_path_is_the_stock_acc_one_on_the_cars_own_cruise(monkeypatch):
  # selfdrived never sees the engagement ahead of the takeover, so cruise_engaged alone reads lateral-only
  drawn = []
  monkeypatch.setattr(mici_model_renderer, 'draw_polygon', lambda rect, pts, color=None, gradient=None: drawn.append(gradient))
  monkeypatch.setattr(type(ui_state), 'cruise_engaged', property(lambda self: False))
  monkeypatch.setattr(ui_state, 'rainbow_path', False, raising=False)
  renderer = MiciModelRenderer.__new__(MiciModelRenderer)
  renderer._rect, renderer._visible = None, 1.0
  renderer._path = SimpleNamespace(projected_points=np.zeros((4, 2)))
  renderer._draw_offset = lambda: 0.0
  for state, gradient in (("stockCruiseOn", mici_model_renderer.STOCK_PATH_GRADIENT), ("parkToTakeOver", mici_model_renderer.LAT_ONLY_PATH_GRADIENT)):
    _set(monkeypatch, state=state)
    renderer._draw_path()
    assert drawn[-1] is gradient

