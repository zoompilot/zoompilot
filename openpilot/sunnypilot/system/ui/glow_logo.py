"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math

import raylib_nb as rl

from openpilot.system.ui.lib.application import gui_app

# three squares side by side: the logo's stripes unlit, then lit, the odd ones apart from the even so their glow has room
ASSET = "../../sunnypilot/selfdrive/assets/images/spinner_zoompilot_glow.png"
LOOP = 2.5     # s for the light to trace the Z, and for the logo to go dark again
GLOW = 0.0417  # how far a stripe's glow reaches above and below it. This and the rest in parts of the square
# each stripe's top, bottom, left and right. Then when the light enters it, and how long it takes to cross it, in s.
# It goes right along the bars and left down the middle, as a Z is written
STRIPES = [
  (.1300, .1859, .171, .950, .00, .55), (.2009, .2569, .158, .938, .07, .55),
  (.2730, .3371, .500, .916, .62, -.12), (.3546, .4277, .383, .811, .75, -.12),
  (.4467, .5302, .251, .692, .88, -.12), (.5508, .6459, .102, .558, 1.01, -.12),
  (.6685, .7768, .066, .855, 1.12, .55), (.8014, .8700, .050, .832, 1.19, .55),
]


def _level(age: float) -> float:
  """how lit a spot is, this long after the light reached it"""
  rise = min(age / .22, 1.0)
  return rise * rise * (3 - 2 * rise) * math.exp(-max(age - .22, 0.0) / .33)


class GlowLogo:
  """The boot spinner's logo. The light's place comes from the global clock, so the loop keeps no
  per-frame state and skips ahead rather than slowing when the UI drops a frame."""

  def __init__(self, size: int):
    self._size = size
    self._art = gui_app.texture(ASSET, 3 * size, size)
    # The light is drawn in upright slices, thin enough that the steps between them don't show
    step = max(2, round(size / 120))
    self._slices: list[tuple[rl.Rectangle, float]] = []
    for i, (top, bottom, left, right, start, cross) in enumerate(STRIPES):
      y0, y1 = round((top - GLOW) * size), round((bottom + GLOW) * size)
      for x in range(0, size, step):
        along = min(max(((x + step / 2) / size - left) / (right - left), 0.0), 1.0)
        reached = start + (cross * along if cross > 0 else cross * (along - 1))
        if left - GLOW < (x + step) / size and x / size < right + GLOW:
          self._slices.append((rl.Rectangle((1 + i % 2) * size + x, y0, min(step, size - x), y1 - y0), reached))

  def draw(self, center: rl.Vector2) -> None:
    size, now = self._size, rl.get_time()
    left, top = round(center.x - size / 2), round(center.y - size / 2)
    rl.draw_texture_pro(self._art, rl.Rectangle(0, 0, size, size), rl.Rectangle(left, top, size, size), rl.Vector2(0, 0), 0.0, rl.WHITE)
    for src, reached in self._slices:
      alpha = round(255 * _level((now - reached) % LOOP))
      if alpha > 2:
        dst = rl.Rectangle(left + src.x % size, top + src.y, src.width, src.height)
        rl.draw_texture_pro(self._art, src, dst, rl.Vector2(0, 0), 0.0, rl.Color(255, 255, 255, alpha))
