"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The Vehicle panel's live values: a grid four tiles wide, the tire card over the first two columns and rows of it.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot.vehicle_page import TileStyle, TireCard, TireStyle, ValueTile, VehicleInfo
from openpilot.system.ui.lib.application import FontWeight, TextAlignmentVertical
from openpilot.system.ui.sunnypilot.lib.styles import style
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import gui_label

COLUMNS, CARD_COLUMNS, CARD_ROWS = 4, 2, 2
TILE_H, GAP = 214, 24
MARGIN_X, MARGIN_Y = 20, 30
MESSAGE_H = 110

CARD_BG = rl.Color(30, 30, 30, 255)   # Trips' cards
CARD_ROUNDNESS, TILE_ROUNDNESS = 0.08, 0.17
TIRES = TireStyle(car_top=36, car_height=312, gap=122, width=220, number=88, unit=40, temp=40, temp_gap=20, note=36, note_baseline=414)
TILE = TileStyle(pad_x=32, pad_y=32, roundness=TILE_ROUNDNESS, background=CARD_BG, label=36, value=76, unit=38)


class LiveValues(Widget):
  def __init__(self):
    super().__init__()
    self._info = VehicleInfo()
    self._version = -1
    self._items: list | None = None
    self._tires = TireCard(self._info, TIRES)
    self._tiles: list[ValueTile] = []
    self._placed: list[tuple[ValueTile, int, int]] = []
    self.set_visible(False)

  def show_event(self):
    super().show_event()
    self._info.set_active(True)

  def hide_event(self):
    super().hide_event()
    self._info.set_active(False)

  def set_parent_rect(self, parent_rect: rl.Rectangle) -> None:
    super().set_parent_rect(parent_rect)
    self._rect.width = parent_rect.width

  def update(self) -> None:
    """Before the scroller lays the panel out: how tall this is follows what the car sends."""
    self._info.update()
    if self._version == self._info.version:
      return
    self._version = self._info.version
    if self._items is not self._info.items:
      self._items = self._info.items
      self._tiles = [ValueTile(self._info, i, TILE) for i in self._info.tiles]
      self.set_visible(bool(self._items))

    shown, tires = self._info.shown_tiles, self._info.has_tires
    tiles = [t for t in self._tiles if t.item in shown]
    cells = [(row, column) for row in range(len(tiles) + CARD_ROWS) for column in range(COLUMNS)
             if not (tires and row < CARD_ROWS and column < CARD_COLUMNS)]
    self._placed = [(tile, row, column) for tile, (row, column) in zip(tiles, cells, strict=False)]
    rows = max([row + 1 for _, row, _ in self._placed] + [CARD_ROWS if tires else 1])
    self._rect.height = MESSAGE_H if self._info.message else 2 * MARGIN_Y + rows * (TILE_H + GAP) - GAP

  def _render(self, rect: rl.Rectangle):
    x, y, width = rect.x + MARGIN_X, rect.y + MARGIN_Y, rect.width - 2 * MARGIN_X
    if self._info.message:
      gui_label(rl.Rectangle(x, rect.y, width, rect.height), self._info.message, style.ITEM_DESC_FONT_SIZE, style.ITEM_DESC_TEXT_COLOR,
                FontWeight.NORMAL, alignment_vertical=TextAlignmentVertical.MIDDLE)
      return

    tile_w = (width - (COLUMNS - 1) * GAP) / COLUMNS
    if self._info.has_tires:
      # alone, the card takes the row
      card = rl.Rectangle(x, y, CARD_COLUMNS * (tile_w + GAP) - GAP if self._tiles else width, CARD_ROWS * (TILE_H + GAP) - GAP)
      rl.draw_rectangle_rounded(card, CARD_ROUNDNESS, 10, CARD_BG)
      self._tires.render(card)
    for tile, row, column in self._placed:
      tile.render(rl.Rectangle(x + column * (tile_w + GAP), y + row * (TILE_H + GAP), tile_w, TILE_H))
