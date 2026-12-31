"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Makes the images install.py puts on a device from the spinner's own first frame, so the logo does not move or change
between them. Run it on a PC after the logo or the spinner's layout changes. Installed copies replace themselves.
"""
import lzma
import os
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, PngImagePlugin

HERE = Path(__file__).resolve().parent
PIXELS = 54                      # the bitmap's header
SPLASH_W, SPLASH_H = 1080, 2160  # the panel of the comma three and 3X, on its side


def first_frame() -> np.ndarray:
  """what the spinner shows before anything moves, top row first"""
  import raylib_nb as rl

  from openpilot.system.ui.lib.application import gui_app
  from openpilot.system.ui.spinner import Spinner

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


def background(frame: np.ndarray) -> np.ndarray:
  """AGNOS scales its background to the screen's width at 2:1 and centers it: at that size it is not resampled"""
  h, w = frame.shape[:2]
  out = np.zeros((w // 2, w, 3), np.uint8)
  top = (w // 2 - h) // 2
  out[top:top + h] = frame
  return out


def splash(frame: np.ndarray, stock: bytes) -> bytes:
  """comma's bitmap with other pixels: the screen turned a quarter clockwise, rows bottom up, blue first"""
  turned = np.rot90(frame, -1)
  assert turned.shape == (SPLASH_H, SPLASH_W, 3)
  return stock[:PIXELS] + turned[::-1, :, ::-1].tobytes()


def write(big: bool) -> None:
  import raylib_nb as rl

  from openpilot.system.ui.lib.application import gui_app

  rl.set_config_flags(rl.FLAG_WINDOW_HIDDEN)
  gui_app.init_window("boot logo")
  frame = first_frame()

  text = PngImagePlugin.PngInfo()
  text.add_text("Software", "zoompilot")   # install.MARK
  Image.fromarray(background(frame)).save(HERE / f"background_{'tizi' if big else 'mici'}.png", optimize=True, pnginfo=text)
  if big:
    bmp = splash(frame, lzma.decompress((HERE / "splash_stock.bmp.xz").read_bytes()))
    (HERE / "splash.bmp.xz").write_bytes(lzma.compress(bmp, preset=9))


if __name__ == "__main__":
  if len(sys.argv) > 1:
    write(sys.argv[1] == "1")
  else:   # the UI picks its size when it is imported
    for big in "01":
      subprocess.run([sys.executable, __file__, big], env=os.environ | {"BIG": big, "SCALE": "1"}, check=True)
