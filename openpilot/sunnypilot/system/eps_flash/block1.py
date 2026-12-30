"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Flash block 0x10000-0x1FFFF: the pre-flash guard for every image the kit writes (V6 D01, "Stock bytes V6 may touch").

Block 0x10000 holds the stock monitors, the monitor's copy of the LKAS ceiling table (0x1D12C) and both CRC words
(CRC-A 0x1FFE0 for 0xC000-0xFFFF, CRC-B 0x1FFE4 for 0x10000-0x1FFDF). The application's first call after reset is in
this block (0x12778), before its start-up sum, so a wrong byte here is a reset loop or a latched fault (0xA2 after
~8 s) at every start. problems() is checked on the image itself, before anything is erased:
- the application ceiling table 0x5665A-0x5667D (nine speeds, nine values) byte-equal to the monitor copy 0x1D11A-0x1D13D; its speeds
  stock's, or in an image that writes this block exactly V6's own (v6_layout.V6_AXIS); at every speed at least stock's limit AT THAT SPEED
  and at most 0x8A0; and it never rises with speed;
- CRC-B: the CRC over 0x10000-0x1FFDF continued over the word at 0x1FFE4 leaves the residue 0xC704DD7B;
- the SUM-16 word at 0x5FF80 equals the sum of the big-endian words 0xC000-0x5FF7F;
- every other byte of 0x10000-0x1FFFF equal to the unit's own stock dump (only the 36 bytes of the monitor's table with its speeds and
  the CRC-B word may differ; the CRC-A word stays).
The CRC and the sum are written here again, apart from checksums.py (the vendored fix_checksums), so the kit checks a
V6 seal with two implementations: vbf.image_problems() runs the other one on every image it plans.
"""
import itertools
import struct
from fractions import Fraction

from openpilot.sunnypilot.system.eps_flash import v6_layout as L

BLOCK1 = (0x10000, 0x20000)
APP_TABLE, MON_TABLE, APP_AXIS, MON_AXIS = L.APP_TABLE, L.MON_TABLE, L.APP_AXIS, L.MON_AXIS     # nine s16 each, big-endian
CRC_B = (0x10000, 0x1FFE0, 0x1FFE4)    # data start, data end (exclusive), stored word
CRC_A_WORD = (0x1FFE0, 0x1FFE4)
RESIDUE = 0xC704DD7B
SUM = (0x0C000, 0x5FF80, 0x5FF80)      # words from, to (exclusive), stored at
CAVE = (L.CODE_4, (0x4BB00, 0x50000), (0x574B0, 0x57C00), (0x5B1DC, 0x5BFF0))      # what V5.x and V6 use, old and new layout
HOOKS = (0x42C78, 0x48C00, 0x490CC)     # the words our images change to lead there
SWID_AT = 0x37ED7                      # the F188 handler's immediate: '-' in stock, '+' in every image of ours
GUARDS = L.GUARDS
CEILING_MAX = 0x8A0                    # the eight stock movi20 immediates: the absolute bound stock itself coded
MAX_RAW = 600                          # 300 km/h: every speed the table is asked for
# the only bytes of block 0x10000 an image may change (D01): the monitor's table with its speeds and the CRC-B word
MAY_CHANGE = L.BLOCK1_MAY_CHANGE


def _table():
  t = []
  for n in range(256):
    r = n << 24
    for _ in range(8):
      r = (r << 1) ^ (0x04C11DB7 if r & 0x80000000 else 0)
    t.append(r & 0xFFFFFFFF)
  return t


_T = _table()


def crc32_mpeg2(data: bytes, reg: int = 0xFFFFFFFF) -> int:
  """CRC-32/MPEG-2 register (poly 0x04C11DB7, MSB first, no reflection, no final xor): the app's 0x5C232."""
  t = _T
  for b in data:
    reg = ((reg << 8) & 0xFFFFFFFF) ^ t[((reg >> 24) ^ b) & 0xFF]
  return reg


def crc_b_residue(img: bytes) -> int:
  a, b, at = CRC_B
  return crc32_mpeg2(img[at:at + 4], crc32_mpeg2(img[a:b]))


def sum16(img: bytes) -> int:
  a, b, _ = SUM
  return sum(struct.unpack(f">{(b - a) // 2}H", img[a:b])) & 0xFFFF


def table(img: bytes, span=APP_TABLE) -> tuple[int, ...]:
  return struct.unpack(">9h", img[span[0]:span[1]])


def rising(v: tuple[int, ...], axis: tuple[int, ...]) -> list[str]:
  """Where a ceiling table rises with speed."""
  return [f"the ceiling table rises with speed from {a / 2:g} to {b / 2:g} km/h" for (a, x), (b, y) in itertools.pairwise(zip(axis, v, strict=True)) if y > x]


def limit(axis: tuple[int, ...], vals: tuple[int, ...], raw: int) -> Fraction:
  """The ceiling at a speed (raw 0.5 km/h), exact; flat below the first knot and from the last."""
  if raw <= axis[0]:
    return Fraction(vals[0])
  for (x0, y0), (x1, y1) in itertools.pairwise(zip(axis, vals, strict=True)):
    if raw <= x1:
      return Fraction(y0 * (x1 - raw) + y1 * (raw - x0), x1 - x0)
  return Fraction(vals[-1])


def touches(img: bytes, stock: bytes) -> bool:
  """The image writes block 0x10000 (differs there from the unit's stock dump)."""
  return img[BLOCK1[0]:BLOCK1[1]] != stock[BLOCK1[0]:BLOCK1[1]]


def _allowed(a: int) -> bool:
  return any(lo <= a < hi for lo, hi in MAY_CHANGE)


def unnamed(img: bytes) -> list[str]:
  """An image with our cave code that answers stock's F188. openpilot and this kit tell an angle EPS by that text: such an image, an
  emulator's, would pass for stock on a car. The code is read from the bytes: these windows are blank in the stock image."""
  code = [f"0x{a:05X}" for a, b in CAVE if img[a:b].count(0xFF) != b - a]
  return [f"code at {', '.join(code)}, but F188 is stock's (0x{SWID_AT:05X} is not '+'): not an image for a car"] if code and img[SWID_AT] != 0x2B else []


def v6_code(img: bytes) -> bool:
  """V6 by the image's own bytes, whatever its patch says: its calibration block's mark, in the data and in the code that checks it. Every
  V6 image has it, those with stock's limits too, and no release before V6 (nor stock)."""
  return any(img[a:a + 4] == b"C60C" for a in range(0x50000, 0x5FF80, 2))


def cal_id_of(img: bytes) -> int | None:
  """The CAL_ID an angle image will send, from its calibration block (V3 on, or the two releases before the numbering)."""
  at = next((a for a in (0x4F00C, 0x4EC00) if img[a:a + 4] == b"MZA1"), None)
  return None if at is None else struct.unpack_from(">i", img, at + 12)[0]


def problems(img: bytes, stock: bytes) -> list[str]:
  """What is wrong with img as an image to write over a unit whose own stock dump is stock. Empty: none."""
  img, stock = bytes(img), bytes(stock)
  if len(img) != 0x60000 or len(stock) != 0x60000:
    return ["image or stock dump is not 0x60000 bytes"]
  out = []
  stored = struct.unpack_from(">H", img, SUM[2])[0]
  if stored != sum16(img):
    out.append(f"SUM-16 at 0x5FF80 is {stored:04X}, the words sum to {sum16(img):04X}")
  if crc_b_residue(img) != RESIDUE:
    out.append(f"CRC-B over 0x10000-0x1FFDF and the word at 0x1FFE4 leaves {crc_b_residue(img):08X}, not {RESIDUE:08X}")
  odd = [a for a in range(*BLOCK1) if img[a] != stock[a] and not _allowed(a)]
  if odd:
    out.append(f"{len(odd)} bytes of block 0x10000 differ from the stock dump outside the monitor table and the CRC-B " +
               f"word, first at 0x{odd[0]:05X}")
  if img[APP_TABLE[0]:APP_TABLE[1]] != img[MON_TABLE[0]:MON_TABLE[1]]:
    out.append("the ceiling table at 0x5666C is not byte-equal to the monitor copy at 0x1D12C")
  if v6_code(img) and (lost := [f"0x{a:05X}" for a, b in GUARDS if img[a:b] != stock[a:b]]):
    out.append(f"the empty bytes beside V6's code are not empty, at {', '.join(lost)}")
  # its own speeds only for an image that writes this block, and then nothing but V6's: both copies or neither
  own = touches(img, stock)
  want = L.V6_AXIS if own else table(stock, APP_AXIS)
  odd_axis = [(name, span[0]) for name, span in (("application", APP_AXIS), ("monitor", MON_AXIS)) if table(img, span) != want]
  out += [f"the {name} speed axis at 0x{at:05X} is not {'V6' if own else 'stock'}'s" for name, at in odd_axis]
  if not odd_axis:
    # speed by speed, not knot by knot: the two tables have knots at other speeds
    v, s = table(img), table(stock)
    bad = [(raw, x, y) for raw in range(MAX_RAW + 1) if not (y := limit(table(stock, APP_AXIS), s, raw)) <= (x := limit(want, v, raw)) <= CEILING_MAX]
    if bad:
      raw, x, y = bad[0]
      out.append(f"the ceiling at {raw / 2:g} km/h is {float(x):g}, outside {float(y):g}..{CEILING_MAX}")
    out += dict.fromkeys([*rising(v, want), *rising(table(img, MON_TABLE), want)])     # each copy by itself, equal or not
  return out
