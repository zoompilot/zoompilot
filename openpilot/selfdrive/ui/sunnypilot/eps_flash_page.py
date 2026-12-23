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
from types import ModuleType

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


PARK_FIRST = ("park the car first", "stop and shift to\npark to continue")      # why the entry does not open


def page_allowed() -> bool:
  """Offroad, or onroad but stopped in park: opening the page then takes the device offroad (EpsFlashPage)."""
  if ui_state.is_offroad():
    return True
  cs = ui_state.sm["carState"]
  return bool(cs.standstill) and cs.gearShifter == car.CarState.GearShifter.park


class PageController:
  """A page that holds the device offroad while it is open: the hold, the status poll, and leaving when the car does. The EPS
  firmware's below, the radar race test's in race_probe_page.py."""
  COMMAND: str
  STATUS: str
  PAGE: str
  SCREEN_TIMEOUT_S: float
  view: ModuleType              # busy, running and stale of that page's status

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
    """The page came on screen."""
    self.opened = time.monotonic()
    self.hold(True)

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

  def poll(self) -> bool:
    """Read EpsFlashStatus at most every REFRESH_S; True when it was read."""
    now = time.monotonic()
    if now - self.last < REFRESH_S:
      return False
    self.last = now
    self.status = self._read(self._status_source())
    # the car left park (the daemon reads it off the bus): leave the page, which ends the hold; never under a job
    st = self.status or {}
    if self._close is not None and not self.closing and st.get("drive") and not self.view.running(st) and not self.stale():
      self.closing = True
      self._close()
    return True

  def _read(self, st: dict | None) -> dict | None:
    return st

  def stale(self) -> bool:
    return self.view.stale(self.status, time.monotonic(), self.opened)


class EpsFlashController(PageController):
  COMMAND, STATUS, PAGE = COMMAND, STATUS, PAGE
  SCREEN_TIMEOUT_S = SCREEN_TIMEOUT_S
  view = view

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self._ended = None            # the operation whose end the driver has read, or that an ignition cycle put behind us
    self._off = False             # the ignition was off since that end
    self._high = (None, 0.0)      # the bar's farthest point, per operation

  def open(self):
    """Hold, and read the EPS: there is no read button."""
    super().open()
    self.command("identify")

  def command(self, cmd: str, parked: bool = False):
    """parked: the driver confirmed the page's question (view.ask_parked), for this one operation."""
    self._send({**COMMANDS.get(cmd, {"cmd": cmd}), "id": next(_ids), **stamp(), **({"parked": True} if parked else {})})

  def at_work(self) -> bool:
    """An operation runs: the page is not left under it."""
    return view.running(self.status) and self.status.get("action") != "identify" and not self.stale()

  def act(self, a: str, ask: Callable[[str, Callable[[], None]], None]):
    """A tap on a button. ask(a, then) puts the page's own confirmation up and calls then once the driver has confirmed."""
    st = self.status
    if a == "stop" and (st or {}).get("action") == "backup":
      # it may have ended under the question
      ask(a, lambda: self.command("stop") if self.at_work() else None)
    elif a == "stop" or a not in view.SLIDER:
      self.command(a)             # a stop before the first erase loses nothing, a backup erases nothing
    else:
      parked = view.ask_parked(st)
      ask(a, lambda: self.command(a, parked=parked))

  def _read(self, st: dict | None) -> dict | None:
    """The end of an operation stays on the screen until the driver leaves it (leave) or the ignition has gone off and on:
    then the page shows what the EPS holds now, by itself."""
    if not st or view.busy(st) or st.get("state") not in ("done", "failed", "fatal"):
      self._off = False
      return st
    ignition = (st.get("car") or {}).get("ignition")
    if ignition is False:
      self._off = True
    elif ignition and self._off:
      self._off = False
      self._ended = self._end(st)
    return view.seen(st) if self._ended == self._end(st) else st

  @staticmethod
  def _end(st: dict) -> tuple:
    return st.get("action"), st.get("op_started"), st.get("state")

  def leave(self):
    """The driver has read how the operation ended."""
    if self.status:
      self._ended = self._end(self.status)
      self.status = view.seen(self.status)

  def progress(self):
    """What runs, with a bar that never goes back: the number of steps is known only once the EPS has been read."""
    op = (self.status or {}).get("op_started")
    p = None if self.stale() else view.progress(self.status, self._high[1] if self._high[0] == op else 0.0)
    if p is not None:
      self._high = (op, p.bar)
    return p
