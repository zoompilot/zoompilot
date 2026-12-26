"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The comma 4's tire pressure page: the readout as one screen-wide card, then a button to the car
color page.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot import tire_card as card
from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigButtonSP
from openpilot.selfdrive.ui.sunnypilot.tires import CAR_COLORS, TireState
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, MousePos, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.nav_widget import NavWidget
from openpilot.system.ui.widgets.scroller import ITEM_SPACING, NavScroller

CARD_W, CARD_H = 536 - 2 * ITEM_SPACING, 240
STATUS_Y = 25  # clear of the bar that marks the swipe back, along the top edge
CAR_TOP, CAR_H = 41, 184  # down to the scroller's indicator, along the bottom edge
VALUE_FONT, STATUS_FONT, NOTE_FONT = 54, 16, 18
NUMBER_GAP = 15
PICKER_CAR_H = 192


def status_line(state: TireState) -> tuple[str, rl.Color]:
  """The line above the car, and its dot: green while the readings are current."""
  if not state.car_on:
    return tr("Turn the car on to read the tires"), card.NO_TIRE
  if not state.complete:
    return tr("Reading the tires..."), card.LIVE
  if state.stale:
    return tr("Last read {} min ago").format(round(state.age_s / 60)), card.DASH
  if not state.reading:
    return tr("Waiting for the tire sensors"), card.DASH
  if not state.placed:
    return tr("Wheel positions not matched yet"), card.LIVE
  silent = [i for i in range(4) if i not in state.reading]
  if len(silent) == 1:
    return tr("{} sensor is silent").format(tr(card.WHEEL_NAMES[silent[0]])), card.LIVE
  if silent:
    return tr("{} sensors are silent").format(len(silent)), card.LIVE
  return tr("Updated {} s ago").format(round(state.age_s)), card.LIVE


class TireCardMici(Widget):
  def __init__(self):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, CARD_W, CARD_H))

  def _render(self, rect: rl.Rectangle):
    state, color, metric = ui_state.tires.state, ui_state.tire_car_color, ui_state.is_metric
    if card.unplaced(state):
      self._draw_unplaced(rect, state, color, metric)
    else:
      card.draw_around_car(state, color, metric, rect.x + rect.width / 2, rect.y + CAR_TOP, CAR_H, VALUE_FONT, NUMBER_GAP)

    medium = gui_app.font(FontWeight.MEDIUM)
    text, dot = status_line(state)
    y = rect.y + STATUS_Y
    rl.draw_circle(round(rect.x + 4), round(y), 3.5, dot)
    card.draw_text(medium, text, rect.x + 15, y, STATUS_FONT, card.GREY)
    units = card.pressure_unit(metric) + (", °C" if state.temps_c is not None else "")
    card.draw_text(medium, units, rect.x + rect.width, y, STATUS_FONT, card.GREY, 1.0)

  def _draw_unplaced(self, rect: rl.Rectangle, state: TireState, color: int, metric: bool) -> None:
    card.draw_car(rect.x, rect.y + CAR_TOP, CAR_H, color, card.tire_colors(state))
    x = rect.x + card.car_width(CAR_H) + 28
    step = (rect.x + rect.width - x) / 4
    for i in range(4):
      card.draw_corner(state, i, metric, x + step * (i + 0.5), rect.y + 112, VALUE_FONT, 0.5, tag=False)
    if state.low:
      note = tr("One tire is low. Check all four.") if len(state.low) == 1 else tr("{} tires are low. Check all four.").format(len(state.low))
      card.draw_text(gui_app.font(FontWeight.SEMI_BOLD), note, x, rect.y + 180, NOTE_FONT, card.AMBER)


class CarColorLayoutMici(NavWidget):
  COLUMNS = 5

  def __init__(self):
    super().__init__()
    self._grid = card.SwatchGrid(self.COLUMNS, radius=25, cell_w=70, cell_h=68)

  def _handle_mouse_release(self, mouse_pos: MousePos):
    super()._handle_mouse_release(mouse_pos)
    if (i := self._grid.hit(mouse_pos)) is not None:
      ui_state.set_tire_car_color(i)

  def _render(self, rect: rl.Rectangle):
    rl.draw_rectangle_rec(rect, rl.BLACK)
    color = ui_state.tire_car_color
    card.draw_car(rect.x + 30, rect.y + 24, PICKER_CAR_H, color, (card.WHITE,) * 4)
    x = rect.x + 160
    card.draw_text(gui_app.font(FontWeight.DISPLAY), tr("car color"), x, rect.y + 34, 34, card.WHITE)
    self._grid.draw(x - 10, rect.y + 58, color)
    card.draw_text(gui_app.font(FontWeight.MEDIUM), tr(CAR_COLORS[color].name), x, rect.y + 213, 19, card.GREY)


class TirePressureLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()
    self._card = TireCardMici()
    self._color_button = BigButtonSP(tr("car color"))
    self._color_page = CarColorLayoutMici()
    self._color_button.set_click_callback(lambda: gui_app.push_widget(self._color_page))
    self._scroller.add_widgets([self._card, self._color_button])

  def _update_state(self):
    super()._update_state()
    self._color_button.set_value(tr(CAR_COLORS[ui_state.tire_car_color].name).lower())
