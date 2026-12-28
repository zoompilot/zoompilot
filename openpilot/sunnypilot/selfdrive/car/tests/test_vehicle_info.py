"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

card's side of the vehicle page: what it publishes and sends, and when it does neither.
"""
import time
from types import SimpleNamespace
from unittest import mock

import pytest

from opendbc.can import CANPacker
from opendbc.car import structs
from opendbc.car.car_helpers import interfaces
from opendbc.sunnypilot.car.stock_ecu import StockEcuState
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.pandad import can_list_to_can_capnp
from openpilot.sunnypilot.selfdrive.car import card_ext
from openpilot.sunnypilot.selfdrive.car.card_ext import FIRST_READ_FRAME, CardExt
from openpilot.sunnypilot.selfdrive.car.race_trial import RaceTrial

MAZDA = "MAZDA_CX5_2022"
TIRE_ADDR = 0x720
TIRE_REPLY_ADDR = 0x728


@pytest.fixture
def prefix():
  with OpenpilotPrefix():
    yield


class Drive:
  """card on a Mazda with openpilot's messages coming, one step a frame. The cluster answers a read on the next one."""

  def __init__(self):
    from openpilot.selfdrive.car.card import Car
    from openpilot.sunnypilot.selfdrive.car import interfaces as sunnypilot_interfaces

    self.params = Params()
    self.params.put_bool("OpenpilotEnabledToggle", True)
    CarInterface = interfaces[MAZDA]
    CP = CarInterface.get_non_essential_params(MAZDA)
    CI = CarInterface(CP, CarInterface.get_non_essential_params_sp(CP, MAZDA))
    sunnypilot_interfaces.setup_interfaces(CI, self.params)
    self.pm = messaging.PubMaster(['can', 'carControl', 'carControlSP', 'onroadEvents'])
    self.page = messaging.sub_sock('customReserved18', conflate=False)
    self.sendcan = messaging.sub_sock('sendcan', conflate=False)
    self.card = Car(CI, CarInterface.RadarInterface(CI.CP, CI.CP_SP))
    self.packer = CANPacker("mazda_2017")
    self.answers = []

  def run(self, frames):
    """The page's messages and the tire reads card put out over these frames."""
    asked = []
    for _ in range(frames):
      msgs = [self.packer.make_can_msg("ENGINE_DATA", 0, {"RPM": 1500}), *self.answers]
      self.pm.send('can', can_list_to_can_capnp(msgs))
      for service in ('carControl', 'carControlSP'):
        self.pm.send(service, messaging.new_message(service, valid=True))
      self.pm.send('onroadEvents', messaging.new_message('onroadEvents', 0))
      time.sleep(0.01)
      self.card.step()
      self.card.card_ext.update_params()
      reads = [c.dat for m in messaging.drain_sock(self.sendcan) for c in m.sendcan if c.address == TIRE_ADDR]
      self.answers = [(TIRE_REPLY_ADDR, bytes([4, 0x62, 0x2A, dat[3], 160, 0, 0, 0]), 0) for dat in reads]
      asked += reads
    return [m.customReserved18 for m in messaging.drain_sock(self.page)], asked


def test_card_publishes_and_asks_only_while_the_page_is_open(prefix, monkeypatch):
  monkeypatch.setattr(card_ext, "FIRST_READ_FRAME", 0)
  drive = Drive()
  assert drive.run(120) == ([], []), "closed: nothing published, nothing asked"

  drive.params.put_bool("VehicleInfoActive", True)
  page, asked = drive.run(120)
  assert len(page) == 2, "2 Hz"
  rows = {v.key: (v.value, v.valid) for v in page[-1].values}
  assert rows["engineRpm"] == (1500, True)
  assert rows["coolantTemp"] == (0, False), "a row the car sent nothing for is there without a reading"
  assert rows["tirePressureFL"] == (pytest.approx(219.7, abs=0.05), True), "an answer card read off the bus"
  assert [dat[:4].hex() for dat in asked[:4]] == ["03222a05", "03222a06", "03222a07", "03222a08"]

  drive.params.put_bool("VehicleInfoActive", False)
  drive.run(2)
  assert drive.run(120) == ([], [])


def asks(frame=FIRST_READ_FRAME, state=StockEcuState.NOT_NEEDED, measuring=False):
  allowed = []
  ext = SimpleNamespace(sm=SimpleNamespace(frame=frame), stock_ecu_state=state, measuring=measuring,
                        vehicle_info=SimpleNamespace(can_sends=lambda ok: allowed.append(ok) or []))
  CardExt.can_sends(ext)
  return allowed == [True]


def test_nothing_is_asked_in_a_drives_first_30_s():
  assert not asks(frame=2999)
  assert asks(frame=3000)


@pytest.mark.parametrize("state", list(StockEcuState))
def test_nothing_is_asked_while_a_stock_ecu_changes_hands(state):
  settled = {StockEcuState.NOT_NEEDED, StockEcuState.READY, StockEcuState.RESTORED, StockEcuState.HANDED_BACK}
  assert asks(state=state) == (state in settled)


def test_nothing_is_asked_while_the_panda_measures_the_pcm():
  assert not asks(measuring=True)


@pytest.mark.parametrize(("wanted", "standstill", "cruise", "off", "measuring"), [
  (True, True, False, False, True),
  (True, False, False, False, False),   # wanted all the way to the next stop: the tires read as dashes on the move
  (True, True, True, False, False),     # stopped behind a car with the cruise on
  (True, True, False, True, False),     # the race given up: the panda still wants it, nobody sends it
  (False, True, False, False, False),
])
def test_the_panda_measures_only_stopped_with_the_cruise_off(wanted, standstill, cruise, off, measuring):
  def want(CC_SP):
    CC_SP.raceReadMeasure = wanted

  trial = RaceTrial(SimpleNamespace(race=False))
  trial.off = off
  ext = SimpleNamespace(v_cruise_helper=mock.Mock(), race_read=SimpleNamespace(update=want), race_trial=trial, controller=None,
                        car_state=SimpleNamespace(radar_acc_active=cruise), handback=mock.Mock(), stock_ecu_state=StockEcuState.NOT_NEEDED)
  CardExt.controls_update(ext, structs.CarState(standstill=standstill), structs.CarControl(), structs.CarControlSP())
  assert ext.measuring == measuring
