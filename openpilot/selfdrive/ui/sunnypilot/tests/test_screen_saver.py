"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import os
import sys
import time

import numpy as np
import pytest
import raylib_nb as rl

from openpilot.system.ui.sunnypilot.widgets import screen_saver
from openpilot.system.ui.sunnypilot.widgets import logo_ribbon
from openpilot.system.ui.sunnypilot.widgets.logo_ribbon import (COLS, DEPTH, HOME, HUE_HOLD, HUE_TRAVEL, LOGO_UNITS, ROWS, STRIPES, LogoRibbon, Threads,
                                                                   _edge, strip_at)

SCREENS = pytest.mark.parametrize("size", [(536, 240), (2160, 1080)], ids=["mici", "tizi"])


def _run(picture: LogoRibbon, seconds: float, dt: float = 0.05, t: float = 0.0) -> float:
  for _ in range(round(seconds / dt)):
    t += dt
    picture.update(t, dt)
  return t


def _gap(picture: LogoRibbon, t: float, whole: bool = False) -> np.ndarray:
  """how far the ribbon is above or below each stripe's middle, in screen heights, and 0 over it. The nearest
  it comes along the whole stripe, if asked"""
  strip = strip_at(picture.start + t, picture.s)
  k = 2.5 / (2.5 - strip.center[:, 2])
  middle = picture._stripe_px()
  x, y = (middle[:, 0] - picture.width / 2) / picture.height, .5 - middle[:, 1] / picture.height
  reach = (STRIPES.half_w + STRIPES.slant * STRIPES.half_h) * picture.unit / picture.height if whole else 0
  x = x + np.linspace(-1, 1, 25)[:, None] * reach
  height = np.interp(x, strip.center[:, 0] * k, strip.center[:, 1] * k)
  half = np.interp(x, strip.center[:, 0] * k, np.abs(strip.across[:, 1])) / 2
  return np.maximum(np.abs(height - y) - half, 0).min(axis=0)


def _carried(picture: LogoRibbon, threads: Threads) -> np.ndarray:
  """how much of each stripe's paint is on each thread at each node"""
  return picture._dye_along()[:, None] * picture._dye_across(threads)[:, :, None]


class TestLogoRibbon:
  def test_stripes_make_the_logo(self):
    """a Z that fills its height, with even slants and room between the stripes, each thicker than the one
    above it, down to a thin one under the red"""
    top, bottom = STRIPES.middle[:, 1] - STRIPES.half_h, STRIPES.middle[:, 1] + STRIPES.half_h
    np.testing.assert_allclose([top[0], bottom[-1]], [-LOGO_UNITS / 2, LOGO_UNITS / 2], atol=.01)
    assert (np.diff(STRIPES.half_h[:7]) > 0).all() and STRIPES.half_h[2] < STRIPES.half_h[7] < STRIPES.half_h[3]
    assert (top[1:] - bottom[:-1] > 6).all()
    left, right = (STRIPES.middle[:, 0] + side * STRIPES.half_w for side in (-1, 1))
    np.testing.assert_allclose([left.min() - STRIPES.slant[-1] * STRIPES.half_h[-1], right.max() + STRIPES.slant[0] * STRIPES.half_h[0]],
                               [-269, 269], atol=1)
    assert (np.diff(left[2:6]) < 0).all() and right[2] < right[1] and left[5] > left[6], "the middle runs from top right to bottom left"

  def test_edge_is_a_distance(self):
    for i, (w, h, k) in enumerate(zip(*(v.tolist() for v in STRIPES[1:]), strict=True)):
      x, y = np.array([0, 0, 0, w]), np.array([0, -h, h + 10, 0])
      np.testing.assert_allclose(_edge(i, x, y), [-h, 0, 10, 0], atol=.01)
      assert abs(float(_edge(i, np.array(w + 10.), np.array(0.))) - 10 / np.hypot(1, k)) < .01

  @SCREENS
  def test_stripes_light_only_from_the_ribbon(self, size):
    """a stripe the ribbon stays on is lit, and one it stays away from goes dark"""
    picture = LogoRibbon(*size)
    dt, t = 0.05, 0.0
    on, off, seen_lit, seen_dark = np.zeros(8), np.zeros(8), np.zeros(8, bool), np.zeros(8, bool)
    for _ in range(round(300 / dt)):
      t += dt
      picture.update(t, dt)
      on = np.where(_gap(picture, t) < .01, on + dt, 0)
      off = np.where(_gap(picture, t, whole=True) > .15, off + dt, 0)
      assert (picture.lit[on > 3][:, ROWS // 2, COLS // 2] > .15).all()  # least for one far off in depth
      assert (picture.lit[off > 12] < .05).all()
      seen_lit |= on > 3
      seen_dark |= off > 12
    assert seen_lit.all() and seen_dark.sum() >= 7, "five minutes should show them both ways, but for one mid-screen that is rarely left alone"

  @SCREENS
  def test_unlit_stripes_still_read(self, size):
    """even jet black stands off the background, with the ribbon elsewhere"""
    picture = LogoRibbon(*size)
    t, seen = 0.0, np.zeros(8, bool)
    while not seen.all() and t < 900:
      t = _run(picture, 1, t=t)
      unlit = ~seen & (picture.lit.max(axis=(1, 2)) < .01) & (_gap(picture, t, whole=True) > .1)
      if unlit.any():
        shown = picture.paint_screen(t)[..., :3].max(axis=2)
        for i in np.flatnonzero(unlit):
          x, y = picture._stripe_px()[i].astype(int)
          assert 18 < shown[y - 1:y + 2, x - 5:x + 6].mean() < 60, i
        seen |= unlit
    assert seen.sum() >= 7

  def test_light_soaks_in_from_the_side_touched(self):
    picture = LogoRibbon(536, 240)
    touch = np.zeros((8, ROWS, COLS))
    touch[..., :5] = 1  # the ribbon crosses the left end

    def columns():
      return picture.lit[0].mean(axis=0)

    for _ in range(50):
      picture._soak(touch, .02)
    assert (np.diff(columns()) <= 0).all() and columns()[0] > 50 * columns()[-1], "a bar is long: its far end stays dark"
    for _ in range(150):
      picture._soak(touch * 0, .02)
    near = columns()[4:8]
    assert near[-1] > .3 * near[0], "it spreads along the stripe once the ribbon has gone"
    for _ in range(600):
      picture._soak(touch * 0, .02)
    assert columns().max() < .02

  def test_lighting_does_not_depend_on_the_frame_rate(self):
    slow, fast = LogoRibbon(536, 240), LogoRibbon(536, 240)
    _run(slow, 20, dt=0.5)  # the longest step the saver takes
    _run(fast, 20, dt=1 / 60)
    np.testing.assert_allclose(slow.lit, fast.lit, atol=.05)
    np.testing.assert_allclose(slow.paint, fast.paint, atol=.08)
    np.testing.assert_allclose(slow.floats, fast.floats, atol=.02)

  def test_swing_does_not_depend_on_the_frame_rate(self):
    slow, fast = LogoRibbon(536, 240), LogoRibbon(536, 240)
    t, seen = 0.0, 0.0
    for _ in range(120):
      _run(slow, .5, dt=.5, t=t)
      t = _run(fast, .5, dt=1 / 60, t=t)
      np.testing.assert_allclose(slow.swing, fast.swing, atol=.15)
      seen = max(seen, np.abs(fast.swing).max())
    assert seen > .3, "the ribbon should have pushed something in a minute"

  @SCREENS
  def test_a_stripe_stays_whole_however_it_is_pushed(self, size):
    """it fills the middle of its sprite and never reaches the sprite's edge, where it would be cut off"""
    picture = LogoRibbon(*size)
    picture.update(.05, .05)
    for i in range(2):
      picture._held["gain", i][:] = 0  # no ribbon
    picture.frame.halo = 0
    picture.sway = np.array((.16, .10))  # as far as it goes
    for push in [(0, 0), (1.5, 0), (9, 0), (-9, 0), (0, 9), (0, -9), (9, 9), (-9, 9), (9, -9), (-9, -9)]:
      picture.swing[:] = push
      picture.lit[:] = 0
      dark = picture.paint_screen(.05).astype(int)
      for i, ((w, h), half_h) in enumerate(zip(picture.sprite, STRIPES.half_h * picture.unit, strict=True)):
        picture.lit[:] = np.arange(8)[:, None, None] == i
        seen = np.abs(picture.paint_screen(.05) - dark).max(axis=2)
        x, y = np.rint(picture._stripe_px()[i]).astype(int)
        n = int(half_h * .5)  # a thin one that is tipped shows about this much
        assert seen[y - n:y + n, x - 5:x + 5].min() > 3
        left, top = np.ceil(picture._stripe_px()[i] - (w / 2, h / 2) - np.array(.5)).astype(int)
        seen[top + 1:top + h - 1, left + 1:left + w - 1] = 0
        assert not seen.any()

  @SCREENS
  def test_nothing_jumps(self, size):
    """In slow motion hardly anything changes from one frame to the next. What does is something that moves in steps"""
    picture = LogoRibbon(*size, 1260)
    t, most, last = _run(picture, 49), 0, None
    n = 8 if size[0] > 1000 else 4
    for _ in range(360):
      t += 1 / 240
      picture.update(t, 1 / 240)
      shot = picture.paint_screen(t)[..., :3].astype(np.float32)
      shot = shot.reshape(size[1] // n, n, size[0] // n, n, 3).mean(axis=(1, 3))
      if last is not None:
        most = max(most, np.abs(shot - last).max())
      last = shot
    assert most < 5

  @SCREENS
  def test_ribbon_passes_in_front_of_stripes_and_behind_them(self, size):
    picture = LogoRibbon(*size)
    t = _run(picture, 22)
    over = int(np.argmax(picture._touch.mean(axis=(1, 2))))
    picture.sway[:] = 0
    picture.dye[:] = 0
    picture.frame.halo = 0
    x, y = picture._stripe_px()[over].astype(int)
    tall, wide = (int(v[over] * picture.unit * .5) for v in (STRIPES.half_h, STRIPES.half_w - STRIPES.half_h * STRIPES.slant))

    def own_light(depth: float) -> float:
      """how much of a stripe's own light shows, with it floating at this depth"""
      picture.floats[over] = depth
      seen = []
      for lit in (0, 1):
        picture.lit[:] = lit
        seen.append(picture.paint_screen(t)[y - tall:y + tall, x - wide:x + wide, :3].astype(float))
      f = picture.frame
      left, top = f.box_at[over]
      box, half = picture._held["front", None][over], int(STRIPES.half_h[over] * picture.unit / picture.step)  # over the stripe itself
      here = slice(f.box_h // 2 - half, f.box_h // 2 + half), slice(f.box_w // 2 - half, f.box_w // 2 + half)
      total = picture._held["total", None][top:, left:]
      shares.append(box[here].sum() / total[here].sum())
      return np.abs(seen[1] - seen[0]).mean()

    shares: list[float] = []
    painted = own_light(-2.0) / own_light(2.0)
    picture.paint[:] = 0
    bare = own_light(-2.0) / own_light(2.0)
    assert bare < .5, "the ribbon hides what is behind it"
    assert painted > .6, "but takes on the color of a painted stripe"
    np.testing.assert_allclose(shares, [1, 0, 1, 0], atol=.02)

  @SCREENS
  def test_picture_does_not_depend_on_the_threads(self, size, monkeypatch):
    shots = []
    monkeypatch.setattr(logo_ribbon.os, "cpu_count", lambda: 8)
    for n in (1, 2, 4, 8):
      monkeypatch.setattr(logo_ribbon, "DRAW_THREADS", n)
      picture = LogoRibbon(*size)
      t = _run(picture, 18)
      assert picture.dye.max() > .3
      shots.append(picture.paint_screen(t).copy())
    assert (shots[0][..., 3] == 255).all(), "nothing shows through it"
    for shot in shots[1:]:
      np.testing.assert_array_equal(shot, shots[0])

  def test_stripes_wander_through_the_ribbon(self):
    """every stripe changes depth, smoothly and within reach, and some do it while they are lit"""
    picture = LogoRibbon(536, 240)
    t, last, seen, lit_travel = 0.0, picture.floats.copy(), [], np.zeros(8)
    for _ in range(2400):
      t = _run(picture, .05, t=t)
      moved = np.abs(picture.floats - last)
      assert moved.max() < .01 and np.abs(picture.floats - HOME).max() < DEPTH * 1.05
      lit_travel += moved * (picture.lit.mean(axis=(1, 2)) > .3)
      last = picture.floats.copy()
      seen.append(last)
    assert (np.ptp(seen, axis=0) > DEPTH).all()
    assert lit_travel.max() > DEPTH

  def test_stripe_that_goes_dark_leaves_for_another_depth(self):
    picture = LogoRibbon(536, 240)
    picture._stays[:] = 100
    before = picture._float_to.copy()
    picture.lit[3] = 1
    picture._wander(.02)
    np.testing.assert_array_equal(picture._float_to, before)
    picture.lit[3] = 0
    picture._wander(.02)
    changed = np.abs(picture._float_to - before)
    assert changed[3] > .5 * DEPTH and not np.delete(changed, 3).any()

  def test_paint_slides_off_and_wells_back(self):
    picture = LogoRibbon(536, 240)
    touch = np.zeros((8, ROWS, COLS))
    touch[2, 0] = 1  # the ribbon covers the top of one stripe
    for _ in range(1000):
      picture._carry(touch, .02)
    top = picture.paint[2, 0]
    assert (np.diff(top) > 0).all(), "clear where the ribbon comes in, painted where it leaves"
    assert top[0] < .3 and top[-1] > .8 and top.mean() > .6, "most of its color stays"
    np.testing.assert_allclose(picture.paint[2, 1:], 1)
    np.testing.assert_allclose(np.delete(picture.paint, 2, axis=0), 1)
    for _ in range(2000):
      picture._carry(touch * 0, .02)
    assert picture.paint.min() > .95

  @pytest.mark.parametrize("start", [0, 600])
  def test_paint_never_jumps(self, start):
    """not even when the strip turns edge-on at a stripe and shows its other side"""
    picture = LogoRibbon(536, 240, start)
    t, last = 0.0, None
    for _ in range(3000):
      t = _run(picture, .05, t=t)
      paint = _carried(picture, picture.threads)
      if last is not None:
        assert np.abs(paint - last).max() < .25
      last = paint

  def test_ribbon_carries_off_paint(self):
    """only downstream of the stripe it came from, only on the threads that ran through it, and it fades"""
    picture = LogoRibbon(536, 240)
    assert not _carried(picture, picture.threads).any()
    picture.dye[6] = 1
    picture.dye_at[6] = .4, 0, .15
    paint = _carried(picture, picture.threads)
    assert not np.delete(paint, 6, axis=0).any()
    amount = paint[6]
    along = amount[np.argmin(picture.threads.u)]
    assert not along[picture.s < .38].any()
    after = along[picture.s > .44]
    assert after[0] > .6 and (np.diff(after) < 0).all() and after[-1] < .3 * after[0]
    assert amount[picture.threads.u > .35].max() < .01

  @SCREENS
  def test_draws_anywhere_along_the_drift(self, gui, size):
    """the strip can turn any way it likes: no warnings, no blank or blown out picture"""
    with np.errstate(all="raise", under="ignore"):
      for start in range(0, 3600, 240 if size[0] > 1000 else 45):
        picture = LogoRibbon(*size, start)
        picture.update(0.05, 0.05)
        rl.begin_drawing()
        rl.clear_background(rl.BLACK)
        picture.draw(0.05)
        rl.end_drawing()
        assert 5 < picture.paint_screen(0.05)[..., :3].max(axis=2).mean() < 130

  def test_draws_straight_onto_the_screen(self, gui):
    """the same picture, the right way up, as from memory of its own"""
    picture = LogoRibbon(gui.width, gui.height)
    t = _run(picture, 10)
    rl.begin_drawing()
    picture.draw(t)
    assert picture.frame.screen != picture.screen.ctypes.data
    shown = rl.cpu.screen()[::-1].copy()
    rl.end_drawing()
    np.testing.assert_array_equal(shown, picture.paint_screen(t))

  @pytest.mark.skipif(not hasattr(os, "sched_setaffinity") or len(os.sched_getaffinity(0)) < 2, reason="needs two cores")
  def test_threads_leave_the_core_the_ui_is_kept_on(self, monkeypatch):
    """the UI is realtime on a core of its own, and threads that stay there never get to help"""
    monkeypatch.setattr(logo_ribbon.os, "cpu_count", lambda: 2)

    def busy() -> float:
      """how many cores were at work, on average"""
      picture = LogoRibbon(2160, 1080)
      t = _run(picture, 10)
      wall, cpu = time.perf_counter(), time.process_time()
      for _ in range(40):
        picture.paint_screen(t)
      return (time.process_time() - cpu) / (time.perf_counter() - wall)

    cores = os.sched_getaffinity(0)
    policy, param = os.sched_getscheduler(0), os.sched_getparam(0)
    try:
      os.sched_setaffinity(0, {max(cores)})
      try:
        os.sched_setscheduler(0, os.SCHED_FIFO | os.SCHED_RESET_ON_FORK, os.sched_param(53))
      except PermissionError:
        pytest.skip("may not go realtime here")
      assert busy() > 1.4
    finally:
      os.sched_setscheduler(0, policy, param)
      os.sched_setaffinity(0, cores)

  @pytest.mark.skipif(sys.platform != "linux", reason="counts threads in /proc")
  def test_its_threads_go_with_it(self, monkeypatch):
    monkeypatch.setattr(logo_ribbon.os, "cpu_count", lambda: 8)
    before = len(os.listdir("/proc/self/task"))
    picture = LogoRibbon(536, 240)
    picture.paint_screen(_run(picture, 1))
    assert len(os.listdir("/proc/self/task")) == before + 7
    del picture
    assert len(os.listdir("/proc/self/task")) == before

  def test_colors_are_made_a_few_at_a_time(self):
    """so that no frame waits for them, and all of them before they show"""
    picture = LogoRibbon(536, 240)
    t, made = 0.0, picture.hues_made
    for _ in range(4 * 100):
      t = _run(picture, .5, dt=.5, t=t)
      assert picture.hues_made - made <= 2
      made = picture.hues_made
      assert made == logo_ribbon.HUE_STEPS or not picture._hue_steps(picture.s).any()

  def test_colors_move_on(self):
    picture = LogoRibbon(536, 240)
    t = _run(picture, HUE_HOLD - 1)
    assert picture.hue == 0 and not picture._hue_steps(picture.s).any()
    t = _run(picture, 1 + HUE_TRAVEL / 2, t=t)
    steps = picture._hue_steps(picture.s)
    assert steps[0] == steps.max() and steps[-1] == 0, "the next color enters from the left"
    _run(picture, HUE_TRAVEL / 2 + .2, t=t)
    assert picture.hue == 1 and not picture._hue_steps(picture.s).any()

  def test_the_last_color_leads_back_to_the_first(self):
    picture = LogoRibbon(536, 240, hue=len(logo_ribbon.HUES) - 1)
    t = _run(picture, HUE_HOLD + HUE_TRAVEL / 2)
    assert picture._hue_steps(picture.s).max() > 0
    picture.paint_screen(t)
    _run(picture, HUE_TRAVEL / 2 + .2, t=t)
    assert picture.hue == 0


class TestScreenSaver:
  @pytest.fixture
  def clock(self, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(screen_saver.time, "monotonic", lambda: now[0])
    return now

  @pytest.fixture
  def saver(self, gui, params, clock):
    params.put("ScreenSaverTimeout", 60, block=True)
    saver = screen_saver.ScreenSaverSP(params)
    saver.initialize()
    gui.push_widget(saver)
    yield saver
    if gui.get_active_widget() is saver:
      gui.pop_widget()

  @staticmethod
  def _frame(gui, saver) -> np.ndarray:
    rl.begin_drawing()
    saver.render(rl.Rectangle(0, 0, gui.width, gui.height))
    shown = rl.cpu.screen()[..., :3].copy()
    rl.end_drawing()
    return shown

  def test_fades_in_from_black(self, gui, saver, clock):
    brightness = []
    for _ in range(4):
      brightness.append(self._frame(gui, saver).mean())
      clock[0] += 0.5
    assert brightness[0] == 0
    assert brightness == sorted(brightness) and brightness[-1] > 5

  def test_begins_in_any_color(self, gui, saver):
    begun = set()
    for _ in range(100):
      self._frame(gui, saver)
      begun.add(saver._picture.hue)
      saver.hide_event()
      saver.initialize()
      if len(begun) == len(logo_ribbon.HUES):
        return
    raise AssertionError(f"only ever began in {begun}")

  def test_ends_after_its_timeout(self, gui, saver, clock):
    self._frame(gui, saver)
    clock[0] += 59
    self._frame(gui, saver)
    assert saver.is_active and not saver.was_dismissed
    clock[0] += 2
    assert self._frame(gui, saver).max() == 0
    assert saver.was_dismissed and not saver.is_active

  @pytest.mark.parametrize("stale", [False, True])
  def test_goes_dark_without_its_library(self, gui, saver, monkeypatch, tmp_path, stale):
    """a broken build costs the saver, not the UI"""
    if stale:
      monkeypatch.setattr(logo_ribbon.ctypes, "sizeof", lambda _: 0)
    else:
      monkeypatch.setattr(logo_ribbon, "_LIB", tmp_path / "gone.so")
    assert self._frame(gui, saver).max() == 0
    assert saver.was_dismissed and not saver.is_active

  def test_tap_closes_it(self, gui, saver):
    self._frame(gui, saver)
    saver._handle_mouse_release(None)
    assert gui.get_active_widget() is not saver
    assert saver._picture is None, "a hidden saver holds no picture"

  def test_nothing_is_drawn_under_it(self, saver):
    assert saver.covers_screen
