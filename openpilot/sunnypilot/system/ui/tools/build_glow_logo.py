#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Builds the boot spinner's glow-logo atlas from the zoompilot logo SVG.

Every frame of the glow animation is the dim logo with each of its 8 tiles faded towards its
lit look by a brightness that rises and falls over time. So the atlas only needs the dim logo
and one lit crop per tile; glow_logo.py draws each crop over the dim logo with that brightness
as its alpha (raylib here draws on the CPU, with alpha blending only).

  lit: the logo in full colour, without the SVG's static white glow stroke along the Z
  dim: the lit logo in grey, DIM x its Rec. 709 luma

Needs rsvg-convert (librsvg2-bin).

  build_glow_logo.py ../../selfdrive/assets/images/zoompilot_logo.svg \
                     ../../selfdrive/assets/images/spinner_zoompilot_glow.png

Prints ATLAS and TILES to paste into glow_logo.py.
"""
import argparse
import io
import re
import subprocess

import numpy as np
from PIL import Image
from scipy import ndimage

SIZE = 360  # the logo's side in atlas pixels: the spinner's size on tici/tizi, so it draws 1:1 there
DIM = 0.3155
PAD = 4  # empty pixels around each tile crop, so bilinear sampling never reads a neighbour, even scaled down
GLOW_STROKE = re.compile(r'<g clip-path="url\(#zclip\)">.*?</g>', re.S)


def render(svg: str, size: int) -> np.ndarray:
  """The SVG at size x size, premultiplied RGBA floats."""
  png = subprocess.run(["rsvg-convert", "-w", str(size), "-h", str(size)], input=svg.encode(), capture_output=True, check=True).stdout
  img = np.array(Image.open(io.BytesIO(png)).convert("RGBA")).astype(np.float32)
  img[..., :3] *= img[..., 3:4] / 255.0
  return img


def unpremultiply(img: np.ndarray) -> np.ndarray:
  out = img.copy()
  a = np.maximum(out[..., 3:4], 1e-6)
  out[..., :3] = np.where(out[..., 3:4] > 0, out[..., :3] * 255.0 / a, 0)
  return out


def dim(lit: np.ndarray) -> np.ndarray:
  out = lit.copy()
  out[..., :3] = (DIM * (lit[..., :3] @ np.array([0.2126, 0.7152, 0.0722], np.float32)))[..., None]
  return out


def tile_crops(base: np.ndarray, lit: np.ndarray):
  """One lit crop per tile, in the order the glow visits them: top row left to right, down the Z,
  bottom row left to right. Every pixel that differs between dim and lit belongs to its nearest tile."""
  labels, n = ndimage.label(base[..., 3] > 250)
  assert n == 8, f"expected the logo's 8 tiles, found {n}"
  _, (iy, ix) = ndimage.distance_transform_edt(labels == 0, return_indices=True)
  owner = labels[iy, ix]
  lit_straight = unpremultiply(lit)
  differs = np.abs(lit - base)[..., :3].max(-1) > 0.5

  crops = []
  for t in range(1, n + 1):
    ys, xs = np.nonzero(differs & (owner == t))
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    crop = lit_straight[y0:y1, x0:x1].copy()
    crop[owner[y0:y1, x0:x1] != t] = 0
    crops.append((int(x0), int(y0), crop))
  row = base.shape[0] / 20  # tiles in a row share their top edge, give or take antialiasing
  crops.sort(key=lambda c: (round(c[1] / row), c[0]))
  return crops


def pack(base: np.ndarray, crops):
  """The dim logo in the left square, the tile crops in two columns to its right."""
  size = base.shape[0]
  col_w = max(c[2].shape[1] for c in crops) + PAD
  placed, y = [], [PAD, PAD]
  for i, (dx, dy, crop) in enumerate(crops):
    h, w = crop.shape[:2]
    col = i % 2
    placed.append((size + PAD + col * col_w, y[col], w, h, dx, dy, crop))
    y[col] += h + PAD
  out = np.zeros((max(size, *y), size + PAD + 2 * col_w, 4), np.float32)
  out[:size, :size] = unpremultiply(base)
  for sx, sy, w, h, _, _, crop in placed:
    out[sy:sy + h, sx:sx + w] = crop
  return np.clip(np.round(out), 0, 255).astype(np.uint8), placed


def main():
  p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  p.add_argument("svg")
  p.add_argument("out")
  p.add_argument("--size", type=int, default=SIZE)
  args = p.parse_args()

  svg = open(args.svg).read()
  plain, n = GLOW_STROKE.subn("", svg)
  assert n == 1, "couldn't find the logo's glow stroke group to leave out"
  lit = render(plain, args.size)
  base = dim(lit)

  atlas, placed = pack(base, tile_crops(base, lit))
  Image.fromarray(atlas).save(args.out)
  print(f"ATLAS = ({atlas.shape[1]}, {atlas.shape[0]}, {args.size})  # width, height, logo side")
  print("TILES = (  # atlas x, y, w, h -> logo x, y")
  for sx, sy, w, h, dx, dy, _ in placed:
    print(f"  ({sx}, {sy}, {w}, {h}, {dx}, {dy}),")
  print(")")


if __name__ == "__main__":
  main()
