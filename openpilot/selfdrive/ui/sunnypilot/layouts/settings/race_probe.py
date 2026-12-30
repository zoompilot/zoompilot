"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > Radar Race Test on the tizi (comma 3X): the mici page (mici/layouts/race_probe.py) on the big screen.
Both show race_probe/view.py's card and buttons and share the poll, the commands and the offroad hold
(race_probe_page.py); only the drawing differs.

It is a sub-panel of Developer like the EPS firmware page (eps_flash.py SubPanelPage: open between its show_event
and hide_event). It opens offroad only: with the engine running that means Enable Always Offroad first.
"""
import math
from collections.abc import Callable

import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot.layouts.settings.eps_flash import SUB_COLOR, SubPanelPage, cap
from openpilot.selfdrive.ui.sunnypilot.race_probe_page import RaceProbeController
from openpilot.sunnypilot.system.race_probe import view
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets.button import Button, ButtonStyle

HEADER_FONT, TEXT_FONT = 75, 50
HEADER_LINE, TEXT_LINE = 95, 64
DETAIL_LINES = 3
BAR_H = 16
BUTTON_H, BUTTON_W = 150, 720
BUTTON_FONT = 55

# the mici download card's palette (sunnypilot/mici/layouts/models.py), at the big UI's sizes
HEADER_COLOR = rl.Color(255, 255, 255, int(255 * 0.9))
TONE_COLORS = {"warn": rl.Color(255, 160, 40, 255), "error": rl.Color(255, 85, 70, 255)}
BAR_TRACK = rl.Color(255, 255, 255, 40)
BAR_FILL = rl.Color(255, 255, 255, 220)


def pulse(color: rl.Color, period: float = 2.5) -> rl.Color:
  """color fading up to full white and back, the mici shimmer's pace: a line that is still under way."""
  k = 0.5 - 0.5 * math.cos(2 * math.pi * rl.get_time() / period)
  return rl.Color(color.r, color.g, color.b, round(color.a + (255 - color.a) * k))


def detail_lines(font: rl.Font, c: view.Card, width: float) -> list[str]:
  return wrap_text(font, c.detail, TEXT_FONT, width) if c.detail else []


class RaceProbeLayout(SubPanelPage):
  def __init__(self, back_callback: Callable[[], None], status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None):
    super().__init__(back_callback)
    self._head_font = gui_app.font(FontWeight.BOLD)
    self._text_font = gui_app.font(FontWeight.NORMAL)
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

  def _text(self, font: rl.Font, text: str, x: float, y: float, size: int, color: rl.Color):
    rl.draw_text_ex(font, text, rl.Vector2(x, y), size, 0, color)

  def _draw_card(self, x: float, y: float, w: float) -> float:
    c = self._card
    self._text(self._head_font, cap(c.title), x, y, HEADER_FONT, TONE_COLORS.get(c.tone or "", HEADER_COLOR))
    y += HEADER_LINE
    if c.sub:
      self._text(self._text_font, c.sub, x, y, TEXT_FONT, pulse(SUB_COLOR) if c.sub_tone == "busy" else SUB_COLOR)
      y += TEXT_LINE
    if c.bar is not None:
      track = rl.Rectangle(x, y + 8, w, BAR_H)
      rl.draw_rectangle_rounded(track, 1.0, 8, BAR_TRACK)
      frac = min(max(c.bar, 0.0), 1.0)
      if frac > 0:
        fill = rl.Rectangle(x, track.y, max(BAR_H, w * frac), BAR_H)
        rl.draw_rectangle_rounded(fill, 1.0, 8, TONE_COLORS.get(c.tone or "", BAR_FILL))
      y += BAR_H + 30
    for line in detail_lines(self._text_font, c, w)[:DETAIL_LINES]:
      self._text(self._text_font, line, x, y, TEXT_FONT, SUB_COLOR)
      y += TEXT_LINE
    return y

  def _render(self, rect: rl.Rectangle):
    self._draw_card(rect.x, self._begin(rect), rect.width)
    for a, _ in self._shown:      # one at a time: start or stop
      self._buttons[a].render(rl.Rectangle(rect.x, rect.y + rect.height - BUTTON_H, min(BUTTON_W, rect.width), BUTTON_H))
