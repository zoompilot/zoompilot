"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Drawing for the tire readout, shared by both settings pages and the onroad alert: the car from
above with its four tires, the number beside each one, and the car color swatches.

The car is a picture (assets/images/cx5, one per CAR_COLORS) with its wheel wells cut out. The
tires go in the wells here, so a low one can turn amber on any paint.
"""
import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot.tires import CAR_COLORS, KPA_TO_PSI, LINE_DRAWING, Status, TireState, psi
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.lib.text_measure import measure_text_cached

ASSETS = "../../sunnypilot/selfdrive/assets/images/cx5"

WHITE = rl.Color(255, 255, 255, 255)
GREY = rl.Color(154, 154, 160, 255)
DASH = rl.Color(110, 110, 116, 255)
OLD_VALUE = rl.Color(180, 180, 186, 255)
OLD_TIRE = rl.Color(142, 142, 148, 255)
NO_TIRE = rl.Color(58, 58, 62, 255)
AMBER = rl.Color(243, 152, 0, 255)  # the cluster's low-tire color
LIVE = rl.Color(52, 199, 89, 255)

# The picture's frame in centimeters of car: a CX-5 is 457 long and 184 wide, axles 270 apart.
FRAME_W, FRAME_H = 236, 473
CENTER_X, NOSE_Y = 118, 8
AXLES = (96.5, 366.5)
TIRE_X, TIRE_W, TIRE_H, TIRE_R = 78, 27, 72, 9
HALO = 9

WHEEL_NAMES = (tr_noop("Front left"), tr_noop("Front right"), tr_noop("Rear left"), tr_noop("Rear right"))


def car_width(height: float) -> float:
  return height * FRAME_W / FRAME_H


def axle_y(top: float, height: float, row: int) -> float:
  return top + (AXLES[row] + NOSE_Y) * height / FRAME_H


def faded(color: rl.Color, alpha: float) -> rl.Color:
  return rl.Color(color.r, color.g, color.b, round(color.a * alpha))


def _rounded(x: float, y: float, w: float, h: float, radius: float, color: rl.Color) -> None:
  rl.draw_rectangle_rounded(rl.Rectangle(x, y, w, h), min(1.0, 2 * radius / min(w, h)), 10, color)


def draw_car(x: float, top: float, height: float, color: int, tires: tuple[rl.Color, ...], alpha: float = 1.0) -> None:
  """The car, x its left edge. tires is one color per wheel, front left, front right, rear left, rear right."""
  texture = gui_app.texture(f"{ASSETS}/{CAR_COLORS[color].asset}.png", round(car_width(height)), round(height))
  rl.draw_texture_ex(texture, rl.Vector2(round(x), round(top)), 0.0, 1.0, faded(WHITE, alpha))
  k = height / FRAME_H
  for i, tire in enumerate(tires):
    tx = x + (CENTER_X + (TIRE_X if i % 2 else -TIRE_X - TIRE_W)) * k
    ty = axle_y(top, height, i // 2) - TIRE_H * k / 2
    if tire is AMBER:
      _rounded(tx - HALO * k, ty - HALO * k, (TIRE_W + 2 * HALO) * k, (TIRE_H + 2 * HALO) * k, (TIRE_R + HALO) * k, faded(AMBER, 0.26 * alpha))
    _rounded(tx, ty, TIRE_W * k, TIRE_H * k, TIRE_R * k, faded(tire, alpha))


def tire_colors(state: TireState) -> tuple[rl.Color, ...]:
  """No tire is singled out while it is not known which one a value belongs to."""
  if not state.placed:
    return (NO_TIRE,) * 4
  ok = OLD_TIRE if state.stale else WHITE
  return tuple({Status.NONE: NO_TIRE, Status.OK: ok, Status.LOW: AMBER}[s] for s in _shown(state))


def _shown(state: TireState) -> tuple[Status, ...]:
  """LOW waits for the whole set (TireState.low); a value read before that shows as it is."""
  return tuple(Status.OK if s == Status.LOW and i not in state.low else s for i, s in enumerate(state.statuses))


def draw_text(font: rl.Font, text: str, x: float, cy: float, size: int, color: rl.Color, anchor: float = 0.0) -> float:
  """One line centered on cy; anchor is the part of its width left of x. Returns the width."""
  box = measure_text_cached(font, text, size)
  rl.draw_text_ex(font, text, rl.Vector2(x - box.x * anchor, cy - box.y / 2), size, 0, color)
  return box.x


def value_text(kpa: float, metric: bool) -> str:
  return f"{kpa:.0f}" if metric else str(psi(kpa))


def pressure_unit(metric: bool) -> str:
  return "kPa" if metric else "psi"


def spread(state: TireState, metric: bool) -> int:
  values = [round(kpa * (1 if metric else KPA_TO_PSI)) for kpa in state.pressures_kpa if kpa > 0]
  return max(values) - min(values) if values else 0


def _detail(state: TireState, i: int, status: Status) -> str:
  if status == Status.NONE:
    return tr("no signal") if state.complete else ""
  return f"{state.temps_c[i]:.0f}°C" if state.temps_c is not None and state.temps_c[i] else ""


def draw_corner(state: TireState, i: int, metric: bool, x: float, cy: float, size: int, anchor: float, tag: bool = True) -> None:
  """Tire i's number, and under it the air temperature with a LOW tag on a low one."""
  bold, medium = gui_app.font(FontWeight.BOLD), gui_app.font(FontWeight.MEDIUM)
  status = _shown(state)[i]
  small = round(size * 0.28)
  if status == Status.NONE:
    w, h = size * 0.5, max(3, size * 0.11)
    rl.draw_rectangle_rec(rl.Rectangle(round(x - w * anchor), round(cy - h / 2), round(w), round(h)), DASH)
  else:
    color = AMBER if status == Status.LOW else OLD_VALUE if state.stale else WHITE
    draw_text(bold, value_text(state.pressures_kpa[i], metric), x, cy, size, color, anchor)

  detail_y = cy + size * 0.72
  detail = _detail(state, i, status)
  label = tr("LOW") if status == Status.LOW and tag else ""
  detail_w = measure_text_cached(medium, detail, small).x if detail else 0.0
  tag_font = round(small * 0.72)
  tag_w = measure_text_cached(bold, label, tag_font).x + small * 0.56 if label else 0.0
  gap = small * 0.36 if detail and label else 0.0
  left = x - (detail_w + tag_w + gap) * anchor
  # the tag sits on the outer side: left of the temperature on the left, right of it on the right
  tag_x = left if anchor == 1.0 else left + detail_w + gap
  if label:
    tag_h = tag_font * 1.36
    _rounded(tag_x, detail_y - tag_h / 2, tag_w, tag_h, small * 0.24, AMBER)
    draw_text(bold, label, tag_x + tag_w / 2, detail_y, tag_font, rl.BLACK, 0.5)
  if detail:
    draw_text(medium, detail, left + tag_w + gap if anchor == 1.0 else left, detail_y, small, GREY)


def draw_around_car(state: TireState, color: int, metric: bool, cx: float, top: float, height: float, size: int, gap: float) -> None:
  """The car centered on cx with each number beside its tire."""
  half = car_width(height) / 2
  draw_car(cx - half, top, height, color, tire_colors(state))
  for i in range(4):
    left = i % 2 == 0
    draw_corner(state, i, metric, cx - half - gap if left else cx + half + gap, axle_y(top, height, i // 2) - size * 0.24, size, 1.0 if left else 0.0)


def unplaced(state: TireState) -> bool:
  """Values to show, and no telling which tire each is from."""
  return state.car_on and bool(state.reading) and not state.placed


def draw_swatch(i: int, cx: float, cy: float, radius: float, selected: bool) -> None:
  center = rl.Vector2(round(cx), round(cy))
  rl.draw_circle_v(center, radius, rl.Color(*CAR_COLORS[i].swatch, 255))
  rl.draw_ring(center, radius - 1.5, radius, 0, 360, 64, DASH)
  if i == LINE_DRAWING:
    h = radius * 1.35
    glyph = gui_app.texture(f"{ASSETS}/glyph.png", round(car_width(h)), round(h))
    rl.draw_texture_ex(glyph, rl.Vector2(center.x - glyph.width // 2, center.y - glyph.height // 2), 0.0, 1.0, OLD_VALUE)
  if selected:
    rl.draw_ring(center, radius * 1.14, radius * 1.26, 0, 360, 64, WHITE)


# The order the swatches are shown in, as indices into CAR_COLORS: black, the grays and white, then red,
# the blues and the line drawing. Apart from that list's own order, which TireCarColor stores.
SWATCH_ORDER = (5, 0, 2, 3, 4, 1, 6, 7, 8)


class SwatchGrid:
  """The nine car colors in rows. Each swatch takes touches over its whole cell."""

  def __init__(self, columns: int, radius: float, cell_w: float, cell_h: float):
    self.columns, self.radius, self.cell_w, self.cell_h = columns, radius, cell_w, cell_h
    self._x = self._y = 0.0

  def cell(self, i: int) -> rl.Rectangle:
    row, column = divmod(SWATCH_ORDER.index(i), self.columns)
    return rl.Rectangle(self._x + column * self.cell_w, self._y + row * self.cell_h, self.cell_w, self.cell_h)

  def draw(self, x: float, y: float, selected: int) -> None:
    self._x, self._y = x, y
    for i in range(len(CAR_COLORS)):
      c = self.cell(i)
      draw_swatch(i, c.x + c.width / 2, c.y + c.height / 2, self.radius, i == selected)

  def hit(self, pos) -> int | None:
    point = rl.Vector2(pos.x, pos.y)
    return next((i for i in range(len(CAR_COLORS)) if rl.check_collision_point_rec(point, self.cell(i))), None)
