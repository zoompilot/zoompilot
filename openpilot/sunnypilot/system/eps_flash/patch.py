"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The EPS image as a patch: no Mazda firmware is shipped. A patch is the byte runs the angle-image
builder changes, the sha256 of the stock image it applies to and the sha256 of the image it must
produce. The device takes the unit's own dump, checks it is that stock image, applies the runs and
checks the result before anything is flashed.

  python -m openpilot.sunnypilot.system.eps_flash.patch STOCK.bin RESULT.bin OUT.json [--for-car]

A patch made from a TEST-ONLY image, or without --for-car, is marked test_only, and the flasher
refuses to send a test-only patch to a real EPS.

V6 (one build, several images) adds "rom" and "stage" to each patch: rom "K" keeps the stock ROM table and never
writes block 0x10000-0x1FFFF, rom "R" carries the raised table (only the monitor table bytes and the CRC-B word may
change in that block); stage 0, 1, 2 is S0, S1, S2. The flasher picks among them by the car's calibration set and the
stage (session.usable_patch).
"""
import argparse
import hashlib
import json
import os

FORMAT = "zoompilot-eps-patch/1"
SIZE = 0x60000
# runs may only touch the application area; the boot block 0x0-0x7FFF and the CCP kernel area
# 0x8000-0xBFFF are never written (flasher guards, PLAN section 0)
APP_LO, APP_HI = 0xC000, 0x60000
F188_SEP_AT, F188_REV_AT = 0x37ED7, 0x37F17   # immediates in the F188 handler (vbf.SEP_AT / PN_AT)
BLOCK1 = (0x10000, 0x20000)
# what an R image may change in block 0x10000 (block1.MAY_CHANGE: the monitor ceiling values and the CRC-B word)
BLOCK1_MAY_CHANGE = ((0x1D12C, 0x1D13E), (0x1FFE4, 0x1FFE8))
ROMS = ("K", "R")
STAGES = range(3)


class PatchError(Exception):
  pass


def sha256(b: bytes) -> str:
  return hashlib.sha256(bytes(b)).hexdigest()


def diff_runs(a: bytes, b: bytes) -> list[tuple[int, bytes]]:
  runs, i, n = [], 0, len(a)
  while i < n:
    if a[i] != b[i]:
      j = i
      while j < n and a[j] != b[j]:
        j += 1
      runs.append((i, bytes(b[i:j])))
      i = j
    else:
      i += 1
  return runs


def make(stock: bytes, result: bytes, name: str, for_car: bool = False, build: int | None = None,
         cal_id: int | None = None, rom: str | None = None, stage: int | None = None) -> dict:
  if len(stock) != SIZE or len(result) != SIZE:
    raise PatchError("images must be 0x60000 bytes")
  runs = diff_runs(stock, result)
  if not runs:
    raise PatchError("images are identical")
  for a, d in runs:
    if a < APP_LO or a + len(d) > APP_HI:
      raise PatchError(f"change at {a:#x} outside the application area")
  test_only = (not for_car) or os.path.basename(name).startswith("TEST-ONLY")
  return {
    "format": FORMAT,
    "name": os.path.basename(name),
    "test_only": test_only,
    "stock_sha256": sha256(stock),
    "result_sha256": sha256(result),
    "result_f188": "KSD5{s}3210X{s}{r}{s}00".format(s=chr(result[F188_SEP_AT]), r=chr(result[F188_REV_AT])),
    "changed_bytes": sum(len(d) for _, d in runs),
    **({"build": build} if build is not None else {}),
    **({"cal_id": cal_id} if cal_id is not None else {}),
    **({"rom": rom} if rom is not None else {}),
    **({"stage": stage} if stage is not None else {}),
    "runs": [[f"0x{a:05X}", d.hex()] for a, d in runs],
  }


RELEASE_KEYS = ("name", "build", "cal_id", "stock_sha256", "result_sha256", "result_f188", "rom", "stage")
V6_KEYS = ("rom", "stage")       # in a release line only for the images that have them


def release_entry(p: dict) -> dict:
  """A patch as one line of releases.json: hashes and names only, never a byte of the image."""
  return {k: p.get(k) for k in RELEASE_KEYS if k not in V6_KEYS or k in p}


def load(path: str) -> dict:
  with open(path) as f:
    p = json.load(f)
  check(p)
  return p


def check(p: dict) -> None:
  if p.get("format") != FORMAT:
    raise PatchError(f"not a {FORMAT} file")
  for k in ("stock_sha256", "result_sha256"):
    if not isinstance(p.get(k), str) or len(p[k]) != 64:
      raise PatchError(f"{k} missing")
  if not isinstance(p.get("test_only"), bool):
    raise PatchError("test_only missing")
  for k in ("build", "cal_id"):
    if k in p and not (isinstance(p[k], int) and 0 <= p[k] <= 0xFFFF):
      raise PatchError(f"{k} must be an integer")
  if "rom" in p and p["rom"] not in ROMS:
    raise PatchError("rom must be K or R")
  if "stage" in p and not (isinstance(p["stage"], int) and p["stage"] in STAGES):
    raise PatchError("stage must be 0, 1 or 2")
  if not p.get("runs"):
    raise PatchError("no runs")
  for a, d in p["runs"]:
    a, d = int(a, 16), bytes.fromhex(d)
    if not d or a < APP_LO or a + len(d) > APP_HI:
      raise PatchError(f"run at {a:#x} outside the application area")
    in_block1 = list(range(max(a, BLOCK1[0]), min(a + len(d), BLOCK1[1])))
    if in_block1 and p.get("rom") == "K":
      raise PatchError(f"a stock-ROM (K) image changes block 0x10000 at {in_block1[0]:#x}")
    if p.get("rom") == "R" and any(not any(lo <= x < hi for lo, hi in BLOCK1_MAY_CHANGE) for x in in_block1):
      raise PatchError(f"run at {a:#x} changes block 0x10000 outside the monitor table and the CRC-B word")


def apply(p: dict, stock: bytes) -> bytes:
  """The patched image, or PatchError. Checks the stock sha before and the result sha after."""
  check(p)
  stock = bytes(stock)
  if len(stock) != SIZE:
    raise PatchError(f"dump is {len(stock):#x} bytes, want {SIZE:#x}")
  if sha256(stock) != p["stock_sha256"]:
    raise PatchError("the unit's dump is not the stock image this patch applies to")
  out = bytearray(stock)
  for a, d in p["runs"]:
    a, d = int(a, 16), bytes.fromhex(d)
    out[a:a + len(d)] = d
  out = bytes(out)
  if sha256(out) != p["result_sha256"]:
    raise PatchError("patched image does not have the result sha256")
  return out


def main(argv=None):
  ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("stock")
  ap.add_argument("result")
  ap.add_argument("out")
  ap.add_argument("--for-car", action="store_true", help="only for a proof-stamped car build (never a TEST-ONLY image)")
  ap.add_argument("--build", type=lambda x: int(x, 0), help="the release's build number, e.g. 0x0A")
  ap.add_argument("--cal-id", type=lambda x: int(x, 0), help="the calibration's CAL_ID")
  ap.add_argument("--rom", choices=ROMS, help="V6: K (stock ROM table) or R (raised ROM table)")
  ap.add_argument("--stage", type=int, choices=list(STAGES), help="V6: the stage, 0 for S0")
  a = ap.parse_args(argv)
  with open(a.stock, "rb") as f:
    stock = f.read()
  with open(a.result, "rb") as f:
    result = f.read()
  p = make(stock, result, a.result, a.for_car, a.build, a.cal_id, a.rom, a.stage)
  if apply(p, stock) != result:
    raise PatchError("internal: patch does not reproduce the result")
  with open(a.out, "w") as f:
    json.dump(p, f, indent=1)
  print(f"{a.out}: {len(p['runs'])} runs, {p['changed_bytes']} bytes, test_only {p['test_only']}")
  if not p["test_only"]:
    print("add to releases.json:", json.dumps(release_entry(p)))


if __name__ == "__main__":
  main()
