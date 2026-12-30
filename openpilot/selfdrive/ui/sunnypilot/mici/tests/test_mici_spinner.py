"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import os

import numpy as np
import pytest
import raylib_nb as rl

os.environ["BIG"] = "0"
os.environ["SCALE"] = "1"

REGISTERING = "registering device"
SERIAL = "registering device - serial: a1b2c3d4, IMEI: 356938035643809"
TOO_LONG = "RequestException caught: " + "https://example.com/a/long/path/without/a/single/space/in/it " * 12


@pytest.fixture
def frame(gui, monkeypatch):
  """draw a widget as it is at a time, and give the brightness of every pixel of the screen"""
  def _frame(widget, now: float) -> np.ndarray:
    monkeypatch.setattr(rl, "get_time", lambda: now)
    rl.begin_drawing()
    rl.clear_background(rl.BLACK)
    widget.render(rl.Rectangle(0, 0, gui.width, gui.height))
    shown = rl.cpu.screen()[::-1, :, :3].max(axis=2)
    rl.end_drawing()
    return shown

  return _frame


@pytest.fixture
def draw(frame):
  """a spinner showing a message, once the logo has been written on, and its screen"""
  from openpilot.system.ui.spinner import Spinner

  def _draw(text: str) -> tuple[Spinner, np.ndarray]:
    spinner = Spinner()
    spinner.set_text(text)
    return spinner, [frame(spinner, now) for now in np.linspace(0, 2, 21)][-1]

  return _draw


def bars(shown: np.ndarray) -> np.ndarray:
  """how much of each row of the screen is the white of the z's bars or of what is below it"""
  return (shown > 230).sum(axis=1) / shown.shape[1]


@pytest.mark.parametrize("text", [REGISTERING, SERIAL, "gjpqy", "W" * 200, TOO_LONG])
def test_nothing_is_cut_off(draw, text):
  _, shown = draw(text)
  assert not shown[[0, -1]].any() and not shown[:, [0, -1]].any(), "it reaches the edge of the screen"
  _, alone = draw("0")
  rows = np.flatnonzero(alone[:len(alone) * 3 // 4].any(axis=1))  # above the progress bar
  logo = alone[rows[0]:rows[-1] + 1]
  top = shown.any(axis=1).argmax()
  np.testing.assert_allclose(shown[top:top + len(logo)].astype(int), logo.astype(int), atol=2)  # a half pixel up rounds differently


def test_a_message_is_shown_whole_and_as_large_as_it_fits(draw):
  sizes = []
  for text in (REGISTERING, SERIAL):
    spinner, _ = draw(text)
    assert " ".join(spinner._wrapped_lines) == text
    sizes.append(spinner._font_size)
  assert sizes[0] == 40 and sizes[0] > sizes[1] >= 28


def test_a_message_too_long_for_the_screen_says_so(draw):
  assert draw(TOO_LONG)[0]._wrapped_lines[-1].endswith("...")


def test_any_frame_after_the_first_second_is_the_logo(frame):
  # the build ends the spinner whenever it is done, and starves it of frames until then
  from openpilot.system.ui.spinner import Spinner
  spinner = Spinner()
  now, rng = 0.0, np.random.default_rng(1)
  frame(spinner, now)
  for i in range(150):
    now += rng.choice([.016, .05, .25, 1.5])
    spinner.set_text(str(min(i, 100)))
    shown = frame(spinner, now)
    if now < 1:
      continue
    z = shown[:len(shown) * 3 // 4]
    rows = np.flatnonzero(bars(z) > .15)
    top, bottom = rows[0], rows[-1]
    lane = z[(top * 3 + bottom) // 4 + 2:(top + bottom * 3) // 4 - 2]
    assert (lane.max(axis=1) > 100).mean() > .4, f"no dashes between the bars at {now:.2f} s"


def test_the_bar_glides_to_the_progress_and_restarts_with_the_build(frame):
  from openpilot.system.ui.spinner import Spinner
  spinner, seen = Spinner(), []
  for i in range(120):
    spinner.set_text("0" if i < 30 else "60" if i < 110 else "5")
    frame(spinner, i / 20)
    seen.append(spinner._logo.progress)
  assert seen[29] == 0 and 0 < seen[31] < 30 and seen[109] == pytest.approx(60, abs=1)
  assert (np.diff(seen[:110]) >= 0).all()
  assert seen[110] <= 5


@pytest.mark.parametrize("font_size", [88, 48])
def test_the_wordmark_takes_the_place_of_its_name_as_text(gui, frame, font_size):
  from openpilot.sunnypilot.system.ui.logo import Wordmark
  from openpilot.system.ui.lib.application import FontWeight
  from openpilot.system.ui.lib.text_measure import measure_text_cached

  wordmark = Wordmark(font_size)
  size = measure_text_cached(gui.font(FontWeight.AUDIOWIDE), "zoompilot", font_size)
  assert (wordmark.rect.width, wordmark.rect.height) == pytest.approx((size.x, size.y), abs=1.5)

  class Text:
    def render(self, _):
      rl.draw_text_ex(gui.font(FontWeight.AUDIOWIDE), "zoompilot", rl.Vector2(0, 0), font_size, 0, rl.WHITE)

  boxes = []
  for widget in (wordmark, Text()):
    shown = frame(widget, 0.0) > 100
    boxes.append([np.flatnonzero(shown.any(axis=axis))[[0, -1]] for axis in (0, 1)])
  np.testing.assert_allclose(*boxes, atol=2 * shown.shape[0] / gui.height)
