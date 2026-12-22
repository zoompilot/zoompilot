"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# The angle EPS's state as card logs it (CarStateZP.angleEps) and the one event selfdrived
# derives from it. The car side's names come from opendbc car/mazda/angle.py; the tests that
# need it skip on an opendbc without the angle EPS.

from enum import IntEnum
from itertools import pairwise
from types import SimpleNamespace

import pytest

from openpilot.cereal import custom, log, messaging
from opendbc.car import structs
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.selfdrive.car.car_specific import ANGLE_EPS_DROP_WINDOW_FRAMES, CarSpecificEventsSP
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
    assert (a.cause, a.feedbackCause, a.epsReason, a.atLimit, a.faultSelfClearing, a.seeds) == ("none", "none", 0, False, False, 0)

  def test_from_the_mazda_carstate(self):
    angle = angle_module()
    fb = SimpleNamespace(cause=angle.Cause.SPEED_UNKNOWN, reason=int(angle.Reason.NO_REQUEST))
    car_state = SimpleNamespace(angle_eps=True, angle_fb=fb, angle_at_limit=True)
    controller = SimpleNamespace(angle_sender=SimpleNamespace(cause=angle.Cause.SPEED_MISMATCH))
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, car_state, controller)
    a = cs_sp.zoompilot.angleEps
    assert a.cause == "speedMismatch" and a.feedbackCause == "speedUnknown"
    assert a.epsReason == angle.Reason.NO_REQUEST and a.atLimit
    assert not a.faultSelfClearing and a.seeds == 0

  def test_self_clearing_and_seeds(self):
    angle = angle_module()
    fb = SimpleNamespace(cause=angle.Cause.CALL_GAP, reason=12, seeds=7)
    car_state = SimpleNamespace(angle_eps=True, angle_fb=fb, angle_fault_self_clearing=True)
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, car_state, SimpleNamespace(angle_sender=None))
    a = cs_sp.zoompilot.angleEps
    assert a.faultSelfClearing and a.seeds == 7 and a.feedbackCause == "callGap"

  def test_clip_flags_and_pages_from_decoded_frames(self):
    """The flags and the LAW / MOTOR pages as angle.decode_slow gives them."""
    angle = angle_module()
    lv = angle.LAYOUT_VERSION << 4
    law = angle.decode_slow(bytes([lv, angle.Page.LAW << 5 | 0x08 | 0x01, 0, 0, 200, 0x80, 0]))
    motor = angle.decode_slow(bytes([lv, angle.Page.MOTOR << 5 | 0x10 | 0x04, 0, 0, 0xFF, 0x38, 0x46]))
    fb = SimpleNamespace(cause=0, reason=None, slow=motor, pages={angle.Page.LAW: law, angle.Page.MOTOR: motor})
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, SimpleNamespace(angle_eps=True, angle_fb=fb), SimpleNamespace(angle_sender=None))
    a = cs_sp.zoompilot.angleEps
    assert (a.dSat, a.stockClip, a.targetClamp) == (False, True, True)
    assert a.authority == 200 and a.motor == -200 and a.hands == 3 and a.driverAssist and not a.driverOppose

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
    assert hasattr(CI.CS, "angle_fault_self_clearing") and not a.faultSelfClearing
    assert hasattr(CI.CS.angle_fb, "seeds") and a.seeds == 0  # no LAW page yet
    CI.CS.angle_fb.seeds = 3
    CI.CS.angle_fault_self_clearing = True
    fill_angle_eps(cs_sp.zoompilot.angleEps, CI.CS, CI.CC)
    assert cs_sp.zoompilot.angleEps.seeds == 3 and cs_sp.zoompilot.angleEps.faultSelfClearing
    CI.CC.angle_sender.cause = angle.Cause.NOT_RUNNING
    fill_angle_eps(cs_sp.zoompilot.angleEps, CI.CS, CI.CC)
    assert cs_sp.zoompilot.angleEps.cause == "notRunning"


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


def drive(car_events, cs_sp, steps):
  """steps: (cause, feedbackCause, frames). The zoompilot event names raised on each frame."""
  out = []
  for cause, feedback_cause, frames in steps:
    cs_sp.zoompilot.angleEps.cause = cause
    cs_sp.zoompilot.angleEps.feedbackCause = feedback_cause
    for _ in range(frames):
      out.append(set(car_events.update(structs.CarState(), Events(), cs_sp).zp.names))
  return out


class TestNotSteeringEvent:
  @pytest.mark.parametrize("cause", ["pandaRefused", "notRunning", "targetClamp"])
  def test_three_drops_in_ten_seconds(self, cause):
    steps = [("none", "none", 100), (cause, "none", 100)] * 3 + [("none", "none", 100)]
    frames = drive(mazda_events(), car_state_sp(), steps)
    on = [EventNameZP.angleEpsNotSteering in f for f in frames]
    # counted once the frame after the third still holds it (lateral stayed on)
    assert not any(on[:501]) and on[501]
    # held until the window passes with no drop, then gone
    assert all(on[501:])

  def test_held_then_released(self):
    car_events, cs_sp = mazda_events(), car_state_sp()
    drive(car_events, cs_sp, [("none", "none", 100), ("notRunning", "none", 100)] * 3)
    frames = drive(car_events, cs_sp, [("none", "none", ANGLE_EPS_DROP_WINDOW_FRAMES)])
    on = [EventNameZP.angleEpsNotSteering in f for f in frames]
    assert on[0] and not on[-1]
    assert sum(1 for a, b in pairwise(on) if a != b) == 1

  def test_two_drops_are_quiet(self):
    steps = [("none", "none", 100), ("pandaRefused", "none", 100)] * 2 + [("none", "none", 2000)]
    assert not any(EventNameZP.angleEpsNotSteering in f for f in drive(mazda_events(), car_state_sp(), steps))

  def test_drops_spread_out_are_quiet(self):
    steps = [("none", "none", 500), ("notRunning", "none", 100)] * 6
    assert not any(EventNameZP.angleEpsNotSteering in f for f in drive(mazda_events(), car_state_sp(), steps))

  def test_one_long_drop_is_one(self):
    # the sender's cause holds from the drop until DRIVE resumes: one drop, however long
    steps = [("none", "none", 100), ("pandaRefused", "none", 3000)]
    assert not any(EventNameZP.angleEpsNotSteering in f for f in drive(mazda_events(), car_state_sp(), steps))


def lateral_off(cause="pandaRefused"):
  """The driver's disengage as drive 00000200 logged it: the panda drops lateral on the press first and refuses the
  DRIVE frame in flight, the host's lateral goes off a frame later and the sender's cause goes to none; the EPS falls
  back to stock (epsFault, then noTelemetry)."""
  return [(cause, "none", 1), ("none", "none", 2), ("none", "epsFault", 15), ("none", "noTelemetry", 80)]


# lateral back on: the engage passes through noTelemetry and speedUnknown for 60-80 ms, then DRIVE
RE_ENGAGE = [("noTelemetry", "noTelemetry", 1), ("noTelemetry", "speedUnknown", 1), ("speedUnknown", "speedUnknown", 6),
             ("speedUnknown", "none", 6), ("none", "none", 2)]


class TestNotSteeringLateralOff:
  """Only a drop with lateral still on counts. A lateral-off press ends DRIVE too (pandaRefused for one frame), and
  counting it kept the window, and the latched alert, alive into the next engage (drive 00000200)."""

  def test_drive_200(self):
    steps, t = [], 0
    def until(t_s, cause, fb):
      nonlocal t
      steps.append((cause, fb, round(t_s * 100) - t))
      t = round(t_s * 100)
    def add(seq):
      nonlocal t
      steps.extend(seq)
      t += sum(n for *_, n in seq)
    # the race burst while steering (rlog t-56 s): each drop held until DRIVE resumes
    for drop in (0.82, 1.12, 5.26, 6.02, 6.86, 8.12, 9.26, 10.46):
      until(drop, "none", "none")
      add([("pandaRefused", "none", 8)])
    last_drop = round(10.46 * 100)
    until(19.54, "none", "none")
    add(lateral_off())
    until(20.55, "none", "noTelemetry")
    re_engage = t
    add(RE_ENGAGE)
    until(24.54, "none", "none")
    add(lateral_off())       # the LKAS-off press
    until(27.89, "none", "noTelemetry")
    re_engage_2 = t
    add(RE_ENGAGE)
    until(32.0, "none", "none")

    on = [EventNameZP.angleEpsNotSteering in f for f in drive(mazda_events(), car_state_sp(), steps)]
    assert on[round(5.26 * 100) + 1] and on[last_drop + ANGLE_EPS_DROP_WINDOW_FRAMES - 1]
    # gone 10 s after the last drop while steering, and nowhere from either engage on
    assert not any(on[last_drop + ANGLE_EPS_DROP_WINDOW_FRAMES:])
    assert re_engage > last_drop + ANGLE_EPS_DROP_WINDOW_FRAMES and not any(on[re_engage:]) and not any(on[re_engage_2:])

  @pytest.mark.parametrize("cause", ["pandaRefused", "notRunning", "targetClamp"])
  def test_lateral_off_edges_do_not_count(self, cause):
    steps = ([("none", "none", 100)] + lateral_off(cause) + RE_ENGAGE) * 3 + [("none", "none", 100)]
    assert not any(EventNameZP.angleEpsNotSteering in f for f in drive(mazda_events(), car_state_sp(), steps))

  def test_one_drop_after_lateral_off_edges_is_quiet(self):
    steps = ([("none", "none", 100)] + lateral_off() + RE_ENGAGE) * 2 + [("none", "none", 100), ("pandaRefused", "none", 8),
                                                                       ("none", "none", 2000)]
    assert not any(EventNameZP.angleEpsNotSteering in f for f in drive(mazda_events(), car_state_sp(), steps))

  def test_lateral_off_does_not_hold_the_alert(self):
    car_events, cs_sp = mazda_events(), car_state_sp()
    drive(car_events, cs_sp, [("none", "none", 100), ("pandaRefused", "none", 8)] * 3)
    third = 2 * 108 + 100
    frames = drive(car_events, cs_sp, [("none", "none", 400)] + lateral_off() + RE_ENGAGE + [("none", "none", 1000)])
    on = [EventNameZP.angleEpsNotSteering in f for f in frames]
    end = ANGLE_EPS_DROP_WINDOW_FRAMES - (3 * 108 - third)  # from here until the window passes the third drop
    assert all(on[:end]) and not any(on[end:])

  def test_drop_into_another_cause_counts(self):
    # with lateral on the sender may hold the feedback's cause in place of the drop's: still lateral on, still a drop
    steps = [("none", "none", 100), ("pandaRefused", "none", 1), ("epsFault", "epsFault", 50)] * 3
    on = [EventNameZP.angleEpsNotSteering in f for f in drive(mazda_events(), car_state_sp(), steps)]
    assert on[-1] and not any(on[:2 * 151 + 101])

  def test_drop_while_steering_counts_at_its_own_frame(self):
    # the window runs from the drop, not the frame that confirmed it
    car_events, cs_sp = mazda_events(), car_state_sp()
    frames = drive(car_events, cs_sp, [("none", "none", 100), ("notRunning", "none", 8)] * 3 +
                   [("none", "none", ANGLE_EPS_DROP_WINDOW_FRAMES)])
    on = [EventNameZP.angleEpsNotSteering in f for f in frames]
    third = 2 * 108 + 100
    assert not on[third] and on[third + 1]
    assert on[third + ANGLE_EPS_DROP_WINDOW_FRAMES - 1] and not on[third + ANGLE_EPS_DROP_WINDOW_FRAMES]


class TestStateFaultAndCallGap:
  def test_state_fault_once_per_occurrence(self):
    steps = [("none", "none", 10), ("stateFault", "stateFault", 3), ("refPending", "refPending", 100),
             ("none", "none", 100), ("stateFault", "stateFault", 2)]
    on = [EventNameZP.angleEpsStateFault in f for f in drive(mazda_events(), car_state_sp(), steps)]
    assert sum(on) == 2 and on[10] and on[213]

  def test_call_gap_is_logged_only(self):
    steps = [("none", "none", 10), ("callGap", "callGap", 3), ("noTelemetry", "noTelemetry", 50)] * 5
    assert not any(drive(mazda_events(), car_state_sp(), steps))


class TestAtLimitTelemetryOnly:
  def test_at_limit_raises_no_event(self):
    # AT_LIMIT is logged only; steerSaturated (the measured angle) is the one steering-limit alert
    car_events, cs_sp = mazda_events(), car_state_sp()
    cs_sp.zoompilot.angleEps.atLimit = True
    assert not any(drive(car_events, cs_sp, [("none", "none", 10)]))


class TestPermanentCauses:
  @pytest.mark.parametrize("cause,event", [("buildOld", EventNameZP.angleEpsBuildOld), ("buildNew", EventNameZP.angleEpsBuildNew),
                                           ("calUnknown", EventNameZP.angleEpsCalUnknown), ("calInvalid", EventNameZP.angleEpsCalInvalid),
                                           ("protocol", EventNameZP.angleEpsProtocol), ("angleModeOff", EventNameZP.angleEpsAngleModeOff)])
  def test_raised_while_the_cause_holds(self, cause, event):
    frames = drive(mazda_events(), car_state_sp(), [("none", cause, 300)])
    assert all(f == {event} for f in frames)

  @pytest.mark.parametrize("event", [EventNameZP.angleEpsBuildOld, EventNameZP.angleEpsBuildNew, EventNameZP.angleEpsCalUnknown,
                                     EventNameZP.angleEpsCalInvalid, EventNameZP.angleEpsProtocol, EventNameZP.angleEpsAngleModeOff])
  def test_permanent_and_over_steer_unavailable(self, event):
    from openpilot.selfdrive.selfdrived.events import EVENTS, ET
    alert = EVENTS_ZP[event][ET.PERMANENT]
    assert alert.priority > EVENTS[EventName.steerUnavailable][ET.PERMANENT].priority
    assert alert.priority > EVENTS[EventName.steerUnavailable][ET.NO_ENTRY].priority

  def test_the_carstate_makes_them_steer_faults(self):
    """steerUnavailable (no entry, disable) comes from steerFaultPermanent: the car side sets it for each."""
    angle = angle_module()
    fb = angle.AngleFeedback()
    fb.bad_build, fb.build_bad = min(angle.BUILDS) - 1, True
    assert fb.cause == angle.Cause.BUILD_OLD and fb.permanent_fault
    fb.bad_build = angle.BUILD_ID + 1
    assert fb.cause == angle.Cause.BUILD_NEW and fb.permanent_fault
    fb = angle.AngleFeedback()
    fb.build_ok, fb.cal_bad = True, True
    assert fb.cause == angle.Cause.CAL_UNKNOWN and fb.permanent_fault
    fb = angle.AngleFeedback()
    fb.build_ok, fb.cal_invalid = True, True
    assert fb.cause == angle.Cause.CAL_INVALID and fb.permanent_fault
    fb = angle.AngleFeedback()
    fb.build_ok, fb.protocol_bad = True, True
    assert fb.cause == angle.Cause.PROTOCOL and fb.permanent_fault
    fb = angle.AngleFeedback()
    assert not fb.permanent_fault
    fb.angle_mode_off = True                 # V6 with "steer by angle" off: from the first frame, before the EPS has said anything
    assert fb.cause == angle.Cause.ANGLE_MODE_OFF and fb.permanent_fault

  def test_texts_are_distinct(self):
    from openpilot.selfdrive.selfdrived.events import ET
    texts = [(EVENTS_ZP[e][ET.PERMANENT].alert_text_1, EVENTS_ZP[e][ET.PERMANENT].alert_text_2) for e in
             (EventNameZP.angleEpsBuildOld, EventNameZP.angleEpsBuildNew, EventNameZP.angleEpsCalUnknown,
              EventNameZP.angleEpsCalInvalid, EventNameZP.angleEpsProtocol, EventNameZP.angleEpsAngleModeOff)]
    assert len({t[0] for t in texts}) == len(texts)

  @pytest.mark.parametrize("cause", ["authLost", "motorMode", "service", "setInvalid"])
  def test_v53_stand_downs_raise_nothing_of_their_own(self, cause):
    # V5.3's hand-backs reach the driver as upstream's steer faults (steerTempUnavailable, steerUnavailable for a motor
    # mode or an invalid assist set word held for the drive): no alert of their own
    assert not any(drive(mazda_events(), car_state_sp(), [(cause, cause, 50), ("none", "none", 50)] * 4))


@pytest.mark.parametrize("event", [EventNameZP.angleEpsNotSteering, EventNameZP.angleEpsStateFault,
                                   EventNameZP.angleEpsBuildOld, EventNameZP.angleEpsBuildNew, EventNameZP.angleEpsCalUnknown,
                                   EventNameZP.angleEpsCalInvalid, EventNameZP.angleEpsProtocol])
def test_every_angle_event_has_an_alert(event):
  assert EVENTS_ZP[event]


def test_torque_mazda_raises_none():
  steps = [("notRunning", "none", 10), ("none", "none", 10)] * 4 + \
          [("none", "buildOld", 10), ("none", "calInvalid", 10), ("none", "protocol", 10), ("stateFault", "stateFault", 2)] + \
          [("none", "none", 100), ("notRunning", "none", 100)] * 3
  assert not any(drive(mazda_events("torque"), car_state_sp(), steps))


def angle_stack(monkeypatch):
  """opendbc's angle stack harness (the real Mazda interface, the stand-in EPS, the panda, controlsd's latActive gating)
  with every frame also run through card's fill (fill_angle_eps), upstream's CarEvents and CarSpecificEventsSP, as
  selfdrived runs them. Returns the harness module and the per-frame list it fills: (sender cause, upstream event
  names, sunnypilot event names, zoompilot event names, faultSelfClearing)."""
  angle_module()
  stack = pytest.importorskip("opendbc.car.mazda.tests.test_mazda_angle_stack", reason="opendbc without the angle stack harness")
  from openpilot.selfdrive.car.car_events import CarEvents
  frames = []
  stack_interface = stack.stack_interface

  def wrapped(*args, **kwargs):
    ci = stack_interface(*args, **kwargs)
    car_events, car_events_sp = CarEvents(ci.CP), mazda_events()
    car_events_sp.CP = ci.CP
    state = {"cs": None, "prev": None}
    update, apply = ci.update, ci.apply

    def update_(*a, **k):
      ret = update(*a, **k)
      state["cs"] = ret[0]
      return ret

    def apply_(*a, **k):
      ret = apply(*a, **k)
      cs, cs_sp = state["cs"], car_state_sp()
      fill_angle_eps(cs_sp.zoompilot.angleEps, ci.CS, ci.CC)
      events = car_events.update(cs, state["prev"] or cs, None)
      events_sp = car_events_sp.update(cs, events, cs_sp)
      frames.append((str(cs_sp.zoompilot.angleEps.cause), set(events.names), set(events_sp.names), set(events_sp.zp.names),
                     cs_sp.zoompilot.angleEps.faultSelfClearing))
      state["prev"] = cs
      return ret
    ci.update, ci.apply = update_, apply_
    return ci

  monkeypatch.setattr(stack, "stack_interface", wrapped)
  return stack, frames


TEMP = EventName.steerTempUnavailable
TEMP_SILENT = EventName.steerTempUnavailableSilent


def mazda_events_flags(steer_control_type, flags):
  car_events = mazda_events(steer_control_type)
  car_events.CP.flags = int(flags)
  return car_events


class TestSilentBanner:
  """The fork's swap of steerTempUnavailable for the silent banner: the torque EPS's non-delivery latch keeps it; on the
  angle EPS only a fault the car side calls self-clearing (CarStateZP.angleEps.faultSelfClearing) gets it, so the silent
  banner never covers a fault that can last indefinitely."""

  def _swap(self, car_events, self_clearing=False, upstream=TEMP):
    cs_sp = car_state_sp()
    cs_sp.zoompilot.angleEps.faultSelfClearing = self_clearing
    events = Events()
    events.add(upstream)
    car_events.update(structs.CarState(), events, cs_sp)
    return TEMP in events.names, TEMP_SILENT in events.names

  def test_torque_path_unchanged(self):
    from opendbc.car.mazda.values import MazdaFlags
    # steer-to-zero torque EPS: silent, whatever the angle field says
    for sc in (False, True):
      assert self._swap(mazda_events_flags("torque", MazdaFlags.STEER_TO_ZERO_EPS), sc) == (False, True)
    # older torque EPS without the flag: upstream's alert stays, as before
    for sc in (False, True):
      assert self._swap(mazda_events_flags("torque", 0), sc) == (True, False)
    # upstream's own silent banner (a standstill, a recent press) stays silent on every torque EPS
    for flags in (0, MazdaFlags.STEER_TO_ZERO_EPS):
      for sc in (False, True):
        assert self._swap(mazda_events_flags("torque", flags), sc, upstream=TEMP_SILENT) == (False, True)

  def test_angle_indefinite_fault_is_not_silent(self):
    from opendbc.car.mazda.values import MazdaFlags
    # the angle EPS also carries STEER_TO_ZERO_EPS; that flag no longer decides
    car_events = mazda_events_flags("angle", MazdaFlags.STEER_TO_ZERO_EPS | MazdaFlags.ANGLE_EPS)
    assert self._swap(car_events, False) == (True, False)
    # nor where upstream itself went silent (a standstill, a recent press): the fault is not the driver's
    assert self._swap(car_events, False, upstream=TEMP_SILENT) == (True, False)

  def test_angle_self_clearing_fault_is_silent(self):
    from opendbc.car.mazda.values import MazdaFlags
    car_events = mazda_events_flags("angle", MazdaFlags.STEER_TO_ZERO_EPS | MazdaFlags.ANGLE_EPS)
    assert self._swap(car_events, True) == (False, True)
    assert self._swap(car_events, True, upstream=TEMP_SILENT) == (False, True)

  def test_no_fault_nothing_added(self):
    from opendbc.car.mazda.values import MazdaFlags
    for steer_control_type in ("torque", "angle"):
      car_events = mazda_events_flags(steer_control_type, MazdaFlags.STEER_TO_ZERO_EPS)
      cs_sp = car_state_sp()
      cs_sp.zoompilot.angleEps.faultSelfClearing = True
      events = Events()
      car_events.update(structs.CarState(), events, cs_sp)
      assert not events.names

  def _faulted(self, monkeypatch, phases_fn, sim_setup=None):
    stack, frames = angle_stack(monkeypatch)
    sim = stack.AngleEpsCar()
    if sim_setup is not None:
      sim_setup(sim)
    recs = stack.run(phases_fn(stack), sim=sim, controlsd=True)
    assert len(frames) == len(recs)
    return recs, frames

  def test_silent_eps_is_alerted(self, monkeypatch):
    """An EPS that stops answering (NO_TELEMETRY, indefinite): upstream's steerTempUnavailable on every fault frame."""
    recs, frames = self._faulted(monkeypatch, lambda st: [("engage", 400, True, lambda i: 2., None),
                                                         ("silent", 600, True, lambda i: 2., lambda s, i: setattr(s, "silent", True))])
    faulted = [i for i, r in enumerate(recs) if r["fault_temp"]]
    assert len(faulted) > 400
    assert all(TEMP in frames[i][1] and TEMP_SILENT not in frames[i][1] and not frames[i][4] for i in faulted)

  def test_call_gap_storm_is_silent_only_within_its_bound(self, monkeypatch):
    """A storm of call gaps (CALL_GAP, the EPS re-arms on its own): silent while the car side calls it self-clearing,
    which ends 5 s into not-ready; from there the full alert."""
    recs, frames = self._faulted(monkeypatch, lambda st: [("engage", 400, True, lambda i: 2., None),
                                                         ("storm", 800, True, lambda i: 2., lambda s, i: setattr(s, "gap_storm", True))])
    storm = [i for i, r in enumerate(recs) if r["phase"] == "storm"]
    faulted = [i for i in storm if recs[i]["fault_temp"]]
    first = faulted[0]
    assert faulted == list(range(first, storm[-1] + 1))
    silent = [i for i in faulted if TEMP_SILENT in frames[i][1]]
    loud = [i for i in faulted if TEMP in frames[i][1]]
    assert silent and loud and set(silent) | set(loud) == set(faulted) and not set(silent) & set(loud)
    # silent exactly while self-clearing, then loud to the end; the silent span stays under 5 s
    assert all(frames[i][4] for i in silent) and not any(frames[i][4] for i in loud)
    assert silent == list(range(first, silent[-1] + 1)) and loud == list(range(silent[-1] + 1, storm[-1] + 1))
    assert len(silent) * 0.01 < 5.


class TestFaultWhilePressing:
  """A temporary fault of the angle EPS that rises while the driver presses on the wheel, where upstream adds no event at all: the silent
  banner with its chime while they press, the full alert once they let go. Upstream's real CarEvents before ours, frame by frame."""

  @staticmethod
  def run(*steps, control="angle", flags=0):
    """steps: (frames, fault, pressed[, standstill]). Per frame "" (no event), "silent" or "loud"."""
    from opendbc.car.mazda.values import CAR
    from openpilot.selfdrive.car.car_events import CarEvents
    ours = mazda_events_flags(control, flags)
    ours.CP.carFingerprint = CAR.MAZDA_CX5_2022
    upstream, prev, out = CarEvents(ours.CP), structs.CarState(), []
    for frames, fault, pressed, *still in steps:
      for _ in range(frames):
        cs = structs.CarState()
        cs.steerFaultTemporary, cs.steeringPressed, cs.standstill = fault, pressed, bool(still and still[0])
        cs.vEgo = 0. if cs.standstill else 20.
        events = upstream.update(cs, prev, structs.CarControl())
        ours.update(cs, events, car_state_sp())
        assert not (events.has(TEMP) and events.has(TEMP_SILENT))
        out.append("loud" if events.has(TEMP) else "silent" if events.has(TEMP_SILENT) else "")
        prev = cs
    return out

  @pytest.mark.parametrize("still", [False, True])
  def test_pressed_as_it_rises(self, still):
    # let go before the fault clears: the full alert from that frame on, a second press does not quieten it
    got = self.run((200, False, False), (30, False, True, still), (100, True, True, still), (50, True, False, still),
                   (50, True, True, still), (50, False, True))
    assert got == [""] * 230 + ["silent"] * 100 + ["loud"] * 100 + [""] * 50
    # let go only after it: they have been told
    got = self.run((200, False, True, still), (100, True, True, still), (50, False, True), (50, False, False))
    assert got == [""] * 200 + ["silent"] * 100 + [""] * 100

  def test_not_pressed_as_it_rises_is_as_before(self):
    assert self.run((200, False, False), (50, True, False), (50, True, True), (50, False, False)) == [""] * 200 + ["loud"] * 100 + [""] * 50

  def test_a_fault_that_comes_and_goes_chimes_once_in_a_while(self):
    got = self.run((200, False, True), *[(20, True, True), (20, False, True)] * 50)[200:]
    rises = [i for i, (a, b) in enumerate(pairwise(["", *got])) if b == "silent" and a == ""]
    assert rises[0] == 0 and len(rises) == 4 and all(b - a >= 500 for a, b in pairwise(rises))
    # one that is still there once the time is up is told then, not lost
    got = self.run((200, False, True), (20, True, True), (100, False, True), (800, True, True))[320:]
    first = got.index("silent")
    assert 390 <= first <= 400 and set(got[first:]) == {"silent"}

  @pytest.mark.parametrize("steer_to_zero", [False, True])
  def test_torque_cars_are_unchanged(self, steer_to_zero):
    from opendbc.car.mazda.values import MazdaFlags
    flags = MazdaFlags.STEER_TO_ZERO_EPS if steer_to_zero else 0
    got = self.run((200, False, True), (100, True, True), (50, True, False), control="torque", flags=flags)
    assert got == [""] * 300 + ["silent"] * 50

  def test_it_ends_nothing(self):
    # the banner is a warning and never a soft disable, however long the fault and the hand last
    from openpilot.selfdrive.selfdrived.events import ET, EVENTS
    assert set(EVENTS[TEMP_SILENT]) == {ET.WARNING}
    assert set(self.run((200, False, True), (2000, True, True))[200:]) == {"silent"}

  @pytest.mark.parametrize("hand", [False, True])
  def test_the_real_stack(self, monkeypatch, hand):
    """The EPS ends steering itself (reason 15), its fault clears on the STANDBY: about a second without steering. V5.2 and V5.3; V6 does not
    come back (TestEpsEnded)."""
    from opendbc.car.mazda import angle
    from opendbc.car.mazda.angle import Reason
    monkeypatch.setattr(angle, "V6_TRACK_FAULT_IS_SUSPECT", False)
    stack, frames = angle_stack(monkeypatch)

    def fault(s, i):
      s.state["driver_torque"] = 40 if hand else 0
      if i == 300:
        s.fault, s.reason = True, Reason.TRACK_FAULT
    recs = stack.run([("engage", 100, True, lambda i: 2., None), ("fault", 700, True, lambda i: 2., fault)], sim=stack.AngleEpsCar(), controlsd=True)
    faulted = [i for i, r in enumerate(recs) if r["fault_temp"]]
    assert len(faulted) > 90
    assert all((TEMP_SILENT if hand else TEMP) in frames[i][1] and (TEMP if hand else TEMP_SILENT) not in frames[i][1] for i in faulted)
    assert not any({TEMP, TEMP_SILENT} & frames[i][1] for i in range(len(recs)) if i not in faulted)

  def test_the_hand_over_latch_is_silent(self, monkeypatch):
    """Reason 7: the EPS gives way to the driver and goes on in DRIVE. No fault, no event."""
    from opendbc.car.mazda.angle import Reason
    stack, frames = angle_stack(monkeypatch)

    def hold(s, i):
      s.override_wheel, s.state["driver_torque"] = (6. if i >= 300 else None), 40 if i >= 300 else 0
    recs = stack.run([("engage", 100, True, lambda i: 2., None), ("hold", 700, True, lambda i: 2., hold)], sim=stack.AngleEpsCar(), controlsd=True)
    assert any(r["reason"] == Reason.AUTHORITY_ZERO for r in recs)
    assert not any({TEMP, TEMP_SILENT} & f[1] for f in frames)


class TestStopAndGo:
  def test_nothing_alerts_through_the_stock_engage_wait(self, monkeypatch):
    """Event level, on opendbc's own stop-and-go: the real Mazda interface, the stand-in EPS with the stock LKAS gate
    (closed below 0.5 km/h, 3.0 s at 1 km/h or more to reopen) and controlsd's latActive gating. Each frame goes
    through card's fill (fill_angle_eps), upstream's CarEvents and CarSpecificEventsSP, as selfdrived runs them."""
    stack, frames = angle_stack(monkeypatch)
    _, recs = stack.stop_and_go()
    assert len(frames) == len(recs)
    pull = [i for i, r in enumerate(recs) if r["phase"] == "pull"]
    i03 = next(i for i in pull if recs[i]["v_ego"] > 0.3)
    steer = next(i for i in pull if recs[i]["eps_drive"] and recs[i]["reason"] == stack.Reason.STEERING)
    # the wait is there and the sender names it (the stock gate's silence, then the re-arm waiting on a SPEED page)
    assert 3.0 <= (steer - i03) * 0.01 <= 4.0
    assert {"noTelemetry", "speedUnknown"} <= {frames[i][0] for i in range(i03, steer)}
    # past the parser's first second (startup's wrongGear and the like), not one event of any kind: the stop, the
    # wait after it, the re-arm, the steering after it
    settled = next(i for i, r in enumerate(recs) if r["mode"] == stack.angle.MODE_DRIVE)
    assert not any(e or e_sp or e_zp for _, e, e_sp, e_zp, _ in frames[settled:])

  @pytest.mark.parametrize("seed_n", [125, 25])
  def test_nothing_alerts_through_the_seeded_engage_wait(self, monkeypatch, seed_n):
    """The same with the angle calibration's shortened engage wait (spec 2.5 engage seed, N ticks)."""
    stack, frames = angle_stack(monkeypatch)
    _, recs = stack.stop_and_go(sim=stack.seeded(seed_n))
    assert len(frames) == len(recs)
    pull = [i for i, r in enumerate(recs) if r["phase"] == "pull"]
    i03 = next(i for i in pull if recs[i]["v_ego"] > 0.3)
    steer = next(i for i in pull if recs[i]["eps_drive"] and recs[i]["reason"] == stack.Reason.STEERING)
    assert (steer - i03) * 0.01 < 3.0
    settled = next(i for i, r in enumerate(recs) if r["mode"] == stack.angle.MODE_DRIVE)
    assert not any(e or e_sp or e_zp for _, e, e_sp, e_zp, _ in frames[settled:])


class TestEpsFlashLock:
  """EpsFlashLock (sunnypilot/system/eps_flash): a flash or restore from the developer page that has not ended with
  the EPS application reporting, and CRC-matching, the expected image. No Mazda steering while it is set."""

  def events(self, locked, steer_control_type="angle"):
    CP = structs.CarParams()
    CP.brand = "mazda"
    CP.steerControlType = getattr(structs.CarParams.SteerControlType, steer_control_type)
    car_events = CarSpecificEventsSP(CP, structs.CarParamsSP(),
                                     params=SimpleNamespace(get_bool=lambda k: locked and k == "EpsFlashLock"))
    events = Events()
    events_sp = car_events.update(structs.CarState(), events, car_state_sp())
    return events, events_sp

  @pytest.mark.parametrize("steer_control_type", ["angle", "torque"])
  def test_locked_refuses_steering_and_says_why(self, steer_control_type):
    from openpilot.selfdrive.selfdrived.events import ET
    events, events_sp = self.events(True, steer_control_type)
    assert events.has(EventName.steerUnavailable)
    assert events_sp.zp.has(EventNameZP.angleEpsFlashLocked)
    alert = EVENTS_ZP[EventNameZP.angleEpsFlashLocked][ET.PERMANENT]
    text = f"{alert.alert_text_1} {alert.alert_text_2}"
    # it stands for a flash that did not finish and for firmware the page does not know: it claims neither
    assert "No openpilot steering" in text and "EPS page" in text and not any(w in text for w in ("Flash", "Finished", "Resume", "estore"))

  def test_unlocked_adds_nothing(self):
    events, events_sp = self.events(False)
    assert not events.has(EventName.steerUnavailable)
    assert not events_sp.zp.has(EventNameZP.angleEpsFlashLocked)


def test_no_angle_trial_switches_left():
  # v5.1 only (owner, 2026-12-16): the plan-lead and speed-band switches went with the older firmwares, as the low-speed
  # hold and roll boost did before them. Neither the car setup nor sunnylink reads them, and the key table has none.
  # The key table is read as text: the params library is not built in every checkout this runs in
  import os
  from openpilot.common.basedir import BASEDIR
  from openpilot.sunnypilot.selfdrive.car.interfaces import initialize_params
  from openpilot.sunnypilot.sunnylink.athena.sunnylinkd import OFFROAD_ONLY_PARAMS

  gone = ("MazdaEpsAnglePlanLead", "MazdaEpsAngleSpeedLead", "MazdaEpsAngleLowSpeedHold", "MazdaEpsAngleRollBoost")

  class P:
    def get(self, k, return_default=False):
      return True if k in gone else None
  got = initialize_params(P())
  assert not any(k in d for d in got for k in gone)
  with open(os.path.join(BASEDIR, "openpilot", "common", "params_keys.h")) as f:
    keys = f.read()
  for k in gone:
    assert f'"{k}"' not in keys and k not in OFFROAD_ONLY_PARAMS
  assert '{"MazdaEpsAngleMode", {PERSISTENT | BACKUP, BOOL, "1"}}' in keys


LAW_EVENTS = {"takeControl": "angleEpsLawSuspect", "takeControlHeld": "angleEpsLawSuspectHeld", "holding": "angleEpsLawSuspectHolding"}


def stack_law(monkeypatch, suspect_at=None, fault_at=None, frames=900, v=lambda i: 20., reason="TRACK_FAULT"):
  """The real car interface behind the simulated V6 EPS: carStateSP's angleEps, frame by frame."""
  law = pytest.importorskip("opendbc.car.mazda.tests.test_mazda_angle_law_suspect", reason="opendbc without LAW_SUSPECT")
  from opendbc.car.mazda import carcontroller
  from opendbc.car.mazda.angle import Reason
  out, init = [], carcontroller.CarController.update

  def update_(self, CC, CC_SP, CS, now_nanos):
    r = init(self, CC, CC_SP, CS, now_nanos)
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, CS, self)
    out.append(cs_sp)
    return r
  monkeypatch.setattr(carcontroller.CarController, "update", update_)
  sim = law.SuspectEpsCar()

  def setup(s, i):
    s.suspect, s.state["v"] = suspect_at is not None and i >= suspect_at, v(i)
    if i == fault_at:
      s.fault, s.reason = True, Reason[reason]                  # its STANDBY clears it, as on the EPS
  law.run([("idle", 50, False, lambda i: 0., None), ("engaged", frames, True, lambda i: 0., setup)], sim=sim, controlsd=True)
  monkeypatch.undo()
  return out[50:]


class TestLawSuspectStack:
  def alerts(self, recs):
    """The warning on each frame, as selfdrived gets it."""
    car_events = mazda_events()
    out = []
    for cs_sp in recs:
      zp = update(car_events, cs_sp).zp
      out.append(next((e for e in LAW_EVENTS.values() if zp.has(getattr(EventNameZP, e))), None))
      assert zp.has(EventNameZP.angleEpsLawSuspectRestart) is (cs_sp.zoompilot.angleEps.lawSuspect and not cs_sp.zoompilot.angleEps.lawFault)
    return out

  def test_from_the_bit_to_the_end_of_the_drive(self, monkeypatch):
    # 20 m/s, the bit at frame 200, a stop at 600, off again at 700, openpilot engaged throughout
    speed = lambda i: 20. if i < 400 else max(0., 20. - (i - 400) * .1) if i < 700 else min(20., (i - 700) * .05)  # noqa: E731
    a = self.alerts(stack_law(monkeypatch, suspect_at=200, frames=1000, v=speed))
    assert set(a[:199]) == {None} and set(a[212:590]) == {"angleEpsLawSuspect"}
    assert set(a[620:700]) == {None}                               # at a standstill openpilot does not steer, and says nothing
    assert set(a[720:]) == {"angleEpsLawSuspect"}                  # moving again without steering: the driver has to know

  # reason 15, and on V6 reason 14 too: its output check, or the check of its angle limit (opendbc angle.V6_SLEW_IS_FINAL)
  @pytest.mark.parametrize("reason", ["TRACK_FAULT", "SLEW"])
  @pytest.mark.parametrize("suspect_at", [None, 100])
  def test_the_epss_own_stop_is_one_other_alert(self, monkeypatch, suspect_at, reason):
    recs = stack_law(monkeypatch, suspect_at=suspect_at, fault_at=200, reason=reason)
    a, car_events = self.alerts(recs), mazda_events()
    told = [[n for n in ("angleEpsEnded", "angleEpsEndedRestart") if zp.has(getattr(EventNameZP, n))]
            for zp in (update(car_events, cs_sp).zp for cs_sp in recs)]
    at = told.index(["angleEpsEnded"])
    assert 199 <= at <= 206 and told[:at] == [[]] * at
    assert told[at:] == [["angleEpsEnded"]] * 250 + [["angleEpsEndedRestart"]] * (len(told) - at - 250) and len(told) > at + 400
    assert set(a[at:]) == {None} and set(a[112:at]) == {None if suspect_at is None else "angleEpsLawSuspect"}

  def test_planted_reason_14_that_is_forgotten(self, monkeypatch):
    # without the rule: "temporarily unavailable" and steering again by itself
    from opendbc.car.mazda import angle
    monkeypatch.setattr(angle, "V6_SLEW_IS_FINAL", False)
    assert not any(cs_sp.zoompilot.angleEps.lawFault for cs_sp in stack_law(monkeypatch, fault_at=200, reason="SLEW"))

  def test_a_healthy_drive_has_none(self, monkeypatch):
    assert set(self.alerts(stack_law(monkeypatch))) == {None}


class TestLawSuspect:
  """The EPS suspects its own steering law and goes on steering (V6): the driver is told, nothing lets go, nothing engages again."""

  def events(self, **fields):
    car_events = mazda_events()
    cs_sp = car_state_sp()
    for k, v in fields.items():
      setattr(cs_sp.zoompilot.angleEps, k, v)
    return update(car_events, cs_sp)

  @pytest.mark.parametrize("warning", ["off", *LAW_EVENTS])
  def test_one_alert_at_a_time(self, warning):
    zp = self.events(lawSuspect=True, lawWarning=warning).zp
    got = [w for w, e in LAW_EVENTS.items() if zp.has(getattr(EventNameZP, e))]
    assert got == ([] if warning == "off" else [warning])
    assert zp.has(EventNameZP.angleEpsLawSuspectRestart)

  @pytest.mark.parametrize("fields,blocked", [({}, False), ({"lawSuspect": True}, True), ({"lawFault": True}, True)])
  def test_no_new_engagement(self, fields, blocked):
    from openpilot.selfdrive.selfdrived.events import ET
    from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EngagementEvents
    events_sp = self.events(**fields)
    assert EngagementEvents(Events(), events_sp).contains(ET.NO_ENTRY) is blocked
    assert events_sp.contains(ET.NO_ENTRY) is blocked                    # MADS asks here

  @pytest.mark.parametrize("name", [*LAW_EVENTS.values(), "angleEpsLawSuspectRestart"])
  def test_nothing_ends_steering(self, name):
    from openpilot.selfdrive.selfdrived.events import ET
    ends = {ET.USER_DISABLE, ET.SOFT_DISABLE, ET.IMMEDIATE_DISABLE, ET.OVERRIDE_LATERAL, ET.OVERRIDE_LONGITUDINAL, ET.PRE_ENABLE}
    assert not ends & set(EVENTS_ZP[getattr(EventNameZP, name)])

  def test_what_the_driver_gets(self):
    from openpilot.selfdrive.selfdrived.events import ET, Priority
    sound = log.SelfdriveState.AudibleAlert
    alert = {w: EVENTS_ZP[getattr(EventNameZP, e)][ET.WARNING] for w, e in LAW_EVENTS.items()}
    urgent, held, calm = alert["takeControl"], alert["takeControlHeld"], alert["holding"]
    assert (urgent.alert_text_1, urgent.alert_text_2) == ("STEERING STUCK", "Hold wheel, press CANCEL or brake")
    assert urgent.alert_size == log.SelfdriveState.AlertSize.full and urgent.priority == Priority.HIGHEST
    assert urgent.audible_alert == sound.warningImmediateSystem and urgent.creation_delay == 0.
    assert (held.alert_text_1, held.alert_text_2, held.alert_size) == (urgent.alert_text_1, urgent.alert_text_2, urgent.alert_size)
    assert held.audible_alert == sound.none and calm.audible_alert == sound.prompt and calm.alert_size == log.SelfdriveState.AlertSize.mid

  def test_its_headline_is_no_other_alerts(self):
    # "Take Control, Turn Exceeds Steering Limit" is an everyday one
    from openpilot.selfdrive.selfdrived.events import EVENTS
    texts = [a.alert_text_1.lower() for m in (EVENTS, EVENTS_ZP) for ev in m.values() for a in ev.values() if hasattr(a, "alert_text_1")]
    assert "take control" in texts and texts.count("steering stuck") == 2 and texts.count("keep holding") == 1

  def test_the_warning_is_only_there_while_openpilot_steers(self):
    from opendbc.car.mazda.angle_v6 import LawWarning
    assert [w.name.lower().replace("_", "") for w in LawWarning] == [n.lower() for n in custom.CarStateZP.AngleEps.LawWarning.schema.enumerants]
    fb = SimpleNamespace(cause=0, reason=0, law_suspect=True, law_fault=False)
    for steers in (True, False):
      cs_sp = car_state_sp()
      fill_angle_eps(cs_sp.zoompilot.angleEps, SimpleNamespace(angle_eps=True, angle_fb=fb, angle_law_warning=LawWarning.TAKE_CONTROL),
                     SimpleNamespace(angle_sender=SimpleNamespace(cause=0, lat_active=steers)))
      a = cs_sp.zoompilot.angleEps
      assert a.lawSuspect and not a.lawFault and a.lawWarning == ("takeControl" if steers else "off")


class TestEpsEnded:
  """The EPS ends steering itself (V6, TRACK_FAULT): one alert from the first frame, whatever the driver's hand does, then the restart line."""

  @staticmethod
  def frame(car_events, fault, upstream=None, unasked=False):
    cs_sp, events = car_state_sp(), Events()
    cs_sp.zoompilot.angleEps.lawFault = fault
    cs_sp.zoompilot.angleEps.unaskedTorque = cs_sp.zoompilot.angleEps.unaskedTorqueSeen = unasked
    if upstream is not None:
      events.add(upstream)
    return events, car_events.update(structs.CarState(), events, cs_sp)

  # None: upstream's own gap, the driver pressing on the wheel as the fault comes
  @pytest.mark.parametrize("upstream", [EventName.steerTempUnavailable, EventName.steerTempUnavailableSilent, None])
  def test_whatever_upstream_says(self, upstream):
    from openpilot.selfdrive.selfdrived.events import ET
    from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EngagementEvents
    car_events = mazda_events()
    for i in range(400):
      events, events_sp = self.frame(car_events, True, upstream if i < 100 else None)
      assert not events.names
      assert events_sp.zp.has(EventNameZP.angleEpsEnded) is (i < 250) and events_sp.zp.has(EventNameZP.angleEpsEndedRestart) is (i >= 250)
      assert events_sp.contains(ET.NO_ENTRY) and EngagementEvents(Events(), events_sp).contains(ET.NO_ENTRY)
    # an EPS that never says it (V5.x): upstream's alert as ever
    events, events_sp = self.frame(mazda_events(), False, upstream)
    assert len(events.names) == (upstream is not None) and not events_sp.zp.has(EventNameZP.angleEpsEnded)

  def test_a_permanent_fault_keeps_its_alert(self):
    assert self.frame(mazda_events(), True, EventName.steerUnavailable)[0].has(EventName.steerUnavailable)

  @pytest.mark.parametrize("stays", [False, True])
  def test_what_is_on_the_screen(self, stays):
    # through the real alert manager; stays: torque that is still there after a healthy fall
    from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
    from openpilot.selfdrive.selfdrived.events import ET
    car_events, am, seen = mazda_events(), AlertManager(), []
    for i in range(700):
      events, events_sp = self.frame(car_events, i >= 100, EventName.steerTempUnavailable if 100 <= i < 203 else None, stays and 230 <= i < 500)
      am.add_many(i, events.create_alerts([ET.PERMANENT], [None] * 6) + events_sp.create_alerts([ET.PERMANENT], [None] * 6))
      am.process_alerts(i, set())
      a = am.current_alert
      seen.append((a.alert_text_1, a.alert_text_2, a.audible_alert))
    sound = log.SelfdriveState.AudibleAlert
    ended, fault = [("HOLD THE WHEEL", t, sound.warningImmediateSystem) for t in ("Steering is off until you restart the car", "Steering fault, stop the car")]
    shown = [x for i, x in enumerate(seen) if i == 0 or x != seen[i - 1]]
    assert seen[99][0] == "" and seen[100] == ended
    assert shown[1:-1] == ([ended, fault] if stays else [ended])
    assert shown[-1][1:] == ("Stop, then restart the car", sound.none) and shown[-1][0] in ("Steering Is Off", "Steering Fault")


class TestUnaskedTorque:
  """The EPS gives steering torque that nobody asked for: the driver is told whether openpilot is engaged or not, and nothing engages again."""

  @staticmethod
  def events(on, seen):
    cs_sp = car_state_sp()
    fb = SimpleNamespace(cause=0, reason=0)
    fill_angle_eps(cs_sp.zoompilot.angleEps, SimpleNamespace(angle_eps=True, angle_fb=fb, unasked_torque=SimpleNamespace(on=on, seen=seen)),
                   SimpleNamespace(angle_sender=SimpleNamespace(cause=0)))
    return update(mazda_events(), cs_sp)

  @pytest.mark.parametrize("on,seen", [(False, False), (True, True), (False, True)])
  def test_the_events(self, on, seen):
    from openpilot.selfdrive.selfdrived.events import ET
    from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EngagementEvents
    events_sp = self.events(on, seen)
    assert events_sp.zp.has(EventNameZP.angleEpsUnaskedTorque) is on
    assert events_sp.zp.has(EventNameZP.angleEpsUnaskedTorqueRestart) is seen
    assert events_sp.contains(ET.NO_ENTRY) is seen and EngagementEvents(Events(), events_sp).contains(ET.NO_ENTRY) is seen

  def test_what_the_driver_gets_engaged_or_not(self):
    from openpilot.selfdrive.selfdrived.events import ET, Priority
    told, after = (EVENTS_ZP[e] for e in (EventNameZP.angleEpsUnaskedTorque, EventNameZP.angleEpsUnaskedTorqueRestart))
    assert set(told) == {ET.PERMANENT} and set(after) == {ET.PERMANENT, ET.NO_ENTRY}       # permanent: shown in every state, and ends nothing
    a = told[ET.PERMANENT]
    assert (a.alert_text_1, a.alert_text_2) == ("HOLD THE WHEEL", "Steering fault, stop the car") and a.creation_delay == 0.
    assert a.audible_alert == log.SelfdriveState.AudibleAlert.warningImmediateSystem and a.priority == Priority.HIGHEST
    zp = self.events(True, True).zp
    for types in ([ET.PERMANENT], [ET.PERMANENT, ET.WARNING, ET.ENABLE]):
      alerts = zp.create_alerts(types, [None] * 6)
      assert max(alerts, key=lambda x: x.priority).alert_text_1 == "HOLD THE WHEEL"
