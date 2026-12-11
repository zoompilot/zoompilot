"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import json

from opendbc.car.mazda.values import MazdaFlags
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
  """sunnylink shows the radar method only where the device does: a Mazda on a PCM the race is offered on."""

  @staticmethod
  def _caps(**cp):
    params = Params()
    params.put("CarParamsPersistent", car.CarParams.new_message(**cp).to_bytes(), block=True)
    return generate_capabilities(params)

  def test_is_a_car_field(self):
    assert "mazda_race_offered" in CAR_CAPABILITY_FIELDS
    assert generate_capabilities(Params())["mazda_race_offered"] is False

  def test_follows_the_car(self):
    for brand, alpha, flags, offered in [
      ("mazda", True, int(MazdaFlags.RACE_PCM), True),
      ("mazda", True, 0, False),
      ("mazda", False, int(MazdaFlags.RACE_PCM), False),
      ("toyota", True, int(MazdaFlags.RACE_PCM), False),
    ]:
      caps = self._caps(brand=brand, alphaLongitudinalAvailable=alpha, flags=flags)
      assert caps["mazda_race_offered"] is offered, (brand, alpha, flags)

  def test_row_matches_the_device(self):
    with open(DEFINITION_PATH) as f:
      row = next(i for i in _items(json.load(f)) if i["key"] == "MazdaRadarMode")
    # RADAR_MODE_TEARDOWN, RADAR_MODE_RACE; sunnylinkd writes it offroad only
    assert [o["value"] for o in row["options"]] == [0, 1]
    assert {"type": "offroad_only"} in row["enablement"]
    assert {"type": "param", "key": "AlphaLongitudinalEnabled", "equals": True} in row["enablement"]
