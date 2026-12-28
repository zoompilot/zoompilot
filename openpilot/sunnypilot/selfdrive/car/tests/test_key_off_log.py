"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

CarStateZP.keyOff: the car's own key-off reaches selfdrived, and a car whose carstate reads none never reports one.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock

from openpilot.cereal import messaging
from opendbc.car.mazda.tests.conftest import car_interface
from openpilot.sunnypilot.selfdrive.car.card_ext import CardExt


def key_off(car_state) -> bool:
  ext = MagicMock(car_state=car_state, controller=None, stock_ecu_state="notNeeded", race_read=SimpleNamespace(state="none"))
  ext.v_cruise_helper.icbm_latch.activation = "unset"
  CS_SP = messaging.new_message('carStateSP').carStateSP
  CardExt.update_v_cruise_post(ext, messaging.new_message('carState').carState, CS_SP)
  return CS_SP.zoompilot.keyOff


def test_the_key_off_is_published():
  CI = car_interface(alpha_long=False)
  for i, (byte_0, want) in enumerate(((0xD0, False), (0x50, True), (0xD0, False))):
    CI.update([(i * 10_000_000, [(0x9E, bytes([byte_0]) + bytes(7), 0)])])
    assert key_off(CI.CS) is want


def test_a_car_without_one_never_reports_it():
  assert not key_off(SimpleNamespace())
