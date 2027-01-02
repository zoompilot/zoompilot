"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl

from openpilot.system.ui.sunnypilot.lib.application import GuiApplicationExt


class MenuFrames(GuiApplicationExt):
  """The big UI's menus."""
  def warm_font(self, font: rl.Font) -> None:
    """Draw with a font before the first frame. Its first use takes 50 ms on a comma 3X: raylib goes through its whole
    picture of every character, and again for small sizes."""
    for size in (92, 50):
      rl.draw_text_ex(font, "0", rl.Vector2(0, 0), size, 0, rl.WHITE)
