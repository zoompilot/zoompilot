"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > EPS firmware: back up, flash and restore the Mazda EPS through epsflashd. The page only
writes EpsFlashCommand and shows EpsFlashStatus; the session runs in epsflashd, never here. What the
cards say and which buttons appear is eps_flash/view.py.
"""
import itertools
import time
from collections.abc import Callable

from openpilot.selfdrive.ui.mici.widgets.button import BigButton, GreyBigButton
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationCircleButton, BigConfirmationDialog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.system.eps_flash import view
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.widgets.scroller import NavScroller

COMMAND, STATUS = "EpsFlashCommand", "EpsFlashStatus"
REFRESH_S = 0.5
MAX_CARDS = 2
_ids = itertools.count(int(time.monotonic() * 1000))


def _warning_icon():
  return gui_app.texture("icons_mici/setup/warning.png", 64, 64)


class ActionConfirmPage(NavScroller):
  """The question, its one line, then a slider. Erasing actions get the red slider."""

  def __init__(self, action: str, on_confirm: Callable[[], None]):
    super().__init__()
    title, line = view.CONFIRM[action]
    self._scroller.add_widgets([
      GreyBigButton(title, line, _warning_icon()),
      BigConfirmationCircleButton(view.TITLES[action], _warning_icon(), lambda: self.dismiss(on_confirm),
                                  red=action in view.ERASING),
    ])


class LogPage(NavScroller):
  """The session's last log lines; the log file under /data/eps_flash has everything."""

  def __init__(self, lines: list[str], path: str | None):
    super().__init__()
    self._scroller.add_widgets([GreyBigButton("", line) for line in lines] + ([GreyBigButton("log file", path)] if path else []))


class EpsFlashLayoutMici(NavScroller):
  def __init__(self, status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None):
    super().__init__()
    self._status_source = status_source or (lambda: ui_state.params.get(STATUS))
    self._send = send or (lambda cmd: ui_state.params.put(COMMAND, cmd))
    self._status: dict | None = None
    self._last = 0.0
    self._cards = [GreyBigButton("", "") for _ in range(MAX_CARDS)]
    self._buttons: dict[str, BigButton] = {}
    self._shown: dict[str, tuple[bool, str]] = {}
    for a in view.ACTIONS:
      b = BigButton(view.TITLES[a])
      b.set_click_callback(lambda a=a: self._on_action(a))
      b.set_visible(lambda a=a: a in self._shown)
      b.set_enabled(lambda a=a: self._shown.get(a, (False, ""))[0])
      self._buttons[a] = b
    self._scroller.add_widgets([*self._cards, *self._buttons.values()])
    self._apply(None)

  def _command(self, cmd: str):
    self._send({"cmd": cmd, "id": next(_ids)})

  def _on_action(self, a: str):
    if a in view.CONFIRM:
      gui_app.push_widget(ActionConfirmPage(a, lambda: self._command(a)))
    elif a == "confirm":
      # the erase itself, after the pre-flight: a second, red slider
      title, _ = view.status(self._status)
      gui_app.push_widget(BigConfirmationDialog(title, _warning_icon(), lambda: self._command("confirm"), red=True))
    elif a == "log":
      st = self._status or {}
      gui_app.push_widget(LogPage(view.log_lines(st), st.get("log")))
    else:
      self._command(a)

  def _apply(self, st: dict | None):
    cards = view.cards(st)
    for k, w in enumerate(self._cards):
      if k < len(cards):
        w.set_visible(True)
        w.set_text(cards[k][0])
        w.set_value(cards[k][1])
      else:
        w.set_visible(False)
    self._shown = {a: (enabled, line) for a, enabled, line in view.buttons(st)}
    for a, b in self._buttons.items():
      b.set_value(self._shown.get(a, (False, ""))[1])

  def _update_state(self):
    super()._update_state()
    now = time.monotonic()
    if now - self._last >= REFRESH_S:
      self._last = now
      self._status = self._status_source()
      self._apply(self._status)
