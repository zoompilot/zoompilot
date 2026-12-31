"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Makes the images install.py puts on a device from the spinner's own first frame, so the logo does not move or change
between them. Run it on a PC after the logo or the spinner's layout changes. Installed copies replace themselves.

  python render.py [somewhere else to put them]
"""
import io
import lzma
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
import raylib_nb as rl
from PIL import Image, PngImagePlugin

from openpilot.sunnypilot.system.boot_logo.install import HERE, MARK, background_art
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.spinner import Spinner


def first_frame() -> np.ndarray:
  """what the spinner shows before anything moves, top row first"""
  rl.set_config_flags(rl.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("boot logo")
  spinner = Spinner()
  # a Mac's window has two pixels for each of the device's: unfiltered, they are the same
  rl.set_texture_filter(spinner._logo._art, rl.TextureFilter.TEXTURE_FILTER_POINT)
  rl.begin_drawing()
  rl.clear_background(rl.BLACK)
  spinner.render(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
  shown = rl.cpu.screen()[::-1, :, :3]
  k = len(shown) // gui_app.height
  shown = shown[::k, ::k].copy()
  rl.end_drawing()
  assert shown.shape == (gui_app.height, gui_app.width, 3)
  return shown


def write(out: Path) -> None:
  frame, big = first_frame(), gui_app.big_ui()

  # AGNOS scales its background to the screen's width at 2:1 and centers it: at that size it is not resampled
  h, w = frame.shape[:2]
  edge = (w // 2 - h) // 2
  background = np.pad(frame, ((edge, edge), (0, 0), (0, 0)))
  text = PngImagePlugin.PngInfo()
  text.add_text("Software", MARK.decode())
  Image.fromarray(background).save(out / background_art(big).name, optimize=True, pnginfo=text)

  if big:   # the panel is on its side. No dpi, as in comma's: the bootloader gets the header it knows
    bmp = io.BytesIO()
    Image.fromarray(np.rot90(frame, -1)).save(bmp, "BMP", dpi=(0, 0))
    (out / "splash.bmp.xz").write_bytes(lzma.compress(bmp.getvalue(), preset=9))


if __name__ == "__main__":
  if "BIG" in os.environ:
    write(Path(sys.argv[1]))
  else:   # the UI picks its size when it is imported
    out = sys.argv[1] if len(sys.argv) > 1 else HERE
    for big in "01":
      subprocess.run([sys.executable, __file__, out], env=os.environ | {"BIG": big, "SCALE": "1"}, check=True)
