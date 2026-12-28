"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time
from collections.abc import Callable

from openpilot.common.params import Params, ParamKeyFlag
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot import jetlink_adapter
from openpilot.sunnypilot.selfdrive.car.stock_ecu_handback import StockEcuHandBackGate

# the longest a shutdown waits on the accelerator: jetlink's own deadline
# (SHUTDOWN_TIMEOUT) and 5 s, so a jetlink regression never keeps a comma on
ACCELERATOR_OFF_WAIT_T = 25.0 + 5.0


def is_engaged(sm) -> bool:
  """IsEngaged: openpilot or MADS enabled, each only while its message is alive. MADS paused counts, as in the UI's engaged."""
  return bool((sm.alive['selfdriveState'] and sm['selfdriveState'].enabled) or
              (sm.alive['selfdriveStateSP'] and sm['selfdriveStateSP'].mads.enabled))


class HardwaredExt:
  """zoompilot's hooks into hardwared's hardware_thread, one object so hardwared.py carries one-line call sites.

  Ordering contract with hardware_thread: update runs at the top of every loop, before the
  onroad conditions are evaluated. It returns True on the loop that starts an onroad cycle.

  hardwared owns the requested started/offroad transitions. Two intents reach it:
  OnroadCycleRequested (upstream's) and OffroadModeRequested, the forced-offroad preference
  that the UI and remote settings write. OffroadMode itself is written here alone, because
  pandad reads it and drops the panda's ignition within 100 ms, before any hand-back could
  run. Entering waits on the stock ECU hand-back while onroad (stock_ecu_handback.py); a
  failed hand-back keeps the forced-offroad request open (the exit button withdraws it)
  rather than stopping on a timer. A page's offroad hold (eps_flash/page.py HOLD_PAGES: the EPS firmware page, the
  Mazda radar race test) takes the
  same way in and out: eps_page_held is set after the hand-back and cleared, with the same early clear, on exit.
  Exiting with the ignition on clears the previous session's CarParams and readiness first, so
  pandad sequences the fresh session like a boot (ELM327 until the new CarParams is ready) instead of
  applying the old safety and opening the relay seconds before controls come up.

  An accelerator on its own supply outlives the comma, so a shutdown asks it to power off
  (jetlink's shutdown_step, which asks once and keeps its own deadline) and DoShutdown waits
  until jetlink says it may, or ACCELERATOR_OFF_WAIT_T has passed. hardware_thread keeps
  publishing deviceState through that wait, and no drive may start under the power-off
  that follows (powering_off is a startup condition).
  """

  def __init__(self, params: Params) -> None:
    self.params = params
    self.handback = StockEcuHandBackGate(params)
    self.now = time.monotonic
    self.accelerator_off_ts: float | None = None
    self.chestnut_seen = params.get_bool("ChestnutSeen")
    # the EPS firmware page holds the device offroad (EpsFlashPage heartbeat); held from after the hand-back
    self.eps_page_held = False

  @property
  def powering_off(self) -> bool:
    return self.accelerator_off_ts is not None

  def alerts(self, set_offroad_alert: Callable[..., None], device_state) -> None:
    # an enabled accelerator that cannot come up is otherwise silently absent
    accelerator_error = jetlink_adapter.reason()
    set_offroad_alert("Offroad_AcceleratorUnavailable", accelerator_error is not None, extra_text=accelerator_error)

    # remembered, as the chestnut may only have power while the comma is onroad: the model
    # manager (offroad only) downloads the chestnut's model on it
    if device_state.chestnutPresent and not self.chestnut_seen:
      self.chestnut_seen = True
      self.params.put_bool("ChestnutSeen", True)

  def shutdown_ready(self, should_shutdown: bool, off_ts: float | None) -> bool:
    """True once hardwared may put DoShutdown. From the first should_shutdown on, the power
    monitor is not consulted again."""
    if should_shutdown and self.accelerator_off_ts is None:
      cloudlog.warning(f"shutting device down, offroad since {off_ts}")
      self.accelerator_off_ts = self.now()
    wanted = self.accelerator_off_ts is not None
    # every loop from boot: the first also clears a request an earlier hardwared left
    ready = jetlink_adapter.shutdown_step(wanted, f"comma shutting down, offroad since {off_ts}")
    return wanted and (ready or self.now() - self.accelerator_off_ts >= ACCELERATOR_OFF_WAIT_T)

  def update(self, started: bool, ignition: bool = True, eps_page: bool = False) -> bool:
    cycle = self.params.get_bool("OnroadCycleRequested")
    offroad_wanted = self.params.get_bool("OffroadModeRequested")
    offroad = self.params.get_bool("OffroadMode")
    if offroad and not offroad_wanted:
      self.on_offroad_exit(ignition)
    if self.eps_page_held and not eps_page:
      self.eps_page_held = False
      cloudlog.warning("leaving the offroad page hold")
      # an exit that goes straight onroad, like a forced-offroad exit; after an install the old
      # CarParams also names the old firmware's safety
      if ignition and not offroad_wanted:
        self.prepare_onroad_entry()
    enter = offroad_wanted and not offroad
    eps_enter = eps_page and not self.eps_page_held
    if not (cycle or enter or eps_enter):
      self.handback.reset()
      return False
    # forced offroad and the EPS page each have a way out (exit button, back), so they may hold
    # on a failed hand-back; a cycle has no cancel and proceeds on any answer, like a reboot
    if not self.handback.ready(started, hold_on_failure=enter or eps_enter):
      return False
    if enter:
      cloudlog.warning("entering forced offroad")
      self.params.put_bool("OffroadMode", True, block=True)
    if eps_page and not self.eps_page_held:
      cloudlog.warning("entering the offroad page hold")
      self.eps_page_held = True
    if cycle:
      self.params.put_bool("OnroadCycleRequested", False, block=True)
      self.prepare_onroad_entry()
    return cycle

  def on_offroad_exit(self, ignition: bool) -> None:
    cloudlog.warning("leaving forced offroad")
    # only an exit with the ignition on goes straight onroad and races pandad. Parked, the next
    # key-on is an ordinary onroad transition, and clearing now would drop UpdateAvailable and
    # the onroad-cleared offroad alerts while the car sits
    if ignition:
      self.prepare_onroad_entry()
    self.params.put_bool("OffroadMode", False, block=True)

  def prepare_onroad_entry(self) -> None:
    # pandad races manager's onroad-transition param clearing on every software-initiated
    # entry (an onroad cycle, a forced-offroad exit). If it wins, it applies the previous
    # session's CarParams safety immediately and opens the harness relay seconds before
    # controls come up, cutting the camera off from the car long enough to fault it. Run the
    # same clear early so the new session sequences like a normal boot: ELM327 (relay closed)
    # until the fresh CarParams is ready.
    self.params.clear_all(ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION)
