"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Puts our logo in place of comma's on the screens a device shows before our spinner, and takes it off on uninstall:
  the splash, which the bootloader draws from a partition of its own. No AGNOS update touches that one. The comma four's
    bootloader never reads it: its first logo is part of the signed bootloader, and stays comma's
  the background, which AGNOS draws until something else has the screen. It is part of the system image, so an AGNOS
    update brings comma's back, and the next launch replaces it again
Only comma's own images are replaced, so one that somebody else put there stays.

  sudo python3 -IB install.py install|restore      root, and only the standard library: it runs before anything is built
"""
import glob
import hashlib
import lzma
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODEL = Path("/sys/firmware/devicetree/base/model")
BACKGROUND = Path("/usr/comma/bg.png")
# comma's background, the same in every AGNOS so far. If one changes it, ours stays off until its hash is added here
STOCK_BACKGROUNDS = {"a00615fa3128a693e44bafce86e651f351174cb20e4efe1dec7d9dafe606eaab"}

MARK = b"zoompilot"    # in our background's PNG text, and right after our splash, where comma's has zeros
SPLASH_AT = 0x4000     # the splash is a bitmap this far into its partition, after a header of the display driver's
BLOCK = 4096


def splash_partition() -> str | None:
  for uevent in glob.glob("/sys/class/block/*/uevent"):
    if "PARTNAME=splash" in Path(uevent).read_text().splitlines():
      return f"/dev/{Path(uevent).parent.name}"
  return None


def set_splash(install: bool, device: str) -> str:
  stock, ours = (lzma.decompress((HERE / name).read_bytes()) for name in ("splash_stock.bmp.xz", "splash.bmp.xz"))
  mark_at = SPLASH_AT + len(stock)
  fd = os.open(device, os.O_RDWR)
  try:
    shown, marked = os.pread(fd, len(stock), SPLASH_AT), os.pread(fd, len(MARK), mark_at) == MARK
    if not marked and shown != stock:
      return "not comma's, left alone"

    # marked for as long as any of ours is there: a write that was cut short is finished by the next one
    if install and not marked:
      os.pwrite(fd, MARK, mark_at)
      os.fsync(fd)
    want = ours if install else stock
    changed = [i for i in range(0, len(want), BLOCK) if shown[i:i + BLOCK] != want[i:i + BLOCK]]
    for i in changed:
      os.pwrite(fd, want[i:i + BLOCK], SPLASH_AT + i)
    os.fsync(fd)
    if marked and not install:
      os.pwrite(fd, bytes(len(MARK)), mark_at)
      os.fsync(fd)
    return "written" if changed else "already there"
  finally:
    os.close(fd)


def set_background(install: bool, art: Path, target: Path = BACKGROUND) -> str:
  stock = target.with_name(target.name + ".stock")   # comma's, kept beside ours: AGNOS updates replace both
  shown, want = target.read_bytes(), art.read_bytes()
  ours = MARK in shown
  if shown == want if install else not ours:
    return "already there"
  if not ours and hashlib.sha256(shown).hexdigest() not in STOCK_BACKGROUNDS:
    return "not comma's, left alone"

  read_only = bool(os.statvfs(target).f_flag & os.ST_RDONLY)
  if read_only:
    subprocess.run(["mount", "-o", "remount,rw", "/"], check=True)
  try:
    if install:
      if not ours:
        stock.unlink(missing_ok=True)
        os.link(target, stock)
      staged = target.with_name(target.name + ".new")
      staged.write_bytes(want)
      staged.chmod(0o644)
      os.sync()
      staged.replace(target)
    else:
      stock.replace(target)
    os.sync()
  finally:
    if read_only:
      subprocess.run(["mount", "-o", "remount,ro", "/"], check=True)
  return "written"


def main(action: str) -> int:
  install = {"install": True, "restore": False}[action]
  device = MODEL.read_text().strip("\0\n").removeprefix("comma ")
  big = device in ("tici", "tizi")
  if not big and device != "mici":
    print(f"boot logo: nothing for {device}")
    return 0

  steps = {"background": lambda: set_background(install, HERE / f"background_{'tizi' if big else 'mici'}.png")}
  if big:
    steps["splash"] = lambda: set_splash(install, splash_partition() or "no splash partition")
  failed = 0
  for name, step in steps.items():
    try:
      print(f"boot logo: {action} {name}: {step()}")
    except Exception as e:   # one must not keep the other from its turn, nor either of them the device from starting
      failed = 1
      print(f"boot logo: {action} {name} failed: {e!r}")
  return failed


if __name__ == "__main__":
  sys.exit(main(sys.argv[1]))
