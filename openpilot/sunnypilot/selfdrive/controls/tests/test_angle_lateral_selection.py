"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# An angle-steered car keeps the controller controlsd chose for it (LatControlAngle), whatever
# its lateralTuning union holds. CarParams of an angle car can still carry a torque tune: the
# Mazda angle EPS does (its interface configures the torque tune for every Mazda), and the tune
# resolver keys on lateralTuning. Without the guard a torque controller replaced LatControlAngle,
# controlsd wrote its LateralTorqueState into angleState and the publish raised (capnp type
# mismatch); had it not, the torque controller's 0.0 angle output would have been the command.

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from opendbc.car.structs import car
from openpilot.cereal import custom
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.sunnypilot.selfdrive.controls import controls_lateral_zp
from openpilot.sunnypilot.selfdrive.controls.controls_lateral_zp import TUNE_SWAP_INACTIVE_FRAMES, ControlsLateralZP


class FakeLaC(str):
  resets = 0

  def reset(self):
    self.resets += 1


ANGLE = FakeLaC("angle")  # stands in for the LatControlAngle controlsd passes in


def make_controls(params, steer_control_type: str, tuning: str):
  CP = car.CarParams.new_message(steerControlType=steer_control_type)
  CP.lateralTuning.init(tuning)
  return SimpleNamespace(params=params, CP=CP.as_reader(), CP_SP=custom.CarParamsSP.new_message().as_reader(),
                         _inactive_frames=TUNE_SWAP_INACTIVE_FRAMES)


@pytest.fixture
def params(monkeypatch):
  monkeypatch.setattr(controls_lateral_zp, "LatControlTorqueV0", lambda *a, **k: FakeLaC("v0"))
  monkeypatch.setattr(controls_lateral_zp, "LatControlTorqueV2", lambda *a, **k: FakeLaC("v2"))
  with OpenpilotPrefix():
    yield Params()


class TestAngleLateralSelection:
  @pytest.mark.parametrize("enforce", [None, False, True])
  @pytest.mark.parametrize("small, big", [(0.0, 0.0), (1.0, 2.0), (2.0, 0.0)])
  @pytest.mark.parametrize("tuning", ["torque", "pid"])
  @pytest.mark.parametrize("steer_control_type", ["angle", "curvature"])
  def test_non_torque_car_keeps_its_controller(self, params, steer_control_type, tuning, enforce, small, big):
    """Whatever tune params are stored (a car that was a torque car before, a stale seed) and
    whatever lateralTuning the interface filled in."""
    if enforce is None:
      params.remove("EnforceTorqueControl")  # what _cleanup_unsupported_params leaves on a non-torque car
    else:
      params.put_bool("EnforceTorqueControl", enforce, block=True)
    params.put("TorqueControlTune", small, block=True)
    params.put("TorqueControlTuneBig", big, block=True)
    controls = make_controls(params, steer_control_type, tuning)

    controls.LaC = ControlsLateralZP.initialize_lateral_control(controls, ANGLE, MagicMock(), 0.01)
    assert controls.LaC is ANGLE
    for model_big in (True, False, True):
      ControlsLateralZP.select_lateral_control(controls, {'modelV2': SimpleNamespace(big=model_big)})
      assert controls.LaC is ANGLE

  def test_speed_bins_are_not_dispatched_to_an_angle_controller(self, params):
    """dispatch_speed_bins calls lac.extension on every controller; LatControlAngle has none.
    torqued publishes lateralTorqueParameters for every car, so this ran every time it updated."""
    controls = make_controls(params, "angle", "torque")
    controls.LaC = ControlsLateralZP.initialize_lateral_control(controls, ANGLE, MagicMock(), 0.01)
    sm = MagicMock()
    sm.updated = {'lateralTorqueParameters': True}
    sm.all_checks.return_value = True
    ControlsLateralZP.dispatch_speed_bins(controls, sm)  # FakeLaC has no .extension either

  def test_torque_car_still_resolves_its_tune(self, params):
    """The guard is on steerControlType only: a torque car is unchanged (test_torque_tune_selection.py)."""
    params.put_bool("EnforceTorqueControl", True, block=True)
    params.put("TorqueControlTune", 2.0, block=True)
    controls = make_controls(params, "torque", "torque")
    assert ControlsLateralZP.initialize_lateral_control(controls, ANGLE, MagicMock(), 0.01) == "v2"
