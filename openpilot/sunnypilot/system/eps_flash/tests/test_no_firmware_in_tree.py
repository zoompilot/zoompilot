"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

No EPS firmware in the repo, and so none on a device: eps_flash works from the unit's own CCP backup and a
patch file (byte runs, plus the stock and result sha256 as data). This fails if any tracked file
- is 0x60000 bytes (the size of a KSD5 code flash image), or a 0x8000-byte data flash dump, or
- holds a run of MIN_RUN bytes or more of the stock image (or of a target image), anywhere in the file.
The size check always runs. The content check needs the images, which are not in the repo and may not be:
it runs where they are on disk (EPS_STOCK_IMAGE / EPS_TARGET_IMAGE) and skips elsewhere.
"""
import functools
import os
import subprocess

import numpy as np
import pytest

ROOT = subprocess.run(["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True,
                      cwd=os.path.dirname(os.path.abspath(__file__))).stdout.strip()
STOCK = os.environ.get("EPS_STOCK_IMAGE", "/Volumes/Transcend/Developer/mazda_re/modules/eps/ksd5/in/2025CX5_EPS.bin")
TARGET = os.environ.get("EPS_TARGET_IMAGE", os.path.expanduser(
  "~/Developer/experiments/sunnypilot_proj/zoompilot-research/eps_angle/builder/out/final264_r8q/" +
  "ksd5-m1_b0c_cal_target_r8q_c61a26eb52c1.bin"))
IMAGE_SIZES = {0x60000, 0x8000}
MIN_RUN = 64          # bytes of the image in a row (raw bytes: a patch file holds its runs as hex text)
KEY = 8               # 8-byte keys at every 8th offset of the image: any MIN_RUN match holds at least one whole


@functools.cache
def tracked_files() -> list[str]:
  out = subprocess.run(["git", "ls-files", "-z", "--cached"], capture_output=True, cwd=ROOT, check=True).stdout
  files = []
  for rel in out.decode().split("\0"):
    p = os.path.join(ROOT, rel)
    if rel and os.path.isfile(p) and not os.path.islink(p):
      files.append(p)
  return files


def test_tree_is_found():
  files = tracked_files()
  assert len(files) > 100 and any(f.endswith("eps_flash/session.py") for f in files)


def test_no_tracked_file_has_an_image_size():
  hits = [os.path.relpath(f, ROOT) for f in tracked_files() if os.path.getsize(f) in IMAGE_SIZES]
  assert hits == [], f"tracked files with an EPS image size: {hits}"


def _ramp(rows: np.ndarray) -> np.ndarray:
  """Rows that count by a fixed step in bytes or 16-bit words, either endianness: index tables any binary may hold
  (the Inter fonts hold the 0x04A4.. word ramp the stock image has at 0x40186)."""
  out = np.zeros(len(rows), dtype=bool)
  for view in (rows, rows.view(">u2"), rows.view("<u2")):
    d = np.diff(view.astype(np.int32), axis=1)
    out |= (d == d[:, :1]).all(axis=1)
  return out


def _keys(img: bytes):
  """The image's 8-byte keys, sorted, and the image offset of each."""
  a = np.frombuffer(img[:len(img) // KEY * KEY], dtype="<u8")
  b = np.frombuffer(img[:len(img) // KEY * KEY], dtype=np.uint8).reshape(-1, KEY)
  # keys of fill (0xFF, 0x00, repeated words) or a ramp match any file with the same fill or table: only keys
  # with 5+ distinct bytes that are not a ramp count
  distinct = 1 + np.count_nonzero(np.diff(np.sort(b, axis=1), axis=1), axis=1)
  keep = np.flatnonzero((distinct >= 5) & ~_ramp(b))
  order = np.argsort(a[keep], kind="stable")
  return a[keep][order], keep[order] * KEY


def find_runs(data: bytes, img: bytes, keys, key_offsets) -> list[tuple[int, int, int]]:
  """(file offset, image offset, length) of runs of >= MIN_RUN image bytes in data; keys sorted, as _keys gives them."""
  if len(data) < MIN_RUN:
    return []
  buf = np.frombuffer(data, dtype=np.uint8)
  vals = np.lib.stride_tricks.sliding_window_view(buf, KEY).copy().view("<u8").reshape(-1)
  idx = np.minimum(np.searchsorted(keys, vals), len(keys) - 1)
  hit = np.flatnonzero(keys[idx] == vals)
  out = []
  for fo, io in zip(hit.tolist(), key_offsets[idx[hit]].tolist(), strict=True):
    s, e = fo, fo + KEY
    i0, i1 = io, io + KEY
    while s > 0 and i0 > 0 and data[s - 1] == img[i0 - 1]:
      s, i0 = s - 1, i0 - 1
    while e < len(data) and i1 < len(img) and data[e] == img[i1]:
      e, i1 = e + 1, i1 + 1
    if e - s >= MIN_RUN and not any(a == s for a, _, _ in out):
      out.append((s, i0, e - s))
  return out


@pytest.mark.parametrize("path", [STOCK, TARGET], ids=["stock", "target"])
def test_no_tracked_file_holds_image_bytes(path):
  if not os.path.exists(path):
    pytest.skip(f"{os.path.basename(path)} not on disk")
  with open(path, "rb") as f:
    img = f.read()
  keys, offs = _keys(img)
  hits = []
  for p in tracked_files():
    with open(p, "rb") as f:
      data = f.read()
    for s, io, n in find_runs(data, img, keys, offs):
      hits.append(f"{os.path.relpath(p, ROOT)} @0x{s:X}: {n} bytes of the image from 0x{io:05X}")
  assert hits == [], "\n".join(hits)


def test_the_scanner_finds_an_embedded_run():
  rng = np.random.default_rng(0)
  img = rng.integers(0, 256, 0x60000, dtype=np.uint8).tobytes()
  keys, offs = _keys(img)
  data = b"header" + img[0x30003:0x30003 + MIN_RUN] + b"tail"
  assert find_runs(data, img, keys, offs) == [(6, 0x30003, MIN_RUN)]
  assert find_runs(b"x" + img[0x30003:0x30003 + MIN_RUN - 9] + b"y", img, keys, offs) == []
