"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# The angle offset in LatControlAngle's target. paramsd's fast offset takes up the vehicle model's error through
# a long curve: on the Mazda angle EPS's 2026-12-08 drives it reached -6.3 deg in a 2.9 m/s^2 highway curve
# (route 157, 203-217 s) and decayed at about 1.2 deg/s after it, pulling the target back into the curve. On
# Tesla and MEB drives it stays within about +-1.1 deg. The Mazda angle target takes only the average offset;
# every other angle car keeps upstream's total.

import pytest

from opendbc.car.structs import car
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import log
from openpilot.common.mock.generators import generate_deviceMotion
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.car.helpers import convert_to_capnp
from openpilot.selfdrive.controls.lib.latcontrol_angle import LatControlAngle
from openpilot.selfdrive.locationd.helpers import Pose
from openpilot.sunnypilot.selfdrive.controls.tests.test_angle_saturation import ANGLE_FW, controller

CURVATURE = 0.002
AVG, TOTAL = 0.7, -4.3


def target(lac, CP, active=True):
  CS = car.CarState.new_message(vEgo=25., steeringAngleDeg=3., steeringPressed=False)
  VM = VehicleModel(CP)
  params = log.VehicleParameters.new_message(angleOffsetDeg=TOTAL, angleOffsetAverageDeg=AVG, roll=0.01)
  pose = Pose.from_device_motion(generate_deviceMotion().deviceMotion)
  _, angle, _ = lac.update(active, CS, VM, params, False, CURVATURE, pose, False, 0.3)
  model = float(VM.get_steer_from_curvature(-CURVATURE, 25., 0.01)) * 180. / 3.141592653589793
  return angle, model


def test_mazda_angle_target_takes_the_average_offset():
  CP, lac = controller(ANGLE_FW)
  angle, model = target(lac, CP)
  assert angle == pytest.approx(model + AVG)


def test_mazda_inactive_target_is_the_wheel():
  CP, lac = controller(ANGLE_FW)
  angle, _ = target(lac, CP, active=False)
  assert angle == pytest.approx(3.)


@pytest.mark.parametrize("platform", ["TESLA_MODEL_Y", "NISSAN_LEAF", "TOYOTA_RAV4_TSS2_2023"])
def test_other_angle_cars_take_the_total_offset(platform):
  from opendbc.car.car_helpers import interfaces
  CarInterface = interfaces[platform]
  CP = CarInterface.get_non_essential_params(platform)
  CP_SP = CarInterface.get_non_essential_params_sp(CP, platform)
  lac = LatControlAngle(CP.as_reader(), convert_to_capnp(CP_SP).as_reader(), None, DT_CTRL)
  angle, model = target(lac, CP)
  assert angle == pytest.approx(model + TOTAL)
