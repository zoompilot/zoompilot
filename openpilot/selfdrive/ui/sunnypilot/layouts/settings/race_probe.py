"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > Radar Race Test on the tizi (comma 3X): the mici page (mici/layouts/race_probe.py) on the big screen.
Both show race_probe/view.py's card and buttons and share the poll, the commands and the offroad hold
(race_probe_page.py); only the drawing differs.

It is a sub-panel of Developer like the EPS firmware page (eps_flash.py SubPanelPage: open between its show_event
and hide_event, and the same card), and like it opens offroad only: going offroad sends the big UI home, which would
close a page opened onroad. With the engine running that means Enable Always Offroad first.
"""
from collections.abc import Callable

import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot.layouts.settings.eps_flash import BUTTON_FONT, BUTTON_H, BUTTON_W, SubPanelPage, cap
from openpilot.selfdrive.ui.sunnypilot.race_probe_page import RaceProbeController
from openpilot.sunnypilot.system.race_probe import view
from openpilot.system.ui.widgets.button import Button, ButtonStyle


class RaceProbeLayout(SubPanelPage):
  def __init__(self, back_callback: Callable[[], None], status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None):
    super().__init__(back_callback)
    self._ctl = RaceProbeController(self._in_view, status_source, send, close=back_callback)
    self._buttons = {a: Button(cap(view.TITLES[a]), lambda a=a: self._ctl.command(a), font_size=BUTTON_FONT)
                     for a in view.ACTIONS}
    self._buttons["start"].set_button_style(ButtonStyle.PRIMARY)
    self._shown: list[tuple[str, bool]] = []
    self._apply()

  def _apply(self):
    self._card = self._ctl.card()
    self._shown = self._ctl.buttons()
    for a, enabled in self._shown:
      self._buttons[a].set_enabled(enabled)

  def _update_state(self):
    super()._update_state()
    if self._ctl.poll():
      self._apply()

  def _render(self, rect: rl.Rectangle):
    self._draw_card(rect.x, self._begin(rect), rect.width)
    for a, _ in self._shown:      # one at a time: start or stop
      self._buttons[a].render(rl.Rectangle(rect.x, rect.y + rect.height - BUTTON_H, min(BUTTON_W, rect.width), BUTTON_H))
