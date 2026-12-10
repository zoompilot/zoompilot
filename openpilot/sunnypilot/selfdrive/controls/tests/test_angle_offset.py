"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# The angle offset in LatControlAngle's target. paramsd's fast offset takes up the vehicle model's error through a
# long curve (to -6.3 deg on the Mazda angle EPS's 2026-12-08 drives). A closed-loop simulation with the logged
# roads and planner gains kept it: with only the average offset the car sat about 1 m off the lane centre in a
# steady 1.5 m/s^2 curve whenever the true steering need was 1.4x the model's. So every angle car, the Mazda
# included, takes upstream's total offset, the same one controlsd takes out when it turns the wheel into the
# curvature it holds while lateral is inactive, so the first active target equals the wheel.

import math

import pytest

from opendbc.car.structs import car
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import log
from openpilot.common.mock.generators import generate_deviceMotion
from openpilot.common.realtime import DT_CTRL
from openpilot.selfdrive.car.helpers import convert_to_capnp
from openpilot.selfdrive.controls.lib.drive_helpers import clip_curvature
from openpilot.selfdrive.controls.lib.latcontrol_angle import LatControlAngle
from openpilot.selfdrive.locationd.helpers import Pose
from openpilot.sunnypilot.selfdrive.controls.tests.test_angle_saturation import ANGLE_FW, controller

CURVATURE = 0.002
AVG, TOTAL = 0.7, -4.3
V, ROLL = 25., 0.01


def target(lac, CP, active=True, wheel=3., curvature=CURVATURE):
  CS = car.CarState.new_message(vEgo=V, steeringAngleDeg=wheel, steeringPressed=False)
  VM = VehicleModel(CP)
  params = log.VehicleParameters.new_message(angleOffsetDeg=TOTAL, angleOffsetAverageDeg=AVG, roll=ROLL)
  pose = Pose.from_device_motion(generate_deviceMotion().deviceMotion)
  _, angle, _ = lac.update(active, CS, VM, params, False, curvature, pose, False, 0.3)
  model = math.degrees(VM.get_steer_from_curvature(-curvature, V, ROLL))
  return angle, model


def other(platform):
  from opendbc.car.car_helpers import interfaces
  CarInterface = interfaces[platform]
  CP = CarInterface.get_non_essential_params(platform)
  CP_SP = CarInterface.get_non_essential_params_sp(CP, platform)
  return CP, LatControlAngle(CP.as_reader(), convert_to_capnp(CP_SP).as_reader(), None, DT_CTRL)


def test_mazda_angle_target_takes_the_total_offset():
  CP, lac = controller(ANGLE_FW)
  angle, model = target(lac, CP)
  assert angle == pytest.approx(model + TOTAL)


def test_mazda_inactive_target_is_the_wheel():
  CP, lac = controller(ANGLE_FW)
  angle, _ = target(lac, CP, active=False)
  assert angle == pytest.approx(3.)


@pytest.mark.parametrize("platform", ["TESLA_MODEL_Y", "NISSAN_LEAF", "TOYOTA_RAV4_TSS2_2023"])
def test_other_angle_cars_take_the_total_offset(platform):
  CP, lac = other(platform)
  angle, model = target(lac, CP)
  assert angle == pytest.approx(model + TOTAL)


@pytest.mark.parametrize("platform", ["MAZDA_ANGLE", "TESLA_MODEL_Y", "NISSAN_LEAF"])
def test_engage_after_a_curve_targets_the_wheel(platform):
  # controlsd while inactive: the desired curvature follows the wheel's, taken without paramsd's total offset. On the
  # first active frame (the model asking for the curve the car is on) the target is the wheel, fast offset and all.
  CP, lac = controller(ANGLE_FW) if platform == "MAZDA_ANGLE" else other(platform)
  VM = VehicleModel(CP)
  wheel = -12.
  curvature = -VM.calc_curvature(math.radians(wheel - TOTAL), V, ROLL)
  desired = 0.
  for _ in range(300):
    desired, _ = clip_curvature(V, desired, curvature, ROLL)
    assert target(lac, CP, active=False, wheel=wheel, curvature=desired)[0] == pytest.approx(wheel)
  assert desired == pytest.approx(curvature)
  desired, _ = clip_curvature(V, desired, curvature, ROLL)
  angle, _ = target(lac, CP, active=True, wheel=wheel, curvature=desired)
  assert angle == pytest.approx(wheel)
