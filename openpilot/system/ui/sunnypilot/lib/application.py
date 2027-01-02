"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import os
import time

import numpy as np
import raylib_nb as rl

from openpilot.common.hardware import COMMA_HARDWARE, HARDWARE

SHOW_MOUSE_COORDS = os.getenv("SHOW_MOUSE_COORDS") == "1"
SUNNYPILOT_UI = os.getenv("SUNNYPILOT_UI", "1") == "1"
OFFSCREEN = os.getenv("OFFSCREEN") == "1"

PANEL_FPS = 60  # the panels' refresh rate
# the big UI's rate on every screen without a camera view. FPS still sets one rate for everything
MENU_FPS = int(os.getenv("UI_MENU_FPS", os.getenv("FPS", str(PANEL_FPS))))
MENU_IDLE = 3.0  # s after the last touch that the menus keep MENU_FPS, longer than a flicked list coasts

# A frame for the comma 3X is rotated into one of two buffers, and copied from there to the panel from the next refresh on. One
# that isn't ready 1.2 ms before it waits for another refresh, but rl.end_drawing() returns at the first one all the same. The UI
# would then be one frame ahead, and every frame from there on drawn into the buffer that is being copied, which tears, until
# something makes it pause.
TWO_BUFFERS = HARDWARE.get_device_type() in ("tici", "tizi")
REFRESH_TIME = "/sys/class/drm/card0/sde-crtc-0/vsync_event"  # of the last one: VSYNC=ns
ROTATION = 0.0044  # s from rl.end_drawing() to a rotated frame, always the same
IN_TIME = 0.0016  # s that it has to be ready before the refresh, with some margin
# the display turns off 66 ms after a frame. one that comes meanwhile can take most of a refresh longer, a later one 2.4 ms
TURNING_OFF, OFF, WAKE = 0.055, 0.1, 0.0024  # s since the last frame was shown, and s


class GuiApplicationExt:
  _width: int
  _scale: float
  _scaled_width: int
  _target_fps: int

  def __init__(self):
    self._show_mouse_coords = SHOW_MOUSE_COORDS
    self._shown = 0.0
    self._refresh_file = os.open(REFRESH_TIME, os.O_RDONLY) if TWO_BUFFERS and os.path.exists(REFRESH_TIME) else None

  @staticmethod
  def sunnypilot_ui() -> bool:
    return SUNNYPILOT_UI

  def _draw_mouse_coordinates(self, font):
    mouse_pos = rl.get_mouse_position()
    coords_text = f"X:{int(mouse_pos.x)}, Y:{int(mouse_pos.y)}"

    green_color = rl.Color(0, 159, 47, 255)  # Match the green color of FPS counter

    # Calculate text width to position it at the right edge; estimate width based on text length
    # Each character is approximately 10-12 pixels wide at font size 20
    estimated_text_width = len(coords_text) * 11

    # Position text at the top right corner, 10px from the top
    screen_width = self._scaled_width if self._scale != 1.0 else self._width
    text_pos = rl.Vector2(screen_width - estimated_text_width - 10, 6)

    # Draw the text
    rl.draw_text_ex(font, coords_text, text_pos, 20, 0, green_color)

  def set_show_mouse_coords(self, show: bool):
    self._show_mouse_coords = show

  def set_target_fps(self, fps: int) -> None:
    """Change the frame rate while running. A widget built after this animates at the new rate: its filters
    take their time step from target_fps when they are made."""
    if fps == self._target_fps:
      return
    self._target_fps = fps
    if not OFFSCREEN:
      # at the panel's rate the vblank paces the frames: a timer beside it drifts and drops some
      rl.set_target_fps(0 if COMMA_HARDWARE and fps >= PANEL_FPS else fps)

  def _last_refresh(self) -> float:
    """when it was. end_drawing() can return a little later, if the core was busy"""
    return int(os.pread(self._refresh_file, 64, 0).split(b"=")[1]) / 1e9

  def _show_frame(self) -> None:
    """rl.end_drawing(). A frame that came too late for the refresh is waited for, so that the next one doesn't tear it."""
    start = time.monotonic()
    rest = start - self._shown
    rl.end_drawing()
    if self._refresh_file is not None:
      early = self._last_refresh() - (start + ROTATION)
      # at the first refresh it was ready for. end_drawing() can return long after: the first one after a start takes 70 ms
      self._shown = start + ROTATION + early % (1 / PANEL_FPS)
      if early < IN_TIME + (WAKE if rest > OFF else 0) or TURNING_OFF < rest <= OFF:
        time.sleep(1 / PANEL_FPS)

  def grayscale_texture(self, asset_path: str, width: int, height: int) -> rl.Texture:
    """texture(), in greyscale with its alpha kept: a control that is on but greyed out."""
    cache_key = f"grayscale:{asset_path}_{width}_{height}"
    if cache_key in self._textures:
      return self._textures[cache_key]

    from importlib.resources import as_file
    from openpilot.system.ui.lib.application import ASSETS_DIR
    with as_file(ASSETS_DIR.joinpath(asset_path)) as fspath:
      image = self._load_image_from_path(fspath.as_posix(), width, height)
    # raylib's ImageColorGrayscale weights, alpha kept
    assert image.format == rl.PixelFormat.PIXELFORMAT_UNCOMPRESSED_R8G8B8A8, f"{asset_path}: expected RGBA8"
    w, h = image.width, image.height
    rgba = np.frombuffer(image.to_bytes(w * h * 4), dtype=np.uint8).reshape(h, w, 4).copy()
    rgba[..., :3] = (rgba[..., :3] @ np.array([0.299, 0.587, 0.114]))[..., None].astype(np.uint8)
    texture = self._load_texture_from_image(image)
    rl.update_texture(texture, rgba)
    if self._scale != 1.0:
      texture.width, texture.height = width, height   # logical size, as texture() sets it

    self._textures[cache_key] = texture
    return texture
