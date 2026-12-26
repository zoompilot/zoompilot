"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The comma 3X's Tires panel: the car with its four numbers, and a column beside it that says what
they add up to. Car Color swaps the column for the swatches, so the car changes as they are tapped.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot import tire_card as card
from openpilot.selfdrive.ui.sunnypilot.tires import CAR_COLORS, KPA_TO_PSI, LOW_PSI, TireState
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, MousePos, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.button import Button

PANEL = rl.Color(20, 20, 22, 255)
PANEL_LINE = rl.Color(42, 42, 46, 255)
WARN_BG = rl.Color(42, 29, 6, 255)
WARN_LINE = rl.Color(138, 90, 10, 255)
TEXT = rl.Color(214, 214, 218, 255)

COLUMN_GAP = 48
MAX_COLUMN_W = 640
CAR_H, VALUE_FONT, NUMBER_GAP = 800, 140, 20
UNPLACED_CAR_H, UNPLACED_FONT = 620, 112
HEAD_FONT, BODY_FONT, SMALL_FONT, TILE_FONT = 60, 40, 34, 54
TILE_H, TILE_GAP = 140, 20
BUTTON_H = 120


def headline(state: TireState, metric: bool) -> tuple[str, str, bool]:
  """What the numbers add up to: a title, a sentence, and whether it is a warning."""
  if not state.car_on:
    return tr("Car is off"), tr("Turn the car on to read the tires."), False
  if not state.complete:
    return tr("Reading the tires"), tr("This takes about 10 seconds."), False
  if not state.reading:
    return tr("Waiting for the tires"), tr("Their sensors start sending once the car is moving."), False

  unit = card.pressure_unit(metric)
  if state.low:
    lowest = min(state.low, key=lambda i: state.pressures_kpa[i])
    value = f"{card.value_text(state.pressures_kpa[lowest], metric)} {unit}"
    fill = tr("Fill to the door jamb placard when cold.")
    if len(state.low) > 1:
      return tr("{} tires are low").format(len(state.low)), tr("Lowest is {}.").format(value) + " " + fill, True
    if not state.placed:
      return tr("One tire is low"), tr("It reads {}. Check all four.").format(value) + " " + fill, True
    return tr("{} is low").format(tr(card.WHEEL_NAMES[lowest])), f"{value}. {fill}", True

  within = tr("Within {} of each other.").format(f"{card.spread(state, metric)} {unit}")
  even = card.spread(state, False) <= 3
  return (tr("All four look even") if even and len(state.reading) == 4 else tr("None are low")), within, False


def note(state: TireState) -> str:
  if not state.complete:
    return ""
  if state.stale:
    return tr("Last read {} min ago").format(round(state.age_s / 60))
  if not state.placed:
    return tr("Wheel positions not matched yet")
  return tr("Updated {} s ago").format(round(state.age_s))


class TirePressureLayout(Widget):
  def __init__(self):
    super().__init__()
    self._picking = False
    self._grid = card.SwatchGrid(3, radius=62, cell_w=190, cell_h=170)
    self._button = self._child(Button("", self._toggle_picker, font_size=44))

  def _toggle_picker(self):
    self._picking = not self._picking

  def show_event(self):
    super().show_event()
    self._picking = False

  def _handle_mouse_release(self, mouse_pos: MousePos):
    super()._handle_mouse_release(mouse_pos)
    if self._picking and (i := self._grid.hit(mouse_pos)) is not None:
      ui_state.set_tire_car_color(i)

  def _render(self, rect: rl.Rectangle):
    column_w = min(MAX_COLUMN_W, rect.width * 0.42)
    diagram = rl.Rectangle(rect.x, rect.y, rect.width - column_w - COLUMN_GAP, rect.height)
    column = rl.Rectangle(diagram.x + diagram.width + COLUMN_GAP, rect.y, column_w, rect.height)
    self._draw_diagram(diagram)

    button = rl.Rectangle(column.x, column.y + column.height - BUTTON_H, column.width, BUTTON_H)
    above = rl.Rectangle(column.x, column.y, column.width, column.height - BUTTON_H - TILE_GAP)
    self._button.set_text(tr("Done") if self._picking else tr("Car Color"))
    if self._picking:
      self._draw_picker(above)
    else:
      self._draw_summary(above)
    self._button.render(button)

  def _draw_diagram(self, rect: rl.Rectangle):
    state, color, metric = ui_state.tires.state, ui_state.tire_car_color, ui_state.is_metric
    rl.draw_rectangle_rounded(rect, 0.06, 12, PANEL)
    rl.draw_rectangle_rounded_lines_ex(rect, 0.06, 12, 2, PANEL_LINE)
    cx = rect.x + rect.width / 2
    if card.unplaced(state):
      top = rect.y + 50
      card.draw_car(cx - card.car_width(UNPLACED_CAR_H) / 2, top, UNPLACED_CAR_H, color, card.tire_colors(state))
      step = rect.width / 4.4
      for i in range(4):
        card.draw_corner(state, i, metric, cx + (i - 1.5) * step, top + UNPLACED_CAR_H + 130, UNPLACED_FONT if not metric else 84, 0.5, tag=False)
    else:
      top = rect.y + (rect.height - CAR_H) / 2
      card.draw_around_car(state, color, metric, cx, top, CAR_H, VALUE_FONT if not metric else 96, NUMBER_GAP)
    card.draw_text(gui_app.font(FontWeight.SEMI_BOLD), card.pressure_unit(metric), rect.x + rect.width - 36, rect.y + 46, 36, card.GREY, 1.0)

  def _draw_lines(self, lines: list[str], font: rl.Font, size: int, color: rl.Color, x: float, y: float) -> float:
    step = size * 1.3
    for line in lines:
      card.draw_text(font, line, x, y + step / 2, size, color)
      y += step
    return y

  def _draw_summary(self, rect: rl.Rectangle):
    state, metric = ui_state.tires.state, ui_state.is_metric
    title, body, warn = headline(state, metric)
    bold, medium = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.MEDIUM)
    pad = 32 if warn else 0
    width = int(rect.width - 2 * pad)
    titles, bodies = wrap_text(bold, title, HEAD_FONT, width), wrap_text(medium, body, BODY_FONT, width)
    head_h = 1.3 * (HEAD_FONT * len(titles) + BODY_FONT * len(bodies)) + 10 + 2 * pad
    if warn:
      box = rl.Rectangle(rect.x, rect.y, rect.width, head_h)
      rl.draw_rectangle_rounded(box, 0.14, 12, WARN_BG)
      rl.draw_rectangle_rounded_lines_ex(box, 0.14, 12, 2, WARN_LINE)
    y = self._draw_lines(titles, bold, HEAD_FONT, card.AMBER if warn else card.WHITE, rect.x + pad, rect.y + pad)
    self._draw_lines(bodies, medium, BODY_FONT, TEXT, rect.x + pad, y + 10)

    y = rect.y + head_h + 32
    if state.complete and state.reading:
      self._draw_tiles(rl.Rectangle(rect.x, y, rect.width, 2 * TILE_H + TILE_GAP), state, metric)
      y += 2 * TILE_H + TILE_GAP + 28
      self._draw_lines([note(state), tr("Warm tires read higher.")], medium, SMALL_FONT, card.GREY, rect.x, y)

  def _draw_tiles(self, rect: rl.Rectangle, state: TireState, metric: bool):
    unit = card.pressure_unit(metric)
    values = [state.pressures_kpa[i] for i in state.reading]
    tiles = [(tr("Spread"), str(card.spread(state, metric)), unit),
             (tr("Average"), card.value_text(sum(values) / len(values), metric), unit)]
    temps = [round(state.temps_c[i]) for i in state.reading] if state.temps_c is not None else []
    if temps:
      tiles.append((tr("Tire Air"), str(temps[0]) if min(temps) == max(temps) else f"{min(temps)}–{max(temps)}", "°C"))
    tiles.append((tr("Low Mark"), f"{LOW_PSI / KPA_TO_PSI:.0f}" if metric else str(LOW_PSI), unit))

    w = (rect.width - TILE_GAP) / 2
    for n, (name, value, suffix) in enumerate(tiles):
      box = rl.Rectangle(rect.x + (n % 2) * (w + TILE_GAP), rect.y + (n // 2) * (TILE_H + TILE_GAP), w, TILE_H)
      rl.draw_rectangle_rounded(box, 0.3, 12, PANEL)
      rl.draw_rectangle_rounded_lines_ex(box, 0.3, 12, 2, PANEL_LINE)
      card.draw_text(gui_app.font(FontWeight.SEMI_BOLD), name, box.x + 28, box.y + 40, 32, card.GREY)
      shown = card.draw_text(gui_app.font(FontWeight.BOLD), value, box.x + 28, box.y + 94, TILE_FONT, card.WHITE)
      card.draw_text(gui_app.font(FontWeight.SEMI_BOLD), suffix, box.x + 28 + shown + 12, box.y + 100, 34, card.GREY)

  def _draw_picker(self, rect: rl.Rectangle):
    color = ui_state.tire_car_color
    card.draw_text(gui_app.font(FontWeight.BOLD), tr("Car Color"), rect.x, rect.y + HEAD_FONT * 0.65, HEAD_FONT, card.WHITE)
    self._grid.draw(rect.x + (rect.width - 3 * self._grid.cell_w) / 2, rect.y + 120, color)
    card.draw_text(gui_app.font(FontWeight.MEDIUM), tr(CAR_COLORS[color].name), rect.x + rect.width / 2, rect.y + 680, 44, TEXT, 0.5)
