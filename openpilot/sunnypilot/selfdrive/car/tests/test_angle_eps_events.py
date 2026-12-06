"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# The angle EPS's state as card logs it (CarStateZP.angleEps) and the one event selfdrived
# derives from it. The car side's names come from opendbc car/mazda/angle.py; the tests that
# need it skip on an opendbc without the angle EPS.

from enum import IntEnum
from types import SimpleNamespace

import pytest

from openpilot.cereal import custom, log, messaging
from opendbc.car import structs
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.selfdrive.car.car_specific import ANGLE_EPS_RESTART_FRAMES, CarSpecificEventsSP
from openpilot.sunnypilot.selfdrive.car.card_ext import angle_eps_cause_name, fill_angle_eps
from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EVENTS_ZP

EventName = log.OnroadEvent.EventName
EventNameZP = custom.OnroadEventZP.EventName
SCHEMA_CAUSES = list(custom.CarStateZP.AngleEps.Cause.schema.enumerants)


def angle_module():
  return pytest.importorskip("opendbc.car.mazda.angle", reason="opendbc without the angle EPS")


def mazda_angle_interface():
  from opendbc.car.mazda.interface import CarInterface
  from opendbc.car.mazda.values import CAR
  fw = [structs.CarParams.CarFw(ecu="eps", fwVersion=b'KSD5+3210X+C+00' + b'\x00' * 9, address=0x730, subAddress=0)]
  fingerprint = {i: {} for i in range(8)}
  CP = CarInterface.get_params(CAR.MAZDA_CX5_2022, fingerprint, fw, False, False, False)
  CP_SP = CarInterface.get_params_sp(CP, CAR.MAZDA_CX5_2022, fingerprint, fw, False, False, False)
  return CarInterface(CP, CP_SP)


def car_state_sp():
  return messaging.new_message('carStateSP').carStateSP


class TestCauseNames:
  def test_every_car_side_cause_has_a_schema_name(self):
    """A cause the car side has and the schema does not name would be logged as other."""
    angle = angle_module()
    for cause in angle.Cause:
      name = angle_eps_cause_name(cause)
      assert name != "other" and name in SCHEMA_CAUSES, cause
    assert angle_eps_cause_name(angle.Cause.NONE) == "none"
    # and no two causes share a schema name
    assert len({angle_eps_cause_name(c) for c in angle.Cause}) == len(angle.Cause)

  def test_no_sender_or_a_plain_value(self):
    assert angle_eps_cause_name(None) == "none" and angle_eps_cause_name(0) == "none"
    assert angle_eps_cause_name(3) == "other"

  def test_names_not_values(self):
    """Mapped by name: a cause added on the car side before the schema has it is other, never
    whichever schema name shares its value."""
    Later = IntEnum("Later", {"NONE": 0, "REF_CHECK": 1, "SOMETHING_NEW": 9})
    assert angle_eps_cause_name(Later.REF_CHECK) == "refCheck"
    assert angle_eps_cause_name(Later.SOMETHING_NEW) == "other"
    assert angle_eps_cause_name(Later.NONE) == "none"

  def test_schema_has_other(self):
    assert SCHEMA_CAUSES[0] == "none" and "other" in SCHEMA_CAUSES


class TestFill:
  def test_car_without_angle_eps_is_untouched(self):
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, SimpleNamespace(lkas_arming=True), SimpleNamespace())
    a = cs_sp.zoompilot.angleEps
    assert (a.cause, a.feedbackCause, a.epsReason, a.authorityLimited) == ("none", "none", 0, False)

  def test_from_the_mazda_carstate(self):
    angle = angle_module()
    fb = SimpleNamespace(cause=angle.Cause.REF_CHECK, reason=int(angle.Reason.NO_REQUEST))
    car_state = SimpleNamespace(angle_eps=True, angle_fb=fb, angle_auth_clipped=True)
    controller = SimpleNamespace(angle_sender=SimpleNamespace(cause=angle.Cause.SPEED_MISMATCH))
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, car_state, controller)
    a = cs_sp.zoompilot.angleEps
    assert a.cause == "speedMismatch" and a.feedbackCause == "refCheck"
    assert a.epsReason == angle.Reason.NO_REQUEST and a.authorityLimited

  def test_no_feedback_yet(self):
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, SimpleNamespace(angle_eps=True, angle_fb=SimpleNamespace(cause=0, reason=None)),
                   SimpleNamespace(angle_sender=None))
    assert cs_sp.zoompilot.angleEps.epsReason == 0

  def test_real_carstate_fields(self):
    """The attributes read here are the ones the Mazda carstate and carcontroller have."""
    angle = angle_module()
    CI = mazda_angle_interface()
    assert CI.CS.angle_eps
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, CI.CS, CI.CC)
    a = cs_sp.zoompilot.angleEps
    assert a.cause == "none" and a.feedbackCause == "build"  # no IDENT page seen yet
    CI.CC.angle_sender.cause = angle.Cause.TRACKING
    fill_angle_eps(cs_sp.zoompilot.angleEps, CI.CS, CI.CC)
    assert cs_sp.zoompilot.angleEps.cause == "tracking"


def update(car_events, cs_sp, frames=1):
  events_sp = None
  for _ in range(frames):
    events_sp = car_events.update(structs.CarState(), Events(), cs_sp)
  return events_sp


def mazda_events(steer_control_type="angle"):
  CP = structs.CarParams()
  CP.brand = "mazda"
  CP.steerControlType = getattr(structs.CarParams.SteerControlType, steer_control_type)
  return CarSpecificEventsSP(CP, structs.CarParamsSP(), params=SimpleNamespace(get_bool=lambda k: False))


class TestRestartEvent:
  def test_raised_after_five_seconds_of_reference_check(self):
    car_events = mazda_events()
    cs_sp = car_state_sp()
    cs_sp.zoompilot.angleEps.feedbackCause = "refCheck"
    assert not update(car_events, cs_sp, ANGLE_EPS_RESTART_FRAMES - 1).zp.has(EventNameZP.angleEpsRestartRequired)
    assert update(car_events, cs_sp).zp.has(EventNameZP.angleEpsRestartRequired)

  def test_a_clear_frame_starts_over(self):
    car_events = mazda_events()
    cs_sp = car_state_sp()
    cs_sp.zoompilot.angleEps.feedbackCause = "refCheck"
    update(car_events, cs_sp, ANGLE_EPS_RESTART_FRAMES - 1)
    cs_sp.zoompilot.angleEps.feedbackCause = "none"
    update(car_events, cs_sp)
    cs_sp.zoompilot.angleEps.feedbackCause = "refCheck"
    assert not update(car_events, cs_sp, ANGLE_EPS_RESTART_FRAMES - 1).zp.has(EventNameZP.angleEpsRestartRequired)

  @pytest.mark.parametrize("cause", [c for c in SCHEMA_CAUSES if c != "refCheck"])
  def test_other_causes_use_upstream_events(self, cause):
    car_events = mazda_events()
    cs_sp = car_state_sp()
    cs_sp.zoompilot.angleEps.feedbackCause = cause
    assert not update(car_events, cs_sp, ANGLE_EPS_RESTART_FRAMES + 1).zp.has(EventNameZP.angleEpsRestartRequired)

  def test_torque_mazda_never_raises_it(self):
    car_events = mazda_events("torque")
    cs_sp = car_state_sp()
    cs_sp.zoompilot.angleEps.feedbackCause = "refCheck"
    assert not update(car_events, cs_sp, ANGLE_EPS_RESTART_FRAMES + 1).zp.has(EventNameZP.angleEpsRestartRequired)

  def test_has_an_alert(self):
    assert EventNameZP.angleEpsRestartRequired in EVENTS_ZP

