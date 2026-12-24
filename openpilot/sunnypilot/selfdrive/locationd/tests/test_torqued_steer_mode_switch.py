"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The angle EPS switched between torque and angle steering on one fingerprint: an angle-mode drive
neither writes nor invalidates the torque caches, and the next torque drive restores what the last
torque drive learned. Before, the angle CP (lateralTuning pid) became CarParamsPrevRoute and keyed
the restore, so one angle drive sent both caches back to their seeds.
"""
import pytest

import openpilot.cereal.messaging as messaging
from opendbc.car.structs import car
from openpilot.selfdrive.locationd import torqued
from openpilot.selfdrive.locationd.torqued import TorqueEstimator
from openpilot.sunnypilot.selfdrive.locationd.speed_bin_learner import LIVE_TORQUE_PARAMETERS_SP_KEY
from openpilot.sunnypilot.selfdrive.locationd.tests.speed_dep_helpers import SPEED_DEP_FINGERPRINT, in_bounds_values, make_cp

pytestmark = pytest.mark.skipif(SPEED_DEP_FINGERPRINT is None, reason="No cars in speed_dependent.toml")

LEARNED_LAF, LEARNED_FRICTION, LEARNED_DECAY = 1.6, 0.15, 150.


def torque_cp(**kwargs) -> bytes:
  return make_cp(**kwargs).to_bytes()


def angle_cp() -> bytes:
  CP = make_cp()
  CP.steerControlType = car.CarParams.SteerControlType.angle
  CP.lateralTuning.init('pid')
  return CP.to_bytes()


def start_route(fake, cp_bytes):
  """card at start: the previous route's CarParams, then this one's; torqued reads CarParams"""
  prev = fake.get("CarParamsPersistent")
  if prev is not None:
    fake.put("CarParamsPrevRoute", prev)
  fake.put("CarParamsPersistent", cp_bytes)
  return TorqueEstimator(messaging.log_from_bytes(cp_bytes, car.CarParams))


def drive(fake, est, cp_bytes, n_writes=3):
  """torqued's 60 s cache writes over a drive"""
  for _ in range(n_writes):
    torqued.write_cache(fake, est, cp_bytes, True)


def learn(est, monkeypatch):
  """What a long torque drive leaves: global values valid, every bin fit."""
  for name, x in (('latAccelFactor', LEARNED_LAF), ('frictionCoefficient', LEARNED_FRICTION)):
    est.filtered_params[name].x = x
  est.decay = LEARNED_DECAY
  lafs, frictions = in_bounds_values(est)
  for i in range(len(est.speed_bin_bounds)):
    est.speed_bin_filtered[i]['latAccelFactor'].x = lafs[i]
    est.speed_bin_filtered[i]['frictionCoefficient'].x = frictions[i]
    est.speed_bin_learned[i] = True
  # no points to refit from: the bins and globals stay as learned, the global cache as valid
  monkeypatch.setattr(est.filtered_points, "is_calculable", lambda: False)
  monkeypatch.setattr(est, "_estimate_params_speed_binned", lambda: [(i, True) for i in range(len(est.speed_bin_bounds))])
  get_msg = est.get_msg

  def valid_msg(*args, **kwargs):
    msg = get_msg(*args, **kwargs)
    msg.lateralTorqueParameters.valid = True
    return msg
  monkeypatch.setattr(est, "get_msg", valid_msg)
  return lafs, frictions


def assert_restored(est, lafs, frictions):
  assert est.filtered_params['latAccelFactor'].x == pytest.approx(LEARNED_LAF)
  assert est.filtered_params['frictionCoefficient'].x == pytest.approx(LEARNED_FRICTION)
  assert est.decay == LEARNED_DECAY
  for i in range(len(est.speed_bin_bounds)):
    assert est.speed_bin_filtered[i]['latAccelFactor'].x == pytest.approx(lafs[i])
    assert est.speed_bin_filtered[i]['frictionCoefficient'].x == pytest.approx(frictions[i])
  assert all(est.speed_bin_learned)


def test_torque_angle_torque_restores_the_learned_values(fake_params, monkeypatch):
  torque_CP = torque_cp()
  est = start_route(fake_params, torque_CP)
  lafs, frictions = learn(est, monkeypatch)
  drive(fake_params, est, torque_CP)
  caches = {k: fake_params.get(k) for k in ("LiveTorqueParameters", LIVE_TORQUE_PARAMETERS_SP_KEY, "LiveTorqueCarParams")}
  assert all(caches.values())

  # control: torque -> torque restores
  assert_restored(start_route(fake_params, torque_CP), lafs, frictions)

  # an angle-mode drive: nothing written, nothing removed
  A = angle_cp()
  est = start_route(fake_params, A)
  drive(fake_params, est, A)
  assert {k: fake_params.get(k) for k in caches} == caches

  # back to torque: CarParamsPrevRoute is the angle CP, the cache's own CP keys the restore
  est = start_route(fake_params, torque_CP)
  assert fake_params.get("CarParamsPrevRoute") == A
  assert_restored(est, lafs, frictions)


def test_a_cache_from_before_the_stored_cp_still_keys_on_the_previous_route(fake_params, monkeypatch):
  """Upstream's behaviour, for a cache written before LiveTorqueCarParams existed"""
  torque_CP = torque_cp()
  est = start_route(fake_params, torque_CP)
  lafs, frictions = learn(est, monkeypatch)
  drive(fake_params, est, torque_CP)
  fake_params.remove("LiveTorqueCarParams")
  est = start_route(fake_params, torque_CP)
  assert_restored(est, lafs, frictions)


def test_another_tune_is_not_restored(fake_params, monkeypatch):
  torque_CP = torque_cp()
  est = start_route(fake_params, torque_CP)
  learn(est, monkeypatch)
  drive(fake_params, est, torque_CP)
  est = start_route(fake_params, torque_cp(lat_accel_factor=2.0))
  assert est.filtered_params['latAccelFactor'].x == pytest.approx(2.0)


@pytest.mark.parametrize("live", [True, False])
def test_angle_mode_never_uses_params(fake_params, live):
  """Enforce Torque Control still set at an angle-mode start: torqued does not publish useParams, as for any
  car not steered by torque. Before, the toggle path set it from Self-Tune alone."""
  fake_params.put_bool("LiveTorqueParamsToggle", live)
  est = start_route(fake_params, angle_cp())
  for _ in range(3):
    torqued.TorqueEstimatorExt.update_use_params(est)
    assert not est.use_params
    assert not est.get_msg(valid=True).lateralTorqueParameters.useParams
  # the same toggles on the torque path: self-tune runs
  est = start_route(fake_params, torque_cp())
  torqued.TorqueEstimatorExt.update_use_params(est)
  assert est.use_params == live
