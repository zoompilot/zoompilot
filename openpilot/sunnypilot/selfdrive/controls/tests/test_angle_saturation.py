"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# LatControlAngle's saturation on the Mazda angle EPS: the measured angle against the plan, as VW, Nissan and Toyota (over
# 2.5 deg for steerLimitTimer). Its sender passes the plan through (angle.AngleSender limits it only at the lateral-accel
# ceiling), and the EPS's stock assist ceiling is what holds the wheel back: carOutput never shows that, so
# steer_limited_by_safety (the Tesla / Hyundai rule, here 2026-12-06 to 12-11) could never warn before a TRACK_FAULT
# (v3 testers: route A 5.6 s, the 2021.6-2025 s road curve). Out of DRIVE the timer starts over
# (test_angle_standby_saturation.py).

import pytest

from opendbc.car import structs
from opendbc.car.structs import car
from opendbc.car.vehicle_model import VehicleModel
from openpilot.cereal import log
from openpilot.common.realtime import DT_CTRL
from openpilot.common.mock.generators import generate_deviceMotion
from openpilot.selfdrive.car.helpers import convert_to_capnp
from openpilot.selfdrive.controls.lib.latcontrol_angle import LatControlAngle
from openpilot.selfdrive.locationd.helpers import Pose

ANGLE_FW = b'KSD5+3210X+C+00' + b'\x00' * 9


def controller(fw):
  pytest.importorskip("opendbc.car.mazda.angle", reason="opendbc without the angle EPS")
  from opendbc.car.mazda.interface import CarInterface
  from opendbc.car.mazda.values import CAR
  car_fw = [structs.CarParams.CarFw(ecu="eps", fwVersion=fw, address=0x730, subAddress=0)]
  fingerprint = {i: {} for i in range(8)}
  CP = CarInterface.get_params(CAR.MAZDA_CX5_2022, fingerprint, car_fw, False, False, False)
  CP_SP = CarInterface.get_params_sp(CP, CAR.MAZDA_CX5_2022, fingerprint, car_fw, False, False, False)
  # (LatControlAngle reads nothing from CI)
  return CP, LatControlAngle(CP.as_reader(), convert_to_capnp(CP_SP).as_reader(), None, DT_CTRL)


def run(lac, CP, steer_limited_by_safety, measured_deg, frames=200):
  """The plan asks for straight ahead (curvature 0) at 20 m/s; the wheel is at measured_deg."""
  CS = car.CarState.new_message(vEgo=20., steeringAngleDeg=measured_deg, steeringPressed=False)
  VM = VehicleModel(CP)
  params = log.VehicleParameters.new_message()
  pose = Pose.from_device_motion(generate_deviceMotion().deviceMotion)
  lac_log = None
  for _ in range(frames):
    _, _, lac_log = lac.update(True, CS, VM, params, steer_limited_by_safety, 0., pose, False, 0.2)
  return lac_log


def test_angle_eps_uses_the_measured_angle():
  CP, lac = controller(ANGLE_FW)
  assert CP.steerControlType == structs.CarParams.SteerControlType.angle
  assert not lac.use_steer_limited_by_safety


def test_far_from_the_plan_is_saturated():
  """The wheel held 10 deg off the plan (the EPS at its stock ceiling) while every command went out as asked."""
  CP, lac = controller(ANGLE_FW)
  assert run(lac, CP, False, 10.).saturated


def test_close_to_the_plan_is_not_saturated():
  CP, lac = controller(ANGLE_FW)
  assert not run(lac, CP, True, 2.).saturated


def test_saturation_waits_for_the_limit_timer():
  CP, lac = controller(ANGLE_FW)
  assert not run(lac, CP, False, 10., frames=round(CP.steerLimitTimer / DT_CTRL) - 1).saturated
  assert run(lac, CP, False, 10., frames=2).saturated


def test_other_angle_cars_unchanged():
  """Brand-keyed, as upstream's list: an angle car not on it still compares the measured angle."""
  from opendbc.car.car_helpers import interfaces
  from opendbc.car.nissan.values import CAR as NISSAN
  CarInterface = interfaces[NISSAN.NISSAN_LEAF]
  CP = CarInterface.get_non_essential_params(NISSAN.NISSAN_LEAF)
  CP_SP = CarInterface.get_non_essential_params_sp(CP, NISSAN.NISSAN_LEAF)
  lac = LatControlAngle(CP.as_reader(), convert_to_capnp(CP_SP).as_reader(), None, DT_CTRL)
  assert not lac.use_steer_limited_by_safety
  assert run(lac, CP, False, 10.).saturated
