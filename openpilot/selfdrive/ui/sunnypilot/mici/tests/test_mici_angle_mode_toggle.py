"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# Steering > steer by angle: shown on a Mazda angle EPS, changed only while disengaged, onroad by an onroad cycle.

import os

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from unittest import mock

import pytest

from opendbc.car import structs
from opendbc.car.mazda.values import ANGLE_EPS_FW, V6_EPS_FW
from openpilot.selfdrive.ui.sunnypilot.tests.helpers import render

ANGLE = V6_EPS_FW
OLDER, = ANGLE_EPS_FW - {V6_EPS_FW}
STOCK = ANGLE.replace(b"+", b"-")


def _cp(brand: str, eps: bytes | None) -> structs.CarParams:
  CP = structs.CarParams()
  CP.brand = brand
  CP.carFw = [structs.CarParams.CarFw(ecu="eps", fwVersion=eps)] if eps is not None else []
  return CP


@pytest.fixture
def layout(params):
  from openpilot.selfdrive.ui.ui_state import ui_state
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
  old = ui_state.CP
  ui_state.CP = _cp("mazda", ANGLE)
  params.put_bool("MazdaEpsAngleMode", True, block=True)    # the declared default, written at boot
  yield SteeringLayoutMici()
  ui_state.CP = old


def _engaged(on: bool):
  from openpilot.selfdrive.ui.ui_state import UIState
  return mock.patch.object(UIState, "engaged", new_callable=mock.PropertyMock, return_value=on)


def _started(on: bool):
  from openpilot.selfdrive.ui.ui_state import ui_state
  return mock.patch.object(ui_state, "started", on)


@pytest.mark.parametrize("brand, eps, want", [
  ("mazda", ANGLE, True),
  ("mazda", STOCK, False),
  ("mazda", OLDER, False),  # steers by torque until it has V6
  ("mazda", None, False),
  ("toyota", ANGLE, False),
])
def test_shown_only_on_a_mazda_angle_eps(layout, brand, eps, want):
  from openpilot.selfdrive.ui.ui_state import ui_state
  ui_state.CP = _cp(brand, eps)
  with _engaged(False):
    render(layout)
  assert layout._angle_mode.is_visible == want
  assert layout._angle_mode in layout._scroller.items


def test_shown_in_torque_mode_too(layout, params):
  # torque mode sets the car up as the stock image; carFw keeps what the EPS reported
  params.put_bool("MazdaEpsAngleMode", False, block=True)
  with _engaged(False):
    render(layout)
  assert layout._angle_mode.is_visible


@pytest.mark.parametrize("last_start", [structs.CarParams.SteerControlType.angle, structs.CarParams.SteerControlType.torque])
def test_the_torque_settings_open_with_the_switch(layout, params, last_start):
  # at once, not from the next car start: CarParams is the last start's
  from openpilot.selfdrive.ui.ui_state import ui_state
  ui_state.CP.steerControlType = last_start
  params.put_bool("EnforceTorqueControl", False, block=True)
  params.put_bool("LateralJerkTorqueController", False, block=True)
  with _started(False), _engaged(False):
    for angle in (True, False, True):
      params.put_bool("MazdaEpsAngleMode", angle, block=True)
      render(layout)
      assert layout._torque_settings_btn.enabled is not angle
      assert layout._torque_toggle.enabled is not angle
      assert layout._nnlc_toggle.enabled is not angle


@pytest.mark.parametrize("started", [False, True])
def test_locked_only_while_engaged(layout, started):
  with _started(started), _engaged(True):
    assert not layout._angle_mode.enabled
  with _started(started), _engaged(False):
    assert layout._angle_mode.enabled


def test_offroad_a_change_writes_the_param_and_no_cycle(layout, params):
  params.put_bool("OnroadCycleRequested", False, block=True)
  with _started(False):
    layout._on_angle_mode(False)
  assert not params.get_bool("MazdaEpsAngleMode")
  assert not params.get_bool("OnroadCycleRequested")


@pytest.mark.parametrize("on", [False, True])
def test_onroad_a_change_writes_the_param_then_cycles(layout, params, on):
  params.put_bool("MazdaEpsAngleMode", not on, block=True)
  params.put_bool("OnroadCycleRequested", False, block=True)
  with _started(True):
    layout._on_angle_mode(on)
  assert params.get_bool("MazdaEpsAngleMode") == on
  assert params.get_bool("OnroadCycleRequested")


def test_the_tap_goes_through_the_callback(layout):
  assert layout._angle_mode._toggle_callback == layout._on_angle_mode


def test_it_leads_the_torque_settings(layout):
  items = layout._scroller.items
  assert items.index(layout._angle_mode) == items.index(layout._torque_settings_btn) - 1
