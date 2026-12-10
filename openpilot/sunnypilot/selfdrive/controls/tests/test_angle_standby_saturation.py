"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# "Turn Exceeds Steering Limit" while the angle EPS is simply not steering (route 156, 204.7 s and 267.7 s,
# both in STANDBY with cause noTelemetry). In STANDBY the car side reports the wheel's angle as carOutput's,
# so controlsd's flag (command against carOutput, 2.5 deg) read the plan's distance from the wheel, and
# LatControlAngle saturated after steerLimitTimer. With the sender out of DRIVE the flag is cleared.

from types import SimpleNamespace

import pytest

from opendbc.car import structs
from openpilot.cereal import messaging
from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.selfdrive.controls.controls_lateral_zp import ControlsLateralZP
from openpilot.sunnypilot.selfdrive.controls.tests.test_angle_saturation import ANGLE_FW, controller, run



def car_state_sp(cause: str):
  msg = messaging.new_message('carStateSP')
  msg.carStateSP.zoompilot.angleEps.cause = cause
  return msg.carStateSP


class Host(ControlsLateralZP):
  """run_lateral_zp's tail on its own: the speed bins and the tune swap are not this test's."""
  def __init__(self, CP):
    self.CP = CP
    ControlsLateralZP.__init__(self, CP)
    self.steer_limited_by_safety = False
    self._lacs = ()
    self.LaC = SimpleNamespace()   # LatControlAngle: no torque extension, reclassify_steer_limit leaves the flag

  def dispatch_speed_bins(self, sm):
    pass

  def select_lateral_control(self, sm):
    pass


def standby_frames(CP, lac, cause: str, seconds=1.5):
  """Each frame as controlsd runs it: LaC.update reads last frame's flag, publish() sets it from the 5 deg the
  plan is off the wheel (carOutput = the wheel in STANDBY), then run_ext's tail."""
  host = Host(CP)
  sm = {'carStateSP': car_state_sp(cause), 'carState': SimpleNamespace(vEgo=20.)}
  sat = False
  for _ in range(round(seconds / DT_CTRL)):
    sat = run(lac, CP, host.steer_limited_by_safety, 0., frames=1).saturated or sat
    host.steer_limited_by_safety = True   # publish(): |CC angle - carOutput angle| > 2.5
    host.run_lateral_zp(sm)
  return sat, host


@pytest.mark.parametrize("cause", ["noTelemetry", "refPending", "callGap", "notRunning", "tracking"])
def test_no_saturation_while_the_sender_is_out_of_drive(cause):
  CP, lac = controller(ANGLE_FW)
  sat, host = standby_frames(CP, lac, cause)
  assert not sat and not host.steer_limited_by_safety


def test_a_limited_drive_command_still_saturates():
  """In DRIVE (cause none) the flag is the carcontroller's limiting, as on Tesla and Hyundai."""
  CP, lac = controller(ANGLE_FW)
  sat, host = standby_frames(CP, lac, "none")
  assert sat and host.steer_limited_by_safety


def test_torque_steered_cars_untouched():
  CP = structs.CarParams()
  CP.steerControlType = structs.CarParams.SteerControlType.torque
  host = Host(CP)
  host.steer_limited_by_safety = True
  host.angle_eps_steer_limit({'carStateSP': car_state_sp("noTelemetry")})
  assert host.steer_limited_by_safety
