"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The vehicle page's half of card. While the page is open (VehicleInfoActive, which the page sets and clears) card hands the
bus to the reader (opendbc/sunnypilot/car/vehicle_info.py) and publishes its rows on customReserved18. The reader never
touches the car's own parsers, and with the page closed nothing is parsed, published or asked.
"""
from opendbc.car.can_definitions import CanData
from opendbc.sunnypilot.car.vehicle_info import VehicleInfo
from openpilot.cereal import messaging
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL

SERVICE = "customReserved18"
ACTIVE_PARAM = "VehicleInfoActive"
PUBLISH_FRAMES = int(0.5 / DT_CTRL)


class VehicleInfoPublisher:
  def __init__(self, CI, params: Params) -> None:
    self.params = params
    self.info = VehicleInfo(CI.CP, CI.can_parsers)
    self.pm = messaging.PubMaster([SERVICE])
    self.active = False
    self.frame = 0

  def update_params(self) -> None:
    self.active = self.params.get_bool(ACTIVE_PARAM)

  def update(self, can_packets: list[tuple[int, list[CanData]]]) -> None:
    if not self.active:
      return
    self.info.update(can_packets)
    self.frame += 1
    if self.frame % PUBLISH_FRAMES == 0:
      msg = messaging.new_message(SERVICE, valid=True)
      msg.customReserved18.values = [{"key": key, "value": value, "valid": valid} for key, value, valid in self.info.values()]
      self.pm.send(SERVICE, msg)

  def can_sends(self, allowed: bool) -> list[CanData]:
    return self.info.can_sends(self.active and allowed)
