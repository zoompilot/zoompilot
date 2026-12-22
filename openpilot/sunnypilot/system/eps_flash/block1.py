"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Flash block 0x10000-0x1FFFF: the pre-flash guard for every image the kit writes (V6 D01, "Stock bytes V6 may touch").

Block 0x10000 holds the stock monitors, the monitor's copy of the LKAS ceiling table (0x1D12C) and both CRC words
(CRC-A 0x1FFE0 for 0xC000-0xFFFF, CRC-B 0x1FFE4 for 0x10000-0x1FFDF). The application's first call after reset is in
this block (0x12778), before its start-up sum, so a wrong byte here is a reset loop or a latched fault (0xA2 after
~8 s) at every start. problems() is checked on the image itself, before anything is erased:
- the application ceiling table 0x5666C-0x5667D byte-equal to the monitor copy 0x1D12C-0x1D13D, each of its nine
  s16 values between the stock value at that knot and 0x8A0, and the table never rises with speed, except on the one
  segment a ruling names (RISE), both axes stock;
- CRC-B: the CRC over 0x10000-0x1FFDF continued over the word at 0x1FFE4 leaves the residue 0xC704DD7B;
- the SUM-16 word at 0x5FF80 equals the sum of the big-endian words 0xC000-0x5FF7F;
- every other byte of 0x10000-0x1FFFF equal to the unit's own stock dump (only the 18 monitor-table bytes and the
  CRC-B word may differ; the CRC-A word stays).
The CRC and the sum are written here again, apart from checksums.py (the vendored fix_checksums), so the kit checks a
V6 seal with two implementations: vbf.image_problems() runs the other one on every image it plans.
"""
import itertools
import struct

BLOCK1 = (0x10000, 0x20000)
APP_TABLE, MON_TABLE = (0x5666C, 0x5667E), (0x1D12C, 0x1D13E)     # nine s16 ceiling values, big-endian
APP_AXIS, MON_AXIS = (0x5665A, 0x5666C), (0x1D11A, 0x1D12C)
CRC_B = (0x10000, 0x1FFE0, 0x1FFE4)    # data start, data end (exclusive), stored word
CRC_A_WORD = (0x1FFE0, 0x1FFE4)
RESIDUE = 0xC704DD7B
SUM = (0x0C000, 0x5FF80, 0x5FF80)      # words from, to (exclusive), stored at
V6_CODE_4 = (0x479F0, 0x48000)         # V6's fourth place. The 16 bytes before it are its guard and stay 0xFF: never in a list here
CAVE = (V6_CODE_4, (0x4BB00, 0x50000), (0x574B0, 0x57C00), (0x5B1DC, 0x5BFF0))      # what V5.x and V6 use, old and new layout
HOOKS = (0x42C78, 0x48C00, 0x490CC)     # the words our images change to lead there
SWID_AT = 0x37ED7                      # the F188 handler's immediate: '-' in stock, '+' in every image of ours
CEILING_MAX = 0x8A0                    # the eight stock movi20 immediates: the absolute bound stock itself coded
KNOTS_KPH = (10, 20, 30, 40, 50, 60, 80, 100, 120)
# The one segment that may rise with speed, and the knot whose value it may never pass: (from, to, bound), km/h. D19 section 4:
# the table may rise between the 50 and 60 km/h knots if at every speed it is at or under a non-increasing table that meets the
# other rules, which is one with the 60 km/h value at 50 too, so 60 may not pass 40. The builder's 7.20b says the same.
# Condition: the whole-image ROM sweep. It passed on an emulator-only image (2026-12-21) and must pass again on the final one;
# if it does not, this is None (the table never rises) and the table has 1272 at 50.
RISE: tuple[int, int, int] | None = (50, 60, 40)
# the only bytes of block 0x10000 an image may change (D01): the monitor's ceiling values and the CRC-B word
MAY_CHANGE = (MON_TABLE, (CRC_B[2], CRC_B[2] + 4))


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


def rising(v: tuple[int, ...]) -> list[str]:
  """Where a ceiling table rises with speed though it may not."""
  at, out = dict(zip(KNOTS_KPH, v, strict=True)), []
  for a, b in itertools.pairwise(KNOTS_KPH):
    if at[b] <= at[a]:
      continue
    if RISE is None or (a, b) != RISE[:2]:
      out.append(f"the ceiling table rises with speed from {a} to {b} km/h")
    elif at[b] > at[RISE[2]]:
      out.append(f"the ceiling table rises with speed from {a} to {b} km/h past its value at {RISE[2]} km/h")
  return out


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
  for name, span, ref in (("application", APP_AXIS, APP_AXIS), ("monitor", MON_AXIS, MON_AXIS)):
    if img[span[0]:span[1]] != stock[ref[0]:ref[1]]:
      out.append(f"the {name} speed axis at 0x{span[0]:05X} is not stock")
  v, s = table(img), table(stock)
  bad = [k for k in range(9) if not s[k] <= v[k] <= CEILING_MAX]
  if bad:
    out.append(f"ceiling knot {bad[0]} is {v[bad[0]]}, outside {s[bad[0]]}..{CEILING_MAX}")
  out += dict.fromkeys([*rising(v), *rising(table(img, MON_TABLE))])     # each copy by itself, equal or not
  return out
