"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A SET/RES press before openpilot owns the stock ECU it stands in for is answered by an alert
in the shape of upstream's no-entry conditions, keyed on the published state, whatever
selfdrived and MADS are doing. Route 0000021b (2026-09-11): three minutes of presses under
parkToTakeOver with lateral off, nothing shown.
"""
import pytest

from openpilot.cereal import custom, log, messaging
from opendbc.car import DT_CTRL, structs
from openpilot.selfdrive.selfdrived.alertmanager import AlertManager
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.sunnypilot.selfdrive.car.car_specific import CarSpecificEventsSP
from openpilot.sunnypilot.selfdrive.car.stock_ecu_handback import FAILED_KEY
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP
from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EVENTS_ZP, EngagementEvents
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import ET, AudibleAlert

EventName = log.OnroadEvent.EventName
EventNameSP = custom.OnroadEventSP.EventName
EventNameZP = custom.OnroadEventZP.EventName
ButtonType = structs.CarState.ButtonEvent.Type


def _car_events(brand: str = 'mazda', **params) -> CarSpecificEventsSP:
  CP = structs.CarParams()
  CP.brand = brand
  return CarSpecificEventsSP(CP, structs.CarParamsSP(), FakeParams(**params))


def _update(car_events: CarSpecificEventsSP, state: str, button=None, pressed: bool = True, standstill: bool = False,
            race_read: str = "none"):
  CS = structs.CarState()
  CS.standstill = standstill
  if button is not None:
    CS.buttonEvents = [structs.CarState.ButtonEvent(type=button, pressed=pressed)]
  CS_SP = messaging.new_message('carStateSP').carStateSP
  CS_SP.zoompilot.stockEcu = state
  CS_SP.zoompilot.raceRead = race_read
  return car_events.update(CS, Events(), CS_SP)


def _events_for(state: str, button=ButtonType.accelCruise, pressed: bool = True, brand: str = 'mazda'):
  return _update(_car_events(brand), state, button, pressed)


def _car_state_sp(state: str):
  CS_SP = messaging.new_message('carStateSP').carStateSP
  CS_SP.zoompilot.stockEcu = state
  return CS_SP


def _lines(event) -> dict[str, str]:
  """An event's own line per alert type (the title of a disable or a no-entry is upstream's)."""
  return {et: alert.alert_text_2 for et, alert in EVENTS_ZP[event].items()}


def _shown(events_sp, state: str) -> list[str]:
  """Alert types a disabled selfdrived would create from these events."""
  machine = StateMachine()
  machine.update(Events())
  args = [structs.CarParams(), structs.CarState(), {'carStateSP': _car_state_sp(state)}, False, 0, None]
  return [a.alert_type for a in events_sp.create_alerts(machine.current_alert_types, args)]


def _alert(state: str, standstill: bool):
  CS = structs.CarState()
  CS.standstill = standstill
  alert = EVENTS_ZP[EventNameZP.stockEcuNotReady][ET.PERMANENT](structs.CarParams(), CS, {'carStateSP': _car_state_sp(state)}, False, 0, None)
  return alert, {alert.alert_text_1, alert.alert_text_2}  # mici swaps the two lines


class TestStockEcuNotReady:
  @pytest.mark.parametrize("state", ["starting", "parkToTakeOver", "stockCruiseOn", "restoring", "failed"])
  def test_a_set_press_before_ownership_raises_it(self, state):
    assert _events_for(state).zp.has(EventNameZP.stockEcuNotReady)

  @pytest.mark.parametrize("state", ["notNeeded", "ready", "restored"])
  def test_an_owned_or_stock_body_engages_without_comment(self, state):
    assert not _events_for(state).zp.has(EventNameZP.stockEcuNotReady)

  def test_only_set_and_resume_presses_count(self):
    assert not _events_for("parkToTakeOver", button=ButtonType.mainCruise).zp.has(EventNameZP.stockEcuNotReady)
    assert not _events_for("parkToTakeOver", button=ButtonType.cancel).zp.has(EventNameZP.stockEcuNotReady)
    assert _events_for("parkToTakeOver", button=ButtonType.resumeCruise).zp.has(EventNameZP.stockEcuNotReady)
    assert not _events_for("parkToTakeOver", pressed=False).zp.has(EventNameZP.stockEcuNotReady)

  def test_brand_independent(self):
    assert _events_for("starting", brand='honda').zp.has(EventNameZP.stockEcuNotReady)

  def test_shows_with_nothing_engaged(self):
    # selfdrived disabled, MADS not active: the state a driver presses SET in before the
    # takeover, and the one the *AlertOnly WARNING convention never reaches
    assert _shown(_events_for("parkToTakeOver"), "parkToTakeOver") == ["stockEcuNotReady/permanent"]

  def test_the_no_entry_shape(self):
    alert, _ = _alert("parkToTakeOver", standstill=False)
    assert alert.audible_alert == AudibleAlert.refuse
    assert alert.duration == int(3. / DT_CTRL)  # frames

  @pytest.mark.parametrize("state, standstill, expected", [
    ("starting", True, {"Longitudinal Enabling", "Stay stopped"}),
    ("starting", False, {"Longitudinal Not Ready", "Stop to enable"}),  # the takeover needs a stop
    ("parkToTakeOver", False, {"Longitudinal Not Ready", "Stop to enable"}),
    ("stockCruiseOn", False, {"Longitudinal Not Ready", "Turn off cruise"}),
    ("restoring", False, {"Longitudinal Disabling", "Wait a few seconds"}),
    ("failed", True, {"Longitudinal Failed", "Restart the car"}),
  ])
  def test_text_names_what_the_driver_has_to_do(self, state, standstill, expected):
    assert _alert(state, standstill)[1] == expected


class TestStockEcuUnprompted:
  """Two alerts need no press: stopped with the takeover still starting (waiting helps; route
  0000021b pulled away 5 s short of it), and the edge into ready."""

  def test_stopped_and_starting_shows_the_line_every_frame(self):
    car_events = _car_events()
    for _ in range(3):
      events_sp = _update(car_events, "starting", standstill=True)
      assert events_sp.zp.has(EventNameZP.stockEcuInitializing)
      assert not events_sp.zp.has(EventNameZP.stockEcuNotReady)  # no press, no press alert

  def test_moving_clears_it(self):
    car_events = _car_events()
    assert _update(car_events, "starting", standstill=True).zp.has(EventNameZP.stockEcuInitializing)
    assert not _update(car_events, "starting", standstill=False).zp.has(EventNameZP.stockEcuInitializing)

  @pytest.mark.parametrize("state", ["notNeeded", "parkToTakeOver", "stockCruiseOn", "ready", "restoring", "restored", "failed", "handedBack"])
  def test_only_the_starting_state(self, state):
    assert not _update(_car_events(), state, standstill=True).zp.has(EventNameZP.stockEcuInitializing)

  def test_ready_edge_fires_once(self):
    car_events = _car_events()
    assert not _update(car_events, "starting", standstill=True).zp.has(EventNameZP.stockEcuReady)
    assert _update(car_events, "ready").zp.has(EventNameZP.stockEcuReady)
    assert not _update(car_events, "ready").zp.has(EventNameZP.stockEcuReady)
    # a returned radar (accFaulted) and a fresh ownership: told again
    _update(car_events, "starting")
    assert _update(car_events, "ready").zp.has(EventNameZP.stockEcuReady)

  def test_longitudinal_handed_back_is_told_once_and_asks_nothing(self):
    # the radar race taken off the car mid-drive (race_trial.py): one line, then SET engages the car's cruise as ever
    car_events = _car_events()
    _update(car_events, "notNeeded")
    assert _update(car_events, "handedBack").zp.has(EventNameZP.raceOff)
    events = _update(car_events, "handedBack", button=ButtonType.setCruise)
    assert not events.zp.has(EventNameZP.raceOff) and not events.zp.has(EventNameZP.stockEcuNotReady)

  def test_longitudinal_handed_back_disengages_with_its_own_words(self):
    machine = StateMachine()
    machine.state = log.SelfdriveState.OpenpilotState.enabled
    events_sp = EventsSP()
    events_sp.zp.add(EventNameZP.raceOff)
    enabled, _ = machine.update(EngagementEvents(Events(), events_sp))
    assert not enabled and ET.IMMEDIATE_DISABLE in machine.current_alert_types
    assert _lines(EventNameZP.raceOff) == {ET.IMMEDIATE_DISABLE: "Longitudinal Failed: Use Mazda Cruise", ET.PERMANENT: "Using Mazda cruise this drive"}

  @pytest.mark.parametrize("state, race_lost, cruise_fault, race_lost_event", [
    ("notNeeded", "radarTaken", False, True),    # a lost race: its own words
    ("handedBack", "frozen", False, False),      # the one that ended the trial: raceOff's
    ("notNeeded", "inhibit", True, False),       # the PCM's own inhibit is a cruise fault
    ("notNeeded", "none", True, False),          # and so is any other
  ])
  def test_a_lost_race_is_not_a_cruise_fault(self, state, race_lost, cruise_fault, race_lost_event):
    CS_SP = _car_state_sp(state)
    CS_SP.zoompilot.raceLost = race_lost
    events = Events()
    events.add(EventName.accFaulted)
    events_sp = _car_events().update(structs.CarState(), events, CS_SP)
    assert events.has(EventName.accFaulted) == cruise_fault
    assert events_sp.zp.has(EventNameZP.raceLost) == race_lost_event

  def test_a_lost_race_ends_and_refuses_engagement(self):
    events_sp = EventsSP()
    events_sp.zp.add(EventNameZP.raceLost)
    machine = StateMachine()
    machine.state = log.SelfdriveState.OpenpilotState.enabled
    assert machine.update(EngagementEvents(Events(), events_sp)) == (False, False)
    pressing = Events()
    pressing.add(EventName.buttonEnable)
    assert machine.update(EngagementEvents(pressing, events_sp)) == (False, False) and ET.NO_ENTRY in machine.current_alert_types
    assert machine.update(EngagementEvents(pressing, EventsSP()))[0]   # the race is back
    assert _lines(EventNameZP.raceLost) == {ET.IMMEDIATE_DISABLE: "Longitudinal Fault: Engage Again", ET.NO_ENTRY: "Longitudinal Fault"}

  def test_our_other_no_entries_do_not_refuse_engagement(self):
    events_sp = EventsSP()
    events_sp.zp.add(EventNameZP.stockLkasOff)
    assert events_sp.zp.contains(ET.NO_ENTRY) and not EngagementEvents(Events(), events_sp).contains(ET.NO_ENTRY)

  def test_boot_straight_into_ready_is_still_told(self):
    # first frame of a session already owned (comma restart onroad adopting a quiet radar)
    assert _update(_car_events(), "ready").zp.has(EventNameZP.stockEcuReady)

  def test_shape(self):
    initializing = EVENTS_ZP[EventNameZP.stockEcuInitializing][ET.PERMANENT](structs.CarParams(), structs.CarState(), {'carStateSP': _car_state_sp("starting")},
                                                                             False, 0, None)
    ready = EVENTS_ZP[EventNameZP.stockEcuReady][ET.PERMANENT]
    for alert in (initializing, ready):
      assert alert.audible_alert == AudibleAlert.none
    assert {initializing.alert_text_1, initializing.alert_text_2} == {"Longitudinal Enabling", "Stay stopped"}
    assert {ready.alert_text_1, ready.alert_text_2} == {"Longitudinal Ready", "Car's radar disabled"}
    assert ready.duration == int(2. / DT_CTRL)

  def test_both_show_with_nothing_engaged(self):
    car_events = _car_events()
    _update(car_events, "starting", standstill=True)
    assert _shown(_update(car_events, "starting", standstill=True), "starting") == ["stockEcuInitializing/permanent"]
    assert _shown(_update(car_events, "ready"), "ready") == ["stockEcuReady/permanent"]

  def test_before_selfdrived_initializes(self):
    # selfdrived runs the stock ECU block ahead of its init gate; the ready edge carries over
    car_events = _car_events()
    for state, standstill, expected in (("starting", True, True), ("starting", False, False), ("notNeeded", True, False)):
      CS = structs.CarState(standstill=standstill)
      events_sp = EventsSP()
      car_events.update_stock_ecu(CS, _car_state_sp(state), events_sp)
      assert events_sp.zp.has(EventNameZP.stockEcuInitializing) == expected
    car_events.update_stock_ecu(structs.CarState(), _car_state_sp("ready"), EventsSP())
    assert not _update(car_events, "ready").zp.has(EventNameZP.stockEcuReady)  # told once, pre-init

  def test_not_covered_by_the_boot_banners(self):
    # startup (LOWER, frame 0) and the big model banner (LOW, raised later) both lose to it
    machine = StateMachine()
    machine.update(Events())
    sm = {'carStateSP': _car_state_sp("starting"), 'modelDataV2SP': messaging.new_message('modelDataV2SP').modelDataV2SP}
    args = [structs.CarParams(), structs.CarState(), sm, False, 0, None]
    startup, initializing, big_model = Events(), EventsSP(), EventsSP()
    startup.add(EventName.startup)
    initializing.zp.add(EventNameZP.stockEcuInitializing)
    big_model.add(EventNameSP.bigModelReady)
    AM = AlertManager()
    for frame, events in enumerate((startup, initializing, big_model)):
      AM.add_many(frame, events.create_alerts(machine.current_alert_types, args))
    AM.process_alerts(2, set())
    assert AM.current_alert.alert_type == "stockEcuInitializing/permanent"


class TestStockCruiseFailed:
  """A stop that went ahead on a failed hand-back leaves stock cruise blocked until ignition:
  the next session says so for as long as it runs."""

  def test_raised_every_frame_of_the_next_session(self):
    car_events = _car_events(**{FAILED_KEY: True})
    for state in ("notNeeded", "notNeeded", "starting"):
      assert _update(car_events, state).zp.has(EventNameZP.stockCruiseFailed)

  def test_not_without_the_flag(self):
    assert not _update(_car_events(), "notNeeded").zp.has(EventNameZP.stockCruiseFailed)

  def test_shape(self):
    alert = EVENTS_ZP[EventNameZP.stockCruiseFailed][ET.PERMANENT]
    assert {alert.alert_text_1, alert.alert_text_2} == {"Stock Cruise Failed", "Restart the car"}
    assert alert.audible_alert == AudibleAlert.prompt

  def test_shows_with_nothing_engaged(self):
    events_sp = _update(_car_events(**{FAILED_KEY: True}), "notNeeded")
    assert _shown(events_sp, "notNeeded") == ["stockCruiseFailed/permanent"]


class TestRaceReadWording:
  """The radar race waiting for the panda to measure the PCM's read: the takeover's states, its own words."""

  @staticmethod
  def _alert(state: str, standstill: bool):
    CS = structs.CarState()
    CS.standstill = standstill
    CS_SP = _car_state_sp(state)
    CS_SP.zoompilot.raceRead = "waiting"
    alert = EVENTS_ZP[EventNameZP.stockEcuNotReady][ET.PERMANENT](structs.CarParams(), CS, {'carStateSP': CS_SP}, False, 0, None)
    return {alert.alert_text_1, alert.alert_text_2}

  @pytest.mark.parametrize("state, standstill, expected", [
    ("starting", True, {"Calibrating Radar", "Stay stopped"}),
    ("starting", False, {"Radar Not Ready", "Stop to calibrate"}),
    ("parkToTakeOver", False, {"Radar Not Ready", "Stop to calibrate"}),
    ("stockCruiseOn", False, {"Radar Not Ready", "Turn off cruise"}),
  ])
  def test_a_press_names_the_race(self, state, standstill, expected):
    assert self._alert(state, standstill) == expected

  def test_stopped_and_measuring_shows_the_races_line(self):
    car_events = _car_events()
    for _ in range(3):
      assert _update(car_events, "starting", standstill=True, race_read="waiting").zp.has(EventNameZP.stockEcuInitializing)
    for race_read, expected in (("waiting", {"Calibrating Radar", "Stay stopped"}), ("none", {"Longitudinal Enabling", "Stay stopped"})):
      CS_SP = _car_state_sp("starting")
      CS_SP.zoompilot.raceRead = race_read
      alert = EVENTS_ZP[EventNameZP.stockEcuInitializing][ET.PERMANENT](structs.CarParams(), structs.CarState(), {'carStateSP': CS_SP}, False, 0, None)
      assert {alert.alert_text_1, alert.alert_text_2} == expected

  def test_no_banner_while_only_the_pandas_first_word_is_missing(self):
    # a drive with a stored read, 12-30: "Calibrating Radar" for up to a second on 22 of 35 starts, with nothing to wait for
    assert not _update(_car_events(), "starting", standstill=True, race_read="linking").zp.has(EventNameZP.stockEcuInitializing)

  def test_one_line_when_the_measurement_lands(self):
    car_events = _car_events()
    _update(car_events, "starting", standstill=True, race_read="waiting")
    events_sp = _update(car_events, "notNeeded", standstill=True, race_read="measured")
    assert events_sp.zp.has(EventNameZP.raceReadReady)
    assert not events_sp.zp.has(EventNameZP.stockEcuReady)
    assert not _update(car_events, "notNeeded", standstill=True, race_read="measured").zp.has(EventNameZP.raceReadReady)
    alert = EVENTS_ZP[EventNameZP.raceReadReady][ET.PERMANENT]
    assert {alert.alert_text_1, alert.alert_text_2} == {"Radar Ready", "Calibrated"}

  def test_no_line_on_a_drive_that_never_waited(self):
    # a later drive measures silently; a wait that ends without a measurement says nothing either
    car_events = _car_events()
    assert not _update(car_events, "notNeeded", race_read="measured").zp.has(EventNameZP.raceReadReady)
    car_events = _car_events()
    _update(car_events, "starting", standstill=True, race_read="waiting")
    assert not _update(car_events, "notNeeded", standstill=True, race_read="none").zp.has(EventNameZP.raceReadReady)
