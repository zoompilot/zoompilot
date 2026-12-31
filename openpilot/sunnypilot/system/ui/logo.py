"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math

import raylib_nb as rl

from openpilot.system.ui.lib.application import FONT_SCALE, gui_app
from openpilot.system.ui.widgets import Widget

IMAGES = "../../sunnypilot/selfdrive/assets/images/"
Z_ASSET = IMAGES + "logo_z.png"                 # side by side: the z's two bars, and the whole diagonal in white
WORDMARK_ASSET = IMAGES + "logo_wordmark.png"   # cropped to its ink

# the logo is "zoompilot" in Audiowide, in font units here. First the z: its box, and the lane between its bars
Z_W, Z_H = 1082, 1081
LANE_TOP, LANE_H = 260, 561
# then the word: a line of text and how far it advances, and the box its ink takes in that
LINE_H, ADVANCE = 2611, 10934
INK_X, INK_Y, INK_W, INK_H = 75, 489, 10810, 1876

# the lane's dashes: each this much longer than the one beyond it, and half the gap between two
GROW, HALF_GAP = 1.3, .13
COLORS = ((224, 48, 74), (194, 171, 134), (127, 147, 157))   # in the order the dashes set off: soul red, zircon sand, polymetal

CRUISE = 1.4            # dashes a second
EASE_IN = .5            # s it takes them to get up to that from standing still
SURGE = .10             # dashes a second faster for each percent the bar still has to catch up
MAX_STEP = .3           # dashes a frame: on starved frames they slow down rather than flicker
CATCH_UP = .45          # s
BELOW = .30, .30        # when what stands below the logo comes in, and how long it takes, in s


def _ease(age: float, start: float, duration: float) -> float:
  t = min(max((age - start) / duration, 0.0), 1.0)
  return 1 - (1 - t) ** 3


def _lane(u: float) -> float:
  """how far down the z a point of the road is, in font units. u counts dashes from the far bar"""
  return LANE_TOP + LANE_H * (GROW ** (u + HALF_GAP) - 1) / (GROW ** (3 + 2 * HALF_GAP) - 1)


class BootLogo:
  """The z while the device starts. Its first frame is the logo at rest, which the screens before it show in the same
  place (system/boot_logo). Then lane dashes run toward you down it for as long as the wait lasts. They cruise, and speed
  up while the build moves on. Every frame is the logo."""

  def __init__(self, height: int):
    self._k = height / Z_H
    self.width, self.height = round(Z_W * self._k), height
    self._art = gui_app.texture(Z_ASSET, 2 * self.width, height, keep_aspect_ratio=False)
    self._start: float | None = None
    self._last = 0.0
    self._gone = 3.0       # dashes that have set off: at rest, the three in the lane
    self._target = 0.0
    self.progress = 0.0    # percent, gliding to the last one set
    self.below_alpha = 0.0  # how far what stands below the logo has faded in

  def set_progress(self, percent: float) -> None:
    self._target = percent
    if percent < self.progress:   # another build attempt
      self.progress = percent

  def _advance(self) -> None:
    now = rl.get_time()
    if self._start is None:
      self._start = self._last = now
    dt, age = now - self._last, now - self._start
    self._last = now
    behind = self._target - self.progress
    self._gone += min((CRUISE + SURGE * behind) * (1 - math.exp(-age / EASE_IN)) * dt, MAX_STEP)
    self.progress += behind * (1 - math.exp(-dt / CATCH_UP))
    self.below_alpha = _ease(age, *BELOW)

  def _draw_part(self, tile: int, x: int, y: int, top: float, w: float, h: float, tint: rl.Color) -> None:
    s = self._art.height / self.height   # 1 but in a scaled window
    src = rl.Rectangle(tile * self.width * s, top * s, w * s, h * s)
    rl.draw_texture_pro(self._art, src, rl.Rectangle(x, y + top, w, h), rl.Vector2(0, 0), 0.0, tint)

  def _draw_dashes(self, x: int, y: int) -> None:
    # The dashes' ends are level, so each is some rows of the diagonal. Its first and last row are faded by how much
    # of them it covers, or it would jump from row to row
    newest = math.floor(self._gone)
    for i in range(newest - 3, newest + 1):
      far, near = max(self._gone - 1 - i + HALF_GAP, HALF_GAP), min(self._gone - i - HALF_GAP, 3 - HALF_GAP)
      if near <= far:
        continue
      top, bottom, color = _lane(far) * self._k, _lane(near) * self._k, COLORS[i % 3]
      first, last = math.ceil(top), math.floor(bottom)
      if last > first:
        self._draw_part(1, x, y, first, self.width, last - first, rl.Color(*color, 255))
      for row, cover in ((first - 1, first - top), (last, bottom - last)) if last >= first else ((last, bottom - top),):
        if cover > .01:
          self._draw_part(1, x, y, row, self.width, 1, rl.Color(*color, round(255 * cover)))

  def draw(self, center: rl.Vector2) -> None:
    self._advance()
    x, y = round(center.x - self.width / 2), round(center.y - self.height / 2)
    self._draw_part(0, x, y, 0, self.width, self.height, rl.WHITE)
    self._draw_dashes(x, y)


class Wordmark(Widget):
  """The whole logo, for where its name would be set in Audiowide: the same size and place as that text"""

  def __init__(self, font_size: int):
    super().__init__()
    self.font_size = font_size
    k = font_size * FONT_SCALE / LINE_H
    self.set_rect(rl.Rectangle(0, 0, ADVANCE * k, LINE_H * k))
    self._ink = rl.Rectangle(INK_X * k, INK_Y * k, round(INK_W * k), round(INK_H * k))
    self._art = gui_app.texture(WORDMARK_ASSET, self._ink.width, self._ink.height, keep_aspect_ratio=False)

  def _render(self, rect: rl.Rectangle) -> None:
    # on whole pixels, or it blurs
    dst = rl.Rectangle(round(rect.x + self._ink.x), round(rect.y + self._ink.y), self._ink.width, self._ink.height)
    rl.draw_texture_pro(self._art, rl.Rectangle(0, 0, self._art.width, self._art.height), dst, rl.Vector2(0, 0), 0.0, rl.WHITE)
