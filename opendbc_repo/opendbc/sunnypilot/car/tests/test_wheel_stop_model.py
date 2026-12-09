"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The wheel-stop model the torque controller predicts with: which EPS gets one, and its arithmetic.
"""
import math

import pytest

from opendbc.car import DT_CTRL, structs
from opendbc.car.mazda.tests.conftest import car_params, eps_fw
from opendbc.car.mazda.values import CAR, CarControllerParams, MazdaFlags, STEER_TO_ZERO_EPS_FW
from opendbc.sunnypilot.car.lateral_tune import get_wheel_stop_model

STEER_MAX = CarControllerParams.STEER_MAX
MODEL = get_wheel_stop_model(car_params())
SPRING, DAMPING = 5. / STEER_MAX, 2.5 / STEER_MAX


def mazda_params(candidate=CAR.MAZDA_CX5_2022, eps=None):
  return car_params(candidate, car_fw=eps_fw(eps) if eps else None)


def travel(rate, spring=SPRING, damping=DAMPING):
  return MODEL.travel(rate, spring, damping)


class TestWhichEps:
  @pytest.mark.parametrize("fw", sorted(STEER_TO_ZERO_EPS_FW))
  def test_every_steer_to_zero_firmware(self, fw):
    CP = mazda_params(CAR.MAZDA_CX5, eps=fw)  # in any body: a swapped EPS carries it
    assert CP.flags & MazdaFlags.STEER_TO_ZERO_EPS
    model = get_wheel_stop_model(CP)
    assert model is not None
    # on the carcontroller's torque scale, per second
    assert model.slew == pytest.approx(CarControllerParams.EPS_SLEW / DT_CTRL / CarControllerParams.STEER_MAX)
    assert model.spring_min == pytest.approx(CarControllerParams.WHEEL_STOP_SPRING_MIN / CarControllerParams.STEER_MAX)
    assert model.lag == CarControllerParams.WHEEL_STOP_LAG

  def test_an_unread_eps_follows_the_platform(self):
    assert get_wheel_stop_model(mazda_params(CAR.MAZDA_CX5_2022)) is not None
    assert get_wheel_stop_model(mazda_params(CAR.MAZDA_CX5)) is None

  def test_a_legacy_eps_gets_none(self):
    # it does not steer below 45 km/h, where the model's range ends
    CP = mazda_params(CAR.MAZDA_CX5_2022, eps=b'KD45-3210X-G-00\x00\x00\x00\x00\x00\x00\x00\x00\x00')
    assert not CP.flags & MazdaFlags.STEER_TO_ZERO_EPS
    assert get_wheel_stop_model(CP) is None

  def test_another_brand_gets_none(self):
    CP = structs.CarParams(brand='toyota', carFingerprint='TOYOTA_CAMRY')
    assert get_wheel_stop_model(CP) is None


class TestTravel:
  def test_a_still_wheel_goes_nowhere(self):
    assert travel(0.) == 0.

  @pytest.mark.parametrize("rate", [1., 30., 150., 460.])
  def test_it_runs_on_the_way_it_turns(self, rate):
    assert travel(rate) > 0.
    assert travel(-rate) == -travel(rate)

  def test_faster_runs_further(self):
    travels = [travel(r) for r in (5., 20., 80., 200., 460.)]
    assert travels == sorted(travels)

  def test_the_closed_form_integrates_the_plant(self):
    # torque comes off at the slew from where it holds the rate; the wheel is a damped spring
    for rate in (40., 150., 460.):
      w, integrated, dt = rate, 0., 1e-4
      while w > 0.:
        integrated += w * dt
        w += -(MODEL.slew + SPRING * w) / DAMPING * dt
      assert travel(rate) - rate * MODEL.lag == pytest.approx(integrated, rel=5e-3)

  def test_a_slow_wheel_is_the_series(self):
    # no spring to speak of in the time it takes: damping w^2 / (2 slew), continuous across the switch
    slow = 1e-3 * MODEL.slew / SPRING
    below, above = (travel(slow * k) - slow * k * MODEL.lag for k in (0.999, 1.001))
    assert below == pytest.approx(DAMPING * slow ** 2 / (2 * MODEL.slew), rel=5e-3)
    assert above == pytest.approx(below, rel=5e-3)

  def test_a_stiffer_wheel_stops_sooner(self):
    assert travel(300., spring=4 * SPRING) < travel(300.)

  def test_the_drive_that_asked_for_it(self):
    # route 00000173, t = 770 s: 462 deg/s at 1.2 m/s, and the wheel ran 70 deg past centre with
    # the command reversed only at the crossing. The model has it stopping further on than that.
    assert travel(462., MODEL.spring_min, 3.6 / STEER_MAX) > 70.
    assert math.isfinite(travel(1e4, MODEL.spring_min, 4.5 / STEER_MAX))
