"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# The car's low-speed scale on the torque controller's proportional gain (CarControllerParams
# LOW_SPEED_KP_SCALE_BP/_V), applied by the shared extension to every tune's PID and to the
# torque-space override PID, so it holds whichever tune the driver picked.

import numpy as np
import pytest

from opendbc.sunnypilot.car.lateral_tune import get_low_speed_kp_scale
from openpilot.selfdrive.controls.lib.latcontrol_torque import INTERP_SPEEDS, KP_INTERP, LatControlTorque as LatControlTorqueV1
from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_ext_zp import scale_gain_schedule
from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_v0 import LatControlTorque as LatControlTorqueV0
from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_v2 import LatControlTorque as LatControlTorqueV2
from openpilot.sunnypilot.selfdrive.controls.lib.tests.torque_harness import make_cp, make_lac


def kp_at(pid, v):
  return float(np.interp(v, pid._k_p[0], pid._k_p[1]))


def test_the_schedule_is_the_product_everywhere():
  scale = ([2., 3., 7.5], [0.6, 0.4, 1.])
  bp, gains = scale_gain_schedule((INTERP_SPEEDS, KP_INTERP), scale)
  for v in np.arange(0.5, 35., 0.05):
    want = np.interp(v, INTERP_SPEEDS, KP_INTERP) * np.interp(v, *scale)
    assert np.interp(v, bp, gains) == pytest.approx(want, rel=0.02)


def test_the_mazda_declares_one_and_others_do_not():
  assert get_low_speed_kp_scale(make_cp(mazda=True)) is not None
  assert get_low_speed_kp_scale(make_cp(mazda=False)) is None


@pytest.mark.parametrize("cls", [LatControlTorqueV0, LatControlTorqueV1, LatControlTorqueV2])
def test_every_tune_runs_the_scaled_gain(params, cls):
  bp, scale = get_low_speed_kp_scale(make_cp(mazda=True))
  mazda, other = make_lac(cls, mazda=True), make_lac(cls, mazda=False)
  for v in (1., 3., 5., 7.5, 20.):
    factor = float(np.interp(v, bp, scale))
    assert kp_at(mazda.pid, v) == pytest.approx(kp_at(other.pid, v) * factor, rel=0.02)
    assert kp_at(mazda.extension._pid, v) == pytest.approx(kp_at(other.extension._pid, v) * factor, rel=0.02)
  # untouched from 7.5 m/s up
  assert kp_at(mazda.pid, 20.) == kp_at(other.pid, 20.)
