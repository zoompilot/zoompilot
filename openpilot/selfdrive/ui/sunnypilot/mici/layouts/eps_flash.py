"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > EPS firmware: back up, install and restore the Mazda EPS through epsflashd. The page only writes
EpsFlashCommand and shows EpsFlashStatus; the session runs in epsflashd, never here. What the cards say and
which buttons appear is eps_flash/view.py. With angle firmware installed, one toggle picks how openpilot steers it:
by angle, or by torque as on stock firmware (MazdaEpsAngleMode, read when the car starts).

While the page (or a dialog over it) is on the navigation stack it holds the device offroad (EpsFlashPage, a
heartbeat hardwared honours while fresh) and keeps the screen from timing out back to home.
"""
import itertools
import time
from collections.abc import Callable

import raylib_nb as rl

from openpilot.selfdrive.ui.mici.widgets.button import BigButton, GreyBigButton
from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigParamControlSP
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.sunnypilot.system.eps_flash import view
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.scroller import NavScroller

COMMAND, STATUS = "EpsFlashCommand", "EpsFlashStatus"
ANGLE_MODE = "MazdaEpsAngleMode"
PAGE = "EpsFlashPage"
HEARTBEAT_S = 0.5
SCREEN_TIMEOUT_S = 30 * 60     # no kick back to home while the page is open; restarted while a job runs
REFRESH_S = 0.5
_ids = itertools.count(int(time.monotonic() * 1000))

STEP_FONT = 36          # the grey cards' size; a long label is cut, the font never shrinks
STEP_LINE = 46
WHITE = rl.Color(255, 255, 255, 255)
DIM = rl.Color(255, 255, 255, int(255 * 0.45))
RED = rl.Color(255, 90, 90, 255)


def _warning_icon():
  return gui_app.texture("icons_mici/setup/warning.png", 64, 64)


class StepsCard(Widget):
  """Rows of (label, mark, state): the finished step dim with "ok", the current one white with its percent,
  a failed one red. Same size and background as a GreyBigButton."""

  PAD_X, PAD_Y = 30, 21

  def __init__(self, rows: Callable[[], list[tuple[str, str, str]] | None], n: int = 3):
    super().__init__()
    self._rows = rows
    self.set_rect(rl.Rectangle(0, 0, 476, self.PAD_Y * 2 + STEP_LINE * n))

  def _render(self, _):
    rl.draw_rectangle_rounded(self._rect, 0.4, 10, rl.Color(255, 255, 255, int(255 * 0.15)))
    y = self._rect.y + self.PAD_Y
    for label, mark, state in self._rows() or []:
      bold = state in ("run", "fail")
      font = gui_app.font(FontWeight.BOLD if bold else FontWeight.DISPLAY_REGULAR)
      color = RED if state == "fail" else WHITE if bold else DIM
      mw = measure_text_cached(font, mark, STEP_FONT).x if mark else 0
      room = self._rect.width - self.PAD_X * 2 - mw - 16
      while label and measure_text_cached(font, label, STEP_FONT).x > room:
        label = label[:-1]
      rl.draw_text_ex(font, label, rl.Vector2(self._rect.x + self.PAD_X, y), STEP_FONT, 0, color)
      if mark:
        rl.draw_text_ex(font, mark, rl.Vector2(self._rect.x + self._rect.width - self.PAD_X - mw, y), STEP_FONT, 0, color)
      y += STEP_LINE


class LogPage(NavScroller):
  """Every step of the last operation, its short sentences, and where the full log is."""

  def __init__(self, st: dict | None):
    super().__init__()
    rows = view.steps_all(st)
    w: list[Widget] = []
    for k in range(0, len(rows), 3):
      w.append(StepsCard(lambda r=rows[k:k + 3]: r, n=len(rows[k:k + 3])))
    w += [GreyBigButton("", line) for line in view.log_lines(st)]
    path = view.log_path_short((st or {}).get("log"))
    if path:
      w.append(GreyBigButton("full log", path))
    self._scroller.add_widgets(w)


class EpsFlashLayoutMici(NavScroller):
  def __init__(self, status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None):
    super().__init__()
    self._status_source = status_source or (lambda: ui_state.params.get(STATUS))
    self._send = send or (lambda cmd: ui_state.params.put(COMMAND, cmd))
    self._status: dict | None = None
    self._last = 0.0
    self._card = GreyBigButton("", "")
    self._steps = StepsCard(lambda: view.steps(self._status))
    self._steps.set_visible(lambda: view.steps(self._status) is not None)
    self._buttons: dict[str, BigButton] = {}
    self._shown: dict[str, bool] = {}
    for a in view.ACTIONS:
      b = BigButton(view.TITLES[a])
      b.set_click_callback(lambda a=a: self._on_action(a))
      b.set_visible(lambda a=a: a in self._shown)
      b.set_enabled(lambda a=a: self._shown.get(a, False))
      self._buttons[a] = b
    # how openpilot steers the angle firmware; the car setup reads it at the next start
    self._angle_mode = BigParamControlSP("steer by angle", ANGLE_MODE,
                                         description="Off steers by torque, like stock firmware.\nApplies at the next drive.")
    self._angle_mode.set_visible(lambda: self._status is not None and view.firmware(self._status) == "angle" and not view.busy(self._status))
    self._angle_mode.set_enabled(lambda: ui_state.is_offroad())
    self._scroller.add_widgets([self._card, self._steps, *self._buttons.values(), self._angle_mode])
    self._opened = time.monotonic()
    self._beat = 0.0
    self._holding = False
    self._apply(None)

  def show_event(self):
    super().show_event()
    self._opened = time.monotonic()
    self._hold(True)
    self._command("identify")         # the page reads the EPS by itself; there is no read button

  # ---- offroad hold and screen timeout, for as long as the page is on the stack (a slider over it included)
  def _hold(self, on: bool):
    if on and not self._holding:
      self._holding = True
      device.set_override_interactive_timeout(SCREEN_TIMEOUT_S)
      gui_app.add_nav_stack_tick(self._tick)
      self._tick()
    elif not on and self._holding:
      self._holding = False
      device.set_override_interactive_timeout(None)
      gui_app.remove_nav_stack_tick(self._tick)
      ui_state.params.remove(PAGE)

  def _tick(self):
    if not gui_app.widget_in_stack(self):
      self._hold(False)
      return
    now = time.monotonic()
    if now - self._beat >= HEARTBEAT_S:
      self._beat = now
      ui_state.params.put(PAGE, now)
      if view.busy(self._status):
        # a backup can outlast the timeout: count it from the end of the job, not the opening of the page
        device.set_override_interactive_timeout(SCREEN_TIMEOUT_S)

  def _command(self, cmd: str):
    self._send({"cmd": cmd, "id": next(_ids)})

  def _on_action(self, a: str):
    if a in view.SLIDER:
      # the one confirmation of an erase: the red slider
      gui_app.push_widget(BigConfirmationDialog(view.SLIDER[a], _warning_icon(), lambda: self._command(a), red=True))
    elif a == "log":
      gui_app.push_widget(LogPage(self._status))
    else:
      self._command(a)

  def _apply(self, st: dict | None):
    title, line = view.status(st, view.stale(st, time.monotonic(), self._opened))
    self._card.set_text(title)
    self._card.set_value(line)
    self._shown = dict(view.buttons(st))

  def _update_state(self):
    super()._update_state()
    now = time.monotonic()
    if now - self._last >= REFRESH_S:
      self._last = now
      self._status = self._status_source()
      self._apply(self._status)
      self._angle_mode.refresh()
