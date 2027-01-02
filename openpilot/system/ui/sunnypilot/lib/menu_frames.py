"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time
from typing import TYPE_CHECKING

import raylib_nb as rl

from openpilot.common.hardware import COMMA_HARDWARE
from openpilot.system.ui.sunnypilot.lib.application import GuiApplicationExt, OFFSCREEN, PANEL_FPS

if TYPE_CHECKING:
  from openpilot.system.ui.lib.application import MouseState


class MenuFrames(GuiApplicationExt):
  """The big UI's menus: a touch ends the wait for the next frame."""
  _mouse: "MouseState"
  _should_render: bool

  def __init__(self):
    super().__init__()
    self._wake_on_touch = False
    self._frame_start = 0.0

  def set_target_fps(self, fps: int, wake_on_touch: bool = False) -> None:
    """With wake_on_touch, a touch is drawn at once and not with the next frame that is due."""
    if fps == self._target_fps and wake_on_touch == self._wake_on_touch:
      return
    self._target_fps = fps
    self._wake_on_touch = wake_on_touch
    if not OFFSCREEN:
      rl.set_target_fps(0 if COMMA_HARDWARE and (wake_on_touch or fps >= PANEL_FPS) else fps)

  def warm_font(self, font: rl.Font) -> None:
    """Draw with a font before the first frame. Its first use takes 50 ms on a comma 3X: raylib goes through its whole
    picture of every character, and again for small sizes."""
    for size in (92, 50):
      rl.draw_text_ex(font, "0", rl.Vector2(0, 0), size, 0, rl.WHITE)

  def _wait_for_touch(self) -> None:
    """In an idle menu, the wait for the next frame: in place of raylib's, which nothing can cut short."""
    if COMMA_HARDWARE and self._wake_on_touch and self._should_render:
      self._mouse.touched.wait(max(0.0, self._frame_start + 1 / self._target_fps - time.monotonic()))
    self._mouse.touched.clear()  # before the events are read: one that comes after is not lost
    self._frame_start = time.monotonic() if self._should_render else 0.0  # the first picture once the screen is on is not waited for
