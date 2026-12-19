"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math

import raylib_nb as rl

from openpilot.system.ui.lib.application import gui_app

# the dim zoompilot logo, and beside it a lit crop of each of its 8 tiles, built from
# zoompilot_logo.svg by sunnypilot/system/ui/tools/build_glow_logo.py
ASSET = "../../sunnypilot/selfdrive/assets/images/spinner_zoompilot_glow.png"
ATLAS = (528, 360, 360)  # width, height, logo side
TILES = (  # atlas x, y, w, h -> logo x, y, in the order the glow visits them
  (364, 4, 77, 70, 84, 28),
  (446, 4, 77, 70, 162, 28),
  (364, 78, 77, 70, 240, 28),
  (446, 78, 78, 70, 174, 106),
  (364, 152, 78, 70, 108, 184),
  (446, 152, 77, 70, 43, 262),
  (364, 226, 77, 70, 121, 262),
  (446, 226, 77, 70, 199, 262),
)
PEAKS = (0.474, 0.678, 0.874, 1.136, 1.385, 1.651, 1.853, 2.050)  # when each tile is brightest (s)
PERIOD = 2.5  # seconds per lap of the Z
RISE = 0.106  # each tile lights up quickly (Gaussian sigma, s)
FALL = 0.277  # and fades out more slowly


def _brightness(t: float, peak: float) -> float:
  """0..1 for a tile peaking at `peak`, on a loop: a tail that runs past the end of a lap
  carries on into the next instead of being cut off."""
  d = (t - peak + PERIOD / 2) % PERIOD - PERIOD / 2
  return math.exp(-0.5 * (d / (RISE if d < 0 else FALL)) ** 2)


class GlowLogo:
  """The boot spinner's logo, a glow travelling along the Z. Each tile's brightness is worked
  out from the clock, so the animation is smooth at any frame rate and keeps no state."""

  def __init__(self):
    self._size = 0.0
    self._atlas: rl.Texture | None = None

  def _load(self, size: float) -> rl.Texture:
    # load the atlas resampled so the logo is `size` pixels: 1:1 at the atlas's own size, and
    # never minified by bilinear sampling at draw time, which would alias on the small UI
    if self._atlas is None or size != self._size:
      k = size / ATLAS[2]
      self._atlas = gui_app.texture(ASSET, ATLAS[0] * k, ATLAS[1] * k)
      self._size = size
    return self._atlas

  def draw(self, center: rl.Vector2, size: float) -> None:
    atlas = self._load(size)
    t = rl.get_time()
    kx, ky = atlas.width / ATLAS[0], atlas.height / ATLAS[1]  # atlas pixels -> texture pixels
    scale = size / ATLAS[2]  # logo pixels -> screen pixels
    x0, y0 = center.x - size / 2.0, center.y - size / 2.0
    origin = rl.Vector2(0, 0)
    side = ATLAS[2]
    rl.draw_texture_pro(atlas, rl.Rectangle(0, 0, side * kx, side * ky), rl.Rectangle(x0, y0, size, size), origin, 0.0, rl.WHITE)
    for (sx, sy, w, h, dx, dy), peak in zip(TILES, PEAKS, strict=True):
      alpha = round(255 * _brightness(t, peak))
      if alpha == 0:
        continue
      src = rl.Rectangle(sx * kx, sy * ky, w * kx, h * ky)
      dst = rl.Rectangle(x0 + dx * scale, y0 + dy * scale, w * scale, h * scale)
      rl.draw_texture_pro(atlas, src, dst, origin, 0.0, rl.Color(255, 255, 255, alpha))
