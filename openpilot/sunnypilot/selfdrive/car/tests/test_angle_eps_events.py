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
from openpilot.sunnypilot.selfdrive.car.car_specific import ANGLE_EPS_DROP_WINDOW_FRAMES, ANGLE_EPS_RESTART_FRAMES, \
  ANGLE_EPS_TRACKING_HOLD_FRAMES, CarSpecificEventsSP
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
    assert (a.cause, a.feedbackCause, a.epsReason, a.authorityLimited, a.faultSelfClearing, a.seeds) == ("none", "none", 0, False, False, 0)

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
    assert not a.faultSelfClearing and a.seeds == 0

  def test_self_clearing_and_seeds(self):
    angle = angle_module()
    fb = SimpleNamespace(cause=angle.Cause.CALL_GAP, reason=12, seeds=7)
    car_state = SimpleNamespace(angle_eps=True, angle_fb=fb, angle_fault_self_clearing=True)
    cs_sp = car_state_sp()
    fill_angle_eps(cs_sp.zoompilot.angleEps, car_state, SimpleNamespace(angle_sender=None))
    a = cs_sp.zoompilot.angleEps
    assert a.faultSelfClearing and a.seeds == 7 and a.feedbackCause == "callGap"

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
    assert hasattr(CI.CS.angle_fb, "seeds") and a.seeds == 0  # no TBAR page yet
    CI.CS.angle_fb.seeds = 3
    CI.CS.angle_fault_self_clearing = True
    fill_angle_eps(cs_sp.zoompilot.angleEps, CI.CS, CI.CC)
    assert cs_sp.zoompilot.angleEps.seeds == 3 and cs_sp.zoompilot.angleEps.faultSelfClearing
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


def drive(car_events, cs_sp, steps):
  """steps: (cause, feedbackCause, frames). The zoompilot event names raised on each frame."""
  out = []
  for cause, feedback_cause, frames in steps:
    cs_sp.zoompilot.angleEps.cause = cause
    cs_sp.zoompilot.angleEps.feedbackCause = feedback_cause
    for _ in range(frames):
      out.append(set(car_events.update(structs.CarState(), Events(), cs_sp).zp.names))
  return out


def stuck_output(trips, steering=150, blocked=100, rearm=100):
  """The sender as angle.py runs it against an output that stays stuck: DRIVE for 1.5 s until the
  tracking monitor trips, TRACKING through the 1 s block and the re-arm, DRIVE again."""
  steps = []
  for _ in range(trips):
    steps += [("none", "none", steering), ("tracking", "none", blocked + rearm)]
  return steps


class TestTrackingEvent:
  def test_one_trip_is_one_alert(self):
    frames = drive(mazda_events(), car_state_sp(), stuck_output(1) + [("none", "none", 1000)])
    on = [EventNameZP.angleEpsTracking in f for f in frames]
    first = on.index(True)
    assert first == 150
    # held for the hold time from the trip, then gone; one rising edge
    assert sum(on) == ANGLE_EPS_TRACKING_HOLD_FRAMES
    assert sum(1 for a, b in pairwise(on) if b and not a) == 1

  def test_a_stuck_output_is_one_alert_not_a_flicker(self):
    frames = drive(mazda_events(), car_state_sp(), stuck_output(6))
    on = [EventNameZP.angleEpsTracking in f for f in frames]
    first = on.index(True)
    assert all(on[first:]), "the alert dropped between trips"

  def test_trips_far_apart_are_separate_alerts(self):
    steps = stuck_output(1) + [("none", "none", 1500)] + stuck_output(1)
    on = [EventNameZP.angleEpsTracking in f for f in drive(mazda_events(), car_state_sp(), steps)]
    assert sum(1 for a, b in pairwise(on) if b and not a) == 2

  def test_feedback_tracking_is_not_a_trip(self):
    # the trip is the sender's: the feedback never names it
    frames = drive(mazda_events(), car_state_sp(), [("none", "tracking", 1000)])
    assert not any(EventNameZP.angleEpsTracking in f for f in frames)


class TestNotSteeringEvent:
  @pytest.mark.parametrize("cause", ["pandaRefused", "notRunning", "targetClamp"])
  def test_three_drops_in_ten_seconds(self, cause):
    steps = [("none", "none", 100), (cause, "none", 100)] * 3 + [("none", "none", 100)]
    frames = drive(mazda_events(), car_state_sp(), steps)
    on = [EventNameZP.angleEpsNotSteering in f for f in frames]
    assert not any(on[:500]) and on[500]
    # held until the window passes with no drop, then gone
    assert all(on[500:])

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


class TestStateFaultAndCallGap:
  def test_state_fault_once_per_occurrence(self):
    steps = [("none", "none", 10), ("stateFault", "stateFault", 3), ("refPending", "refPending", 100),
             ("none", "none", 100), ("stateFault", "stateFault", 2)]
    on = [EventNameZP.angleEpsStateFault in f for f in drive(mazda_events(), car_state_sp(), steps)]
    assert sum(on) == 2 and on[10] and on[213]

  def test_call_gap_is_logged_only(self):
    steps = [("none", "none", 10), ("callGap", "callGap", 3), ("noTelemetry", "noTelemetry", 50)] * 5
    assert not any(drive(mazda_events(), car_state_sp(), steps))


class TestPermanentCauses:
  @pytest.mark.parametrize("cause,event", [("buildOld", EventNameZP.angleEpsBuildOld), ("buildNew", EventNameZP.angleEpsBuildNew),
                                           ("calUnknown", EventNameZP.angleEpsCalUnknown), ("calInvalid", EventNameZP.angleEpsCalInvalid),
                                           ("protocol", EventNameZP.angleEpsProtocol)])
  def test_raised_while_the_cause_holds(self, cause, event):
    frames = drive(mazda_events(), car_state_sp(), [("none", cause, 300)])
    assert all(f == {event} for f in frames)

  @pytest.mark.parametrize("event", [EventNameZP.angleEpsBuildOld, EventNameZP.angleEpsBuildNew, EventNameZP.angleEpsCalUnknown,
                                     EventNameZP.angleEpsCalInvalid, EventNameZP.angleEpsProtocol])
  def test_permanent_and_over_steer_unavailable(self, event):
    from openpilot.selfdrive.selfdrived.events import EVENTS, ET
    alert = EVENTS_ZP[event][ET.PERMANENT]
    assert alert.priority > EVENTS[EventName.steerUnavailable][ET.PERMANENT].priority
    assert alert.priority > EVENTS[EventName.steerUnavailable][ET.NO_ENTRY].priority

  def test_the_carstate_makes_them_steer_faults(self):
    """steerUnavailable (no entry, disable) comes from steerFaultPermanent: the car side sets it for each."""
    angle = angle_module()
    fb = angle.AngleFeedback()
    fb.bad_build, fb.build_bad = angle.BUILD_IDS[0] - 1, True
    assert fb.cause == angle.Cause.BUILD_OLD and fb.permanent_fault
    fb.bad_build = angle.BUILD_IDS[-1] + 1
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

  def test_texts_are_distinct(self):
    from openpilot.selfdrive.selfdrived.events import ET
    texts = [(EVENTS_ZP[e][ET.PERMANENT].alert_text_1, EVENTS_ZP[e][ET.PERMANENT].alert_text_2) for e in
             (EventNameZP.angleEpsBuildOld, EventNameZP.angleEpsBuildNew, EventNameZP.angleEpsCalUnknown,
              EventNameZP.angleEpsCalInvalid, EventNameZP.angleEpsProtocol, EventNameZP.angleEpsRestartRequired)]
    assert len({t[0] for t in texts}) == len(texts)


@pytest.mark.parametrize("event", [EventNameZP.angleEpsTracking, EventNameZP.angleEpsNotSteering, EventNameZP.angleEpsStateFault,
                                   EventNameZP.angleEpsBuildOld, EventNameZP.angleEpsBuildNew, EventNameZP.angleEpsCalUnknown,
                                   EventNameZP.angleEpsCalInvalid, EventNameZP.angleEpsProtocol])
def test_every_angle_event_has_an_alert(event):
  assert EVENTS_ZP[event]


def test_torque_mazda_raises_none():
  steps = stuck_output(4) + [("none", "buildOld", 10), ("none", "calInvalid", 10), ("none", "protocol", 10), ("stateFault", "stateFault", 2)] + \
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

  def test_reference_check_is_alerted(self, monkeypatch):
    """The reference check refusing (REF_CHECK, indefinite): never silent from the car-specific swap, and the restart
    alert after 5 s."""
    recs, frames = self._faulted(monkeypatch, lambda st: [("x", 1200, True, lambda i: 0., None)],
                                 sim_setup=lambda sim: setattr(sim, "theta_offset", 2.))
    faulted = [i for i, r in enumerate(recs) if r["fault_temp"]]
    assert faulted
    # every fault frame the full alert, from the first, though it rose in upstream's silent window (the first 1.5 s)
    assert faulted[0] * 0.01 < 1.5
    assert all(TEMP in frames[i][1] and TEMP_SILENT not in frames[i][1] and not frames[i][4] for i in faulted)
    assert any(EventNameZP.angleEpsRestartRequired in f[3] for f in frames)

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
    # the wait is there and the sender names it (the stock gate's silence, then the re-arm)
    assert 3.0 <= (steer - i03) * 0.01 <= 4.0
    assert {"noTelemetry", "refPending"} <= {frames[i][0] for i in range(i03, steer)}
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
    events, events_sp = self.events(True, steer_control_type)
    assert events.has(EventName.steerUnavailable)
    assert events_sp.zp.has(EventNameZP.angleEpsFlashLocked)
    assert EventNameZP.angleEpsFlashLocked in EVENTS_ZP

  def test_unlocked_adds_nothing(self):
    events, events_sp = self.events(False)
    assert not events.has(EventName.steerUnavailable)
    assert not events_sp.zp.has(EventNameZP.angleEpsFlashLocked)


def test_the_car_setup_reads_the_trial_switches():
  # the angle EPS's two A/B params go to the car code at fingerprint (opendbc: MazdaFlagsSP.ANGLE_*), the plan lead declared
  # on and the low-speed hold off, changed offroad only
  import os
  from openpilot.common.basedir import BASEDIR
  from openpilot.sunnypilot.selfdrive.car.interfaces import initialize_params
  from openpilot.sunnypilot.sunnylink.athena.sunnylinkd import OFFROAD_ONLY_PARAMS

  class P:
    def get(self, k, return_default=False):
      return {"MazdaEpsAnglePlanLead": False, "MazdaEpsAngleLowSpeedHold": True, "MazdaEpsAngleRollBoost": True}.get(k)
  got = initialize_params(P())
  assert {"MazdaEpsAnglePlanLead": False} in got and {"MazdaEpsAngleLowSpeedHold": True} in got and {"MazdaEpsAngleRollBoost": True} in got
  with open(os.path.join(BASEDIR, "openpilot", "common", "params_keys.h")) as f:
    keys = f.read()
  # (the swing package: the roll term and the speed band's lead both off; the lead is lagd's, read there, not by the car
  # code). Trial switches are not in the sunnylink backup set (no BACKUP flag: backups/manager.py saves and restores only
  # keys that carry it), so a trial setting cannot come back with a restore. The key table is read as text: the params
  # library is not built in every checkout this runs in
  for k, default in (("MazdaEpsAnglePlanLead", "1"), ("MazdaEpsAngleLowSpeedHold", "0"), ("MazdaEpsAngleRollBoost", "0"),
                     ("MazdaEpsAngleSpeedLead", "0")):
    assert f'{{"{k}", {{PERSISTENT, BOOL, "{default}"}}}}' in keys and k in OFFROAD_ONLY_PARAMS
  assert '{"MazdaEpsAngleMode", {PERSISTENT | BACKUP, BOOL, "1"}}' in keys
