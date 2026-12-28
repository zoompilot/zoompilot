"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import json

from opendbc.car.mazda.values import ANGLE_EPS_FW, V6_EPS_FW
from opendbc.car.structs import car
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.sunnylink.capabilities import CAR_CAPABILITY_FIELDS, generate_capabilities
from openpilot.sunnypilot.sunnylink.tools.generate_settings_schema import DEFINITION_PATH

ANGLE = V6_EPS_FW
OLDER, = ANGLE_EPS_FW - {V6_EPS_FW}
STOCK = ANGLE.replace(b"+", b"-")


class TestAngleModeRow(OpenpilotTestCase):
  """sunnylink shows steer by angle only where the device does: a Mazda whose EPS reported V6."""

  def test_is_a_car_field(self):
    assert "mazda_angle_eps" in CAR_CAPABILITY_FIELDS
    assert generate_capabilities(Params())["mazda_angle_eps"] is False

  def test_follows_the_eps(self):
    for brand, eps, fitted in [
      ("mazda", ANGLE, True),
      ("mazda", STOCK, False),
      ("mazda", OLDER, False),      # steers by torque until it has V6
      ("toyota", ANGLE, False),
    ]:
      params = Params()
      CP = car.CarParams.new_message(brand=brand, carFw=[{'ecu': 'eps', 'fwVersion': eps}])
      params.put("CarParamsPersistent", CP.to_bytes(), block=True)
      assert generate_capabilities(params)["mazda_angle_eps"] is fitted, (brand, eps)

  def test_the_torque_settings_follow_the_switch(self):
    params = Params()
    for eps, last_start, switch, torque in [
      (ANGLE, "angle", True, False),
      (ANGLE, "angle", False, True),      # the last start was by angle: the settings open with the switch, not a drive later
      (ANGLE, "torque", True, False),
      (STOCK, "torque", True, True),
    ]:
      CP = car.CarParams.new_message(brand="mazda", steerControlType=last_start, carFw=[{'ecu': 'eps', 'fwVersion': eps}])
      params.put("CarParamsPersistent", CP.to_bytes(), block=True)
      params.put_bool("MazdaEpsAngleMode", switch, block=True)
      assert generate_capabilities(params)["torque_allowed"] is torque, (eps, last_start, switch)

  def test_row_is_offroad_only(self):
    # sunnylinkd writes MazdaEpsAngleMode offroad only (OFFROAD_ONLY_PARAMS)
    with open(DEFINITION_PATH) as f:
      d = json.load(f)
    section = next(s for p in d["panels"] for s in p.get("sections", []) if s["id"] == "angle_eps")
    assert {"type": "capability", "field": "mazda_angle_eps", "equals": True} in section["visibility"]
    row = next(i for i in section["items"] if i["key"] == "MazdaEpsAngleMode")
    assert {"type": "offroad_only"} in row["enablement"]
