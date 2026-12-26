"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import random
import time

import raylib_nb as rl

from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.sunnypilot.widgets.logo_ribbon import HUES, LogoRibbon
from openpilot.system.ui.widgets import Widget

FADE_IN = 1.5  # s from black to full brightness


class ScreenSaverSP(Widget):
  def __init__(self, params: Params | None = None):
    super().__init__()
    self.set_rect(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
    self._params = params or Params()
    self._picture: LogoRibbon | None = None  # only held while showing
    self._last_draw = 0.0
    self._start_time: float | None = None
    self._dismiss = False
    self._screensaver_timeout = 300

  @property
  def covers_screen(self) -> bool:
    return True

  @property
  def is_active(self) -> bool:
    return self._start_time is not None and not self._dismiss

  @property
  def was_dismissed(self) -> bool:
    return self._dismiss

  def initialize(self):
    self._screensaver_timeout = self._params.get("ScreenSaverTimeout", return_default=True)
    if self._start_time is None:
      self._start_time = time.monotonic()
    self._dismiss = False

  def hide_event(self):
    super().hide_event()
    self._dismiss = False
    self._start_time = None
    self._picture = None

  def _handle_mouse_release(self, mouse_pos):
    self._dismiss = True
    self._start_time = None
    gui_app.pop_widget()
    return super()._handle_mouse_release(mouse_pos)

  def _update_state(self):
    super()._update_state()
    if self._start_time and time.monotonic() - self._start_time > self._screensaver_timeout:
      self._dismiss = True
      self._start_time = None

  def _render(self, rect: rl.Rectangle):
    self.set_rect(rect)
    if self._start_time is None:  # done, and about to be closed
      rl.clear_background(rl.BLACK)
      return -1

    now = time.monotonic()
    if self._picture is None:
      # the ribbon never repeats, so each run starts somewhere else along its drift, and in any of its colors
      try:
        self._picture = LogoRibbon(int(rect.width), int(rect.height), random.uniform(0, 3600), random.randrange(len(HUES)))
      except (OSError, AttributeError):  # its library is missing or stale. The screen goes dark as it would without a saver
        cloudlog.exception("screen saver can't draw")
        self._dismiss = True
        self._start_time = None
        rl.clear_background(rl.BLACK)
        return -1
      self._start_time = self._last_draw = now
    t = now - self._start_time
    self._picture.update(t, min(now - self._last_draw, 0.5))
    self._last_draw = now
    self._picture.draw(t)

    if t < FADE_IN:
      rl.draw_rectangle_rec(rect, rl.Color(0, 0, 0, int(255 * (1 - t / FADE_IN))))
    return -1
