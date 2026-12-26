"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The screen saver's picture: a ribbon of light drifting through the zoompilot logo, a Z of eight stripes that
each glow in their own paint where the ribbon touches them. Each stripe floats at a depth of its own and wanders,
so the ribbon runs in front of some, behind others, and now and then right through one. They tip when it brushes
past, and it carries off their paint: it leaves clear glass, lit in the ribbon's color, until more wells up. The
gray paints are metal, and take on the ribbon's color instead.

The ribbon is a strip in space that slowly turns, drawn as threads running along it. Every thread lays
down the same light per length, so where the strip turns edge-on its threads crowd together and the fold
glows by itself. Threads are added up in one map of light, which is blurred for the glow and turned into
colors last. Nothing steers the ribbon, and the stripes only answer to where it happens to be.

This file moves the ribbon and the stripes. The picture itself is drawn by logo_ribbon.cc, from what Frame holds.

Lengths are in screen heights unless a name says px, with 0, 0 mid-screen, y up and z toward the viewer.
"""
import ctypes
import math
import os
import sys
import weakref
from pathlib import Path
from typing import NamedTuple

import numpy as np
import raylib_nb as rl

# ***** ribbon *****
NODES = 280                       # points along the strip
STRIP_WIDTH = 0.56
CAMERA = 2.5                      # how far away the viewer is
SPAN = 3.3                        # length of the strip, which runs off both sides of the screen
BRIGHTNESS = 0.55
LIGHT_MAX = 5.0                   # light saturates toward this where a fold stacks every thread in one spot

# red, blue, steel: each the strip's color and the color of its brightest folds
HUES = np.array([[(1.0, .035, .055), (1.0, .62, .50)], [(.10, .34, .95), (.72, .86, 1.0)],
                 [(.30, .42, .52), (.86, .93, 1.0)]])
HUE_HOLD, HUE_TRAVEL = 22.0, 16.0  # s a color stays, and s the next one takes to run along the strip
DRAW_THREADS = 8                  # at most, and no more than there are cores
HUE_STEPS = 48                    # colors between the two while it does
LEVELS = 4096                     # entries in the light to color table

# ***** logo, in its own units: 442 high *****
LOGO_UNITS = 442.0
LOGO_HEIGHT = 0.68                # of the screen
GROWTH = 1.13                     # each stripe is this many times as thick as the one above it
LAST = 2                          # but the last is only as thick as this one, counted from 0: a line under the red
BAR, SHORT = 460.0, 199.0         # length of the two stripes at the top and at the bottom, and of the four between
GAP = 12.0                        # between stripes, a little less at the top and more at the bottom
LEAN = 0.17633                    # tan 10 degrees
CORNER = 6.0
ROOM = 1.24, 1.12                 # a stripe's sprite is this many times its size, across and up, for it to lean into


class Stripes(NamedTuple):
  """from top to bottom. A stripe is a slanted box: its ends run slant to the left for every unit down"""
  middle: np.ndarray   # from the logo's middle, y down
  half_w: np.ndarray
  half_h: np.ndarray
  slant: np.ndarray


def _stripes() -> Stripes:
  thick = GROWTH ** np.append(np.arange(7.0), LAST)
  edges = LOGO_UNITS * np.append(0, np.cumsum(thick) / thick.sum())
  gaps = GAP * (.7 + .6 * edges / LOGO_UNITS)
  gaps[[0, -1]] = 0
  top, bottom = edges[:-1] + gaps[:-1] / 2, edges[1:] - gaps[1:] / 2
  y, bar = (top + bottom) / 2, np.isin(np.arange(8), (0, 1, 6, 7))
  # the four in the middle step from the right end of the top bars to the left end of the bottom ones
  run = (BAR - SHORT) / (edges[6] - edges[2])
  x = np.where(bar, BAR / 2, BAR - SHORT / 2 - run * (y - edges[2])) + LEAN * (LOGO_UNITS - y)
  middle = np.stack([x - (BAR + LEAN * LOGO_UNITS) / 2, y - LOGO_UNITS / 2], axis=1)
  parts = middle, np.where(bar, BAR, SHORT) / 2, (bottom - top) / 2, np.where(bar, 0, run) + LEAN
  return Stripes(*(p.astype(np.float32) for p in parts))


STRIPES = _stripes()
# eternal blue, deep crystal blue, white pearl, silver, polymetal gray, machine gray, soul red, jet black.
# Each paint lit from within: through the body, and at the core. The dark paints are lifted so they still read
PAINT = np.array([
  [(.028, .120, .330), (.13, .37, .84)], [(.012, .050, .200), (.05, .17, .62)], [(.50, .48, .44), (.98, .95, .88)],
  [(.215, .230, .250), (.58, .61, .65)], [(.075, .108, .135), (.26, .345, .41)], [(.058, .064, .072), (.170, .186, .208)],
  [(.42, .006, .014), (1.0, .045, .06)], [(.028, .030, .040), (.105, .115, .15)]], np.float32)
METAL = np.array([0, 0, .10, .22, .15, .55, 0, .45], np.float32)  # how far a lit paint takes on the ribbon's color
# Light soaks into a stripe where the ribbon is on it, spreads through the enamel and fades: a grid of cells per stripe
ROWS, COLS = 3, 24
CELL_W, CELL_H = 2 * STRIPES.half_w / COLS, 2 * STRIPES.half_h / ROWS
_down = np.broadcast_to((np.arange(ROWS)[None, :, None] - (ROWS - 1) / 2) * CELL_H[:, None, None], (8, ROWS, COLS))
CELL_AT = (np.arange(COLS) - (COLS - 1) / 2) * CELL_W[:, None, None] - _down * STRIPES.slant[:, None, None], _down  # their middles, x and y down
WARM_RATE, COOL_RATE = 2.4, 0.38  # per s
SPREAD = 700.0                    # logo units squared per s
HALO = 0.16                       # how strongly a lit stripe lights the air around it

# ***** how they act on each other *****
HOME = np.linspace(-.075, .075, 8)  # each stripe's depth from the logo's middle: the top one far back, the bottom one near
DEPTH = 0.12                      # how far from there it may float
WANDER = 7.0, 16.0                # s before it leaves for another depth. One that goes dark leaves at once
WANDER_PACE = 0.9                 # how fast it gets there
CARRY = 8.0                       # logo units per s that paint slides off under the ribbon
REFILL = 0.25                     # how fast more wells up, per s, so a stripe keeps most of its color
OVER_STRIPE = 0.90                # how far the ribbon takes on a lit stripe's color where it passes in front
CLEAR_BODY, CLEAR_CORE = 0.03, 0.25  # a stripe without paint, next to the ribbon's color
DYE_FADE = 3.2                    # how fast paint fades along the strip
# the paint the ribbon carries off from each stripe, and how readily: the grays would only bleach it
DYES = np.array([(.16, .50, 1.), (.10, .28, 1.), (1., .97, .90), (.80, .84, .90),
                 (.45, .62, .76), (.62, .62, .66), (1., .05, .07), (.34, .36, .50)], np.float32)
GIVES = np.array([1, 1, .55, .45, .8, .12, 1, .25], np.float32)

TABLE_RIM = 30                    # a stripe's surface is looked up on a fine grid, that reaches this many logo units past it
# the windows its gloss reflects: direction, brightness
WINDOWS = [(*(np.array(v) / np.linalg.norm(v)), bright) for v, bright in (((-.42, .70, .72), 1.5), ((.60, -.55, .70), .30))]


def _smoothstep(a: float, b: float, x):
  k = np.clip((x - a) / (b - a), 0.0, 1.0)
  return k * k * (3 - 2 * k)


def _edge(i: int, x: np.ndarray, y: np.ndarray) -> np.ndarray:
  """distance out from the edge of stripe i, and negative inside it. x, y from its middle, y down"""
  a, b, k = (float(v[i]) for v in STRIPES[1:])
  a, b = a - CORNER * math.hypot(1, k), b - CORNER                                # its four corners, before they are rounded
  corners = [(-a + b * k, -b), (a + b * k, -b), (a - b * k, b), (-a - b * k, b)]
  out = np.full(np.broadcast(x, y).shape, np.inf)
  for (x0, y0), (x1, y1) in zip(corners, corners[1:] + corners[:1], strict=True):
    ex, ey = x1 - x0, y1 - y0
    along = np.clip(((x - x0) * ex + (y - y0) * ey) / (ex * ex + ey * ey), 0, 1)
    out = np.minimum(out, np.hypot(x - x0 - along * ex, y - y0 - along * ey))
  inside = (np.abs(y) < b) & (np.abs(x + y * k) < a)
  return np.where(inside, -out, out) - CORNER


def _tone(light):
  """light, 0 up, to what the screen shows, 0 to 1"""
  return np.clip(((1 - np.exp(-1.25 * light)) ** (1 / 1.55) - 0.012) * 1.012, 0.0, 1.0)


def _hash(n):
  return np.modf(np.abs(np.sin(n * 127.1) * 43758.5453))[0]


class Strip(NamedTuple):
  """the strip at each node: a point at c across it (-0.5 to 0.5) is center + across * c + curl * (4c^2 - 0.35)"""
  center: np.ndarray
  across: np.ndarray
  curl: np.ndarray


def strip_at(t: float, s: np.ndarray) -> Strip:
  t += 40.0  # a start with a good shape
  x = (s - .5) * SPAN
  # center line and its direction
  c = np.stack([x + .08 * np.sin(1.7 * x + .06 * t + 1.3),
                .24 * np.sin(1.35 * x + .110 * t) + .15 * np.sin(2.3 * x - .083 * t + 1.3) + .05 * np.sin(4.1 * x + .13 * t),
                .36 * np.sin(1.05 * x - .071 * t + 2.1) + .12 * np.sin(2.05 * x + .097 * t)], axis=1)
  d = np.stack([1 + .136 * np.cos(1.7 * x + .06 * t + 1.3),
                .324 * np.cos(1.35 * x + .110 * t) + .345 * np.cos(2.3 * x - .083 * t + 1.3) + .205 * np.cos(4.1 * x + .13 * t),
                .378 * np.cos(1.05 * x - .071 * t + 2.1) + .246 * np.cos(2.05 * x + .097 * t)], axis=1)
  d /= np.linalg.norm(d, axis=1, keepdims=True)
  n = np.cross(d, (0.0, .3, 1.0))
  n /= np.linalg.norm(n, axis=1, keepdims=True)
  b = np.cross(d, n)
  # its turn, its width, and a shallow curl across it like cloth
  turn = (1.15 * np.sin(1.15 * x + .127 * t + 2.1) + .95 * np.sin(2.2 * x - .09 * t) + .045 * t + 1.3)[:, None]
  width = (STRIP_WIDTH * (.80 + .28 * np.sin(1.6 * x - .08 * t + 1.3)))[:, None]
  across = width * (np.cos(turn) * n + np.sin(turn) * b)
  curl = .34 * width * np.sin(1.3 * x + .1 * t)[:, None] * (np.cos(turn) * b - np.sin(turn) * n)
  return Strip(c, across, curl)


class Threads:
  """threads spread across the strip, each with its own shimmer. uneven: how much their brightness varies, 0 to 1"""
  def __init__(self, count: int, share: float, uneven: float, seed: int):
    i = np.arange(count) + seed
    self.count = count
    self.u = (np.arange(count) + .5) / count
    edge = _smoothstep(0, .13, self.u) * _smoothstep(1, .87, self.u)
    self.gain = share / count * edge * (1 - uneven + uneven * (.15 + 1.7 * _hash(i) ** 3))
    self.uneven = uneven
    self.pace, self.drift, self.phase = 5 + 9 * _hash(i + 7), .12 + .25 * _hash(i + 3), 2 * np.pi * _hash(i + 1)


def _flow(t: float, s: np.ndarray) -> np.ndarray:
  """light runs along the strip, and its ends fade out"""
  t += 40.0
  run = .5 + .5 * _smoothstep(.1, 1, .5 + .5 * np.sin(7.5 * s - .34 * t)) + .55 * (.5 + .5 * np.sin(3.4 * s - .21 * t)) ** 10
  return run * _smoothstep(0, .1, s) * _smoothstep(1, .9, s)


def _kernel(sigma: float) -> np.ndarray:
  """half of a soft blur, from the middle out to where it no longer shows"""
  k = np.exp(-np.arange(math.ceil(sigma * math.sqrt(2 * math.log(1e4)))) ** 2 / (2 * sigma ** 2))
  return (k / (sigma * math.sqrt(2 * math.pi))).astype(np.float32)


def _smooth(a: np.ndarray, sigma: float) -> np.ndarray:
  """a small gaussian blur"""
  r = math.ceil(2.5 * sigma)
  k = np.exp(-np.arange(-r, r + 1) ** 2 / (2 * sigma ** 2))
  for _ in range(2):  # rows, then columns by way of a transpose
    p, out = np.pad(a, ((r, r), (0, 0)), mode="edge"), np.zeros_like(a)
    for i, share in enumerate(k / k.sum()):
      out += p[i:i + len(a)] * np.float32(share)
    a = np.ascontiguousarray(out.T)
  return a


_LIB = Path(__file__).with_name("liblogo_ribbon" + (".dylib" if sys.platform == "darwin" else ".so"))
_int, _float, _array = ctypes.c_int32, ctypes.c_float, ctypes.c_void_p


class Frame(ctypes.Structure):
  """all that logo_ribbon.cc draws from, the same as there"""
  _fields_ = [
    *((n, _int) for n in "width height w h box_w box_h shade_w shade_h step nodes rows cols levels dyes dyed".split()),
    ("count", _int * 2),
    *((n, _int * 8) for n in "sprite_w sprite_h outline_w outline_h outline_at surface_w surface_h surface_at".split()),
    *((n, _float) for n in "outline_step surface_step unit camera light_max scale soften strip_width".split()),
    *((n, _float) for n in "depth over_stripe clear_body clear_core halo".split()),
    ("box_at", _int * 2 * 8), ("order", _int * 8), ("box_use", _int * 8),
    ("middle", _float * 2 * 8), ("turn", _float * 2 * 8), ("floats", _float * 8), ("tint", _float * 3 * 8),
    *((n, _float * 8) for n in "slant cell_w cell_h metal".split()), *((n, _float * 3 * 8) for n in "body core dye".split()),
    ("windows", _float * 4 * 2),
    *((n, _array) for n in "center across curl run".split()),
    *((n, _array * 2) for n in "u gain pace phase".split()), ("uneven", _float * 2), ("strength", _float * 2),
    ("dye_along", _array), ("dye_across", _array * 2),
    *((n, _array) for n in "outline surface shade lit paint spots hues dither linear colors tone8".split()),
    ("kernels", _array * 5), ("reach", _int * 5), ("halo_share", _float * 2),
    *((n, _array * 2) for n in "lines raw raw_front raw_cut raw_dyed".split()),
    *((n, _array) for n in "total half front cut small_front small_cut soft_front soft_cut small near far share glow scratch picture screen".split()),
    ("stride", ctypes.c_int64),
  ]


class Grids:
  """a fine grid over each stripe, straightened out, for looking up what its surface is like. One after the other"""
  def __init__(self, step: float):  # logo units
    self.step = step
    self.w, self.h = (np.ceil(2 * (v + TABLE_RIM) / step).astype(int).tolist() for v in (STRIPES.half_w, STRIPES.half_h))
    self.start = np.append(0, np.cumsum(np.multiply(self.w, self.h))[:-1]).tolist()

  def points(self) -> list[tuple[np.ndarray, np.ndarray]]:
    x, y = ([(np.arange(n) + .5 - n / 2) * self.step for n in sizes] for sizes in (self.w, self.h))
    return [(np.broadcast_to(a, (len(b), len(a))), np.broadcast_to(b[:, None], (len(b), len(a)))) for a, b in zip(x, y, strict=True)]


class LogoRibbon:
  def __init__(self, width: int, height: int, seed_time: float = 0.0, hue: int = 0):
    self.width, self.height = width, height
    self.start = seed_time              # where in its endless drift the ribbon begins
    self.big = width > 1000
    # The light map. On the big screen it is drawn at a third the size, which its glow hides
    self.step = 3 if self.big else 1
    self.w, self.h = width // self.step, height // self.step
    self.s = np.linspace(0, 1, NODES)
    # loose threads, over a silk of fine ones packed too close to tell apart
    self.threads = Threads(46, .74 if self.big else .60, 1.0 if self.big else .75, 1407)
    self.silk = Threads(84 if self.big else 48, .40 if self.big else .54, .25, 40)

    # light to color, on a scale that spends its steps on the dark end
    self.scale = LEVELS / math.sqrt(LIGHT_MAX * 1.8)
    self.light = ((np.arange(LEVELS) + .5) / self.scale) ** 2
    self.tone8 = np.rint(255 * _tone(self.light)).astype(np.uint8)
    self.hue, self.hue_time, self.hues_made = hue, 0.0, 0  # the color it begins in
    self.linear = np.zeros((HUE_STEPS * LEVELS, 3), np.float32)
    self.colors = np.zeros(HUE_STEPS * LEVELS, np.uint32)
    self._make_colors(1)

    self.unit = LOGO_HEIGHT * self.height / LOGO_UNITS  # screen px per logo unit
    self.soaked = np.zeros((8, ROWS, COLS))  # light taken in, rows down and columns across
    self.lit = np.zeros((8, ROWS, COLS))     # what shows of it, a moment behind
    self._touch = np.zeros((8, ROWS, COLS))
    self.at = np.zeros(2)
    self.depth = float(strip_at(self.start, np.array([.5])).center[0, 2])  # where the logo floats: it keeps to the ribbon's middle
    self.swing = np.zeros((8, 2))              # how far each stripe has been pushed, across and up, and how fast it is going
    self._swing_speed = np.zeros((8, 2))
    self._push: np.ndarray | None = None
    self._last_height: np.ndarray | None = None
    self.dye = np.zeros(8)                     # how much paint the ribbon is taking from each stripe
    self.dye_at = np.zeros((8, 3))             # and where: along the strip, across it, and how wide a band
    self.paint = np.ones((8, ROWS, COLS))    # how much is left on it
    self._rngs = [np.random.default_rng((int(seed_time * 1000), i)) for i in range(8)]
    self.floats = HOME + np.array([r.uniform(-DEPTH, DEPTH) for r in self._rngs])  # each stripe's depth, from the logo's middle
    self._float_speed, self._float_to = np.zeros(8), self.floats.copy()
    self._stays, self._was_lit = np.array([r.uniform(*WANDER) for r in self._rngs]), np.zeros(8, bool)
    self._make_frame()

  # ***** color *****

  def _make_colors(self, steps: int) -> None:
    """The next few of the tables from light to the screen's color, stepping from this hue to the next. Only the first is
    needed until the next hue comes in, and all of them at once would hold up a frame"""
    heat = _smoothstep(.35, 3.2, self.light)[:, None]
    for i in range(self.hues_made, min(self.hues_made + steps, HUE_STEPS)):
      k = i / (HUE_STEPS - 1)
      strip, fold = self._hue_at(k)
      mixed = (strip * (1 - heat) + fold * heat) * (1 + 1.1 * k * (1 - k))         # brightest where they meet
      here = slice(i * LEVELS, (i + 1) * LEVELS)
      self.linear[here] = mixed * self.light[:, None]
      rgb = np.rint(255 * _tone(self.linear[here])).astype(np.uint32)
      self.colors[here] = rgb[:, 0] | rgb[:, 1] << 8 | rgb[:, 2] << 16 | 255 << 24
      self.hues_made = i + 1

  def _hue_at(self, k: float) -> np.ndarray:
    """this hue, k of the way to the next"""
    return HUES[self.hue] * (1 - k) + HUES[(self.hue + 1) % len(HUES)] * k

  def _hue_steps(self, s: np.ndarray) -> np.ndarray:
    """how far along to the next hue the strip is at s, in steps of the color tables"""
    front = (self.hue_time - HUE_HOLD) / HUE_TRAVEL * 1.5 - .25
    return _smoothstep(-.22, .22, front - s).astype(np.float32) * (HUE_STEPS - 1)

  # ***** ribbon *****

  def _dye_along(self) -> np.ndarray:
    """how much of each stripe's paint is carried along the strip. It is picked up at a stripe and fades downstream"""
    along = self.s - self.dye_at[:, :1]
    return np.where(self.dye > .01, self.dye, 0)[:, None] * _smoothstep(-.012, .03, along) * np.exp(-DYE_FADE * np.maximum(along, 0))

  def _dye_across(self, threads: Threads) -> np.ndarray:
    """and by each thread"""
    return np.exp(-((threads.u - self.dye_at[:, 1:2]) / np.maximum(self.dye_at[:, 2:], 1e-3)) ** 4)

  # ***** logo *****

  def _make_surfaces(self, grids: Grids) -> np.ndarray:
    """what never changes about a stripe: its surface, looked up by place on it, however it is turned"""
    tables = []
    for i, (x, y) in enumerate(grids.points()):
      b, k = float(STRIPES.half_h[i]), float(STRIPES.slant[i])
      d = _edge(i, x - y * k, y)
      out_y, out_x = np.gradient(d)
      out_y += k * out_x
      far = np.maximum(np.hypot(out_x, out_y), 1e-6)
      out_x, out_y = out_x / far, out_y / far
      # a pillow: steep at the rim and flat along the middle, however long it is
      rim = 1 - np.clip(-d / b, 1e-3, 1)
      steep = np.minimum(1.0416 * np.maximum(1 - rim ** 4, 1e-3) ** -.38 * rim ** 3, 1.9)  # the very edge would mirror far-off places
      fine = min(1.0, b / 30)                                                     # the thin ones have a thinner rim
      surface = (out_x * steep, out_y * steep, out_x, out_y, .30 + .70 * _smoothstep(0, -7 * fine, d),
                 .13 + 1.5 * _smoothstep(.15, 1.6, steep),
                 _smoothstep(-15 * fine, -1, d) ** 2,                             # the ribbon's light reaches a little way around the edge
                 _smoothstep(.55, 1.3, steep) * _smoothstep(2.6, 1.2, steep) * .30,
                 np.exp(-rim ** 4 * .62 - rim ** 2 * .42))                        # how deep it is there, for light from within
      # as coarse as the points it is looked up at, so that thin edges don't break up
      soft = .85 * self.step / self.unit / grids.step
      tables.append(np.stack([d, *(_smooth(v.astype(np.float32), soft) for v in surface)], axis=2).astype(np.float32).reshape(-1, len(surface) + 1))
    return np.concatenate(tables)

  def _make_frame(self) -> None:
    """everything that is drawn from. The arrays are filled in place, so that logo_ribbon.cc always finds them"""
    self._lib = ctypes.CDLL(str(_LIB))
    self._lib.logo_ribbon_open.argtypes, self._lib.logo_ribbon_open.restype = [ctypes.c_int], ctypes.c_void_p
    self._lib.logo_ribbon_draw.argtypes, self._lib.logo_ribbon_draw.restype = [ctypes.c_void_p, ctypes.POINTER(Frame)], None
    self._lib.logo_ribbon_close.argtypes, self._lib.logo_ribbon_close.restype = [ctypes.c_void_p], None
    if self._lib.logo_ribbon_frame_size() != ctypes.sizeof(Frame):
      raise OSError(f"{_LIB.name} was built from something else")
    f = self.frame = Frame(width=self.width, height=self.height, w=self.w, h=self.h, step=self.step, nodes=NODES, rows=ROWS, cols=COLS, levels=LEVELS,
                           dyes=8, unit=self.unit, camera=CAMERA, light_max=LIGHT_MAX, scale=self.scale,
                           soften=.14 if self.big else .25, strip_width=STRIP_WIDTH, over_stripe=OVER_STRIPE, clear_body=CLEAR_BODY,
                           clear_core=CLEAR_CORE, halo=HALO)
    self._held = {}  # the arrays, by name

    def give(name: str, a: np.ndarray, layer: int | None = None) -> np.ndarray:
      a = self._held[name, layer] = np.ascontiguousarray(a)
      if layer is None:
        setattr(f, name, a.ctypes.data)
      else:
        getattr(f, name)[layer] = a.ctypes.data
      return a

    def room(name: str, *shape: int, layer: int | None = None) -> np.ndarray:
      return give(name, np.zeros(shape, np.float32), layer)

    # stripes
    # a sprite is as large as its stripe can look. In whole blocks of the points that its face is shaded at, since faces are smooth
    half = np.stack([STRIPES.half_w + STRIPES.slant * STRIPES.half_h, STRIPES.half_h], axis=1) * ROOM * self.unit + 2 * self.step
    self.sprite = 2 * self.step * np.ceil(half / self.step).astype(int)
    outlines, surfaces = Grids(.66 / self.unit), Grids(max(.66, .45 * self.step) / self.unit)
    f.outline_step, f.surface_step = outlines.step, surfaces.step
    for name, v in (("sprite_w", self.sprite[:, 0]), ("sprite_h", self.sprite[:, 1]), ("outline_w", outlines.w), ("outline_h", outlines.h),
                    ("outline_at", outlines.start), ("surface_w", surfaces.w), ("surface_h", surfaces.h), ("surface_at", surfaces.start),
                    ("slant", STRIPES.slant), ("cell_w", CELL_W), ("cell_h", CELL_H), ("metal", METAL),
                    ("body", PAINT[:, 0]), ("core", PAINT[:, 1]), ("dye", DYES), ("windows", WINDOWS)):
      np.ctypeslib.as_array(getattr(f, name))[:] = v
    give("outline", np.concatenate([_edge(i, x - y * STRIPES.slant[i], y).astype(np.float32).reshape(-1) for i, (x, y) in enumerate(outlines.points())]))
    give("surface", self._make_surfaces(surfaces))

    # the shadow each rests on the ribbon behind it, as a mask
    reach = float((STRIPES.half_w + STRIPES.slant * STRIPES.half_h).max()), float(STRIPES.half_h.max())
    f.shade_w, f.shade_h = (math.ceil((v + 40) * self.unit / self.step) for v in reach)
    mx, my = np.meshgrid(*((np.arange(-n, n) + .5) * self.step / self.unit for n in (f.shade_w, f.shade_h)))
    give("shade", np.stack([.45 * np.exp(-np.maximum(_edge(i, mx, my - 3), 0) / 6) for i in range(8)]).astype(np.float32))
    # The box around each stripe that is sorted by depth, wide enough for its shadow. In whole blocks of the maps a quarter its size
    f.box_w, f.box_h = (8 * math.ceil((n + 4) / 4) for n in (f.shade_w, f.shade_h))
    use = ((STRIPES.half_w + STRIPES.slant * STRIPES.half_h) * ROOM[0] + 40) * self.unit / self.step  # the short ones need less of theirs
    f.box_use[:] = np.minimum(8 * np.ceil(use / 8), f.box_w // 2).astype(int).tolist()

    # soft light: near the ribbon and far from it, and the glow a lit stripe throws around it, close by and wide.
    # All but the first, which is also needed sharp, are worked out at half the size
    f.halo_share[:] = .75, .55
    for i, sigma in enumerate((.011 * self.w / 4, .040 * self.w / 8, 16 * self.unit / self.step / 8, 52 * self.unit / self.step / 8, .011 * self.w / 8)):
      f.reach[i] = len(give("kernels", _kernel(sigma), i)) - 1

    # the ribbon
    for i, threads in enumerate((self.threads, self.silk)):
      f.count[i], f.uneven[i], f.strength[i] = threads.count, threads.uneven, 1.35 * .4645 * BRIGHTNESS * STRIP_WIDTH
      for name in ("u", "gain", "pace"):
        give(name, getattr(threads, name).astype(np.float32), i)
      room("phase", threads.count, layer=i)
      room("dye_across", 8, threads.count, layer=i)
      room("lines", threads.count, 8, NODES, layer=i)
      room("raw", self.h >> i, self.w >> i, layer=i)
      room("raw_front", 8, f.box_h >> i, f.box_w >> i, layer=i)
      room("raw_cut", 8, f.box_h >> i, f.box_w >> i, layer=i)
      room("raw_dyed", 5, self.h // 4, self.w // 4, layer=i)
    for name in ("center", "across", "curl"):
      room(name, NODES, 3)
    room("run", NODES)
    room("dye_along", 8, NODES)
    room("hues", self.w)
    room("lit", 8, ROWS, COLS)
    room("paint", 8, ROWS, COLS)
    give("dither", np.random.default_rng(1).random((self.h, self.w), np.float32))
    give("tone8", self.tone8)

    # and the maps that it is worked out on
    room("total", self.h, self.w)
    room("half", self.h // 2, self.w // 2)
    for name in ("spots", "glow"):
      room(name, 3, self.h // 4, self.w // 4)
    for name in ("small", "near", "far"):
      room(name, self.h // 4, self.w // 4)
    room("share", 4, self.h // 4, self.w // 4)
    room("scratch", 5, self.h // 4, self.w // 4)
    for name in ("front", "cut"):
      room(name, 8, f.box_h, f.box_w)
      room(f"small_{name}", 8, f.box_h // 4, f.box_w // 4)
      room(f"soft_{name}", 8, f.box_h // 4, f.box_w // 4)
    give("picture", np.zeros((self.h, self.w), np.uint32))
    f.stride = 4 * self.width
    self._helpers = self._lib.logo_ribbon_open(min(DRAW_THREADS, os.cpu_count() or 1))
    weakref.finalize(self, self._lib.logo_ribbon_close, self._helpers)
    self._now = {n: np.ctypeslib.as_array(getattr(f, n)) for n in ("middle", "turn", "floats", "tint", "box_at", "order")}
    self.screen = give("screen", np.full((self.height, self.width, 4), 255, np.uint8))

  def _place(self, t: float) -> None:
    """the logo wanders a little, so it never sits on the same pixels, and sways, so the depths of its stripes show"""
    reach = (150, 40) if self.big else (40, 6)
    self.at[:] = (self.width / 2 + math.sin(.037 * t) * reach[0], self.height / 2 + math.sin(.029 * t + 1) * reach[1])
    self.sway = np.array((.16 * math.sin(.23 * t), .10 * math.sin(.17 * t + 1)))

  def _turn(self) -> np.ndarray:
    """each stripe's angle, across and up. It tips like a slat, and hardly turns end to end. However hard it is pushed, it never turns edge-on"""
    return np.stack([25 / STRIPES.half_w, np.full(8, .75)], axis=1) * np.tanh(1.35 * self.swing) + self.sway * (.55, 1)

  def _stripe_px(self) -> np.ndarray:
    pushed = np.tanh(1.35 * self.swing) * (5, -5)
    return self.at + (STRIPES.middle + self.floats[:, None] * self.sway * (236, 127) + pushed) * self.unit

  def update(self, t: float, dt: float) -> None:
    """moves the colors on, and works out everything the ribbon does to the stripes"""
    self.hue_time += dt
    if self.hue_time > HUE_HOLD + HUE_TRAVEL:
      self.hue, self.hue_time, self.hues_made = (self.hue + 1) % len(HUES), 0.0, 0
    self._make_colors(2 if self.hue_time < HUE_HOLD - 1 else HUE_STEPS)

    self._place(t)
    strip = strip_at(self.start + t, self.s)
    k = CAMERA / (CAMERA - strip.center[:, 2])
    cx, cy, cz = strip.center[:, 0] * k, strip.center[:, 1] * k, strip.center[:, 2]
    up, back = strip.across[:, 1] * k, strip.across[:, 2]                         # its width as seen, and in depth
    middle = self._stripe_px()
    x, y = (middle[:, 0] - self.width / 2) / self.height, .5 - middle[:, 1] / self.height
    self.depth += (np.interp((self.at[0] - self.width / 2) / self.height, cx, cz) - self.depth) * (1 - math.exp(-.8 * dt))

    # where it is over each cell of each stripe, and in front or behind
    size = self.unit / self.height
    cell_x, cell_y = x[:, None, None] + CELL_AT[0] * size, y[:, None, None] - CELL_AT[1] * size
    center, width = np.interp(cell_x, cx, cy), np.interp(cell_x, cx, up)
    half = np.abs(width) / 2
    touch = 1 - _smoothstep(-.02, .07, np.abs(center - cell_y) - half)
    touch *= np.clip(.90 + .022 / (half + .02), 0, 1.5)                           # a tight fold is brighter, and heats more
    part = np.clip((cell_y - center) / np.where(np.abs(width) < 1e-3, 1e-3, width), -.5, .5)
    away = np.interp(cell_x, cx, cz) + part * np.interp(cell_x, cx, back) - self.depth - self.floats[:, None, None]
    touch *= .35 + .65 * np.exp(-away ** 2 / .03)                                 # it warms a stripe most at the stripe's own depth

    # It leans on the side it touches, harder where it is moving
    w = touch + 1e-3                                                              # a bar is long, so it matters where along it that is
    x = (w * cell_x).sum(axis=(1, 2)) / w.sum(axis=(1, 2))
    height, thick = np.interp(x, cx, cy), (STRIPES.half_h + 14) * self.unit / self.height
    above, half = height - y, np.abs(np.interp(x, cx, up)) / 2
    lift = np.interp((middle[:, 0] - self.width / 2) / self.height, cx, cy)
    speed = 0 if self._last_height is None else (lift - self._last_height) / max(dt, 1e-3)
    self._last_height = lift
    near = np.exp(-(np.maximum(np.abs(above) - .6 * half, 0) / (1.1 * thick)) ** 2)
    slope = np.clip(np.interp(x, cx, np.gradient(cy, cx)), -1, 1)
    across, along = .55 * np.clip(above / thick, -1, 1) + np.clip(7 * speed, -.5, .5), .55 * slope * np.where(np.arange(8) % 2, 1, -1)
    push = near[:, None] * np.stack([along, across], axis=1)

    pushed = push if self._push is None else self._push
    for i in range(n := max(1, math.ceil(dt / .02))):                             # the same at any frame rate
      part = (i + .5) / n
      now = self._touch + (touch - self._touch) * part
      self._soak(now, dt / n)
      self._carry(now, dt / n)
      self._wander(dt / n)
      self._swing_speed += (-11 * (self.swing - pushed - (push - pushed) * part) - 1.5 * self._swing_speed) * dt / n
      self.swing += self._swing_speed * dt / n
    self._touch, self._push = touch, push

    # the threads that run through each stripe take on its paint
    hit = 1 - _smoothstep(0, .06, np.abs(above) - half)
    hit *= (touch * self.paint).sum(axis=(1, 2)) / (touch.sum(axis=(1, 2)) + 1.0)
    follow = np.where(self.dye > .02, 1 - np.exp(-2.5 * hit * dt), 1)[:, None]    # paint already on its way stays where it is on the strip
    hit *= GIVES
    self.dye += (hit - self.dye) * (1 - np.exp(-dt * np.where(hit > self.dye, 1.2, .5)))
    width = np.interp(x, cx, up)
    part = above * width / (width ** 2 + .05 ** 2)                                # edge-on, every thread runs through it
    where = np.stack([np.interp(x, cx, self.s), .5 - part, np.minimum(1.2, .9 * thick / np.maximum(np.abs(width), 1e-3))], axis=1)
    self.dye_at += (where - self.dye_at) * follow

  def _soak(self, touch: np.ndarray, dt: float) -> None:
    c = self.soaked
    more = touch - c
    change = np.where(more > 0, WARM_RATE, COOL_RATE) * more
    for out, into, flow in ((change[:, :-1], change[:, 1:], SPREAD / CELL_H ** 2), (change[..., :-1], change[..., 1:], SPREAD / CELL_W ** 2)):
      along = 1 if out.shape[1] < ROWS else 2
      passed = np.diff(c, axis=along) * flow[:, None, None]                       # from each cell to the one before it
      out += passed
      into -= passed
    c += dt * change
    self.lit += (c - self.lit) * min(1, 3.5 * dt)

  def _carry(self, touch: np.ndarray, dt: float) -> None:
    """the ribbon's light runs left to right, and takes the paint along"""
    p, touch = self.paint, np.minimum(touch, 1)
    change = p.copy()
    change[..., 1:] -= p[..., :-1]                                                # clear at the near end
    change *= CARRY / CELL_W[:, None, None] * touch
    p += dt * (REFILL * (1 - p) - change)

  def _wander(self, dt: float) -> None:
    """every stripe now and then leaves for another depth, through the ribbon if that is in the way"""
    lit = self.lit.mean(axis=(1, 2)) > np.where(self._was_lit, .04, .06)
    self._stays -= dt
    for i in np.flatnonzero((self._stays <= 0) | (self._was_lit & ~lit)):
      rng = self._rngs[i]
      self._float_to[i] = HOME[i] + (self._float_to[i] - HOME[i] + DEPTH * (1 + 2 * rng.uniform(.3, .7))) % (2 * DEPTH) - DEPTH  # never close to where it was
      self._stays[i] = rng.uniform(*WANDER)
    self._was_lit = lit
    self._float_speed += (WANDER_PACE ** 2 * (self._float_to - self.floats) - 2 * WANDER_PACE * self._float_speed) * dt
    self.floats += self._float_speed * dt

  def _ribbon_colors(self, hues: np.ndarray) -> np.ndarray:
    """the ribbon's own color at each stripe"""
    hue = np.interp(self._stripe_px()[:, 0] / self.step, np.arange(self.w) + .5, hues)
    here, part = hue.astype(int), (hue % 1)[:, None]                              # between two tables, or it would change in steps
    tint = self.linear[here * LEVELS + int(self.scale * .5)] * (1 - part)
    tint += self.linear[np.minimum(here + 1, HUE_STEPS - 1) * LEVELS + int(self.scale * .5)] * part
    return (tint / tint.max(axis=1, keepdims=True) * HUES[self.hue].max()).astype(np.float32)

  def _lit_spots(self, tint: np.ndarray) -> np.ndarray:
    """the light of every cell of the stripes, where it is on a map 1/4 the light map's size. Red, green and blue"""
    h, w = self.h // 4, self.w // 4
    x, y = ((self._stripe_px()[:, i, None, None] + v * self.unit) / (4 * self.step) for i, v in enumerate(CELL_AT))
    # each shares its light between the four spots around it. All of it in the nearest would jump there from the last one
    x, y = np.clip(x - .5, 0, w - 1.01), np.clip(y - .5, 0, h - 1.01)
    left, top = x.astype(np.intp), y.astype(np.intp)
    x, y, at = x - left, y - top, top * w + left
    at = np.stack([at, at + 1, at + w, at + w + 1])
    share = np.stack([(1 - y) * (1 - x), (1 - y) * x, y * (1 - x), y * x])
    metal = METAL[:, None] * np.minimum(1.3 * self.lit.mean(axis=(1, 2)), 1)[:, None]
    core, left = PAINT[:, 1], self.paint[..., None]
    own = core * (1 - metal) + tint * (1.25 * core.max(axis=1, keepdims=True) * metal)
    color = own[:, None, None] * left + tint[:, None, None] * (CLEAR_CORE * (1 - left))
    color *= (self.lit * (CELL_W * CELL_H)[:, None, None] * (self.unit / self.step / 4) ** 2)[..., None]
    return np.stack([np.bincount(at.reshape(-1), (share * color[..., i]).reshape(-1), w * h) for i in range(3)]).reshape(3, h, w)

  # ***** the picture *****

  def paint_screen(self, t: float, onto: np.ndarray | None = None) -> np.ndarray:
    """the whole picture, rgba and from the top down, onto a screen or one of its own"""
    f, held = self.frame, self._held
    onto = self.screen if onto is None else onto
    f.screen, f.stride = onto.ctypes.data, onto.strides[0]
    t += self.start
    for name, v in zip(("center", "across", "curl"), strip_at(t, self.s), strict=True):
      held[name, None][:] = v
    held["run", None][:] = _flow(t, self.s)
    for i, threads in enumerate((self.threads, self.silk)):
      held["phase", i][:] = threads.phase - threads.drift * (t + 40.0)
    f.dyed = int(self.dye.max() > .01)
    if f.dyed:
      held["dye_along", None][:] = self._dye_along()
      for i, threads in enumerate((self.threads, self.silk)):
        held["dye_across", i][:] = self._dye_across(threads)

    hues = self._hue_steps((np.arange(self.w) + .5 - self.w / 2) / self.h / SPAN + .5)
    tint = self._ribbon_colors(hues)
    held["hues", None][:], held["spots", None][:] = hues, self._lit_spots(tint)
    held["lit", None][:], held["paint", None][:] = self.lit, self.paint
    f.linear, f.colors, f.depth = self.linear.ctypes.data, self.colors.ctypes.data, self.depth
    middle = self._stripe_px()
    box_at = np.rint(middle / self.step).astype(int) // 4 * 4 - np.array((f.box_w, f.box_h)) // 2
    for name, v in (("middle", middle), ("turn", self._turn()), ("floats", self.floats), ("tint", tint), ("box_at", box_at),
                    ("order", np.argsort(self.floats))):
      self._now[name][:] = v
    self._lib.logo_ribbon_draw(self._helpers, f)
    return onto

  def draw(self, t: float) -> None:
    rl.cpu.target_raylib()
    onto = rl.cpu.screen()[::-1]                                                  # its rows are bottom up
    if onto.shape == self.screen.shape and onto.dtype == np.uint8:
      self.paint_screen(t, onto)
      return
    picture = self.paint_screen(t)                                                # a window of another scale
    screen = rl.Rectangle(0, 0, self.width, self.height)
    rl.cpu.blit(picture, self.width, self.height, 4 * self.width, False, screen, screen, rl.Vector2(0, 0), 0.0, rl.WHITE, False)
