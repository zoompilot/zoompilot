"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""


from openpilot.cereal import custom, log
from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.mads.state import StateMachine, SOFT_DISABLE_TIME
from openpilot.selfdrive.selfdrived.events import ET, NormalPermanentAlert, Events
from openpilot.selfdrive.selfdrived.state import StateMachine as SelfdriveStateMachine
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP, EVENTS_SP
from openpilot.common.test import OpenpilotTestCase

State = custom.ModularAssistiveDrivingSystem.ModularAssistiveDrivingSystemState
EventNameSP = custom.OnroadEventSP.EventName
EventNameZP = custom.OnroadEventZP.EventName
EventName = log.OnroadEvent.EventName

# The event types that maintain the current state
MAINTAIN_STATES = {State.enabled: (None,), State.disabled: (None,), State.softDisabling: (ET.SOFT_DISABLE,),
                   State.paused: (None,), State.overriding: (ET.OVERRIDE_LATERAL,)}
ALL_STATES = (State.schema.enumerants.values())
# The event types checked in DISABLED section of state machine
ENABLE_EVENT_TYPES = (ET.ENABLE, ET.OVERRIDE_LATERAL)


# make_event borrows the lkasEnable slot in the shared mapping; restore it so later tests in
# the session see the real event again
LKAS_ENABLE_EVENT = EVENTS_SP[0]


def make_event(event_types):
  event = {}
  for ev in event_types:
    event[ev] = NormalPermanentAlert("alert")
  EVENTS_SP[0] = event  # type: ignore[assignment] # ty: ignore[invalid-assignment]
  return 0


class MockMADS:
  def __init__(self, mocker):
    self.selfdrive = mocker.MagicMock()
    self.selfdrive.state_machine = mocker.MagicMock()
    self.selfdrive.events = Events()
    self.selfdrive.events_sp = EventsSP()
    self.selfdrive.model_events.startup.starting = False
    self.selfdrive.big_model_loading = False
    self.button_owns_lateral = False


class TestMADSStateMachine(OpenpilotTestCase):
  def setup_method(self):
    mocker = self._fixture("mocker")
    self.mads = MockMADS(mocker)
    self.state_machine = StateMachine(self.mads)
    self.events = self.mads.selfdrive.events
    self.events_sp = self.mads.selfdrive.events_sp
    self.mads.selfdrive.state_machine.soft_disable_timer = int(SOFT_DISABLE_TIME / DT_CTRL)

  def teardown_method(self):
    EVENTS_SP[0] = LKAS_ENABLE_EVENT

  def clear_events(self):
    self.events.clear()
    self.events_sp.clear()

  def test_a_suspect_steering_law_ends_nothing_and_lets_nothing_in(self):
    # the angle EPS V6 suspects its own law and goes on steering: MADS stays on while it is on, and does not come on again
    for state in (State.enabled, State.overriding):
      for warning in (EventNameZP.angleEpsLawSuspect, EventNameZP.angleEpsLawSuspectHeld, EventNameZP.angleEpsLawSuspectHolding):
        self.clear_events()
        self.events_sp.zp.add(warning)
        self.events_sp.zp.add(EventNameZP.angleEpsLawSuspectRestart)
        if state == State.overriding:
          self.events_sp.add(make_event([ET.OVERRIDE_LATERAL]))
        self.state_machine.state = state
        assert self.state_machine.update() == (True, True) and self.state_machine.state == state
    for state in (State.disabled, State.paused):
      for blocked in (True, False):
        self.clear_events()
        self.events_sp.add(make_event([ET.ENABLE]))
        if blocked:
          self.events_sp.zp.add(EventNameZP.angleEpsLawSuspectRestart)
        self.state_machine.state = state
        assert self.state_machine.update()[1] is not blocked          # steering

  def test_a_brake_pause_does_not_come_back_with_a_suspect_law(self):
    # the silent resume on release is an engagement like any other
    for suspect in (True, False):
      self.clear_events()
      self.events_sp.add(EventNameSP.silentLkasEnable)
      if suspect:
        self.events_sp.zp.add(EventNameZP.angleEpsLawSuspectRestart)
      self.state_machine.state = State.paused
      assert self.state_machine.update()[1] is not suspect

  def test_a_suspect_steering_law_keeps_cruise_out_too(self):
    from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EngagementEvents
    for blocked in (True, False):
      self.clear_events()
      self.events_sp.add(make_event([]))
      self.events.add(EventName.pcmEnable)
      if blocked:
        self.events_sp.zp.add(EventNameZP.angleEpsLawSuspectRestart)
      machine = SelfdriveStateMachine()
      assert machine.update(EngagementEvents(self.events, self.events_sp))[0] is not blocked
      # and one that is on stays on
      machine = SelfdriveStateMachine()
      machine.state = log.SelfdriveState.OpenpilotState.enabled
      self.events.clear()
      assert machine.update(EngagementEvents(self.events, self.events_sp)) == (True, True)

  def test_immediate_disable(self):
    for state in ALL_STATES:
      for et in MAINTAIN_STATES[state]:
        self.events_sp.add(make_event([et, ET.IMMEDIATE_DISABLE]))
        self.state_machine.state = state
        self.state_machine.update()
        assert State.disabled == self.state_machine.state
        self.clear_events()

  def test_user_disable(self):
    for state in ALL_STATES:
      for et in MAINTAIN_STATES[state]:
        self.events_sp.add(make_event([et, ET.USER_DISABLE]))
        self.state_machine.state = state
        self.state_machine.update()
        assert State.disabled == self.state_machine.state
        self.clear_events()

  def test_user_disable_to_paused(self):
    paused_events = (EventNameSP.silentLkasDisable, )
    for state in ALL_STATES:
      for et in MAINTAIN_STATES[state]:
        self.events_sp.add(make_event([et, ET.USER_DISABLE]))
        for en in paused_events:
          self.events_sp.add(en)
          self.state_machine.state = state
          self.state_machine.update()
          final_state = State.paused if self.events_sp.has(en) and state != State.disabled else State.disabled
          assert self.state_machine.state == final_state
          self.clear_events()

  def test_soft_disable(self):
    for state in ALL_STATES:
      for et in MAINTAIN_STATES[state]:
        self.events_sp.add(make_event([et, ET.SOFT_DISABLE]))
        self.state_machine.state = state
        self.state_machine.update()
        assert self.state_machine.state == State.disabled if state == State.disabled else State.softDisabling
        self.clear_events()

  def test_soft_disable_timer(self):
    self.state_machine.state = State.enabled
    self.events_sp.add(make_event([ET.SOFT_DISABLE]))
    self.state_machine.update()
    for _ in range(int(SOFT_DISABLE_TIME / DT_CTRL)):
      assert self.state_machine.state == State.softDisabling
      self.mads.selfdrive.state_machine.soft_disable_timer -= 1
      self.state_machine.update()

    assert self.state_machine.state == State.disabled
    self.clear_events()

  def test_no_entry(self):
    for et in ENABLE_EVENT_TYPES:
      self.events_sp.add(make_event([ET.NO_ENTRY, et]))
      self.state_machine.update()
      assert self.state_machine.state == State.disabled
      self.clear_events()

  def test_no_entry_paused(self):
    self.state_machine.state = State.paused
    self.events_sp.add(make_event([ET.NO_ENTRY]))
    self.state_machine.update()
    assert self.state_machine.state == State.paused
    self.clear_events()

  def test_big_model_loading_pauses_except_for_modelds_first_load(self):
    # a chestnut's load or a jetlink swap waits in paused; modeld's first load on every boot is refused,
    # as the commIssue it stands in for was
    for starting, chestnut_loading, expected in ((False, False, State.paused), (True, False, State.disabled),
                                                 (True, True, State.paused)):
      self.mads.selfdrive.model_events.startup.starting = starting
      self.mads.selfdrive.big_model_loading = chestnut_loading
      self.state_machine.state = State.disabled
      self.events.add(EventName.bigModelLoading)
      self.events_sp.add(make_event([ET.ENABLE]))
      self.state_machine.update()
      assert self.state_machine.state == expected
      self.clear_events()

  def test_override_lateral(self):
    self.state_machine.state = State.enabled
    self.events_sp.add(make_event([ET.OVERRIDE_LATERAL]))
    self.state_machine.update()
    assert self.state_machine.state == State.overriding
    self.clear_events()

  def test_paused_to_enabled(self):
    self.state_machine.state = State.paused
    self.events_sp.add(make_event([ET.ENABLE]))
    self.state_machine.update()
    assert self.state_machine.state == State.enabled
    self.clear_events()

  def test_explicit_lkas_enable_alert_while_selfdrive_enabled(self):
    # a declared MADS button (Mazda TJA) owning lateral: the explicit enable still chimes
    self.mads.button_owns_lateral = True
    self.mads.selfdrive.enabled = True
    self.mads.selfdrive.state_machine.current_alert_types = []
    self.events_sp.add(EventNameSP.lkasEnable)

    self.state_machine.update()

    assert self.state_machine.state == State.enabled
    assert ET.ENABLE in self.mads.selfdrive.state_machine.current_alert_types

  def test_lkas_enable_stays_silent_while_selfdrive_enabled_on_every_other_car(self):
    # upstream's rule for toyota, hyundai and the rest: no enable alert while already enabled
    self.mads.selfdrive.enabled = True
    self.mads.selfdrive.state_machine.current_alert_types = []
    self.events_sp.add(EventNameSP.lkasEnable)

    self.state_machine.update()

    assert self.state_machine.state == State.enabled
    assert ET.ENABLE not in self.mads.selfdrive.state_machine.current_alert_types

  def test_silent_lkas_enable_remains_silent_while_selfdrive_enabled(self):
    self.mads.button_owns_lateral = True
    self.mads.selfdrive.enabled = True
    self.mads.selfdrive.state_machine.current_alert_types = []
    self.events_sp.add(EventNameSP.lkasEnable)
    self.events_sp.add(EventNameSP.silentLkasEnable)

    self.state_machine.update()

    assert self.state_machine.state == State.enabled
    assert ET.ENABLE not in self.mads.selfdrive.state_machine.current_alert_types

  def test_maintain_states(self):
    for state in ALL_STATES:
      for et in MAINTAIN_STATES[state]:
        self.state_machine.state = state
        self.events_sp.add(make_event([et]))
        self.state_machine.update()
        assert self.state_machine.state == state
        self.clear_events()


class TestStockLkasOffLateralOnly(OpenpilotTestCase):
  """Mazda's stockLkasOff: the selfdrive engages while the MADS machine alone holds lateral."""

  def setup_method(self):
    mocker = self._fixture("mocker")
    self.mads = MockMADS(mocker)
    self.mads_machine = StateMachine(self.mads)
    self.events = self.mads.selfdrive.events
    self.events_sp = self.mads.selfdrive.events_sp

  def test_lka_off_engages_selfdrive_but_not_lateral(self):
    self.events.add(EventName.pcmEnable)
    self.events_sp.zp.add(EventNameZP.stockLkasOff)
    enabled, _ = SelfdriveStateMachine().update(self.events)
    assert enabled
    enabled, active = self.mads_machine.update()
    assert self.mads_machine.state == State.paused
    assert enabled and not active

  def test_lka_off_alone_never_disables(self):
    for state in (State.enabled, State.paused):
      self.mads_machine.state = state
      self.events_sp.zp.add(EventNameZP.stockLkasOff)
      self.mads_machine.update()
      assert self.mads_machine.state == state
      self.events_sp.clear()
