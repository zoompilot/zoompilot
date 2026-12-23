"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > EPS firmware on the comma 4: back up, install and restore the Mazda EPS through epsflashd. The page only writes
EpsFlashCommand and shows EpsFlashStatus; the session runs in epsflashd, never here. What it says and which buttons appear
is eps_flash/view.py. How openpilot steers the angle firmware is a Steering setting.

Built from comma's own parts, so it reads as the software update does: the first thing on the page is one wide button that
does the next step, or a card that says what to do first; the other actions are one swipe behind it. While something runs it
is comma's updater screen: what happens, the time left, a bar and the percent, with nothing to scroll and no way to leave.

While the page (or a dialog over it) is on the navigation stack it holds the device offroad and keeps the screen
from timing out back to home (eps_flash_page.py, shared with the tizi page).
"""
from collections.abc import Callable

import raylib_nb as rl

from openpilot.selfdrive.ui.mici.widgets.button import BigButton, GreyBigButton
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog
# the models page's download card: one palette and one bar for both pages
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import BAR_FILL, BAR_H, HEADER_COLOR, SUB_COLOR, TONE_COLORS, draw_bar
from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import EpsFlashController
from openpilot.sunnypilot.system.eps_flash import view
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import SmallCircleIconButton
from openpilot.system.ui.widgets.label import TextAlignmentVertical, UnifiedLabel
from openpilot.system.ui.widgets.scroller import NavScroller

STEP_FONT = 36          # the grey cards' size; a long label is cut, the font never shrinks
STEP_LINE = 46
WHITE = rl.Color(255, 255, 255, 255)
DIM = rl.Color(255, 255, 255, int(255 * 0.45))
RED = rl.Color(255, 90, 90, 255)
CARD_W, CARD_H = 476, 180
HEADER_FONT, TEXT_FONT = 48, 32
CARD_PAD_X = 16
TEXT_W = CARD_W - 2 * CARD_PAD_X


DETAIL_LINES = 3        # a status card (no step line, no bar): the detail starts right under the header


def detail_lines(c: "view.Card") -> int:
  """Lines the detail may wrap to: 3 under the header alone, one fewer for a step line and one for a bar."""
  return DETAIL_LINES - bool(c.sub) - (c.bar is not None)


def _label(text: str, header: bool = False, color: rl.Color = SUB_COLOR) -> UnifiedLabel:
  """The card's text: its header (48 pt) or a sentence (32 pt), wrapped to the card's width."""
  return UnifiedLabel(text, HEADER_FONT if header else TEXT_FONT, max_width=TEXT_W,
                      text_color=HEADER_COLOR if header else color,
                      font_weight=FontWeight.DISPLAY if header else FontWeight.ROMAN)


ICONS = {view.UPDATE: ("settings/device/update.png", 64, 75), view.OK: ("settings/device/up_to_date.png", 64, 64),
         view.WARN: ("setup/warning.png", 64, 58), view.BAD: ("setup/red_warning.png", 64, 58), "restore": ("setup/restore.png", 64, 64),
         "stop": ("setup/cancel.png", 40, 40)}
ACTION_ICONS = {"restore_stock": "restore", "check": view.WARN, "finish": view.BAD, "stop": "stop", "log": None}


def icon(name: str | None):
  if name is None:
    return None
  path, w, h = ICONS[name]
  return gui_app.texture(f"icons_mici/{path}", w, h)


def action_icon(a: str):
  return icon(ACTION_ICONS.get(a, view.UPDATE))


class GuideCard(Widget):
  """view.Card drawn as the download card: header (tone colour, shimmer while busy), small line, bar, detail."""

  PAD_X = CARD_PAD_X

  def __init__(self):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, CARD_W, CARD_H))
    self.header, self.sub, self.detail = _label("", header=True), _label(""), _label("")
    self.card = view.Card("")

  def set_card(self, c: "view.Card"):
    self.card = c
    self.header.set_text(c.title)
    self.header.set_text_color(TONE_COLORS.get(c.tone or "", HEADER_COLOR))
    self.header._shimmer = c.tone == "busy"
    self.sub.set_text(c.sub)
    shimmer = c.sub_tone == "busy"
    if shimmer and not self.sub._shimmer:
      self.sub.reset_shimmer()
    self.sub._shimmer = shimmer
    self.detail.set_text(c.detail)

  def _draw(self, label: UnifiedLabel, x: float, y: float, size: int, lines: int = 1):
    # an explicit rect: a label sizes itself from its text at construction (UnifiedLabel.set_text does not
    # re-measure, system/ui/widgets/label.py), and these start empty: 0 px tall, nothing drawn
    label.render(rl.Rectangle(x, y, CARD_W - 2 * self.PAD_X, size * 1.25 * lines))

  def _render(self, _):
    x = self._rect.x + self.PAD_X
    self._draw(self.header, x, self._rect.y - 10, HEADER_FONT)
    # top to bottom under the header; a status (no step line) has its detail right under it
    y = self._rect.y + 43
    if self.card.sub:
      self._draw(self.sub, x, y, TEXT_FONT)
      y += 49
    if self.card.bar is not None:
      color = TONE_COLORS.get(self.card.tone or "", BAR_FILL)
      draw_bar(x, y, self._rect.width - 2 * self.PAD_X, max(self.card.bar, 0.0), color)
      y += 18
    # the detail is a sentence: it wraps into what is left of the card
    self._draw(self.detail, x, y, TEXT_FONT, detail_lines(self.card))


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


class TextBlock(Widget):
  """A header over a sentence or two, as one screen of the sideways scroller; no background, nothing to tap."""

  def __init__(self, header: str, text: str, color: rl.Color = SUB_COLOR):
    super().__init__()
    self.header = _label(header, header=True) if header else None
    self.text = _label(text, color=color)
    top = self.header.rect.height + 8 if self.header else 0
    self.set_rect(rl.Rectangle(0, 0, CARD_W, top + self.text.rect.height))

  def _render(self, _):
    x, y = self._rect.x + CARD_PAD_X, self._rect.y
    if self.header:
      self.header.render(rl.Rectangle(x, y, TEXT_W, self.header.rect.height))
      y += self.header.rect.height + 8
    self.text.render(rl.Rectangle(x, y, TEXT_W, self.text.rect.height))


LOG_SENTENCES = 3       # per screen: three short sentences fill the 240 px under a header


class LogPage(NavScroller):
  """The last operation: how it ended, every step, what happened in plain text, and where the full log is. Nothing
  here is a button: the text is drawn as text."""

  def __init__(self, st: dict | None):
    super().__init__()
    outcome = GuideCard()
    outcome.set_card(view.log_card(st))
    w: list[Widget] = [outcome]
    rows = view.steps_all(st)
    for k in range(0, len(rows), 3):
      w.append(StepsCard(lambda r=rows[k:k + 3]: r, n=len(rows[k:k + 3])))
    lines = view.log_lines(st)
    for k in range(0, len(lines), LOG_SENTENCES):
      w.append(TextBlock("what happened" if k == 0 else "", " ".join(lines[k:k + LOG_SENTENCES])))
    if (st or {}).get("log"):
      w.append(TextBlock("", "Full log saved on the comma, in eps_flash/logs.", DIM))
    self._scroller.add_widgets(w)


class WideButton(BigButton):
  """comma's button at the width of its grey card, so that two versions fit and the next one shows only its edge."""

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self._rect.width = CARD_W

  def _load_images(self):
    self._txt_default_bg, self._txt_pressed_bg, self._txt_disabled_bg = (
      gui_app.texture(f"icons_mici/buttons/button_rectangle{x}.png", CARD_W, CARD_H, keep_aspect_ratio=False) for x in ("", "_pressed", "_disabled"))


class ProgressScreen(Widget):
  """view.Progress as comma's updater page (system/ui/mici_updater.py ProgressPage), with a line and a bar under its title."""

  X = 12
  BAR_Y = 118

  def __init__(self, on_stop: Callable[[], None]):
    super().__init__()
    self.shown: view.Progress | None = None
    self._title = UnifiedLabel("", 64, text_color=HEADER_COLOR, font_weight=FontWeight.DISPLAY, line_height=0.8)
    self._line = UnifiedLabel("", 36, text_color=SUB_COLOR, font_weight=FontWeight.ROMAN, wrap_text=False)
    # a little smaller than comma's 132: the bar needs its own air
    self._big = UnifiedLabel("", 112, text_color=SUB_COLOR, font_weight=FontWeight.ROMAN, alignment_vertical=TextAlignmentVertical.BOTTOM)
    self.stop = self._child(SmallCircleIconButton(icon("stop")))
    self.stop.set_click_callback(on_stop)
    self.stop.set_enabled(lambda: self.enabled)

  def show(self, p: "view.Progress | None", stoppable: bool):
    self.shown = p
    self.stop.set_visible(stoppable)
    if p is not None:
      for label, text in ((self._title, p.title), (self._line, p.line), (self._big, p.big)):
        label.set_text(text)

  def _render(self, rect: rl.Rectangle):
    if self.shown is None:
      return
    x, w = rect.x + self.X, rect.width - 2 * self.X
    self._title.render(rl.Rectangle(x, rect.y + 2, w, 64))
    self._line.render(rl.Rectangle(x + 2, rect.y + 70, w, 44))
    draw_bar(x + 2, rect.y + self.BAR_Y, w - 4, self.shown.bar)
    top = self.BAR_Y + BAR_H
    self._big.render(rl.Rectangle(x, rect.y + top, w, rect.height - top + 12))
    size = self.stop.rect
    self.stop.render(rl.Rectangle(rect.x + rect.width - size.width - 8, rect.y + rect.height - size.height - 2, size.width, size.height))


class EpsFlashLayoutMici(NavScroller):
  def __init__(self, status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None):
    super().__init__()
    # open while the page is on the navigation stack, a slider or the log page over it included
    self._ctl = EpsFlashController(lambda: gui_app.widget_in_stack(self), status_source, send, close=lambda: self.dismiss())
    self.said: view.Brief | view.Progress = view.brief(None)
    self._shown: dict[str, bool] = {}
    # what to do first, where that is not something to tap here
    self._card = GreyBigButton("-", "-")
    self._card.set_visible(lambda: isinstance(self.said, view.Brief) and self.said.tap is None)
    self._progress = self._child(ProgressScreen(lambda: self._on_action("stop")))
    self._progress.set_enabled(lambda: self.enabled and not self.is_dismissing)
    self._buttons: dict[str, BigButton] = {}
    for a in view.ACTIONS:
      if a == "stop":
        continue                # the X on the progress screen
      b = WideButton(view.TITLES[a], "", action_icon(a))
      b.set_click_callback(lambda a=a: self._on_action(a))
      b.set_visible(lambda a=a: a in self._shown)
      b.set_enabled(lambda a=a: self._shown.get(a, False))
      self._buttons[a] = b
    self._note = GreyBigButton(*view.NOTE_BACKUP)
    self._note.set_visible(lambda: view.note(self._ctl.status))
    self._scroller.add_widgets([self._card, *self._buttons.values(), self._note])
    self._apply()

  def show_event(self):
    super().show_event()
    self._ctl.open()

  def _back_enabled(self) -> bool:
    # leaving would end the offroad hold under an erase or a backup
    return super()._back_enabled() and not self._ctl.at_work()

  def _on_action(self, a: str):
    if a == "log":
      gui_app.push_widget(LogPage(self._ctl.status))
    else:
      self._ctl.act(a, self._ask)

  def _ask(self, a: str, then: Callable[[], None]):
    # the one confirmation, red where it may cost the steering
    st = self._ctl.status
    gui_app.push_widget(BigConfirmationDialog(view.slider(a, st), action_icon(a), then, red=view.risky(a, st)))

  def _apply(self):
    st = self._ctl.status
    was, self.said = self.said, self._ctl.progress() or view.brief(st, self._ctl.stale())
    self._shown = dict(view.buttons(st))
    going = self.said if isinstance(self.said, view.Progress) else None
    self._progress.show(going, "stop" in self._shown)
    if going is not None:
      return
    tap = self.said.tap
    first = self._card if tap is None else self._buttons[tap]
    self._fill(first, self.said.title, self.said.text, icon(self.said.icon))
    for a, b in self._buttons.items():
      if b is not first and a in self._shown:
        self._fill(b, view.TITLES[a], view.button_text(a, st), action_icon(a))
    if not isinstance(was, view.Brief) or was.tap != tap:
      self._scroller.scroll_panel.set_offset(0.0)       # something else comes first now: show it

  @staticmethod
  def _fill(b: BigButton, title: str, text: str, picture):
    if (b.text, b.get_value()) != (title, text):
      b.set_text(title)
      b.set_value(text)
    b.set_icon(picture)

  def _update_state(self):
    super()._update_state()
    if self._ctl.poll():
      self._apply()

  def _render(self, rect: rl.Rectangle):
    if self._ctl.at_work():
      self._nav_bar.set_alpha(0.0)      # nothing to swipe away
    if self._progress.shown is not None:
      self._progress.render(rect)
    else:
      super()._render(rect)
