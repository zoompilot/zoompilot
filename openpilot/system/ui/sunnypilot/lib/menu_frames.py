"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

import raylib_nb as rl

from openpilot.common.hardware import COMMA_HARDWARE
from openpilot.system.ui.sunnypilot.lib.application import GuiApplicationExt, OFFSCREEN, PANEL_FPS
from openpilot.system.ui.sunnypilot.lib.same_picture import SamePicture

if TYPE_CHECKING:
  from openpilot.system.ui.lib.application import MouseState


class MenuFrames(GuiApplicationExt):
  """The big UI's menus: frames that show nothing new are left out, and a touch ends the wait for the next one."""
  _mouse: "MouseState"
  _mouse_events: list
  _nav_stack: list
  _should_render: bool
  _show_fps: bool
  _show_touches: bool
  _grid_size: int
  _dim_color: rl.Color

  def __init__(self):
    super().__init__()
    self._wake_on_touch = False
    self._frame_start = 0.0
    self._same_picture = SamePicture()
    self._skip_same = False
    self._skipped = False
    self._vblank = 0.0

  def set_target_fps(self, fps: int, wake_on_touch: bool = False) -> None:
    """With wake_on_touch, a touch is drawn at once and not with the next frame that is due."""
    if fps == self._target_fps and wake_on_touch == self._wake_on_touch:
      return
    self._target_fps = fps
    self._wake_on_touch = wake_on_touch
    if not OFFSCREEN:
      rl.set_target_fps(0 if COMMA_HARDWARE and (wake_on_touch or fps >= PANEL_FPS) else fps)

  def skip_same_picture(self, skip: bool) -> None:
    """Whether frames that show the same as the last one are left out, from the next frame on."""
    self._skip_same = skip

  def clear_screen(self) -> None:
    """to black. The menus' own, faster one is not for the camera views or the comma four."""
    if self._skip_same:
      self._same_picture.clear()
    else:
      rl.clear_background(rl.BLACK)

  def warm_font(self, font: rl.Font) -> None:
    """Draw with a font before the first frame. Its first use takes 50 ms on a comma 3X: raylib goes through its whole
    picture of every character, and again for small sizes."""
    for size in (92, 50):
      rl.draw_text_ex(font, "0", rl.Vector2(0, 0), size, 0, rl.WHITE)

  def keep_background(self, name: str, x: float, draw: Callable[[], None]) -> None:
    """Before the first frame: a still background, from x to the right edge of the screen, for paste_background()."""
    rl.begin_drawing()  # never ended, as nothing is to be shown. on a Mac the pixels' scale is only set here
    rl.rl_push_matrix()
    rl.rl_scalef(self._scale, self._scale, 1.0)
    self._same_picture.keep(name, x / self._width, draw)
    rl.rl_pop_matrix()

  def paste_background(self, name: str) -> None:
    self._same_picture.paste(name)

  def part_done(self) -> None:
    """To call when what was drawn so far is a part of the screen that nothing else draws on: see SamePicture."""
    over = self._show_fps or self._show_touches or self._show_mouse_coords or self._grid_size or self._dim_color.a
    self._same_picture.part_done(alone=len(self._nav_stack) == 1 and not over)

  def _screen_off_wait(self, seconds: float) -> None:
    """until the next look at whether the screen is to come on. a touch turns it on at once, if it was the menus that went dark"""
    if not self._skip_same:
      time.sleep(seconds)
    elif not self._mouse_events:  # what they do is only seen to after this
      self._mouse.touched.wait(seconds)

  def _wait_for_touch(self) -> None:
    """The wait for the next frame, where the panel's vblank doesn't make it: after one that was left out, and in an idle
    menu, in place of raylib's wait, which nothing can cut short."""
    if not self._should_render:
      self._same_picture.forget()
    elif self._skipped and not OFFSCREEN:
      # as if it had waited for the vblank: in step with the last one that a frame did wait for
      period, now = 1 / self._target_fps, time.monotonic()
      self._mouse.touched.wait(period - (now - self._vblank) % period)
    elif COMMA_HARDWARE and self._wake_on_touch:
      self._mouse.touched.wait(max(0.0, self._frame_start + 1 / self._target_fps - time.monotonic()))
    self._mouse.touched.clear()  # before the events are read: one that comes after is not lost
    self._frame_start = time.monotonic() if self._should_render else 0.0  # the first picture once the screen is on is not waited for

  def _begin_frame(self) -> None:
    self._same_picture.set_enabled(self._skip_same)
    rl.begin_drawing()
    self._same_picture.start()

  def _show_frame(self) -> None:
    self._skipped = self._same_picture.finish()
    if not self._skipped:
      super()._show_frame()
      self._vblank = time.monotonic()
