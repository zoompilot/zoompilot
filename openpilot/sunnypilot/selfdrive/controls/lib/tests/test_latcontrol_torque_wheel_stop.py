"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# The proportional term on the angle the wheel will stop at (LatControlTorqueExtZP
# apply_wheel_stop_prediction, the car's WheelStopModel): at parking speed the Mazda EPS takes
# torque off at 933 counts/s and the wheel is a damped spring, so a wheel turning at 400 deg/s
# runs 100 to 200 deg past the point where the command reverses. Route 00000173: handed back
# 300 and 420 deg out at walking pace, it went 57 and 70 deg past centre.

from types import SimpleNamespace

import numpy as np
import pytest

from opendbc.car import rate_limit
from opendbc.car.mazda.values import CarControllerParams
from opendbc.sunnypilot.car.lateral_tune import get_wheel_stop_model
from openpilot.selfdrive.controls.lib.latcontrol_torque import LatControlTorque as LatControlTorqueV1
from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_ext_zp import pid_output_with_d
from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_v0 import LatControlTorque as LatControlTorqueV0
from openpilot.sunnypilot.selfdrive.controls.lib.latcontrol_torque_v2 import LatControlTorque as LatControlTorqueV2
from openpilot.sunnypilot.selfdrive.controls.lib.tests.torque_harness import CURV_PER_DEG, DT, LAT_DELAY, LP, VM, make_cp, make_lac

TUNES = [LatControlTorqueV0, LatControlTorqueV1, LatControlTorqueV2]


def cs_at(v_ego, angle, rate=0.0, pressed=False):
  return SimpleNamespace(vEgo=v_ego, aEgo=0.0, steeringAngleDeg=angle, steeringRateDeg=rate, steeringPressed=pressed)


def torque(lac, v_ego, angle, rate, target, pressed=False, active=True):
  out, _, _ = lac.update(active, cs_at(v_ego, angle, rate, pressed), VM, LP, False, -target * CURV_PER_DEG, None, False, LAT_DELAY)
  return out


def settle(lac, v_ego, angle, target, frames=150, pressed=False):
  """The controller's buffers and the request's rate at rest on a held wheel."""
  for _ in range(frames):
    torque(lac, v_ego, angle, 0.0, target, pressed)


def pair(cls, v_ego, angle, target, **kw):
  """The same tune with and without the model, both settled on the same held wheel."""
  lacs = make_lac(cls, mazda=True, wheel_stop=True), make_lac(cls, mazda=True, wheel_stop=False)
  for lac in lacs:
    settle(lac, v_ego, angle, target, **kw)
  return lacs


def test_only_the_steer_to_zero_eps_has_the_model():
  assert get_wheel_stop_model(make_cp(mazda=True)) is not None
  assert get_wheel_stop_model(make_cp()) is None
  assert make_lac(LatControlTorqueV1).extension._wheel_stop is None


@pytest.mark.parametrize("cls", TUNES)
class TestEveryTune:
  def test_a_wheel_about_to_run_past_is_braked(self, params, cls):
    # 40 deg short of straight and closing at 300 deg/s at 2 m/s: it will not stop in 40 deg
    on, off = pair(cls, 2.0, -40.0, 0.0)
    assert torque(off, 2.0, -40.0, 300.0, 0.0) > 0.3   # still driving it in
    assert torque(on, 2.0, -40.0, 300.0, 0.0) < -0.3   # already taking it off

  def test_a_wheel_far_from_its_target_keeps_full_torque(self, params, cls):
    on, off = pair(cls, 2.0, -300.0, 0.0)
    assert torque(on, 2.0, -300.0, 150.0, 0.0) == pytest.approx(torque(off, 2.0, -300.0, 150.0, 0.0))

  def test_a_still_wheel_on_a_still_request_is_untouched(self, params, cls):
    on, off = pair(cls, 2.0, -12.0, 0.0)
    assert torque(on, 2.0, -12.0, 0.0, 0.0) == pytest.approx(torque(off, 2.0, -12.0, 0.0, 0.0), abs=1e-4)

  def test_nothing_above_the_models_speed_range(self, params, cls):
    for v_ego in (4.5, 9.0, 25.0):
      on, off = pair(cls, v_ego, -20.0, 0.0)
      for rate in (0.0, 60.0, 300.0):
        assert torque(on, v_ego, -20.0, rate, 0.0) == torque(off, v_ego, -20.0, rate, 0.0)

  def test_the_drivers_own_turning_is_not_braked(self, params, cls):
    on, off = pair(cls, 2.0, -40.0, 0.0, pressed=True)
    assert torque(on, 2.0, -40.0, 300.0, 0.0, pressed=True) == pytest.approx(torque(off, 2.0, -40.0, 300.0, 0.0, pressed=True))

  def test_a_wheel_keeping_pace_with_the_request_is_not_braked(self, params, cls):
    # request and wheel both turning at 90 deg/s, the wheel 5 deg behind: where it should be
    on, _ = pair(cls, 3.0, 0.0, 0.0)
    for k in range(1, 151):
      target = 0.9 * k
      torque(on, 3.0, target - 5.0, 90.0, target)
    # no brake at all: v2's own derivative, which would have pulled against this, is replaced
    assert abs(on.pid.d) < 0.02 * abs(on.pid.p)

  def test_a_request_leaving_a_held_wheel_is_led(self, params, cls):
    # pegged in a turn, the request starts back toward straight at 150 deg/s: the gap that is
    # opening counts before the wheel has moved
    on, off = pair(cls, 3.0, 240.0, 240.0)
    out = {}
    for name, lac in (("on", on), ("off", off)):
      for k in range(1, 16):
        out[name] = torque(lac, 3.0, 240.0, 0.0, 240.0 - 1.5 * k)
    assert out["on"] < out["off"] - 0.2

  def test_the_request_rate_starts_over_after_an_inactive_frame(self, params, cls):
    on, _ = pair(cls, 2.0, 0.0, 0.0)
    for k in range(1, 30):
      torque(on, 2.0, 0.0, 0.0, 3.0 * k)
    assert on.extension._target_curvature_rate.x != 0.0
    torque(on, 2.0, 0.0, 0.0, 0.0, active=False)
    torque(on, 2.0, 0.0, 0.0, 90.0)  # re-engaged on a request far from where it left off
    assert on.extension._target_curvature_rate.x == 0.0


def test_the_models_term_replaces_v2s_own_derivative_in_range(params):
  on, off = pair(LatControlTorqueV2, 2.5, -40.0, 0.0)
  torque(off, 2.5, -40.0, 100.0, 0.0)
  torque(on, 2.5, -40.0, 100.0, 0.0)
  model = on.extension._wheel_stop
  travel = model.travel(100.0, max(model.spring_min, CURV_PER_DEG * 6.25 / off.torque_params.latAccelFactor), float(np.interp(2.5, *model.damping)))
  assert off.pid.d != 0.0
  assert on.pid.d == pytest.approx(on.pid.k_p * travel * CURV_PER_DEG * 6.25)


@pytest.mark.parametrize("cls", TUNES)
def test_the_pid_sum_is_the_controllers_own(params, cls):
  # pid_output_with_d re-runs PIDController's sum and clip: unchanged d must give update()'s return
  lac = make_lac(cls, mazda=True, wheel_stop=False)
  for angle, rate in ((-40.0, 300.0), (-400.0, 0.0), (3.0, -20.0)):
    torque(lac, 2.0, angle, rate, 0.0)
    control = lac.pid.control
    assert pid_output_with_d(lac.pid, lac.pid.d) == control


def test_a_torque_space_override_is_left_alone(params, monkeypatch):
  # jerk-aware and NNLC run their own PID in torque space: the tune's is not theirs to re-run
  on, off = pair(LatControlTorqueV1, 2.0, -40.0, 0.0)
  monkeypatch.setattr(type(on.extension), "overrides_output", property(lambda self: True))
  assert torque(on, 2.0, -40.0, 300.0, 0.0) == torque(off, 2.0, -40.0, 300.0, 0.0)
  assert on.pid.d == off.pid.d


class Wheel:
  """The fitted plant, without its stiction: delivered torque = spring x angle + damping x rate
  + friction, behind an EPS that slews at the firmware's rate."""
  SPRING, DAMPING, FRICTION, LAG = 3.8, 2.5, 100.0, 0.03  # friction on the harness's gain per degree, a third of the car's

  def __init__(self, angle):
    self.angle, self.rate, self.delivered = angle, 0.0, 0.0

  def step(self, command):
    target = float(np.clip(command, -0.93, 0.93)) * CarControllerParams.STEER_MAX
    self.delivered = rate_limit(target, self.delivered, -CarControllerParams.EPS_SLEW, CarControllerParams.EPS_SLEW)
    net = self.delivered - self.SPRING * self.angle
    rate = (net - np.sign(net) * self.FRICTION) / self.DAMPING if abs(net) > self.FRICTION else 0.0
    self.rate += (rate - self.rate) * DT / self.LAG
    self.angle += self.rate * DT


def hand_back(cls, wheel_stop, v_ego=1.6, angle=-420.0, seconds=5.0):
  """Released `angle` out with the plan straight; returns how far past straight it went and
  where it is at the end."""
  lac = make_lac(cls, mazda=True, wheel_stop=wheel_stop)
  settle(lac, v_ego, angle, 0.0, pressed=True)
  wheel, past = Wheel(angle), 0.0
  for _ in range(int(seconds / DT)):
    wheel.step(torque(lac, v_ego, wheel.angle, wheel.rate, 0.0))
    past = max(past, wheel.angle)
  return past, wheel.angle


@pytest.mark.parametrize("cls", [LatControlTorqueV1, LatControlTorqueV2])
def test_a_hand_back_at_walking_pace_stops_on_target(params, cls):
  past_off, _ = hand_back(cls, wheel_stop=False)
  past_on, end_on = hand_back(cls, wheel_stop=True)
  assert past_off > 20.0             # the drive's 57 and 70 deg, on this plant without its stiction
  assert past_on < 5.0
  assert abs(end_on) < 10.0          # and it still gets there
