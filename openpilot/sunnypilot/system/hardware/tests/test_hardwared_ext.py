"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace

from openpilot.common.params import ParamKeyFlag
from openpilot.sunnypilot.selfdrive.car.stock_ecu_handback import HANDBACK_WAIT_T, REQUEST_KEY
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeClock, FakeParams, answer
from openpilot.sunnypilot.system.hardware import hardwared_ext
from openpilot.sunnypilot.system.hardware.hardwared_ext import ACCELERATOR_OFF_WAIT_T, HardwaredExt, is_engaged


def _ext(**values):
  params = FakeParams(**values)
  ext = HardwaredExt(params)
  clock = FakeClock()
  ext.handback.now = clock
  return ext, params, clock


def _device(chestnut=False):
  return SimpleNamespace(chestnutPresent=chestnut)


class TestIsEngaged:
  @staticmethod
  def _engaged(op=False, mads=False, dead=()):
    msgs = {"selfdriveState": SimpleNamespace(enabled=op), "selfdriveStateSP": SimpleNamespace(mads=SimpleNamespace(enabled=mads))}

    class SM(dict):
      alive = {s: s not in dead for s in msgs}
    return is_engaged(SM(msgs))

  def test_longitudinal_or_mads(self):
    assert not self._engaged()
    assert self._engaged(op=True) and self._engaged(mads=True) and self._engaged(op=True, mads=True)

  def test_a_silent_message_engages_nothing(self):
    assert not self._engaged(op=True, dead=("selfdriveState",))
    assert not self._engaged(mads=True, dead=("selfdriveStateSP",))
    # each on its own: one going quiet does not hide the other
    assert self._engaged(op=True, mads=True, dead=("selfdriveState",))
    assert self._engaged(op=True, mads=True, dead=("selfdriveStateSP",))


class TestOnroadCycle:
  def test_clears_onroad_transition_params(self):
    params = FakeParams()
    HardwaredExt(params).prepare_onroad_entry()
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

  def test_entering_waits_for_as_long_as_the_driver_is_engaged(self):
    ext, params, clock = _ext(OffroadModeRequested=True, IsEngaged=True)
    for _ in range(5):
      clock.t += HANDBACK_WAIT_T
      ext.update(started=True)
    assert not params.get_bool("OffroadMode")
    params.put_bool("IsEngaged", False)
    answer(params, "notNeeded")
    ext.update(started=True)
    assert params.get_bool("OffroadMode")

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
    assert HardwaredExt(params).chestnut_seen
