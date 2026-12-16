"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The angle EPS switched between torque and angle steering on one fingerprint: lagd keeps one estimate per
steer control type, so a drive steered the other way neither restores nor discards it. Before, the one
LiveDelay was restored across the switch (then, from 2026-12-08, discarded by it).
"""
import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.selfdrive.locationd.lagd import retrieve_initial_lag, VERSION
from openpilot.sunnypilot.livedelay.lag_cache import LAG_CACHE_KEYS, lag_cache_key, write_lag_cache

TORQUE, ANGLE = car.CarParams.SteerControlType.torque, car.CarParams.SteerControlType.angle
TORQUE_LAG, ANGLE_LAG = 0.2278, 0.53


class FakeParams:
  def __init__(self):
    self.d = {}

  def get(self, key, **kwargs):
    return self.d.get(key)

  def put(self, key, val, **kwargs):
    self.d[key] = val

  def remove(self, key):
    self.d.pop(key, None)


def cp_bytes(steer_type, fingerprint="MAZDA_CX5_2022"):
  return car.CarParams(carFingerprint=fingerprint, steerActuatorDelay=0.1, steerControlType=steer_type).to_bytes()


def cp(steer_type, fingerprint="MAZDA_CX5_2022"):
  return messaging.log_from_bytes(cp_bytes(steer_type, fingerprint), car.CarParams)


def lag_bytes(lag, blocks=28):
  msg = messaging.new_message('lateralDelay')
  msg.lateralDelay.lateralDelayEstimate = lag
  msg.lateralDelay.validBlocks = blocks
  msg.lateralDelay.status = log.LateralDelay.Status.estimated
  msg.lateralDelay.version = VERSION
  return msg.to_bytes()


def drive(params, steer_type, lag=None, fingerprint="MAZDA_CX5_2022"):
  """One route: what lagd restores at its start. A route long enough to cache writes lag; either way it becomes the previous route"""
  restored = retrieve_initial_lag(params, cp(steer_type, fingerprint))
  if lag is not None:
    write_lag_cache(params, cp(steer_type, fingerprint), cp_bytes(steer_type, fingerprint), lag_bytes(lag))
  params.put("CarParamsPrevRoute", cp_bytes(steer_type, fingerprint))
  return restored


def lag_of(restored):
  return None if restored is None else round(restored[0], 4)


def test_keys():
  assert lag_cache_key(cp(TORQUE)) == "LiveDelay"
  assert lag_cache_key(cp(ANGLE)) == "LiveDelayAngle"
  assert lag_cache_key(None) == "LiveDelay"
  assert set(LAG_CACHE_KEYS) == {"LiveDelay", "LiveDelayCarParams", "LiveDelayFirmware",
                                 "LiveDelayAngle", "LiveDelayAngleCarParams", "LiveDelayAngleFirmware"}


def test_each_steer_type_restores_its_own():
  params = FakeParams()
  assert drive(params, TORQUE, TORQUE_LAG) is None
  assert drive(params, ANGLE, ANGLE_LAG) is None        # torque's estimate is not angle's
  assert lag_of(drive(params, TORQUE, TORQUE_LAG)) == TORQUE_LAG  # and the angle drive left it alone
  assert lag_of(drive(params, ANGLE, ANGLE_LAG)) == ANGLE_LAG
  assert lag_of(drive(params, ANGLE)) == ANGLE_LAG
  assert lag_of(drive(params, TORQUE)) == TORQUE_LAG


def test_short_angle_routes_between_torque_drives():
  # routes too short to cache: the previous route's CarParams no longer say who wrote LiveDelay
  params = FakeParams()
  drive(params, TORQUE, TORQUE_LAG)
  assert drive(params, ANGLE) is None
  assert drive(params, ANGLE) is None
  assert lag_of(drive(params, TORQUE)) == TORQUE_LAG


def test_estimate_from_before_survives_the_first_angle_drive():
  # LiveDelay written by a torque drive before the CarParams were stored beside it
  params = FakeParams()
  params.put("LiveDelay", lag_bytes(TORQUE_LAG))
  params.put("CarParamsPrevRoute", cp_bytes(TORQUE))
  assert drive(params, ANGLE, ANGLE_LAG) is None
  assert drive(params, ANGLE) is not None
  assert lag_of(drive(params, TORQUE)) == TORQUE_LAG


def test_angle_estimate_from_before_is_not_torques():
  # LiveDelay written by an angle drive before the split: an angle car restores it, torque steering discards it
  params = FakeParams()
  params.put("LiveDelay", lag_bytes(ANGLE_LAG))
  params.put("CarParamsPrevRoute", cp_bytes(ANGLE))
  assert lag_of(retrieve_initial_lag(params, cp(ANGLE))) == ANGLE_LAG
  assert params.get("LiveDelay") is not None
  assert retrieve_initial_lag(params, cp(TORQUE)) is None
  assert params.get("LiveDelay") is None


def test_another_car_restores_neither():
  params = FakeParams()
  drive(params, TORQUE, TORQUE_LAG)
  drive(params, ANGLE, ANGLE_LAG)
  # the device moves to another car; its first routes are too short to cache
  assert drive(params, ANGLE, fingerprint="HONDA_CIVIC") is None
  assert drive(params, TORQUE, fingerprint="HONDA_CIVIC") is None
  assert all(params.get(k) is None for k in LAG_CACHE_KEYS)
