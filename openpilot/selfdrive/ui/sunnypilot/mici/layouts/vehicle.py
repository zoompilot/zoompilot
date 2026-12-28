"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Settings > vehicle: the tire pressures around the car on the first screen, then a tile for each other value the car sends.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot.vehicle_page import CAR_ASPECT, CAR_ASSET, GREY, TileStyle, TireCard, TireStyle, ValueTile, VehicleInfo
from openpilot.system.ui.lib.application import FontWeight, TextAlignment, gui_app
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import UnifiedLabel
from openpilot.system.ui.widgets.scroller import ITEM_SPACING, NavScroller

SCREEN_W, SCREEN_H = 536 - 2 * ITEM_SPACING, 240
TIRES = TireStyle(car_top=14, car_height=172, gap=82, width=166, number=56, unit=25, temp=24, temp_gap=12, note=21, note_baseline=215)
TILE = TileStyle(pad_x=28, pad_y=28, roundness=0.4, background=rl.Color(255, 255, 255, 38), label=28, value=56, unit=26)
TILE_W, TILE_H = 240, 180


class NoReadings(Widget):
  """The car, and what to do to see its values."""
  CAR_TOP, CAR_HEIGHT, TEXT_TOP = 24, 128, 168

  def __init__(self, info: VehicleInfo):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, SCREEN_W, SCREEN_H))
    self._car = gui_app.texture(CAR_ASSET, self.CAR_HEIGHT * CAR_ASPECT, self.CAR_HEIGHT)
    self._text = UnifiedLabel(lambda: info.message, font_size=28, font_weight=FontWeight.MEDIUM, text_color=GREY,
                              alignment=TextAlignment.CENTER)

  def _render(self, rect: rl.Rectangle):
    rl.draw_texture_ex(self._car, rl.Vector2(round(rect.x + (rect.width - self._car.width) / 2), rect.y + self.CAR_TOP), 0.0, 1.0,
                       rl.Color(255, 255, 255, 130))
    self._text.render(rl.Rectangle(rect.x, rect.y + self.TEXT_TOP, rect.width, 60))


class VehicleLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()
    self._info = VehicleInfo()
    self._version = -1
    self._items: list | None = None
    self._tires = TireCard(self._info, TIRES)
    self._tires.set_rect(rl.Rectangle(0, 0, SCREEN_W, SCREEN_H))
    self._none = NoReadings(self._info)
    self._tiles: list[ValueTile] = []

  def show_event(self):
    super().show_event()
    self._info.set_active(True)

  def hide_event(self):
    super().hide_event()
    self._info.set_active(False)

  def _update_state(self):
    super()._update_state()
    self._info.update()
    if self._version == self._info.version:
      return
    self._version = self._info.version
    if self._items is not self._info.items:
      self._items = self._info.items
      self._tiles = [ValueTile(self._info, i, TILE) for i in self._info.tiles]
      for tile in self._tiles:
        tile.set_rect(rl.Rectangle(0, 0, TILE_W, TILE_H))
      self._scroller.items.clear()
      self._scroller.add_widgets([self._tires, self._none, *self._tiles])
    message, shown = bool(self._info.message), self._info.shown_tiles
    self._none.set_visible(message)
    self._tires.set_visible(self._info.has_tires and not message)
    for tile in self._tiles:
      tile.set_visible(tile.item in shown)
