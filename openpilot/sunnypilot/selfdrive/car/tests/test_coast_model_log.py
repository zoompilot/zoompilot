"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

CarStateZP.coastModel: the Mazda race carstate's coast line reaches the log, and a car without one leaves it at
its defaults.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import messaging
from opendbc.car.mazda.coast import CoastState
from openpilot.sunnypilot.selfdrive.car.card_ext import fill_coast_model


def test_the_coast_line_is_logged():
  msg = messaging.new_message('carStateSP').carStateSP
  state = CoastState(valid=True, coast_flat=-0.46, grade=0.1, coast=-0.56, brake_line=-0.71, gear=6, fuel_cut=True,
                     observer_frozen=False)
  fill_coast_model(msg.zoompilot.coastModel, SimpleNamespace(coast=state))
  m = msg.zoompilot.coastModel
  assert m.valid and m.fuelCut and not m.observerFrozen and m.gear == 6
  assert (m.coastFlat, m.grade, m.coast, m.brakeLine) == pytest.approx((-0.46, 0.1, -0.56, -0.71), abs=1e-6)


@pytest.mark.parametrize("car_state", [SimpleNamespace(), SimpleNamespace(coast=None)])
def test_a_car_without_one_logs_defaults(car_state):
  msg = messaging.new_message('carStateSP').carStateSP
  fill_coast_model(msg.zoompilot.coastModel, car_state)
  m = msg.zoompilot.coastModel
  assert not m.valid and m.coast == 0. and m.gear == 0
