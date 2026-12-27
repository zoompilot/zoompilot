"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

CarStateZP.cameraFaultClass and cameraViewMonitor: the Mazda camera's own fault class and view flag reach the log,
and a car without them leaves both at their defaults.
"""
from types import SimpleNamespace

from openpilot.cereal import messaging
from opendbc.car.mazda.tests.conftest import car_interface
from openpilot.sunnypilot.selfdrive.car.card_ext import fill_camera_fault


def test_the_camera_fault_is_logged():
  """The frames of route 85d88b45455d79b3/00000341: the view flag on, the fault (class 5) 31 s later, its end."""
  CI = car_interface(alpha_long=False)
  for i, (dat, want) in enumerate((("4201000a00004060", (0, True)), ("030000000005f060", (5, True)),
                                   ("0201000a0000f040", (0, False)))):
    CI.update([(i * 10_000_000, [(0x440, bytes.fromhex(dat), 2)])])
    zp = messaging.new_message('carStateSP').carStateSP.zoompilot
    fill_camera_fault(zp, CI.CS)
    assert (zp.cameraFaultClass, zp.cameraViewMonitor) == want


def test_a_car_without_one_logs_defaults():
  zp = messaging.new_message('carStateSP').carStateSP.zoompilot
  fill_camera_fault(zp, SimpleNamespace())
  assert zp.cameraFaultClass == 0 and not zp.cameraViewMonitor
