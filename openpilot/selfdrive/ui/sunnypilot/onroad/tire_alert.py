"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A low tire while driving: a banner that says which one, then a small car in the corner with its
pressure for as long as it stays low (on the comma 4 the pressure folds away until it drops again).
Display only, with no sound and no part in engagement, and every openpilot alert comes first: nothing
here draws while one is up, and a banner waits its turn.
"""
import time

import raylib_nb as rl

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.selfdrive.ui import UI_BORDER_SIZE
from openpilot.selfdrive.ui.sunnypilot import tire_card as card
from openpilot.selfdrive.ui.sunnypilot.tires import LINE_DRAWING, TireState, psi
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached

BANNER_S = 6.0
EXPANDED_S = 10.0
FADE_RC = 0.1
# the banner's car on every paint: with no color of its own, the amber tire is the one that shows
BANNER_CAR = LINE_DRAWING


class LowTireTimer:
  """When to show what. Each tire gets one banner a drive, so a pressure sitting on the mark does not
  bring it back; the corner car follows the pressures."""

  def __init__(self):
    self.banner = False
    self.corner = False
    # the comma 4's corner opens with the pressure, folds to the car alone, and opens again each time
    # the lowest tire loses another psi
    self.expanded = False
    self._announced: set[int] = set()
    self._left = 0.0
    self._expanded_left = 0.0
    self._lowest: int | None = None
    self._last: float | None = None

  def update(self, state: TireState, alert_up: bool, now: float) -> None:
    elapsed = 0.0 if self._last is None else now - self._last
    self._last = now
    if not state.car_on:
      self._announced.clear()
      self._left = 0.0

    if set(state.low) - self._announced:
      self._announced |= set(state.low)
      self._left = BANNER_S
    elif self.banner:
      self._left -= elapsed  # only time on screen counts

    if state.low:
      # a new low for as long as it stays low, so a pressure flickering between two numbers opens it once
      lowest = psi(lowest_kpa(state))
      if self._lowest is None or lowest < self._lowest or self.banner:
        self._expanded_left = EXPANDED_S
      elif self.corner:
        self._expanded_left -= elapsed
      self._lowest = lowest if self._lowest is None else min(lowest, self._lowest)
    else:
      self._left = 0.0
      self._lowest = None
    self.banner = self._left > 0 and not alert_up
    self.corner = bool(state.low) and not self.banner and not alert_up
    self.expanded = self._expanded_left > 0


def banner_lines(state: TireState, metric: bool) -> tuple[tuple[str, str, str], str]:
  """The title, as the words around what is low and those words themselves, and the low pressure. What is low
  is the one amber thing in the text: with no wheel known, nothing on the car is."""
  if len(state.low) > 1:
    template, subject = tr("{} are low"), tr("{} tires").format(len(state.low))
  elif state.placed:
    template, subject = tr("{} tire is low"), tr(card.WHEEL_NAMES[state.low[0]])
  else:
    template, subject = tr("{} is low"), tr("One tire")
  before, _, after = template.partition("{}")
  return (before, subject, after), f"{card.value_text(lowest_kpa(state), metric)} {card.pressure_unit(metric)}"


def lowest_kpa(state: TireState) -> float:
  return min(state.pressures_kpa[i] for i in state.low)


class TireAlert:
  def __init__(self):
    self._timer = LowTireTimer()
    self._banner_alpha = FirstOrderFilter(0.0, FADE_RC, 1 / gui_app.target_fps)
    self._corner_alpha = FirstOrderFilter(0.0, FADE_RC, 1 / gui_app.target_fps)
    self._expanded = FirstOrderFilter(1.0, FADE_RC, 1 / gui_app.target_fps)

  def update(self, alert_up: bool) -> None:
    self._timer.update(ui_state.tires.state, alert_up, time.monotonic())
    self._expanded.update(1.0 if self._timer.expanded else 0.0)
    for alpha, on in ((self._banner_alpha, self._timer.banner), (self._corner_alpha, self._timer.corner)):
      alpha.update(1.0 if on else 0.0)
      if alert_up or not ui_state.tires.state.low:
        alpha.x = 0.0  # nothing left to draw, or something more important to

  @property
  def banner_up(self) -> bool:
    return self._banner_alpha.x > 0.01

  def render(self, rect: rl.Rectangle) -> None:
    if self._corner_alpha.x > 0.01:
      self._draw_corner(rect, ui_state.tires.state, self._corner_alpha.x)
    if self.banner_up:
      self._draw_banner(rect, ui_state.tires.state, self._banner_alpha.x)

  def _draw_corner(self, rect: rl.Rectangle, state: TireState, alpha: float) -> None:
    raise NotImplementedError

  def _draw_banner(self, rect: rl.Rectangle, state: TireState, alpha: float) -> None:
    raise NotImplementedError


def draw_glyph(x: float, top: float, height: float, state: TireState, alpha: float, body: rl.Color = card.WHITE) -> None:
  """The car small enough for a corner: a silhouette, and the low tires drawn larger than life."""
  glyph = gui_app.texture(f"{card.ASSETS}/glyph.png", round(card.car_width(height)), round(height))
  rl.draw_texture_ex(glyph, rl.Vector2(round(x), round(top)), 0.0, 1.0, card.faded(body, 0.92 * alpha))
  k = height / card.FRAME_H
  for i in range(4):
    low = state.placed and i in state.low
    w, h = (44, 100) if low else (28, 72)
    tx = x + (card.CENTER_X + (72 if i % 2 else -72 - w)) * k
    ty = card.axle_y(top, height, i // 2) - h * k / 2
    rl.draw_rectangle_rounded(rl.Rectangle(tx, ty, w * k, h * k), 0.5, 6, card.faded(card.AMBER if low else card.WHITE, alpha))


class TireAlertMici(TireAlert):
  """Top right, left of the confidence ball's track. The banner reads like a comma 4 alert: the view
  darkened from the top, large type, the car on the right."""
  RIGHT = 54
  PILL_H, PILL_TOP, GLYPH_H = 58, 10, 48

  def _draw_corner(self, rect, state, alpha):
    metric = ui_state.is_metric
    bold, semi = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.SEMI_BOLD)
    value = card.value_text(lowest_kpa(state), metric)
    glyph_w = card.car_width(self.GLYPH_H)
    expanded = self._expanded.x
    w = 12 + glyph_w + 12 + (9 + measure_text_cached(bold, value, 36).x) * expanded
    x, y = rect.x + rect.width - self.RIGHT - w, rect.y + self.PILL_TOP
    rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, self.PILL_H), 0.5, 10, rl.Color(0, 0, 0, round(166 * alpha)))
    # folded, the car alone has to say something is low: with no wheel to name, all of it turns amber
    body = card.WHITE if state.placed or expanded > 0.5 else card.AMBER
    draw_glyph(x + 12, y + (self.PILL_H - self.GLYPH_H) / 2, self.GLYPH_H, state, alpha, body)
    alpha *= max(0.0, 2 * expanded - 1)  # gone before the pill closes over it
    if alpha <= 0.01:
      return
    tx = x + 12 + glyph_w + 9
    card.draw_text(bold, value, tx, y + 21, 36, card.faded(card.AMBER, alpha))
    card.draw_text(semi, card.pressure_unit(metric), tx + 1, y + 46, 15, card.faded(card.WHITE, 0.9 * alpha))

  def _draw_banner(self, rect, state, alpha):
    # Darker and further down than a comma 4 alert, whose text is all large: the pressures and the lines of the
    # car have to read over snow or low sun too.
    x, y, w, h = int(rect.x), int(rect.y), int(rect.width), int(rect.height)
    solid = round(h * 0.5)
    black, below = rl.Color(0, 0, 0, round(230 * alpha)), rl.Color(0, 0, 0, round(110 * alpha))
    rl.draw_rectangle(x, y, w, solid, black)
    rl.draw_rectangle_gradient_v(x, y + solid, w, h - solid, black, below)
    height = 196
    car_x = round(rect.x + rect.width - 14 - card.car_width(height))
    shade, clear, edge = rl.Color(0, 0, 0, round(170 * alpha)), rl.Color(0, 0, 0, 0), 60
    rl.draw_rectangle_gradient_h(car_x - edge, y, edge, h, clear, shade)
    rl.draw_rectangle(car_x, y, x + w - car_x, h, shade)

    title, value = banner_lines(state, ui_state.is_metric)
    # "rear left tire" / "is low": a comma 4 alert is lower case and breaks where it reads
    white, amber = card.faded(card.WHITE, 0.9 * alpha), card.faded(card.AMBER, alpha)
    words = [(word, amber if i == 1 else white) for i, part in enumerate(title) for word in part.lower().split()]
    cut = max(1, len(words) - 2)
    display, roman = gui_app.font(FontWeight.DISPLAY), gui_app.font(FontWeight.ROMAN)
    space = measure_text_cached(display, " ", 50).x
    for line, cy in ((words[:cut], 44), (words[cut:], 95)):
      left = rect.x + 20
      for word, color in line:
        left += card.draw_text(display, word, left, rect.y + cy, 50, color) + space
    shown = card.draw_text(display, value, rect.x + 22, rect.y + 148, 30, white)
    card.draw_text(roman, tr(", inflate soon"), rect.x + 22 + shown, rect.y + 148, 28, card.faded(card.WHITE, 0.75 * alpha))

    card.draw_car(car_x, rect.y + 16, height, BANNER_CAR, card.tire_colors(state), alpha)


class TireAlertTizi(TireAlert):
  """The bottom corner away from the driver monitor, in a frame like the MAX box. The banner sits between the
  two corner columns, so the driver monitor and the confidence ball stay in view."""
  MARGIN = 60
  FRAME_H, GLYPH_H = 192, 146
  BANNER_H, BANNER_CAR_H = 280, 244

  def _place(self, rect: rl.Rectangle) -> tuple[bool, float, float]:
    """Whether the corner is the left one, how far in from that side it starts, and the bottom edge."""
    from openpilot.selfdrive.ui.sunnypilot.onroad.developer_ui import DeveloperUiState, get_bottom_dev_ui_offset

    # the developer column shares the side: it too sits away from the driver monitor
    column = 230 if ui_state.developer_ui in (DeveloperUiState.RIGHT, DeveloperUiState.BOTH) else 0
    on_left = ui_state.sm['driverMonitoringState'].isRHD
    return on_left, self.MARGIN + column, rect.y + rect.height - UI_BORDER_SIZE - get_bottom_dev_ui_offset()

  def _draw_corner(self, rect, state, alpha):
    metric = ui_state.is_metric
    bold, semi = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.SEMI_BOLD)
    value = card.value_text(lowest_kpa(state), metric)
    glyph_w = card.car_width(self.GLYPH_H)
    w = 36 + glyph_w + 26 + measure_text_cached(bold, value, 96).x + 36
    on_left, inset, bottom = self._place(rect)
    x = rect.x + inset if on_left else rect.x + rect.width - inset - w
    y = bottom - self.FRAME_H
    frame = rl.Rectangle(x, y, w, self.FRAME_H)
    rl.draw_rectangle_rounded(frame, 0.35, 10, rl.Color(0, 0, 0, round(166 * alpha)))
    rl.draw_rectangle_rounded_lines_ex(frame, 0.35, 10, 6, rl.Color(255, 255, 255, round(75 * alpha)))
    draw_glyph(x + 36, y + (self.FRAME_H - self.GLYPH_H) / 2, self.GLYPH_H, state, alpha)
    tx = x + 36 + glyph_w + 26
    card.draw_text(bold, value, tx, y + 76, 96, card.faded(card.AMBER, alpha))
    card.draw_text(semi, card.pressure_unit(metric), tx + 3, y + 143, 40, card.faded(card.WHITE, 0.9 * alpha))

  def _draw_banner(self, rect, state, alpha):
    side = 2 * UI_BORDER_SIZE + 120 + 40  # the driver monitor's column, kept clear on both sides
    _, _, bottom = self._place(rect)
    box = rl.Rectangle(rect.x + side, bottom - self.BANNER_H, rect.width - 2 * side, self.BANNER_H)
    rl.draw_rectangle_rounded(box, 0.2, 12, rl.Color(21, 21, 21, round(241 * alpha)))
    card.draw_car(box.x + 80, box.y + (self.BANNER_H - self.BANNER_CAR_H) / 2, self.BANNER_CAR_H, BANNER_CAR,
                  card.tire_colors(state), alpha)

    title, value = banner_lines(state, ui_state.is_metric)
    bold, regular = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.NORMAL)
    cx = box.x + box.width / 2
    white, amber = card.faded(card.WHITE, alpha), card.faded(card.AMBER, alpha)
    x = cx - sum(measure_text_cached(bold, part, 88).x for part in title if part) / 2
    for part, color in zip(title, (white, amber, white), strict=True):
      if part:
        x += card.draw_text(bold, part, x, box.y + 98, 88, color)
    text = tr(", inflate tires soon") if len(state.low) > 1 else tr(", inflate tire soon")
    value_w = measure_text_cached(bold, value, 66).x
    x = cx - (value_w + measure_text_cached(regular, text, 66).x) / 2
    card.draw_text(bold, value, x, box.y + 196, 66, white)
    card.draw_text(regular, text, x + value_w, box.y + 196, 66, white)
