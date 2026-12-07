"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The vendored, core-free pieces against the library they came from (sh2a-eps-emu mazda/flash), on the real stock
image. Skipped where the library or the image is not on disk: neither is in this repo, and neither may be.
"""
import importlib
import os
import random
import sys

import pytest

LIB = os.path.expanduser(os.environ.get("EPS_FLASH_LIB", "~/Developer/experiments/sunnypilot_proj/sh2a-eps-emu-merge/mazda/flash"))
STOCK = os.environ.get("EPS_STOCK_IMAGE", "/Volumes/Transcend/Developer/mazda_re/modules/eps/ksd5/in/2025CX5_EPS.bin")

pytestmark = pytest.mark.skipif(not (os.path.isdir(LIB) and os.path.exists(STOCK)), reason="library or stock image absent")


@pytest.fixture(scope="module")
def lib():
  sys.path[:0] = [LIB, os.path.join(LIB, "container")]
  try:
    yield importlib.import_module("image_secrets"), importlib.import_module("eps_vbf")
  finally:
    del sys.path[:2]


@pytest.fixture(scope="module")
def stock():
  with open(STOCK, "rb") as f:
    return f.read()


def test_boot_secrets_equal_the_library(lib, stock):
  from openpilot.sunnypilot.system.eps_flash.boot_secrets import BootSecrets
  ref, ours = lib[0].ImageSecrets(stock), BootSecrets(stock)
  rnd = random.Random(0)
  for _ in range(500):
    seed = rnd.randbytes(3)
    assert ours.key(seed) == ref.key(seed)
  data = rnd.randbytes(4096)
  assert ours.dec_bytes(data) == ref.dec_bytes(data)
  assert ours.enc_bytes(data) == ref.enc_bytes(data)


def test_vbf_and_part_number_equal_the_library(lib, stock):
  from openpilot.sunnypilot.system.eps_flash import vbf as V
  ref = lib[1]
  m1 = bytearray(stock)
  m1[0x37ED7] = ord("+")
  for img in (stock, bytes(m1)):
    assert V.part_number(img).replace("+", "-") == ref.part_number(img).replace("+", "-")
  t = bytearray(stock)
  t[0x30010] ^= 0x01
  from openpilot.sunnypilot.system.eps_flash import checksums
  t = checksums.fix(bytes(t))
  ref.use_image(stock)
  V.use_image(stock)
  assert V.build_app_vbf(stock, t) == ref.build_app_vbf(stock, t)
