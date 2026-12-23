"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the mici and the tizi EPS firmware pages share, so the two cannot drift: the entry's gate, the status poll, the
commands, and the offroad hold. The pages only draw; what they say is eps_flash/view.py, and the session runs in
epsflashd.

The hold: while the page is open it writes a heartbeat (EpsFlashPage, the page's time.monotonic) that hardwared
honours while fresh, and keeps the screen from timing out back to home. It runs on a nav stack tick, which the app
calls every frame whatever is drawn, so a dialog over the page (a confirmation, the log) keeps it. Each page says
when it is open (in_view); the tick ends the hold as soon as that stops.
"""
import itertools
import time
from collections.abc import Callable

from opendbc.car.structs import car
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.sunnypilot.system.eps_flash import view
from openpilot.sunnypilot.system.eps_flash.page import stamp
from openpilot.system.ui.lib.application import gui_app

COMMAND, STATUS = "EpsFlashCommand", "EpsFlashStatus"
PAGE = "EpsFlashPage"
HEARTBEAT_S = 0.5
SCREEN_TIMEOUT_S = 30 * 60     # no kick back to home while the page is open; restarted while a job runs
REFRESH_S = 0.5
# a button that is no command of its own: what cmd.py update --rom R sends
COMMANDS = {"update_v6": {"cmd": "update", "rom": "R"}}
_ids = itertools.count(int(time.monotonic() * 1000))


def is_mazda() -> bool:
  cp = ui_state.CP
  return cp is not None and cp.brand == "mazda"


def page_allowed() -> bool:
  """Offroad, or onroad but stopped in park: opening the page then takes the device offroad (EpsFlashPage)."""
  if ui_state.is_offroad():
    return True
  cs = ui_state.sm["carState"]
  return bool(cs.standstill) and cs.gearShifter == car.CarState.GearShifter.park


class EpsFlashController:
  # what a page of another kind changes (race_probe_page.py): its params, its timeout and its view model
  COMMAND, STATUS, PAGE = COMMAND, STATUS, PAGE
  SCREEN_TIMEOUT_S = SCREEN_TIMEOUT_S
  view = view

  def __init__(self, in_view: Callable[[], bool], status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None, close: Callable[[], None] | None = None):
    self._in_view = in_view
    self._close = close
    self.closing = False
    self._status_source = status_source or (lambda: ui_state.params.get(self.STATUS))
    self._send = send or (lambda cmd: ui_state.params.put(self.COMMAND, cmd))
    self.status: dict | None = None
    self.last = 0.0
    self.opened = time.monotonic()
    self.beat = 0.0
    self.holding = False

  def open(self):
    """The page came on screen: hold, and read the EPS (there is no read button)."""
    self.opened = time.monotonic()
    self.hold(True)
    self.command("identify")

  def hold(self, on: bool):
    if on and not self.holding:
      self.holding = True
      self.closing = False
      device.set_override_interactive_timeout(self.SCREEN_TIMEOUT_S)
      gui_app.add_nav_stack_tick(self.tick)
      self.tick()
    elif not on and self.holding:
      self.holding = False
      device.set_override_interactive_timeout(None)
      gui_app.remove_nav_stack_tick(self.tick)
      ui_state.params.remove(self.PAGE)

  def tick(self):
    if not self._in_view():
      self.hold(False)
      return
    now = time.monotonic()
    if now - self.beat >= HEARTBEAT_S:
      self.beat = now
      ui_state.params.put(self.PAGE, now)
      if self.view.busy(self.status):
        # a backup can outlast the timeout: count it from the end of the job, not the opening of the page
        device.set_override_interactive_timeout(self.SCREEN_TIMEOUT_S)

  def command(self, cmd: str, parked: bool = False):
    """parked: the driver confirmed the page's question (view.ask_parked), for this one operation."""
    self._send({**COMMANDS.get(cmd, {"cmd": cmd}), "id": next(_ids), **stamp(), **({"parked": True} if parked else {})})

  def poll(self) -> bool:
    """Read EpsFlashStatus at most every REFRESH_S; True when it was read."""
    now = time.monotonic()
    if now - self.last < REFRESH_S:
      return False
    self.last = now
    self.status = self._status_source()
    # the car left park (the daemon reads it off the bus): leave the page, which ends the hold; never under a job
    st = self.status or {}
    if self._close is not None and not self.closing and st.get("drive") and not self.view.running(st) and not self.stale():
      self.closing = True
      self._close()
    return True

  def stale(self) -> bool:
    return self.view.stale(self.status, time.monotonic(), self.opened)

  def card(self):
    return self.view.card(self.status, self.stale())
