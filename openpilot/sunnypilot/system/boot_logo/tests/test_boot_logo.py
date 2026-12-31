"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import hashlib
import io
import json
import lzma
import os
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from openpilot.common.basedir import BASEDIR
from openpilot.common.hardware.comma import hardware
from openpilot.sunnypilot.system.boot_logo import install as logo

STOCK, OURS = logo.bitmap("splash_stock"), logo.bitmap("splash")
with open(os.path.join(BASEDIR, "openpilot/common/hardware/comma/all-partitions.json")) as f:
  PARTITION = next(p for p in json.load(f) if p["name"] == "splash")
render = logo.HERE / "render.py"   # not imported: the UI picks its size then


@pytest.fixture
def splash(tmp_path):
  """comma's splash partition, byte for byte"""
  image = b"DDPH\1".ljust(logo.SPLASH_AT, b"\0") + STOCK
  image += bytes(PARTITION["size"] - len(image))
  assert hashlib.sha256(image).hexdigest() == PARTITION["hash_raw"], "comma has a new splash: splash_stock is not it"
  device = tmp_path / "splash"
  device.write_bytes(image)
  return device


@pytest.fixture
def background(tmp_path, monkeypatch):
  target = tmp_path / "bg.png"
  target.write_bytes(b"comma's")
  monkeypatch.setattr(logo, "STOCK_BACKGROUNDS", {hashlib.sha256(b"comma's").hexdigest()})
  return target


def test_splash_there_and_back(splash):
  stock = splash.read_bytes()
  assert logo.set_splash(False, splash) == "already there" and splash.read_bytes() == stock
  assert logo.set_splash(True, splash) == "written"
  ours = splash.read_bytes()
  end = logo.SPLASH_AT + len(OURS)
  assert ours[logo.SPLASH_AT:end] == OURS
  # the display driver's header and the bitmap's are as they were, and so is the size
  assert ours[:logo.SPLASH_AT + 54] == stock[:logo.SPLASH_AT + 54] and len(ours) == len(stock)
  assert not any(ours[end + len(logo.MARK):])

  assert logo.set_splash(True, splash) == "already there" and splash.read_bytes() == ours
  assert logo.set_splash(False, splash) == "written" and splash.read_bytes() == stock
  assert logo.set_splash(False, splash) == "already there" and splash.read_bytes() == stock


@pytest.mark.parametrize("install", [True, False])
@pytest.mark.parametrize("writes", [0, 1, 2, 40])
def test_a_splash_write_cut_short_is_finished_by_the_next(splash, monkeypatch, install, writes):
  stock = splash.read_bytes()
  if not install:
    logo.set_splash(True, splash)
  pwrite, left = os.pwrite, [writes]

  def cut(*args):
    if not left[0]:
      raise OSError("power cut")
    left[0] -= 1
    return pwrite(*args)

  with monkeypatch.context() as m:
    m.setattr(os, "pwrite", cut)
    with pytest.raises(OSError, match="power cut"):
      logo.set_splash(install, splash)
  logo.set_splash(True, splash)
  assert splash.read_bytes()[logo.SPLASH_AT:][:len(OURS)] == OURS
  logo.set_splash(False, splash)
  assert splash.read_bytes() == stock


@pytest.mark.parametrize("install", [True, False])
def test_an_older_splash_of_ours_is_replaced_and_another_forks_is_not(splash, install):
  stock = splash.read_bytes()
  other = bytearray(stock)
  other[logo.SPLASH_AT + 3_000_000] ^= 0xff
  splash.write_bytes(other)
  assert logo.set_splash(install, splash) == "not comma's, left alone" and splash.read_bytes() == other

  mark_at = logo.SPLASH_AT + len(STOCK)
  other[mark_at:mark_at + len(logo.MARK)] = logo.MARK
  splash.write_bytes(other)
  assert logo.set_splash(install, splash) == "written"
  assert splash.read_bytes()[logo.SPLASH_AT:mark_at] == (OURS if install else STOCK)


def test_background_there_and_back(background, tmp_path):
  art = logo.HERE / "background_mici.png"
  assert logo.set_background(False, art, background) == "already there"
  for _ in range(2):   # and once more after an uninstall
    assert logo.set_background(True, art, background) == "written" and background.read_bytes() == art.read_bytes()
    assert logo.set_background(True, art, background) == "already there"
    # a new logo of ours keeps comma's
    assert logo.set_background(True, logo.HERE / "background_tizi.png", background) == "written"
    assert logo.set_background(False, art, background) == "written" and background.read_bytes() == b"comma's"
    assert os.listdir(tmp_path) == ["bg.png"]

  # comma's is back some other way, with the copy still beside it
  logo.set_background(True, art, background)
  background.unlink()
  background.write_bytes(b"comma's")
  assert logo.set_background(True, art, background) == "written"

  background.write_bytes(b"another fork's")
  for install in (True, False):
    logo.set_background(install, art, background)
    assert background.read_bytes() == b"another fork's"


@pytest.mark.parametrize("read_only", [True, False])
def test_the_system_is_left_as_read_only_as_it_was(background, monkeypatch, read_only):
  ran = []
  monkeypatch.setattr(logo.os, "statvfs", lambda _: SimpleNamespace(f_flag=os.ST_RDONLY if read_only else 0))
  monkeypatch.setattr(logo.subprocess, "run", lambda cmd, check: ran.append(cmd[2]))
  logo.set_background(True, logo.HERE / "background_mici.png", background)
  background.with_name("bg.png.stock").unlink()
  with pytest.raises(FileNotFoundError):   # and when it fails
    logo.set_background(False, logo.HERE / "background_mici.png", background)
  assert ran == ["remount,rw", "remount,ro"] * 2 * read_only


@pytest.mark.parametrize(("model", "steps"), [
  ("comma mici", ["background_mici.png"]),
  ("comma tizi", ["background_tizi.png", "/dev/sde42"]),
  ("comma tici", ["background_tizi.png", "/dev/sde42"]),
  ("something else", []),
])
def test_what_each_device_gets(monkeypatch, tmp_path, model, steps):
  done = []
  (tmp_path / "model").write_text(model + "\0")
  monkeypatch.setattr(logo, "MODEL", tmp_path / "model")
  monkeypatch.setattr(logo, "splash_partition", lambda: "/dev/sde42")

  def fails(install, what):
    done.append(getattr(what, "name", what))
    raise OSError   # one failing does not keep the other from its turn

  monkeypatch.setattr(logo, "set_background", fails)
  monkeypatch.setattr(logo, "set_splash", fails)
  assert logo.main("install") == bool(steps) and done == steps


def test_it_runs_on_its_own():
  # root runs it without our packages. Not a device, so it ends at the model
  ran = subprocess.run([sys.executable, "-IB", logo.HERE / "install.py", "restore"], capture_output=True, text=True, cwd="/")
  assert str(logo.MODEL) in ran.stderr, ran.stderr


def test_uninstall_puts_commas_back_first(monkeypatch):
  done = []
  monkeypatch.setattr(logo.subprocess, "run", lambda cmd, check: done.append(cmd[-2:]))
  monkeypatch.setattr(hardware, "Path", lambda path: SimpleNamespace(touch=lambda: done.append(path)))
  monkeypatch.setattr(hardware.HardwareComma, "reboot", lambda _: done.append("reboot"))
  hardware.HardwareComma().uninstall()
  assert done == [[str(logo.HERE / "install.py"), "restore"], "/data/__system_reset__", "reboot"]


def test_the_images_are_the_spinners_first_frame(tmp_path):
  # if this fails, the logo or the spinner's layout changed: run render.py
  env = {k: v for k, v in os.environ.items() if k != "BIG"}
  subprocess.run([sys.executable, render, tmp_path], env=env, check=True, capture_output=True)

  def pixels(path):
    data = path.read_bytes()
    return np.asarray(Image.open(io.BytesIO(lzma.decompress(data) if path.suffix == ".xz" else data)).convert("RGB")).astype(int)

  made = sorted(path.name for path in tmp_path.iterdir())
  assert made == ["background_mici.png", "background_tizi.png", "splash.bmp.xz"]
  for name in made:
    np.testing.assert_allclose(pixels(logo.HERE / name), pixels(tmp_path / name), atol=1)
  assert all(logo.MARK in logo.background_art(big).read_bytes() for big in (True, False))
