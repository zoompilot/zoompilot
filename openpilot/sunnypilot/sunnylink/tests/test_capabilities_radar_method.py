"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import json

from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.sunnylink.capabilities import CAR_CAPABILITY_FIELDS, generate_capabilities
from openpilot.sunnypilot.sunnylink.tools.generate_settings_schema import DEFINITION_PATH


def _items(node):
  if isinstance(node, dict):
    if "key" in node and "widget" in node:
      yield node
    for v in node.values():
      yield from _items(v)
  elif isinstance(node, list):
    for v in node:
      yield from _items(v)


class TestRadarMethodRow(OpenpilotTestCase):
  """sunnylink shows the radar method only where the device does: a Mazda whose engine part the race is offered on."""

  @staticmethod
  def _caps(**cp):
    params = Params()
    params.put("CarParamsPersistent", car.CarParams.new_message(**cp).to_bytes(), block=True)
    return generate_capabilities(params)

  def test_is_a_car_field(self):
    assert "mazda_race_offered" in CAR_CAPABILITY_FIELDS
    assert generate_capabilities(Params())["mazda_race_offered"] is False

  def test_follows_the_car(self):
    for brand, alpha, pcm, offered in [
      ("mazda", True, b'PX2G-188K2-H', True),
      ("mazda", True, b'PYFB-188K2-A', True),  # unverified: offered until the race loses on it
      ("mazda", False, b'PX2G-188K2-H', False),
      ("toyota", True, b'PX2G-188K2-H', False),
    ]:
      caps = self._caps(brand=brand, alphaLongitudinalAvailable=alpha, carFw=[{'ecu': 'engine', 'fwVersion': pcm}])
      assert caps["mazda_race_offered"] is offered, (brand, alpha, pcm)

  def test_hidden_once_the_race_lost_on_the_part(self):
    Params().put("MazdaRaceLostPcm", "PYFB-188K2-A", block=True)
    caps = self._caps(brand="mazda", alphaLongitudinalAvailable=True, carFw=[{'ecu': 'engine', 'fwVersion': b'PYFB-188K2-A'}])
    assert caps["mazda_race_offered"] is False
    caps = self._caps(brand="mazda", alphaLongitudinalAvailable=True, carFw=[{'ecu': 'engine', 'fwVersion': b'PYFB-188K2-B'}])
    assert caps["mazda_race_offered"] is True

  def test_row_matches_the_device(self):
    with open(DEFINITION_PATH) as f:
      row = next(i for i in _items(json.load(f)) if i["key"] == "MazdaRadarMode")
    # RADAR_MODE_TEARDOWN, RADAR_MODE_RACE; sunnylinkd writes it offroad only
    assert [o["value"] for o in row["options"]] == [0, 1]
    assert {"type": "offroad_only"} in row["enablement"]
    assert {"type": "param", "key": "AlphaLongitudinalEnabled", "equals": True} in row["enablement"]
