"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

lagd on an angle EPS whose firmware sets the steering delay: it starts from the firmware's own once the car
side reports it, and an estimate learnt on one firmware is never restored on another.
"""
import itertools
from types import SimpleNamespace

import pytest

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from opendbc.car.structs import car
from openpilot.selfdrive.locationd.lagd import LateralLagEstimator, retrieve_initial_lag, VERSION, INITIAL_LAG_MARGIN
from openpilot.sunnypilot.livedelay import firmware_lag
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


def cp_bytes(steer_type=ANGLE, delay=CP_DELAY):
  return car.CarParams(carFingerprint="MAZDA_CX5_2022", steerActuatorDelay=delay, steerControlType=steer_type).to_bytes()


def cp(steer_type=ANGLE, delay=CP_DELAY):
  return messaging.log_from_bytes(cp_bytes(steer_type, delay), car.CarParams)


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


def drive(params, fw=None, learn=None, steer_type=ANGLE, cp_delay=CP_DELAY):
  """One route as lagd runs it: restore, the car side reports fw (or nothing), a long route caches learn.
  Returns the starting lag in effect once the firmware is known, and whether it is a restored estimate"""
  CP = cp(steer_type, cp_delay)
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
    write_lag_cache(params, CP, cp_bytes(steer_type, cp_delay), lag_bytes(learn), firmware_lag.tag)
  params.put("CarParamsPrevRoute", cp_bytes(steer_type, cp_delay))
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
  assert read_firmware_tag(params, cp()) == firmware_tag(0x0A, 0xF272, 0.33) == "0a:f272:330"
  assert drive(params, R5)[0] == (0.55, True)
  # flashed to r8n: r5's estimate is not restored, and r8n's replaces it
  assert drive(params, R8N, learn=0.31)[0] == (0.40, False)
  assert read_firmware_tag(params, cp()) == firmware_tag(0x0C, 0x7D80, 0.20)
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


R8Q_LEAD = (0x0C, 0xDAA2, 0.40)   # cal_target_r8q told with its plan lead (opendbc angle.PLAN_LEAD_S), CarParams' longest
R8Q_LOOP = (0x0C, 0xDAA2, 0.25)   # and without it (param MazdaEpsAnglePlanLead off)
NEW_CP_DELAY = 0.40


def test_untagged_estimate_goes_by_the_delay_it_was_written_under():
  # CarParams' delay is the longest in the firmware table and moved to 0.40 with r8q's plan lead. An untagged estimate was
  # learnt under the CarParams of its time (0.33, stored beside it): r5 keeps it, r8q does not, whatever CarParams say now
  for fw, kept in ((R5, True), (R8Q_LEAD, False), (R8Q_LOOP, False)):
    params = FakeParams()
    write_lag_cache(params, cp(), cp_bytes(), lag_bytes(0.55))
    assert drive(params, fw, cp_delay=NEW_CP_DELAY)[0] == ((0.55, True) if kept else (round(fw[2] + 0.2, 4), False))


def test_plan_lead_switch_restarts_the_estimate():
  # an estimate learnt with the lead is not restored without it, and the other way round: the switch always takes effect
  params = FakeParams()
  drive(params, R8Q_LEAD, learn=0.62, cp_delay=NEW_CP_DELAY)
  assert drive(params, R8Q_LEAD, cp_delay=NEW_CP_DELAY)[0] == (0.62, True)
  start, learner = drive(params, R8Q_LOOP, learn=0.5, cp_delay=NEW_CP_DELAY)
  assert start == (0.45, False) and learner.initial_lag == pytest.approx(0.45)
  assert drive(params, R8Q_LOOP, cp_delay=NEW_CP_DELAY)[0] == (0.5, True)
  assert drive(params, R8Q_LEAD, cp_delay=NEW_CP_DELAY)[0] == (0.6, False)


def test_tag_from_before_the_delay_was_part_of_it_is_dropped():
  params = FakeParams()
  drive(params, R8Q_LOOP, learn=0.5)
  params.put("LiveDelayAngleFirmware", "0c:daa2")
  assert drive(params, R8Q_LOOP)[0] == (0.45, False)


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


class TestSpeedLead:
  """The swing study's speed band, off by default: switched on, up to 0.10 s more told delay, ramped in from 42 to 45 km/h,
  for the firmwares the car side lists with a plan lead (v4)."""
  CUR = (0x11, 0x13B7, 0.40)   # the listed pair, told with its plan lead
  ON = {"MazdaEpsAngleSpeedLead": True}

  def _lag(self, fw, d=None):
    from opendbc.car.mazda import angle
    params = FakeParams()
    params.d.update(d or {})
    lag = FirmwareLag(params, cp(), False)
    if fw is not None:
      lag.update(angle_eps(fw))
    return lag, angle

  def test_off_by_default(self):
    # nothing is added on any firmware at any speed: it is told what it was before the band existed
    from opendbc.car.mazda import angle
    for fw in angle.FIRMWARES:
      lag, _ = self._lag((*fw, 0.40))
      assert not lag.speed_lead_on and all(lag.speed_lead(kph / 3.6) == 0. for kph in range(0, 200, 3))

  def test_ramp(self):
    lag, angle = self._lag(self.CUR, self.ON)
    assert (firmware_lag.PLAN_LEAD_HIGH_KPH, firmware_lag.PLAN_LEAD_HIGH_RAMP_KPH) == (45., 3.)
    assert firmware_lag.PLAN_LEAD_HIGH_EXTRA_S == pytest.approx(0.10) and angle.PLAN_LEAD_S + firmware_lag.PLAN_LEAD_HIGH_EXTRA_S == 0.25
    got = [round(lag.speed_lead(kph / 3.6), 4) for kph in (0, 30, 42, 42.75, 43.5, 44.25, 45, 80, 43.5, 41)]
    assert got == [0., 0., 0., 0.025, 0.05, 0.075, 0.10, 0.10, 0.05, 0.]
    # a function of the speed alone, with no step: 0.1 km/h never moves it by more than 0.0034 s
    leads = [lag.speed_lead(kph / 36.) for kph in range(380, 500)]
    assert max(abs(b - a) for a, b in itertools.pairwise(leads)) <= 0.10 / 30 + 1e-9

  def test_every_listed_firmware_and_no_other(self):
    from opendbc.car.mazda import angle
    high = firmware_lag.PLAN_LEAD_HIGH_FIRMWARES
    # v4 only: v5.1 is told its measured delay whole, and is no slower at speed
    assert high == angle.PLAN_LEAD_FIRMWARES == {(angle.BUILD_V4, angle.CAL_ID_V4)}
    for fw in angle.FIRMWARES:
      lag, _ = self._lag((*fw, angle.FIRMWARE_DELAYS[fw]), self.ON)
      assert lag.speed_lead(30.) == pytest.approx(0.10 if fw in high else 0.)
    for fw in (R5, R8N, FD_R5, R8Q_LEAD, (0x10, 0x13B7, 0.40), (0x12, 0x13B7, 0.40)):   # the older firmwares, v3 and v5 included: not listed
      assert self._lag(fw, self.ON)[0].speed_lead(30.) == 0.
    # before a firmware is known, and while its delay is not
    assert self._lag(None, self.ON)[0].speed_lead(30.) == 0. and self._lag((0x11, 0x13B7, 0.0), self.ON)[0].speed_lead(30.) == 0.

  @pytest.mark.parametrize("d,on", [({}, False), ({"MazdaEpsAngleSpeedLead": False}, False), ({"MazdaEpsAngleSpeedLead": b"0"}, False),
                                    ({"MazdaEpsAngleSpeedLead": True}, True), ({"MazdaEpsAngleSpeedLead": b"1"}, True),
                                    ({"MazdaEpsAnglePlanLead": False, "MazdaEpsAngleSpeedLead": True}, False),
                                    ({"MazdaEpsAnglePlanLead": "0", "MazdaEpsAngleSpeedLead": "1"}, False)])
  def test_switches(self, d, on):
    # off unless set on, and only with the plan lead itself
    assert self._lag(self.CUR, d)[0].speed_lead(30.) == (0.10 if on else 0.)

  def test_not_in_the_tag_or_the_cache(self):
    # the estimate and what is cached are the same with the band on or off: the lead is in the published message only
    # (FirmwareLag.published_and_cached, the step lagd's loop runs: executed here, on a real message)
    a, b = self._lag(self.CUR, self.ON)[0], self._lag(self.CUR)[0]
    assert a.tag == b.tag == firmware_tag(*self.CUR)

    def msg():
      m = messaging.new_message('lateralDelay')
      m.lateralDelay.lateralDelay, m.lateralDelay.lateralDelayEstimate = 0.55, 0.55
      m.lateralDelay.status, m.lateralDelay.version, m.lateralDelay.validBlocks = log.LateralDelay.Status.estimated, VERSION, 28
      return m
    outs = {}
    for name, lag in (("on", a), ("off", b)):
      m = msg()
      published, cached = lag.published_and_cached(m, lag.speed_lead(30.))
      outs[name] = (messaging.log_from_bytes(published).lateralDelay, messaging.log_from_bytes(cached).lateralDelay)
    assert outs["on"][0].lateralDelay == pytest.approx(0.65) and outs["off"][0].lateralDelay == pytest.approx(0.55)
    for pub, cached in outs.values():
      assert cached.lateralDelay == pytest.approx(0.55) and cached.lateralDelayEstimate == pub.lateralDelayEstimate == pytest.approx(0.55)
    # and through the cache: written with the lead on at speed, the next start restores the estimate without it
    params, CP = FakeParams(), cp()
    m = msg()
    _, cached = a.published_and_cached(m, a.speed_lead(30.))
    write_lag_cache(params, CP, cp_bytes(), cached, a.tag)
    params.put("CarParamsPrevRoute", cp_bytes())
    restored = retrieve_initial_lag(params, CP)
    assert restored is not None and restored[0] == pytest.approx(0.55)

  def test_toggle_off_path_carries_it(self):
    # live delay off (the software delay param): the told delay is the firmware's own plus the software delay plus the
    # band's lead (LagdToggle.update, executed with a param store stand-in)
    from openpilot.sunnypilot.livedelay.lagd_toggle import LagdToggle

    class P(FakeParams):
      def get_bool(self, k):
        return bool(self.d.get(k))

      def get(self, k, **kw):
        return self.d.get(k, 0.2 if k == "LagdToggleDelay" else None)
    t = LagdToggle.__new__(LagdToggle)
    t.CP, t.params, t.lag, t.steer_actuator_delay, t.speed_lead = cp(), P(), 0.0, 0.40, 0.0
    t.update(messaging.new_message('lateralDelay'))
    assert t.lag == pytest.approx(0.60) and t.params.d["LagdValueCache"] == pytest.approx(0.60)
    t.speed_lead = 0.05
    t.update(messaging.new_message('lateralDelay'))
    assert t.lag == pytest.approx(0.65) and t.params.d["LagdValueCache"] == pytest.approx(0.65)
