"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A lost radar race on an engine part it is not verified on turns the race off for that part: selfdrived stores the
part (MazdaRaceLostPcm) and sets the radar method back to the teardown, once. A verified part only faults.
"""
import pytest

from openpilot.cereal import messaging
from opendbc.car import structs
from opendbc.car.mazda.values import MazdaSafetyFlags
from opendbc.sunnypilot.car.mazda.long_mode import RACE_LOST_PARAM, RADAR_MODE_PARAM, RADAR_MODE_TEARDOWN
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.selfdrive.car.car_specific import CarSpecificEventsSP


class FakeParams:
  def __init__(self):
    self.puts: list[tuple[str, object]] = []

  def get_bool(self, key):
    return False

  def put_nonblocking(self, key, value):
    self.puts.append((key, value))


def _car_events(pcm: bytes, race=True):
  CP = structs.CarParams(brand='mazda', openpilotLongitudinalControl=True,
                         carFw=[structs.CarParams.CarFw(ecu='engine', fwVersion=pcm + b'\x00' * 4)],
                         safetyConfigs=[structs.CarParams.SafetyConfig(safetyParam=MazdaSafetyFlags.RADAR_RACE.value if race else 1)])
  params = FakeParams()
  return CarSpecificEventsSP(CP, structs.CarParamsSP(), params), params


def _update(car_events, lost: bool):
  CS_SP = messaging.new_message('carStateSP').carStateSP
  CS_SP.zoompilot.radarRaceLost = lost
  car_events.update(structs.CarState(), Events(), CS_SP)


def test_a_loss_on_an_unverified_part_turns_the_race_off_for_it():
  car_events, params = _car_events(b'PYFB-188K2-A')
  _update(car_events, False)
  assert params.puts == []
  for _ in range(3):
    _update(car_events, True)
  assert params.puts == [(RACE_LOST_PARAM, "PYFB-188K2-A"), (RADAR_MODE_PARAM, RADAR_MODE_TEARDOWN)]


@pytest.mark.parametrize("pcm, race", [(b'PX2G-188K2-H', True), (b'PYFB-188K2-A', False)])
def test_a_verified_part_or_the_teardown_stores_nothing(pcm, race):
  car_events, params = _car_events(pcm, race)
  _update(car_events, True)
  assert params.puts == []

