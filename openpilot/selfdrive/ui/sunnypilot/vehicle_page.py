"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the mici and the tizi vehicle pages share: the car's rows and their live readings, the tire card and the value
tile. The rows are opendbc's (sunnypilot/car/vehicle_info.py, ui_state.vehicle_info); the readings are card's, which
reads them only while VehicleInfoActive is set, that is while a page shows.
"""
from dataclasses import dataclass

import raylib_nb as rl

from opendbc.sunnypilot.car.vehicle_info import ItemGroup, Unit, VehicleInfoItem
from openpilot.common.constants import CV
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FONT_SCALE, FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import UnifiedLabel

ACTIVE_PARAM = "VehicleInfoActive"
SERVICE = "customReserved18"
DASH = "–"
WHEELS = ("FL", "FR", "RL", "RR")

CAR_ASSET = "../../sunnypilot/selfdrive/assets/images/car_top.png"
CAR_ASPECT = 394 / 800
AXLES = (0.197, 0.777)   # down the picture

WHITE = rl.Color(255, 255, 255, 235)
GREY = rl.Color(160, 160, 164, 255)
DASH_COLOR = rl.Color(110, 110, 114, 255)

# Inter, as a part of the line height raylib measures: down to the baseline, and up from it to a capital's top and a dash's middle
BASELINE, CAP_HEIGHT, DASH_RISE = 0.80, 0.60, 0.265


def display_value(item: VehicleInfoItem, value: float, metric: bool) -> tuple[str, str]:
  """A reading as the driver's units show it: the number and its unit."""
  unit = {Unit.rpm: "rpm", Unit.percent: "%", Unit.volt: "V"}.get(item.unit, "")
  if item.states:
    return tr(item.states.get(int(value), str(int(value)))), unit
  if item.unit == Unit.kpa:
    value, unit = (value, "kPa") if metric else (value * 0.1450377, "psi")
  elif item.unit == Unit.celsius:
    value, unit = (value, "°C") if metric else (value * 1.8 + 32, "°F")
  elif item.unit == Unit.km:
    value, unit = (value, "km") if metric else (value * CV.KPH_TO_MPH, "mi")
  # + 0.0: no "-0"
  return f"{round(value, item.decimals) + 0.0:.{item.decimals}f}".replace("-", "–"), tr(unit) if unit else ""


class VehicleInfo:
  """The car's rows and what they read now. version moves when anything a page shows does."""

  def __init__(self):
    self.items: list[VehicleInfoItem] = []
    self.version = 0
    self._readings: dict[str, float] = {}
    self._seen: set[str] = set()   # read at least once since the car started
    self._shown: tuple = ()

  def set_active(self, active: bool) -> None:
    self._readings = {}   # what was read before the page last closed is old
    self.version += 1
    ui_state.params.put_bool(ACTIVE_PARAM, active)

  def update(self) -> None:
    sm = ui_state.sm
    if not ui_state.started:
      if self._seen:
        self._readings, self._seen = {}, set()
    elif sm.updated[SERVICE]:
      self._readings = {v.key: v.value for v in sm[SERVICE].values if v.valid}
      self._seen.update(self._readings)
      self.version += 1
    elif self._readings and not sm.alive[SERVICE]:
      self._readings = {}
      self.version += 1

    shown = (ui_state.started, ui_state.is_metric)
    if shown != self._shown or self.items is not ui_state.vehicle_info:
      self._shown, self.items = shown, ui_state.vehicle_info
      self.version += 1

  @property
  def has_tires(self) -> bool:
    return any(i.key.startswith("tirePressure") for i in self.items)

  @property
  def tiles(self) -> list[VehicleInfoItem]:
    return [i for i in self.items if i.group != ItemGroup.tires]

  @property
  def shown_tiles(self) -> list[VehicleInfoItem]:
    """The rows read at least once: a car that never sends one never shows it."""
    return [i for i in self.tiles if i.key in self._seen]

  @property
  def message(self) -> str:
    """What stands in for the values while there are none."""
    if not ui_state.started:
      return label(tr("Start the car to see live values"))
    return "" if self.has_tires or self.shown_tiles else label(tr("Waiting for the car"))

  def text(self, item: VehicleInfoItem) -> tuple[str, str]:
    value = self._readings.get(item.key)
    return (DASH, "") if value is None else display_value(item, value, ui_state.is_metric)


def label(text: str) -> str:
  """As the screen writes it: the mici starts in lower case."""
  return text if gui_app.big_ui() else text[:1].lower() + text[1:]


def draw_text(font: rl.Font, text: str, x: float, baseline: float, size: int, color: rl.Color) -> None:
  rl.draw_text_ex(font, text, rl.Vector2(round(x), round(baseline - BASELINE * size * FONT_SCALE)), size, 0, color)


class Value:
  """A big number and its small unit on one baseline. The digits share one width, so the number stays put as they change."""

  def __init__(self):
    self.width = 0.0
    self._glyphs: list[tuple[str, float]] = []
    self._unit = ("", 0.0)
    self._size = self._unit_size = 0
    self.dash = False

  def set(self, text: str, unit: str, size: int, unit_size: int, max_width: float) -> None:
    self._lay_out(text, unit, size, unit_size)
    if self.width > max_width:
      k = max_width / self.width
      self._lay_out(text, unit, int(size * k), int(unit_size * k))

  def _lay_out(self, text: str, unit: str, size: int, unit_size: int) -> None:
    font = gui_app.font(FontWeight.BOLD)
    digit = max(measure_text_cached(font, d, size).x for d in "0123456789")
    x, self._glyphs = 0.0, []
    for c in text:
      w = measure_text_cached(font, c, size).x
      cell = digit if c.isdigit() else w
      self._glyphs.append((c, x + (cell - w) / 2))
      x += cell
    self._unit = (unit, x + size * 0.12)
    self._size, self._unit_size, self.dash = size, unit_size, text == DASH
    self.width = self._unit[1] + measure_text_cached(gui_app.font(FontWeight.MEDIUM), unit, unit_size).x if unit else x

  def draw(self, x: float, baseline: float) -> None:
    font, color = gui_app.font(FontWeight.BOLD), DASH_COLOR if self.dash else WHITE
    for c, dx in self._glyphs:
      draw_text(font, c, x + dx, baseline, self._size, color)
    if self._unit[0]:
      draw_text(gui_app.font(FontWeight.MEDIUM), self._unit[0], x + self._unit[1], baseline, self._unit_size, GREY)


@dataclass(frozen=True)
class TireStyle:
  car_top: int
  car_height: int
  gap: int          # from the car's middle to the text beside it
  width: int        # of that text at most
  number: int
  unit: int
  temp: int
  temp_gap: int
  note: int
  note_baseline: int


class TireCard(Widget):
  """The car from above with each tire's pressure beside it, its temperature under that, and the pressure the car asks for."""

  def __init__(self, info: VehicleInfo, style: TireStyle):
    super().__init__()
    self._info = info
    self._style = style
    self._version = -1
    self._values = [Value() for _ in WHEELS]
    self._temps = [("", 0.0)] * len(WHEELS)
    self._has_temps = False
    self._note = ("", 0.0)
    self._car = gui_app.texture(CAR_ASSET, style.car_height * CAR_ASPECT, style.car_height)

  def _update_state(self):
    super()._update_state()
    if self._version == self._info.version:
      return
    self._version = self._info.version
    s, medium = self._style, gui_app.font(FontWeight.MEDIUM)
    items = {i.key: i for i in self._info.items}
    recommended: list[str] = []
    for n, wheel in enumerate(WHEELS):
      pressure, temp = items.get(f"tirePressure{wheel}"), items.get(f"tireTemp{wheel}")
      text, unit = self._info.text(pressure) if pressure else (DASH, "")
      self._values[n].set(text, unit, s.number, s.unit, s.width)
      text = " ".join(self._info.text(temp)) if temp else ""
      # the pressure's dash says it for both
      text = "" if text.startswith(DASH + " ") else text
      self._temps[n] = (text, measure_text_cached(medium, text, s.temp).x)
      if pressure and pressure.reference:
        # a placard's kPa are in tens: 35 psi is 240
        reference = round(pressure.reference, -1) if ui_state.is_metric else pressure.reference
        recommended.append(" ".join(display_value(pressure, reference, ui_state.is_metric)))
    self._has_temps = any(k.startswith("tireTemp") for k in items)
    note = label(tr("Recommended {}")).format(" / ".join(dict.fromkeys(recommended))) if recommended else ""
    self._note = (note, measure_text_cached(medium, note, s.note).x)

  def _render(self, rect: rl.Rectangle):
    s, medium = self._style, gui_app.font(FontWeight.MEDIUM)
    # with no line under it the car takes the middle
    cx, top = rect.x + rect.width / 2, rect.y + (s.car_top if self._note[0] else (rect.height - s.car_height) / 2)
    rl.draw_texture_ex(self._car, rl.Vector2(round(cx - self._car.width / 2), round(top)), 0.0, 1.0, rl.WHITE)

    number_h, temp_h = CAP_HEIGHT * s.number * FONT_SCALE, CAP_HEIGHT * s.temp * FONT_SCALE
    block = number_h + (s.temp_gap + temp_h if self._has_temps else 0)
    for n, value in enumerate(self._values):
      # both sides line up on the car
      x, left = cx + (s.gap if n % 2 else -s.gap), n % 2 == 0
      axle = top + AXLES[n // 2] * s.car_height
      baseline = axle + (DASH_RISE * s.number * FONT_SCALE if value.dash else number_h - block / 2)
      value.draw(x - value.width * left, baseline)
      text, width = self._temps[n]
      if text:
        draw_text(medium, text, x - width * left, baseline + s.temp_gap + temp_h, s.temp, GREY)
    if self._note[0]:
      draw_text(medium, self._note[0], cx - self._note[1] / 2, rect.y + s.note_baseline, s.note, GREY)


@dataclass(frozen=True)
class TileStyle:
  pad_x: int
  pad_y: int
  roundness: float
  background: rl.Color
  label: int
  value: int
  unit: int


class ValueTile(Widget):
  """One reading: what it is, and under it the number."""

  def __init__(self, info: VehicleInfo, item: VehicleInfoItem, style: TileStyle):
    super().__init__()
    self.item = item
    self._info, self._style = info, style
    self._version = -1
    self._value = Value()
    self._label = UnifiedLabel(label(tr(item.label)), font_size=style.label, font_weight=FontWeight.MEDIUM, text_color=GREY)

  def _update_state(self):
    super()._update_state()
    if self._version != self._info.version:
      self._version = self._info.version
      width = self._rect.width - 2 * self._style.pad_x
      self._value.set(*self._info.text(self.item), self._style.value, self._style.unit, width)
      # a label wraps between words, never inside one
      longest = max(measure_text_cached(gui_app.font(FontWeight.MEDIUM), w, self._style.label).x for w in self._label.text.split())
      self._label.set_font_size(int(self._style.label * min(1.0, width / longest)))

  def _render(self, rect: rl.Rectangle):
    s = self._style
    rl.draw_rectangle_rounded(rect, s.roundness, 10, s.background)
    x, width = rect.x + s.pad_x, rect.width - 2 * s.pad_x
    # the label's capitals sit as far from the top as the number does from the bottom
    self._label.render(rl.Rectangle(x, rect.y + s.pad_y - 0.26 * s.label * FONT_SCALE, width, rect.height / 2))
    self._value.draw(x, rect.y + rect.height - s.pad_y)
