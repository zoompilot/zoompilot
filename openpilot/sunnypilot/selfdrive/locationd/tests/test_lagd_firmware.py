"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

lagd on an angle EPS whose firmware sets the steering delay: it starts from the firmware's own once the car
side reports it, and an estimate learnt on one firmware is never restored on another.
"""
from types import SimpleNamespace

import pytest

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.selfdrive.locationd.lagd import LateralLagEstimator, retrieve_initial_lag, VERSION, INITIAL_LAG_MARGIN
from openpilot.sunnypilot.livedelay.firmware_lag import FirmwareLag, firmware_tag
from openpilot.sunnypilot.livedelay.lag_cache import read_firmware_tag, write_lag_cache
from openpilot.sunnypilot.selfdrive.car.card_ext import fill_angle_eps

ANGLE, TORQUE = car.CarParams.SteerControlType.angle, car.CarParams.SteerControlType.torque
CP_DELAY = 0.33
R5 = (0x0A, 0xF272, 0.33)
FD_R5 = (0x0A, 0x5F86, 0.33)
R8N = (0x0C, 0x7D80, 0.20)
UNKNOWN = (0x0C, 0x7D80, 0.0)  # IDENT not yet seen, or a firmware with no number


class FakeParams:
  def __init__(self):
    self.d = {}

  def get(self, key, **kwargs):
    return self.d.get(key)

  def put(self, key, val, **kwargs):
    self.d[key] = val

  def remove(self, key):
    self.d.pop(key, None)


def cp_bytes(steer_type=ANGLE):
  return car.CarParams(carFingerprint="MAZDA_CX5_2022", steerActuatorDelay=CP_DELAY, steerControlType=steer_type).to_bytes()


def cp(steer_type=ANGLE):
  return messaging.log_from_bytes(cp_bytes(steer_type), car.CarParams)


def angle_eps(fw):
  msg = messaging.new_message('carStateSP')
  a = msg.carStateSP.zoompilot.angleEps
  a.firmwareBuild, a.firmwareCalId, a.steerActuatorDelay = fw
  return a


def lag_bytes(lag, blocks=28):
  msg = messaging.new_message('lateralDelay')
  msg.lateralDelay.lateralDelayEstimate = lag
  msg.lateralDelay.validBlocks = blocks
  msg.lateralDelay.status = log.LateralDelay.Status.estimated
  msg.lateralDelay.version = VERSION
  return msg.to_bytes()


def drive(params, fw=None, learn=None, steer_type=ANGLE):
  """One route as lagd runs it: restore, the car side reports fw (or nothing), a long route caches learn.
  Returns the starting lag in effect once the firmware is known, and whether it is a restored estimate"""
  CP = cp(steer_type)
  learner = LateralLagEstimator(CP, 0.05)
  restored = retrieve_initial_lag(params, CP)
  if restored is not None:
    learner.reset(*restored)
  firmware_lag = FirmwareLag(params, CP, restored is not None)
  if fw is not None:
    for _ in range(3):  # reported on every carStateSP: acted on once
      if (change := firmware_lag.update(angle_eps(fw))) is not None:
        learner.set_steer_actuator_delay(*change)
  start = (round(float(learner.block_avg.values[0][0]), 4), learner.block_avg.valid_blocks > 0)
  if learn is not None and firmware_lag.may_write():
    write_lag_cache(params, CP, cp_bytes(steer_type), lag_bytes(learn), firmware_lag.tag)
  params.put("CarParamsPrevRoute", cp_bytes(steer_type))
  return start, learner


def test_unknown_firmware_keeps_the_car_params_delay():
  learner = drive(FakeParams(), UNKNOWN)[1]
  assert learner.initial_lag == pytest.approx(CP_DELAY + INITIAL_LAG_MARGIN)
  assert learner.get_msg(True).lateralDelay.lateralDelay == pytest.approx(0.53)


def test_r5_is_unchanged():
  (lag, restored), learner = drive(FakeParams(), R5)
  assert learner.initial_lag == pytest.approx(0.53)
  assert learner.get_msg(True).lateralDelay.lateralDelay == pytest.approx(0.53)
  assert (lag, restored) == (0.53, False)


def test_r8n_starts_from_its_own_delay():
  learner = drive(FakeParams(), R8N)[1]
  assert learner.initial_lag == pytest.approx(0.40)
  msg = learner.get_msg(True).lateralDelay
  assert msg.lateralDelay == pytest.approx(0.40)
  assert msg.lateralDelayEstimate == pytest.approx(0.40)


def test_estimate_stays_with_its_firmware():
  params = FakeParams()
  drive(params, R5, learn=0.55)
  assert read_firmware_tag(params, cp()) == firmware_tag(0x0A, 0xF272)
  assert drive(params, R5)[0] == (0.55, True)
  # flashed to r8n: r5's estimate is not restored, and r8n's replaces it
  assert drive(params, R8N, learn=0.31)[0] == (0.40, False)
  assert read_firmware_tag(params, cp()) == firmware_tag(0x0C, 0x7D80)
  assert drive(params, R8N)[0] == (0.31, True)
  # and back to r5
  assert drive(params, R5)[0] == (0.53, False)
  # cal_fd_r5 is another firmware, even with the same delay
  drive(params, R5, learn=0.5)
  assert drive(params, FD_R5)[0] == (0.53, False)


def test_untagged_estimate_belongs_to_the_car_params_delay():
  # written before firmwares were reported: every firmware that could steer ran under CarParams' delay
  for fw, kept in ((R5, True), (FD_R5, True), (R8N, False)):
    params = FakeParams()
    write_lag_cache(params, cp(), cp_bytes(), lag_bytes(0.55))
    assert drive(params, fw)[0] == ((0.55, True) if kept else (0.40, False))


def test_drive_without_firmware_leaves_a_tagged_estimate():
  params = FakeParams()
  drive(params, R8N, learn=0.31)
  drive(params, None, learn=0.6)  # the EPS never named its firmware
  assert drive(params, R8N)[0] == (0.31, True)
  drive(params, UNKNOWN, learn=0.6)
  assert drive(params, R8N)[0] == (0.31, True)


def test_car_without_firmware_is_unchanged():
  params = FakeParams()
  drive(params, None, learn=0.3)
  assert read_firmware_tag(params, cp()) is None
  assert drive(params, None)[0] == (0.3, True)
  drive(params, None, learn=0.25, steer_type=TORQUE)
  assert "LiveDelayFirmware" not in params.d
  assert drive(params, None, steer_type=TORQUE)[0] == (0.25, True)


def test_firmware_change_mid_drive_resets():
  params = FakeParams()
  CP = cp()
  learner = LateralLagEstimator(CP, 0.05)
  firmware_lag = FirmwareLag(params, CP, False)
  assert firmware_lag.update(angle_eps(R5)) == pytest.approx((0.33, True))
  assert firmware_lag.update(angle_eps(UNKNOWN)) is None  # a permanent fault clears the delay: the last stands
  change = firmware_lag.update(angle_eps(R8N))
  assert change == pytest.approx((0.20, False))
  learner.set_steer_actuator_delay(*change)
  assert learner.initial_lag == pytest.approx(0.40)


def test_card_fills_the_firmware():
  msg = messaging.new_message('carStateSP')
  a = msg.carStateSP.zoompilot.angleEps
  fb = SimpleNamespace(cause=0, reason=0, seeds=3, steer_actuator_delay=0.2, firmware=(0x0C, 0x7D80))
  fill_angle_eps(a, SimpleNamespace(angle_eps=True, angle_fb=fb), None)
  assert (a.firmwareBuild, a.firmwareCalId) == (0x0C, 0x7D80)
  assert a.steerActuatorDelay == pytest.approx(0.2)
  fb.steer_actuator_delay, fb.firmware = None, None
  fill_angle_eps(a, SimpleNamespace(angle_eps=True, angle_fb=fb), None)
  assert (a.firmwareBuild, a.firmwareCalId, a.steerActuatorDelay) == (0, 0, 0.0)
