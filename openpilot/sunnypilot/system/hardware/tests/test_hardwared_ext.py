"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace
from unittest import mock

import pytest

from opendbc.car import structs
from opendbc.sunnypilot.car.stock_ecu import StockEcuState as ECU
from openpilot.cereal import custom, log
from openpilot.common.params import ParamKeyFlag
from openpilot.selfdrive.car.cruise import VCruiseHelper
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.sunnypilot.mads.tests.mads_harness import car_state, make_mads
from openpilot.sunnypilot.selfdrive.car.card_ext import CardExt
from openpilot.sunnypilot.selfdrive.car.stock_ecu_handback import HANDBACK_WAIT_T, REQUEST_KEY, RESULT_KEY, HandBackLock, StockEcuHandBackGate
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeClock, FakeControls, FakeParams, answer
from openpilot.sunnypilot.system.hardware import hardwared_ext
from openpilot.sunnypilot.system.hardware.hardwared_ext import ACCELERATOR_OFF_WAIT_T, HardwaredExt


def _ext(**values):
  params = FakeParams(**values)
  clock = FakeClock()
  ext = HardwaredExt(params, FakeControls(clock, params))
  ext.handback.now = clock
  return ext, params, clock


def _device(chestnut=False):
  return SimpleNamespace(chestnutPresent=chestnut)


class TestOnroadCycle:
  def test_clears_onroad_transition_params(self):
    params = FakeParams()
    HardwaredExt(params, FakeControls(FakeClock())).prepare_onroad_entry()
    assert params.cleared == [ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION]

  def test_nothing_requested(self):
    ext, params, _ = _ext()
    assert not ext.update(started=True)
    assert params.get(REQUEST_KEY) is None

  def test_offroad_cycle_needs_no_handback(self):
    ext, params, _ = _ext(OnroadCycleRequested=True)
    assert ext.update(started=False)
    assert not params.get_bool("OnroadCycleRequested")
    assert params.get(REQUEST_KEY) is None
    assert params.cleared == [ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION]

  def test_onroad_cycle_waits_for_the_handback(self):
    ext, params, _ = _ext(OnroadCycleRequested=True)
    assert not ext.update(started=True)
    assert params.get(REQUEST_KEY) == {"id": 1}
    assert params.get_bool("OnroadCycleRequested")  # still pending, not consumed
    assert not ext.update(started=True)
    answer(params, "restored")
    assert ext.update(started=True)
    assert not params.get_bool("OnroadCycleRequested")
    assert params.cleared == [ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION]

  def test_onroad_cycle_gives_up_waiting_with_no_card(self):
    ext, params, clock = _ext(OnroadCycleRequested=True)
    assert not ext.update(started=True)
    clock.t = HANDBACK_WAIT_T + 1
    assert ext.update(started=True)
    assert not params.get_bool("OnroadCycleRequested")

  def test_failed_handback_does_not_hold_the_cycle(self):
    # a cycle has no cancel control, so like a reboot it proceeds on any answer
    ext, params, _ = _ext(OnroadCycleRequested=True)
    ext.update(started=True)
    answer(params, "failed")
    assert ext.update(started=True)
    assert not params.get_bool("OnroadCycleRequested")


class TestForcedOffroad:
  def test_request_is_applied_at_once_when_offroad(self):
    ext, params, _ = _ext(OffroadModeRequested=True)
    assert not ext.update(started=False)  # not a cycle
    assert params.get_bool("OffroadMode")
    assert params.get_bool("OffroadModeRequested")  # the preference stays; it is the state

  def test_entering_waits_for_the_handback_when_onroad(self):
    ext, params, _ = _ext(OffroadModeRequested=True)
    assert not ext.update(started=True)
    assert not params.get_bool("OffroadMode")
    assert params.get(REQUEST_KEY) == {"id": 1}
    answer(params, "restored")
    assert not ext.update(started=True)
    assert params.get_bool("OffroadMode")
    assert params.cleared == []

  def test_entering_holds_on_a_failed_handback(self):
    # the radar never came back: stopping now leaves the camera without radar frames, so the
    # request stays open and visible; the user withdraws it or a late recovery completes it
    ext, params, clock = _ext(OffroadModeRequested=True)
    ext.update(started=True)
    answer(params, "failed")
    clock.t = HANDBACK_WAIT_T * 2
    for _ in range(5):
      assert not ext.update(started=True)
    assert ext.handback.failed and not params.get_bool("OffroadMode")
    answer(params, "restored")
    ext.update(started=True)
    assert params.get_bool("OffroadMode")

  def test_withdrawn_request_resets_the_wait(self):
    ext, params, _ = _ext(OffroadModeRequested=True)
    ext.update(started=True)
    params.put_bool("OffroadModeRequested", False)
    ext.update(started=True)
    assert not ext.handback.pending
    assert params.get(REQUEST_KEY) is None
    assert not params.get_bool("OffroadMode")

  def test_exit_clears_the_old_session_before_pandad_sees_ignition(self):
    # nothing cleared CarParams / ControlsReady while the device sat forced offroad with the
    # ignition on: pandad would apply the old safety and open the relay seconds before controls
    ext, params, _ = _ext(OffroadMode=True, OffroadModeRequested=False)
    assert not ext.update(started=False, ignition=True)
    assert params.cleared == [ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION]
    assert not params.get_bool("OffroadMode")
    assert params.get(REQUEST_KEY) is None  # no hand-back on the way out: nothing was taken over

  def test_exit_while_parked_keeps_the_onroad_cleared_params(self):
    # no drive follows: the next key-on clears them as any onroad transition does, and clearing
    # now would drop UpdateAvailable and its reboot prompt while the car sits
    ext, params, _ = _ext(OffroadMode=True, OffroadModeRequested=False)
    assert not ext.update(started=False, ignition=False)
    assert params.cleared == []
    assert not params.get_bool("OffroadMode")

  def test_steady_states_do_nothing(self):
    for offroad in (True, False):
      ext, params, _ = _ext(OffroadMode=offroad, OffroadModeRequested=offroad)
      assert not ext.update(started=not offroad)
      assert params.cleared == [] and params.get(REQUEST_KEY) is None
      assert params.get_bool("OffroadMode") == offroad

  def test_alpha_edits_while_forced_offroad_touch_nothing(self):
    ext, params, _ = _ext(OffroadMode=True, OffroadModeRequested=True, AlphaLongitudinalEnabled=True)
    for _ in range(5):
      params.put_bool("AlphaLongitudinalEnabled", not params.get_bool("AlphaLongitudinalEnabled"))
      assert not ext.update(started=False)
    assert params.cleared == [] and params.get(REQUEST_KEY) is None and params.get_bool("OffroadMode")


class TestEpsPage:
  def test_held_at_once_when_offroad(self):
    ext, params, _ = _ext()
    assert not ext.update(started=False, eps_page=True)
    assert ext.eps_page_held and params.get(REQUEST_KEY) is None

  def test_opened_onroad_waits_for_the_handback(self):
    # the page used to drop onroad directly, with no ordered hand-back of a taken-over radar
    ext, params, _ = _ext()
    assert not ext.update(started=True, eps_page=True)
    assert not ext.eps_page_held and params.get(REQUEST_KEY) == {"id": 1}
    answer(params, "restored")
    assert not ext.update(started=True, eps_page=True)  # not a cycle
    assert ext.eps_page_held

  def test_holds_on_a_failed_handback_until_the_page_closes(self):
    ext, params, clock = _ext()
    ext.update(started=True, eps_page=True)
    answer(params, "failed")
    clock.t = HANDBACK_WAIT_T * 2
    for _ in range(5):
      ext.update(started=True, eps_page=True)
    assert not ext.eps_page_held
    ext.update(started=True, eps_page=False)
    assert not ext.handback.pending and params.get(REQUEST_KEY) is None

  def test_leaving_with_the_ignition_on_clears_the_old_session(self):
    # after an install the old CarParams names the old firmware's safety: pandad must not apply it
    ext, params, _ = _ext()
    ext.update(started=False, eps_page=True)
    assert not ext.update(started=False, ignition=True, eps_page=False)
    assert not ext.eps_page_held
    assert params.cleared == [ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION]

  def test_leaving_parked_or_into_forced_offroad_clears_nothing(self):
    for ignition, forced in ((False, False), (True, True)):
      ext, params, _ = _ext(OffroadMode=forced, OffroadModeRequested=forced)
      ext.update(started=False, ignition=ignition, eps_page=True)
      ext.update(started=False, ignition=ignition, eps_page=False)
      assert not ext.eps_page_held and params.cleared == []

  def test_steady_hold_does_nothing(self):
    ext, params, _ = _ext()
    for _ in range(5):
      assert not ext.update(started=False, eps_page=True)
    assert ext.eps_page_held and params.cleared == [] and params.get(REQUEST_KEY) is None


class TestHandBackTransitions:
  def setup_method(self):
    self.params = FakeParams(OffroadModeRequested=True, ControlsReady=True)
    self.clock = FakeClock()
    self.sm = FakeControls(self.clock)
    self.sm.alive['carOutput'] = True
    self.sp = self.sm['selfdriveStateSP']
    self.sp.zoompilot.controlsLive = True
    self.hw = HardwaredExt(self.params, self.sm)
    self.hw.handback.now = self.clock
    self.sm['carStateSP'] = custom.CarStateSP.new_message()
    self.sm['longitudinalPlanSP'] = custom.LongitudinalPlanSP.new_message()
    cp, cp_sp = structs.CarParams(pcmCruise=True), structs.CarParamsSP()
    ci = SimpleNamespace(CC=SimpleNamespace(stock_ecu_silenced=True), CS=structs.CarState(canValid=True))
    self.card = CardExt(cp, cp_sp, self.params, self.sm, VCruiseHelper(cp, cp_sp), ci)
    self.card.handback.now = self.clock

  def axes(self, longitudinal=False, lateral=False, paused=False):
    self.sm['selfdriveState'].enabled = self.sm['carControl'].enabled = longitudinal
    self.sp.mads.enabled = lateral or paused
    self.sp.mads.active = lateral
    self.sp.zoompilot.handBackId = 0 if longitudinal or self.sp.mads.enabled else self.hw.handback.request_id

  def apply(self, state=ECU.READY):
    self.card.controller.stock_ecu_state = state
    self.card.update_v_cruise_post(self.card.car_state, self.sm['carStateSP'])
    self.card.update_params()
    cc_sp = structs.CarControlSP()
    cc_sp.mads.enabled, cc_sp.mads.active = self.sp.mads.enabled, self.sp.mads.active
    return self.card.controls_update(self.card.car_state, self.sm['carControl'], cc_sp).stockEcuHandBack

  @pytest.mark.parametrize('longitudinal,lateral,paused', [(True, False, False), (False, True, False), (False, False, True), (True, True, False)])
  @pytest.mark.parametrize('silenced', [True, False])
  def test_engaged_then_disengaged(self, longitudinal, lateral, paused, silenced):
    self.card.controller.stock_ecu_silenced = silenced
    self.axes(longitudinal, lateral, paused)
    self.hw.update(True)
    for t in (1, HANDBACK_WAIT_T + 1, HANDBACK_WAIT_T * 3):
      self.clock.t = t
      asserted = self.apply()
      self.hw.update(True)
      assert not self.params.get_bool('OffroadMode') and self.params.get_bool('OffroadModeRequested')
      assert not asserted and self.params.get(RESULT_KEY) is None
    self.axes()
    assert self.apply() == silenced
    if silenced:
      self.hw.update(True)
      assert not self.params.get_bool('OffroadMode')
      assert self.apply(ECU.RESTORED)
    self.hw.update(True)
    assert self.params.get_bool('OffroadMode')
    self.params.put_bool('OffroadModeRequested', False)
    self.hw.update(False)
    assert not self.params.get_bool('OffroadMode') and self.params.cleared == [ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION]

  @pytest.mark.parametrize('state', [ECU.NOT_NEEDED, ECU.READY, ECU.STOCK_CRUISE_ON])
  def test_cancel_precedes_stock_disengagement(self, state):
    self.card.controller.stock_ecu_silenced = state != ECU.NOT_NEEDED
    self.axes(longitudinal=True)
    self.hw.update(True)
    self.clock.t = 37.43
    self.hw.update(True)  # still engaged on the last poll before CANCEL
    self.clock.t = 37.481  # selfdrived is off, the car has not answered yet
    self.axes()
    cs = self.card.car_state
    cs.cruiseState.available = True
    cs.cruiseState.enabled = state != ECU.STOCK_CRUISE_ON  # suppressed before takeover
    asserted = self.apply(state)
    self.clock.t = 37.5305
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode') and self.params.get_bool('OffroadModeRequested')
    assert not asserted and self.params.get(RESULT_KEY) is None
    self.clock.t = 37.5811
    cs.cruiseState.enabled = False
    if state == ECU.NOT_NEEDED:
      assert not self.apply(state)
    else:
      assert self.apply(ECU.READY)
      assert self.apply(ECU.RESTORED)
    self.hw.update(True)
    assert self.params.get_bool('OffroadMode')

  @pytest.mark.parametrize('fault', ['reengaged', 'invalid', 'delayed', 'missing'])
  def test_recheck_stock_cruise_at_commit(self, fault):
    self.card.controller.stock_ecu_silenced = False
    self.params.put_bool('OnroadCycleRequested', True)
    self.hw.update(True, eps_page=True)
    self.axes()
    assert not self.apply() and self.params.get(RESULT_KEY)['outcome'] == 'notNeeded'
    if fault == 'reengaged':
      self.card.car_state.cruiseState.enabled = True
    elif fault == 'invalid':
      self.card.car_state.canValid = False
    elif fault == 'delayed':
      self.sm.delayed.add('carStateSP')
    else:
      self.sm.alive['carStateSP'] = False
    assert not self.apply()
    for self.clock.t in (0.1, HANDBACK_WAIT_T + 1):
      assert not self.hw.update(True, eps_page=True)
      assert not self.hw.eps_page_held and not self.params.get_bool('OffroadMode') and not self.params.cleared
    assert not self.params.get_bool('OffroadModeRequested') and not self.params.get_bool('OnroadCycleRequested')

  def test_invalid_can_cannot_start_restore_but_does_not_interrupt_one(self):
    self.hw.update(True)
    self.axes()
    self.card.car_state.canValid = False
    assert not self.apply()
    self.card.car_state.canValid = True
    assert self.apply()
    self.card.car_state.canValid = False
    assert self.apply(ECU.RESTORING)
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode')
    self.card.car_state.canValid = True
    assert self.apply(ECU.RESTORED)
    self.hw.update(True)
    assert self.params.get_bool('OffroadMode')

  def test_passive_car_reporting_cruise_is_not_unavailable(self):
    self.hw.update(True)
    self.axes()
    self.sm.alive['carOutput'] = self.sp.zoompilot.controlsLive = False
    self.params.put_bool('ControlsReady', False)
    self.card.car_state.cruiseState.enabled = True
    self.card.update_v_cruise_post(self.card.car_state, self.sm['carStateSP'])
    self.clock.t = HANDBACK_WAIT_T + 1
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode') and not self.params.get_bool('OffroadModeRequested')

  @pytest.mark.parametrize('intent', ['DoShutdown', 'DoReboot', 'DoUninstall'])
  def test_mandatory_restoration_does_not_release_normal_stop(self, intent):
    self.hw.update(True)
    self.axes()
    self.card.car_state.cruiseState.enabled = True
    assert not self.apply()
    self.params.put_bool(intent, True)
    manager = StockEcuHandBackGate(self.params, self.sm, self.clock)
    assert not manager.ready(True, mandatory=True)
    assert self.apply() and self.apply(ECU.RESTORED)
    assert manager.ready(True, mandatory=True)
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode')

  @pytest.mark.parametrize('parked', [True, False])
  def test_no_reentry_between_answer_and_stop(self, parked):
    mads, sd = make_mads(mock, 'mazda', prev_available=False)
    sd.mads, sd.handback = mads, HandBackLock(self.clock)
    sd.state_machine = mads.state_machine.ss_state_machine = StateMachine()
    self.sm.update(sd.sm, deviceState=SimpleNamespace(started=True))
    self.sm.valid['deviceState'] = True
    sd.sm = self.sm
    sd.data_sample.return_value = car_state(True)
    self.card.controller.stock_ecu_silenced = False
    self.hw.update(True)
    sd.handback.update_params(self.params)
    SelfdriveD.step(sd)
    self.sp.zoompilot.handBackId = sd.handback.granted
    assert not self.apply() and self.params.get(RESULT_KEY)['outcome'] == 'notNeeded'

    def press():
      sd.events.clear()
      sd.events_sp.clear()
      sd.events.add(log.OnroadEvent.EventName.buttonEnable)
      sd.events_sp.add(custom.OnroadEventSP.EventName.lkasEnable)
      if parked:
        sd.events.add(log.OnroadEvent.EventName.parkBrake)
      SelfdriveD.step(sd)

    press()
    assert not sd.enabled and not mads.enabled
    self.hw.update(True)
    assert self.params.get_bool('OffroadMode')
    self.params.remove(REQUEST_KEY)
    sd.handback.update_params(self.params)
    press()  # cached started=True predates the clear
    assert not sd.enabled and not mads.enabled
    sd.sm['deviceState'].started = False
    self.clock.t += 1
    press()
    assert not sd.enabled and not mads.enabled
    # A real withdrawal, in contrast, permits a fresh press.
    sd.sm['deviceState'].started = True
    self.clock.t += 1
    press()
    assert mads.enabled and (mads.active != parked)

  def test_engagement_between_open_and_grant_and_a_late_answer(self):
    self.params.put_bool('OnroadCycleRequested', True)
    assert not self.hw.update(True, eps_page=True)
    manager = StockEcuHandBackGate(self.params, self.sm, self.clock)
    assert not manager.ready(True, mandatory=True)
    self.axes(paused=True)
    assert not self.apply()
    answer(self.params, ECU.NOT_NEEDED, manager.request_id)
    self.clock.t = 2 * HANDBACK_WAIT_T
    assert not manager.ready(True, mandatory=True) and not self.hw.update(True, eps_page=True)
    assert not self.hw.eps_page_held and not self.params.get_bool('OffroadMode') and not self.params.cleared
    self.axes()
    assert manager.ready(True, mandatory=True) and self.hw.update(True, eps_page=True)
    assert self.hw.eps_page_held and self.params.get_bool('OffroadMode')

  def test_slow_restore_failure_and_late_recovery(self):
    self.hw.update(True)
    self.axes()
    assert self.apply()
    self.clock.t = 2 * HANDBACK_WAIT_T
    assert self.apply(ECU.RESTORING)
    self.hw.update(True)
    assert self.params.get_bool('OffroadModeRequested') and not self.params.get_bool('OffroadMode')
    assert self.apply(ECU.FAILED)
    self.hw.update(True)
    assert self.hw.handback.failed and not self.params.get_bool('OffroadMode')
    assert self.apply(ECU.RESTORED)
    self.hw.update(True)
    assert self.params.get_bool('OffroadMode')

  def test_withdraw_before_answer_then_reopen(self):
    self.hw.update(True)
    self.axes()
    old = self.hw.handback.request_id
    self.params.put_bool('OffroadModeRequested', False)
    self.hw.update(True)
    assert self.params.get(REQUEST_KEY) is None and not self.apply()
    self.params.put_bool('OffroadModeRequested', True)
    self.hw.update(True)
    answer(self.params, ECU.RESTORED, old)
    self.hw.update(True)
    assert not self.apply() and not self.params.get_bool('OffroadMode')

  @pytest.mark.parametrize('service', ['selfdriveState', 'selfdriveStateSP', 'carControl', 'carControlSP'])
  @pytest.mark.parametrize('fault', ['missing', 'invalid', 'delayed'])
  def test_unknown_is_not_disengaged(self, service, fault):
    self.hw.update(True)
    self.axes()
    if fault == 'missing':
      self.sm.alive[service] = False
    elif fault == 'invalid':
      self.sm.valid[service] = False
    else:
      self.sm.delayed.add(service)
    self.clock.t = HANDBACK_WAIT_T + 1
    assert not self.apply()
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode') and not self.params.get_bool('OffroadModeRequested')
    assert self.params.get(REQUEST_KEY) is None

  def test_missing_grant_cannot_commit_a_settled_answer(self):
    self.hw.update(True)
    self.axes()
    self.card.controller.stock_ecu_silenced = False
    assert not self.apply() and self.params.get(RESULT_KEY)
    self.sm.delayed.add('selfdriveStateSP')
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode')
    self.sm.delayed.clear()
    self.hw.update(True)
    assert self.params.get_bool('OffroadMode')

  def test_command_in_flight_after_grant(self):
    self.hw.update(True)
    self.axes()
    cc_sp = self.sm['carControlSP']
    cc_sp.mads.enabled = True
    self.card.controller.stock_ecu_silenced = False
    self.card.update_params()
    self.card.controls_update(self.card.car_state, self.sm['carControl'], cc_sp)
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode') and self.params.get(RESULT_KEY) is None
    cc_sp.mads.enabled = False
    assert not self.apply()
    cc_sp.mads.enabled = True
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode')
    cc_sp.mads.enabled = False
    self.hw.update(True)
    assert self.params.get_bool('OffroadMode')

  @pytest.mark.parametrize('paused', [False, True])
  def test_card_disappears(self, paused):
    self.hw.update(True)
    self.axes(paused=paused)
    self.sm.alive['carOutput'] = self.sm.alive['carStateSP'] = self.sp.zoompilot.controlsLive = False
    self.clock.t = HANDBACK_WAIT_T - 1
    self.hw.update(True)
    assert not self.params.get_bool('OffroadMode')
    self.clock.t += 2
    self.hw.update(True)
    assert self.params.get_bool('OffroadMode')


class FakeAccelerator:
  """The adapter's shutdown_step and offroad reason, as HardwaredExt sees them: a wanted
  power-off may go ahead once `taken`."""

  def __init__(self, taken: bool = False, why: str | None = None):
    self.taken = taken
    self.why = why
    self.steps: list[tuple[bool, str]] = []

  def shutdown_step(self, should_shutdown: bool, reason: str = '') -> bool:
    self.steps.append((should_shutdown, reason))
    return should_shutdown and self.taken

  def reason(self) -> str | None:
    return self.why


def _power_off(monkeypatch, **kwargs):
  ext, _, clock = _ext()
  ext.now = clock
  jetlink = FakeAccelerator(**kwargs)
  monkeypatch.setattr(hardwared_ext, "jetlink_adapter", jetlink)
  return ext, jetlink, clock


class TestPowerOff:
  """A shutdown asks the accelerator through jetlink's shutdown_step, which asks once and keeps
  its own deadline, and DoShutdown waits until jetlink says it may or ACCELERATOR_OFF_WAIT_T has
  passed; meanwhile powering_off holds any new drive back. jetlink's tests hold the asking."""

  def test_it_is_polled_from_boot_and_powers_nothing_off(self, monkeypatch):
    # the first step clears a request an earlier hardwared left
    ext, jetlink, _ = _power_off(monkeypatch, taken=True)
    assert not any(ext.shutdown_ready(False, 12.0) for _ in range(3))
    assert [wanted for wanted, _ in jetlink.steps] == [False] * 3 and not ext.powering_off

  def test_nothing_to_wait_for_goes_down_at_once(self, monkeypatch):
    ext, jetlink, _ = _power_off(monkeypatch, taken=True)
    assert ext.shutdown_ready(True, 12.0)
    assert jetlink.steps == [(True, "comma shutting down, offroad since 12.0")]

  def test_the_first_shutdown_holds_until_jetlink_says_go(self, monkeypatch):
    ext, jetlink, clock = _power_off(monkeypatch)
    assert not ext.shutdown_ready(True, 12.0)
    assert ext.powering_off
    clock.t = 5.0
    assert not ext.shutdown_ready(False, 12.0)  # the power monitor is not asked again
    jetlink.taken = True
    assert ext.shutdown_ready(False, 12.0)
    assert [wanted for wanted, _ in jetlink.steps] == [True] * 3

  def test_a_jetlink_that_never_says_go_costs_the_cap_and_no_more(self, monkeypatch):
    ext, _, clock = _power_off(monkeypatch)
    assert not ext.shutdown_ready(True, 12.0)
    clock.t = ACCELERATOR_OFF_WAIT_T - 0.1
    assert not ext.shutdown_ready(True, 12.0)
    clock.t = ACCELERATOR_OFF_WAIT_T
    assert ext.shutdown_ready(True, 12.0)

  def test_the_cap_outlasts_jetlinks_own_deadline(self):
    import jetlink.openpilot as jl  # unittest's runner has no jetlink_repo on the path
    assert ACCELERATOR_OFF_WAIT_T == jl.SHUTDOWN_TIMEOUT + 5

  def test_the_unavailable_alert_follows_the_reason(self, monkeypatch):
    ext, jetlink, _ = _power_off(monkeypatch)
    shown = []
    for why in (None, "no Jetson on USB"):
      jetlink.why = why
      ext.alerts(lambda *args, **kwargs: shown.append((*args, kwargs["extra_text"])), _device())
    assert shown == [("Offroad_AcceleratorUnavailable", False, None), ("Offroad_AcceleratorUnavailable", True, "no Jetson on USB")]


class TestChestnutSeen:
  def test_a_chestnut_once_seen_is_remembered(self):
    ext, params, _ = _ext()
    def set_alert(*args, **kwargs):
      pass
    ext.alerts(set_alert, _device())
    assert not params.get_bool("ChestnutSeen")
    # onroad, where a chestnut powered off the ignition is seen, and kept once it is gone
    ext.alerts(set_alert, _device(chestnut=True))
    ext.alerts(set_alert, _device(chestnut=False))
    assert params.get_bool("ChestnutSeen")
    assert HardwaredExt(params, FakeControls(FakeClock())).chestnut_seen
