"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > EPS Firmware on the tizi (comma 3X): the mici page (mici/layouts/eps_flash.py) on the big screen. Both
show eps_flash/view.py's card, steps and buttons and share the poll, the commands and the offroad hold
(eps_flash_page.py); only the drawing differs. The tizi has no slider, so an erase is confirmed in a dialog
(view.confirm), and the last log opens as a text page.

The page is a sub-panel of Developer, drawn inside the settings panel and not pushed on the navigation stack, so it
is open between its show_event and hide_event. Settings passes hide_event down when it closes or changes panel. The
big UI draws only the top of the stack, so a dialog over settings stops the page drawing; the hold does not depend
on it. If a hide_event is ever missed, the hold still ends once the page has not been drawn for LOST_S with nothing
over settings.

It opens offroad only (the mici also opens it parked onroad): the hand-back to offroad sends the big UI's main
layout home (MainLayout._set_mode_for_state), which would close the page and end the hold it just took.
"""
import html
import math
import time
from collections.abc import Callable

import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import EpsFlashController
from openpilot.sunnypilot.system.eps_flash import view
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.widgets.html_render import HtmlModal
from openpilot.system.ui.widgets.network import NavButton

LOST_S = 2.0            # not drawn this long with nothing over settings: a missed hide_event

HEADER_FONT, TEXT_FONT = 75, 50
HEADER_LINE, TEXT_LINE = 95, 64
DETAIL_LINES = 3
BAR_H = 16
STEP_LINE = 64
STEPS_PAD = 30
BUTTON_H, BUTTON_W, BUTTON_GAP = 150, 720, 30
BUTTON_FONT = 55

# the mici download card's palette (sunnypilot/mici/layouts/models.py), at the big UI's sizes
HEADER_COLOR = rl.Color(255, 255, 255, int(255 * 0.9))
SUB_COLOR = rl.Color(255, 255, 255, int(255 * 0.9 * 0.65))
TONE_COLORS = {"warn": rl.Color(255, 160, 40, 255), "error": rl.Color(255, 85, 70, 255)}
BAR_TRACK = rl.Color(255, 255, 255, 40)
BAR_FILL = rl.Color(255, 255, 255, 220)
WHITE = rl.Color(255, 255, 255, 255)
DIM = rl.Color(255, 255, 255, int(255 * 0.45))
RED = rl.Color(255, 90, 90, 255)
STEPS_BG = rl.Color(255, 255, 255, int(255 * 0.08))


def cap(text: str) -> str:
  """view.py writes card titles and button names in lower case (the mici's style); the big UI capitalises them."""
  return text[:1].upper() + text[1:]


def pulse(color: rl.Color, period: float = 2.5) -> rl.Color:
  """color fading up to full white and back, the mici shimmer's pace: a line that is still under way."""
  k = 0.5 - 0.5 * math.cos(2 * math.pi * rl.get_time() / period)
  return rl.Color(color.r, color.g, color.b, round(color.a + (255 - color.a) * k))


def detail_lines(font: rl.Font, c: view.Card, width: float) -> list[str]:
  return wrap_text(font, c.detail, TEXT_FONT, width) if c.detail else []


def note_text(st: dict | None) -> str:
  n = view.note(st)
  return f"{cap(n[0])}. {n[1]}" if n else ""


def log_html(st: dict | None) -> str:
  """The last operation as the mici log page has it: how it ended, every step, what happened, where the file is."""
  e = html.escape
  c = view.log_card(st)
  out = [f"<h2>{e(cap(c.title))}</h2>"]
  out += [f"<p>{e(t)}</p>" for t in (c.sub, c.detail) if t]
  rows = view.steps_all(st)
  if rows:
    out.append(f"<h3>{e(tr('Steps'))}</h3>")
    out += [f"<p>{e(label)}{': ' + e(mark) if mark else ''}</p>" for label, mark, _ in rows]
  lines = view.log_lines(st)
  if lines:
    out.append(f"<h3>{e(tr('What happened'))}</h3>")
    out += [f"<p>{e(t)}</p>" for t in lines]
  if (st or {}).get("log"):
    out.append(f"<p>{e(tr('Full log saved on the comma, in eps_flash/logs.'))}</p>")
  return "".join(out)


def button_style(a: str, first: bool) -> ButtonStyle:
  """An erase is red, the first other action the primary, the rest plain."""
  if a in view.CONFIRM:
    return ButtonStyle.DANGER
  return ButtonStyle.PRIMARY if first and a not in ("stop", "log") else ButtonStyle.NORMAL


def button_width(n: int, w: float) -> float:
  return min(BUTTON_W, (w - BUTTON_GAP * (n - 1)) / n) if n else 0.0


class SubPanelPage(Widget):
  """A Developer sub-panel that holds the device offroad while it is open (see the module docstring): the open
  tracking the hold asks, the back button and the card. A page sets _ctl (an EpsFlashController, given _in_view)
  and _card, and starts its _render with _begin."""

  _ctl: EpsFlashController

  def __init__(self, back_callback: Callable[[], None]):
    super().__init__()
    self._open = False
    self._drawn = 0.0
    self._base: object = None
    self._back = NavButton(tr("Back"))
    self._back.set_click_callback(back_callback)
    self._card = view.Card("")
    self._head_font = gui_app.font(FontWeight.BOLD)
    self._text_font = gui_app.font(FontWeight.NORMAL)

  # ---- open between show_event and hide_event; the controller's tick asks
  def show_event(self):
    super().show_event()
    self._open = True
    self._drawn = time.monotonic()
    self._base = gui_app.get_active_widget()
    self._ctl.open()

  def hide_event(self):
    super().hide_event()
    self._open = False
    self._ctl.hold(False)

  def _in_view(self) -> bool:
    if not self._open:
      return False
    now = time.monotonic()
    if gui_app.get_active_widget() is not self._base:
      # a dialog over settings: the page is not drawn but still open. Counted from when the dialog goes, or the
      # tick (which runs before the frame's render) would find the page lost on the frame the dialog pops
      self._drawn = now
    return now - self._drawn <= LOST_S

  # ---- drawing
  def _text(self, font: rl.Font, text: str, x: float, y: float, size: int, color: rl.Color):
    rl.draw_text_ex(font, text, rl.Vector2(x, y), size, 0, color)

  def _begin(self, rect: rl.Rectangle) -> float:
    """The start of a frame: the hold, the back button; returns where the card starts."""
    self._drawn = time.monotonic()
    if self._open and not self._ctl.holding:
      self._ctl.hold(True)        # drawn again after the fallback ended the hold
    self._back.set_position(rect.x, rect.y + 20)
    self._back.render()
    return rect.y + self._back.rect.height + 60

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


class EpsFlashLayout(SubPanelPage):
  def __init__(self, back_callback: Callable[[], None], status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None):
    super().__init__(back_callback)
    self._ctl = EpsFlashController(self._in_view, status_source, send, close=back_callback)
    self._buttons: dict[str, Button] = {}
    for a in view.ACTIONS:
      self._buttons[a] = Button(cap(view.TITLES[a]), lambda a=a: self._on_action(a), font_size=BUTTON_FONT)
    self._shown: list[tuple[str, bool]] = []
    self._card = self._ctl.card()
    self.content_bottom = 0.0       # where the text ended in the last frame; the buttons start below it
    self._step_bold = gui_app.font(FontWeight.SEMI_BOLD)
    self._apply()

  # ---- actions
  def _on_action(self, a: str):
    if a in view.CONFIRM:
      asked = view.ask_parked(self._ctl.status)

      def done(result, a=a, asked=asked):
        # a dialog left up past the screen timeout outlives the page: nothing is sent from a closed page
        if result == DialogResult.CONFIRM and self._open:
          self._ctl.command(a, parked=asked)
      dialog = ConfirmDialog(view.confirm(a, self._ctl.status), cap(view.TITLES[a]), callback=done)
      dialog._confirm_button.set_button_style(ButtonStyle.DANGER)
      gui_app.push_widget(dialog)
    elif a == "log":
      gui_app.push_widget(HtmlModal(text=log_html(self._ctl.status)))
    else:
      self._ctl.command(a)

  def _apply(self):
    st = self._ctl.status
    self._card = self._ctl.card()
    self._shown = view.buttons(st)
    for k, (a, enabled) in enumerate(self._shown):
      self._buttons[a].set_enabled(enabled)
      self._buttons[a].set_button_style(button_style(a, k == 0))
    self._buttons["log"].set_text(cap(view.log_title(st)))

  def _update_state(self):
    super()._update_state()
    if self._ctl.poll():
      self._apply()

  # ---- drawing
  def _draw_steps(self, rows: list[tuple[str, str, str]], x: float, y: float, w: float) -> float:
    box = rl.Rectangle(x, y, w, STEPS_PAD * 2 + STEP_LINE * len(rows))
    rl.draw_rectangle_rounded(box, 0.1, 10, STEPS_BG)
    y += STEPS_PAD
    for label, mark, state in rows:
      bold = state in ("run", "fail")
      font = self._step_bold if bold else self._text_font
      color = RED if state == "fail" else WHITE if bold else DIM
      self._text(font, label, x + STEPS_PAD, y, TEXT_FONT, color)
      if mark:
        mw = measure_text_cached(font, mark, TEXT_FONT).x
        self._text(font, mark, x + w - STEPS_PAD - mw, y, TEXT_FONT, color)
      y += STEP_LINE
    return box.y + box.height

  def _render(self, rect: rl.Rectangle):
    x, w = rect.x, rect.width
    y = self._draw_card(x, self._begin(rect), w)

    rows = view.steps(self._ctl.status)
    if rows:
      y = self._draw_steps(rows, x, y + 30, w)
    note = note_text(self._ctl.status)
    if note:
      self._text(self._text_font, note, x, y + 30, TEXT_FONT, SUB_COLOR)
      y += 30 + TEXT_LINE
    self.content_bottom = y

    # one row along the bottom, primary first; up to three share the width
    bw = button_width(len(self._shown), w)
    bx, by = x, rect.y + rect.height - BUTTON_H
    for a, _ in self._shown:
      self._buttons[a].render(rl.Rectangle(bx, by, bw, BUTTON_H))
      bx += bw + BUTTON_GAP
