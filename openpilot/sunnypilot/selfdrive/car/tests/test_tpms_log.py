"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

CarStateZP.tpms: the Mazda carstate's tire reads reach the log in the module's DID order, and a car without
them leaves the struct at its defaults.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import messaging
from opendbc.car.mazda.tests.conftest import car_interface
from opendbc.car.mazda.values import CAR
from opendbc.sunnypilot.car.mazda.tpms import KPA_PER_COUNT, PRESSURE_DIDS, TEMP_DIDS, TpmsReadings
from openpilot.sunnypilot.selfdrive.car.card_ext import fill_tpms


def test_the_reads_are_logged_in_did_order():
  readings = TpmsReadings()
  readings.update(PRESSURE_DIDS[0], 0x95)
  readings.update(PRESSURE_DIDS[3], 0xB4)
  readings.update(TEMP_DIDS[1], 68)
  msg = messaging.new_message('carStateSP').carStateSP
  fill_tpms(msg.zoompilot.tpms, SimpleNamespace(tpms_readings=readings))
  t = msg.zoompilot.tpms
  assert list(t.pressuresKpa) == pytest.approx([0x95 * KPA_PER_COUNT, 0., 0., 0xB4 * KPA_PER_COUNT], abs=1e-4)
  assert list(t.tempsC) == pytest.approx([0., 18., 0., 0.])
  assert t.readCount == 3


@pytest.mark.parametrize("car_state", [SimpleNamespace(), SimpleNamespace(tpms_readings=None)])
def test_a_car_without_them_logs_defaults(car_state):
  msg = messaging.new_message('carStateSP').carStateSP
  fill_tpms(msg.zoompilot.tpms, car_state)
  t = msg.zoompilot.tpms
  assert len(t.pressuresKpa) == 0 and len(t.tempsC) == 0 and t.readCount == 0


def test_every_mazda_carstate_carries_them():
  # the attribute card reads, by the name it reads it
  assert isinstance(car_interface(alpha_long=False).CS.tpms_readings, TpmsReadings)
  assert isinstance(car_interface(alpha_long=False, candidate=CAR.MAZDA_CX9_2021).CS.tpms_readings, TpmsReadings)
