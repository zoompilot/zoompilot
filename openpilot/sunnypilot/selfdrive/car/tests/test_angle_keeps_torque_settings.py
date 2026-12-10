"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# An angle-mode start cleared Enforce Torque Control, NNLC and the jerk-aware toggle, as on a car that is never
# torque-steered. The angle EPS steers by torque again with angle mode off, and the one-time Mazda seed does not
# run twice (MazdaTorqueDefaultsApplied), so the next torque drive ran upstream's v0 tune without self-tune: the
# tester's routes 156 and 157 start with EnforceTorqueControl unset and MazdaTorqueDefaultsApplied 1.

import pytest

from opendbc.car.mazda.values import MazdaFlags
from opendbc.car.structs import car
from openpilot.sunnypilot.selfdrive.car import interfaces
from openpilot.sunnypilot.selfdrive.car.mazda_torque_seed import keeps_torque_settings
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams

CarParams = car.CarParams
TOGGLES = ("EnforceTorqueControl", "LateralJerkTorqueController")


def cleanup(CP, monkeypatch):
  monkeypatch.setattr(interfaces, "set_speed_limit_assist_availability", lambda *args: None)
  params = FakeParams(**dict.fromkeys(TOGGLES, True))
  interfaces._cleanup_unsupported_params(CP, None, params)
  return params


def angle_eps_cp(sct=CarParams.SteerControlType.angle):
  return CarParams(brand="mazda", steerControlType=sct, flags=int(MazdaFlags.ANGLE_EPS | MazdaFlags.STEER_TO_ZERO_EPS))


def test_angle_mode_keeps_the_torque_toggles(monkeypatch):
  CP = angle_eps_cp()
  assert keeps_torque_settings(CP)
  params = cleanup(CP, monkeypatch)
  assert all(params.get_bool(k) for k in TOGGLES)


@pytest.mark.parametrize("CP", [
  CarParams(brand="tesla", steerControlType=CarParams.SteerControlType.angle),
  CarParams(brand="volkswagen", steerControlType=CarParams.SteerControlType.curvature),
  # the flag bit alone, on another brand
  CarParams(brand="nissan", steerControlType=CarParams.SteerControlType.angle, flags=int(MazdaFlags.ANGLE_EPS)),
], ids=["tesla", "meb", "flag-only"])
def test_other_angle_cars_still_clear_them(CP, monkeypatch):
  assert not keeps_torque_settings(CP)
  params = cleanup(CP, monkeypatch)
  assert not any(params.get_bool(k) for k in TOGGLES)


def test_torque_cars_untouched(monkeypatch):
  for CP in (angle_eps_cp(CarParams.SteerControlType.torque), CarParams(brand="mazda", flags=int(MazdaFlags.STEER_TO_ZERO_EPS))):
    params = cleanup(CP, monkeypatch)
    assert all(params.get_bool(k) for k in TOGGLES)


def test_angle_mode_never_enforces_torque_control(monkeypatch):
  """Kept, the toggle still does nothing in angle mode: card reads it for torque-steered cars only."""
  params = FakeParams(EnforceTorqueControl=True)
  assert not interfaces._enforce_torque_lateral_control(angle_eps_cp(), params)
  assert interfaces._enforce_torque_lateral_control(angle_eps_cp(CarParams.SteerControlType.torque), params)
