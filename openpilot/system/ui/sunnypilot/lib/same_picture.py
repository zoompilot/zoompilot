"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Leaves out the drawing of a frame that would show the same picture as the last one. Most of a menu's do: nothing moves.

A frame's raylib calls are compared, by value, with those of the last frame, whose picture is still in the screen buffer.
As long as they are the same they are only noted. If the frame ends that way, nothing is drawn or sent to the panel.
At the first one that differs the noted ones are made, and the rest of the frame draws as it always does. So anything
that changes on the screen is drawn, whatever changed it, and no widget has to know about this.
"""
import time
from collections.abc import Callable

import numpy as np
import raylib_nb as rl

from openpilot.system.ui.lib.multilang import multilang

MAX_AGE = 1.0  # s. the picture is drawn and sent this often even so, in case something else has touched the panel
MAX_FRAME_TIME = 1 / 20  # s. what stood still doesn't start to move with a jump

# what the draw calls take, as values and back: a widget can change a struct it has drawn with
STRUCTS: dict[type, Callable] = {
  rl.Rectangle: lambda r: (r.x, r.y, r.width, r.height),
  rl.Vector2: lambda v: (v.x, v.y),
  rl.Color: lambda c: (c.r, c.g, c.b, c.a),
}
VALUES: dict[type, Callable | None] = {
  **STRUCTS,
  # these stay the same for as long as they are loaded
  rl.Texture: lambda t: (t.id, t.width, t.height),
  rl.Font: lambda f: f.texture.id,
  int: None, float: None, str: None, bool: None,
}

STATE = {"begin_scissor_mode", "end_scissor_mode", "rl_push_matrix", "rl_pop_matrix", "rl_scalef", "rl_translatef"}  # for what follows
NOTED = {n for n in dir(rl) if n.startswith("draw_")} - {"draw_fps"} | {"clear_background"} | STATE
# these change pixels, or a texture, in a way their arguments don't tell
OTHERS = {"draw_fps", "begin_shader_mode", "begin_texture_mode", "update_texture", "unload_texture", "unload_font"}
CPU_OTHERS = {"blit", "nv12", "polygon", "rect", "screen", "target", "target_raylib", "triangles"}

screen = rl.cpu.screen  # raylib's own
BLACK = int(np.array([0, 0, 0, 255], np.uint8).view(np.uint32)[0])


class SamePicture:
  def __init__(self):
    self._pixels: dict[str, np.ndarray] = {}
    self.paste = self._note(self._paste)  # by name, in less time than it takes to fill a large area
    self.clear = self._note(self._clear)
    self._real: dict[str, Callable] = {}
    self._real_cpu: dict[str, Callable] = {}
    self._last: list[tuple] | None = None  # the calls behind the picture on the screen. None: unknown
    self._last_t = 0.0
    self._start_t = 0.0
    self._frame_time = 0.0
    self._calls: list[tuple] = []
    self._noted: list[tuple[Callable, tuple, tuple]] = []  # not made yet
    self._noting = False
    self._known = False  # the calls so far tell the whole picture

  def set_enabled(self, enabled: bool) -> None:
    """Between frames. While off, raylib's own functions are back in place, at no cost to who calls them."""
    if enabled == bool(self._real):
      return
    if enabled:
      self._real = {n: getattr(rl, n) for n in NOTED | OTHERS | {"get_frame_time"}}
      self._real_cpu = {n: getattr(rl.cpu, n) for n in CPU_OTHERS}
      vars(rl).update({n: self._note(f) if n in NOTED else self._other(f) for n, f in self._real.items()})
      vars(rl).update(get_frame_time=lambda: self._frame_time)  # raylib's own is that of the last frame it has drawn
      vars(rl.cpu).update({n: self._other(f) for n, f in self._real_cpu.items()})
    else:
      vars(rl).update(self._real)
      vars(rl.cpu).update(self._real_cpu)
      self._real, self._real_cpu = {}, {}
    self.forget()

  def forget(self) -> None:
    """The next frame is drawn whatever it shows."""
    self._last = None

  def start(self) -> None:
    now = time.monotonic()
    self._frame_time, self._start_t = min(now - self._start_t, MAX_FRAME_TIME), now
    self._calls = [(multilang.language,)]  # picks the font for some of them
    self._noted = []
    self._known = bool(self._real)
    self._noting = self._known and self._last is not None and self._last[:1] == self._calls and now - self._last_t < MAX_AGE

  def part_done(self, alone: bool) -> None:
    """What was drawn so far fills a part of the screen that the rest of the frame stays out of: if it is the same as in the
    last frame, it is left as it is even when the rest differs. alone: nothing is drawn over the whole screen either."""
    call = (self.part_done, alone)
    if self._noting and alone and self._last is not None and self._last[len(self._calls):len(self._calls) + 1] == [call]:
      state = [self._real[n] for n in STATE]
      self._noted = [noted for noted in self._noted if noted[0] in state]
    self._calls.append(call)

  def finish(self) -> bool:
    """Whether the frame shows the same picture as the last, and nothing was drawn for it."""
    if self._noting and len(self._calls) == len(self._last or ()):
      self._noting = False
      return True
    self._draw_noted()
    self._last, self._last_t = (self._calls if self._known else None), time.monotonic()
    return False

  def keep(self, name: str, left: float, draw: Callable[[], None]) -> None:
    """What draw() draws on the part of the screen right of left, from 0 to 1, for paste(). Not during a frame."""
    x = round(left * screen().shape[1])
    before = screen()[:, x:].copy()
    draw()
    pixels = screen()[:, x:]
    self._pixels[name] = pixels.copy()
    np.copyto(pixels, before)

  def _paste(self, name: str) -> None:
    pixels = self._pixels[name]
    np.copyto(screen()[:, -pixels.shape[1]:], pixels)

  @staticmethod
  def _clear() -> None:
    """rl.clear_background(rl.BLACK), in a quarter of the time"""
    pixels = screen()
    np.frombuffer(memoryview(pixels).cast("B"), np.uint32).fill(BLACK)

  def _draw_noted(self) -> None:
    if self._noting:
      self._noting = False
      for f, args, call in self._noted:
        f(*(type(a)(*v) if type(a) in STRUCTS else a for a, v in zip(args, call[1:], strict=True)))
      self._noted = []

  def _note(self, f: Callable) -> Callable:
    def noted(*args, **kwargs):
      if not self._known or kwargs:
        self._unknown()
        return f(*args, **kwargs)
      try:
        values = [a if (read := VALUES[type(a)]) is None else read(a) for a in args]
      except KeyError:
        self._unknown()
        return f(*args)
      call = (f, *values)
      self._calls.append(call)
      if self._noting:
        last, i = self._last, len(self._calls) - 1
        if last is not None and i < len(last) and last[i] == call:
          self._noted.append((f, args, call))
          return None
        self._draw_noted()
      return f(*args)
    return noted

  def _other(self, f: Callable) -> Callable:
    def other(*args, **kwargs):
      self._unknown()
      return f(*args, **kwargs)
    return other

  def _unknown(self) -> None:
    self._draw_noted()
    self._known = False
