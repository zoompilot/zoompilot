#!/usr/bin/env python3
import raylib_nb as rl
import select
import sys

from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.wrap_text import wrap_text
from openpilot.system.ui.widgets import Widget
from openpilot.sunnypilot.system.ui.glow_logo import GlowLogo

# Constants
if gui_app.big_ui():
  PROGRESS_BAR_WIDTH = 1000
  PROGRESS_BAR_HEIGHT = 20
  TEXTURE_SIZE = 360
  WRAPPED_SPACING = 50
  CENTERED_SPACING = 150
  MARGIN_H = 100
  MARGIN_V = 40
  FONT_SIZE = 96
else:
  PROGRESS_BAR_WIDTH = 268
  PROGRESS_BAR_HEIGHT = 10
  TEXTURE_SIZE = 140
  WRAPPED_SPACING = 10
  CENTERED_SPACING = 20
  MARGIN_H = 40
  MARGIN_V = 10
  FONT_SIZE = 40
MIN_FONT_SIZE = 20
DEGREES_PER_SECOND = 360.0  # one full rotation per second
DARKGRAY = rl.Color(55, 55, 55, 255)


def clamp(value, min_value, max_value):
  return max(min(value, max_value), min_value)


def line_height(font_size: int) -> int:
  return round(font_size * 104 / 96)


def fit_text(text: str) -> tuple[int, list[str]]:
  """The largest font size at which all of the text fits below the logo, and its lines"""
  room = gui_app.height - TEXTURE_SIZE - WRAPPED_SPACING - MARGIN_V
  for font_size in range(FONT_SIZE, MIN_FONT_SIZE - 1, -2):
    lines = wrap_text(gui_app.font(), text, font_size, gui_app.width - MARGIN_H)
    if len(lines) * line_height(font_size) <= room:
      return font_size, lines
  # too long to read at a glance at any size: as much of it as fits
  lines = lines[:room // line_height(font_size)]
  return font_size, [*lines[:-1], lines[-1][:-3] + "..."]


class Spinner(Widget):
  def __init__(self):
    super().__init__()
    self._logo = GlowLogo(TEXTURE_SIZE)
    self._progress: int | None = None
    self._wrapped_lines: list[str] = []
    self._font_size = FONT_SIZE

  def set_text(self, text: str) -> None:
    if text.isdigit():
      self._progress = clamp(int(text), 0, 100)
      self._wrapped_lines = []
    else:
      self._progress = None
      self._font_size, self._wrapped_lines = fit_text(text)

  def _render(self, rect: rl.Rectangle):
    if self._wrapped_lines:
      # Calculate total height required for spinner and text
      spacing = WRAPPED_SPACING
      total_height = TEXTURE_SIZE + spacing + len(self._wrapped_lines) * line_height(self._font_size)
      center_y = (rect.height - total_height) / 2.0 + TEXTURE_SIZE / 2.0
    else:
      # Center spinner vertically
      spacing = CENTERED_SPACING
      center_y = rect.height / 2.0
    y_pos = center_y + TEXTURE_SIZE / 2.0 + spacing

    center = rl.Vector2(rect.width / 2.0, center_y)
    self._logo.draw(center)

    # Display the progress bar or text based on user input
    if self._progress is not None:
      bar = rl.Rectangle(center.x - PROGRESS_BAR_WIDTH / 2.0, y_pos, PROGRESS_BAR_WIDTH, PROGRESS_BAR_HEIGHT)
      rl.draw_rectangle_rounded(bar, 1, 10, DARKGRAY)

      bar.width *= self._progress / 100.0
      rl.draw_rectangle_rounded(bar, 1, 10, rl.WHITE)
    elif self._wrapped_lines:
      for i, line in enumerate(self._wrapped_lines):
        text_size = measure_text_cached(gui_app.font(), line, self._font_size)
        rl.draw_text_ex(gui_app.font(), line, rl.Vector2(center.x - text_size.x / 2, y_pos + i * line_height(self._font_size)),
                        self._font_size, 0.0, rl.WHITE)


def _read_stdin():
  """Non-blocking read of available lines from stdin."""
  lines = []
  while True:
    rlist, _, _ = select.select([sys.stdin], [], [], 0.0)
    if not rlist:
      break
    line = sys.stdin.readline().strip()
    if line == "":
      break
    lines.append(line)
  return lines


def main():
  gui_app.init_window("Spinner")
  spinner = Spinner()
  for _ in gui_app.render():
    text_list = _read_stdin()
    if text_list:
      spinner.set_text(text_list[-1])

    spinner.render(rl.Rectangle(0, 0, gui_app.width, gui_app.height))


if __name__ == "__main__":
  main()
