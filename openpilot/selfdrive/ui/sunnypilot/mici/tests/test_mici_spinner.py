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
def draw(gui, monkeypatch):
  """a spinner showing a message, and the brightness of every pixel of the screen"""
  from openpilot.system.ui.spinner import Spinner
  monkeypatch.setattr(rl, "get_time", lambda: 1.0)

  def _draw(text: str) -> tuple[Spinner, np.ndarray]:
    spinner = Spinner()
    spinner.set_text(text)
    rl.begin_drawing()
    rl.clear_background(rl.BLACK)
    spinner.render(rl.Rectangle(0, 0, gui.width, gui.height))
    shown = rl.cpu.screen()[::-1, :, :3].max(axis=2)
    rl.end_drawing()
    return spinner, shown

  return _draw


@pytest.mark.parametrize("text", [REGISTERING, SERIAL, "gjpqy", "W" * 200, TOO_LONG])
def test_nothing_is_cut_off(draw, text):
  _, shown = draw(text)
  assert not shown[[0, -1]].any() and not shown[:, [0, -1]].any(), "it reaches the edge of the screen"
  _, alone = draw("0")
  rows = np.flatnonzero(alone[:200].any(axis=1))  # above the progress bar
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
