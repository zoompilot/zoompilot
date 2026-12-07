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
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationCircleButton
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.system.eps_flash import view
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.widgets.scroller import NavScroller

COMMAND, STATUS = "EpsFlashCommand", "EpsFlashStatus"
REFRESH_S = 0.5
MAX_CARDS = 9
ERASING = ("flash", "restore", "resume", "resume_restore")
_ids = itertools.count(int(time.monotonic() * 1000))


class ActionConfirmPage(NavScroller):
  """What the action does, then a slider. Erasing actions get the red slider."""

  def __init__(self, action: str, on_confirm: Callable[[], None]):
    super().__init__()
    title, lines = view.CONFIRM[action]
    icon = gui_app.texture("icons_mici/setup/warning.png", 64, 64)
    self._scroller.add_widgets([
      GreyBigButton(title, "scroll to continue", icon),
      *[GreyBigButton("", line) for line in lines],
      BigConfirmationCircleButton(view.TITLES[action], icon, lambda: self.dismiss(on_confirm), red=action in ERASING),
    ])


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
    for a in (*view.ACTIONS, "confirm", "decline", "cancel"):
      b = BigButton(view.TITLES[a])
      b.set_click_callback(lambda a=a: self._on_action(a))
      self._buttons[a] = b
    self._scroller.add_widgets([*self._buttons.values(), *self._cards])
    self._apply(None)

  def _command(self, cmd: str):
    self._send({"cmd": cmd, "id": next(_ids)})

  def _on_action(self, a: str):
    if a in view.CONFIRM:
      gui_app.push_widget(ActionConfirmPage(a, lambda: self._command(a)))
    elif a == "confirm":
      # the erase itself: a second, red slider with the blocks it will erase
      c = (self._status or {}).get("confirm") or {}
      icon = gui_app.texture("icons_mici/setup/warning.png", 64, 64)
      from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog
      gui_app.push_widget(BigConfirmationDialog(f"erase {len(c.get('erase', []))} blocks", icon,
                                                lambda: self._command("confirm"), red=True))
    else:
      self._command(a)

  def _apply(self, st: dict | None):
    cards = view.cards(st)
    for w, (title, text) in itertools.zip_longest(self._cards, cards[:MAX_CARDS], fillvalue=None):
      if w is None:
        break
      if title is None:
        w.set_visible(False)
        continue
      w.set_visible(True)
      w.set_text(title)
      w.set_value(text)
    shown = set(view.buttons(st))
    for a, b in self._buttons.items():
      b.set_visible(a in shown)

  def _update_state(self):
    super()._update_state()
    now = time.monotonic()
    if now - self._last >= REFRESH_S:
      self._last = now
      self._status = self._status_source()
      self._apply(self._status)
