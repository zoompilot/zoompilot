"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Vendored from sh2a-eps-emu mazda/flash/fix_checksums.py (ea4a458), verify and reseal only, no CLI.

Mazda CX-5 EPS (SH72A0, app KSD5-3210X-C-00) flash image integrity tool.

Static tool for a 384 KB (0x60000) flash image. Nothing here talks to a car.

Checks handled (addresses are flash offsets, all values big-endian):

 1. CRC-32 block A : data 0x0C000..0x0FFFF, stored at 0x1FFE0
 2. CRC-32 block B : data 0x10000..0x1FFDF, stored at 0x1FFE4
      poly 0x04C11DB7, MSB first, init 0xFFFFFFFF, no reflection, stored value = ~crc
      (running the CRC over data + stored word leaves the residue 0xC704DD7B).
      Checked in the background by the routine at 0x5C232 (32 bytes of each block per call).
 3. 16-bit sum    : sum of BE words 0x0C000..0x5FF7F (mod 0x10000) == word at 0x5FF80
      Checked once at every app start by the routine at 0x5CF50 (hangs forever on mismatch).
      It covers the two CRC words, so the CRCs must be fixed first.
 4. Validity word : word 0x0C000 == 0x4837 and word 0x5FFFE == 0xFFFF - 0x4837 (0xB7C8)
      Checked by the bootloader (routine at 0x2102) before it will start the app. Not a checksum:
      this tool only verifies it (and can restore it with --fix).
 5. Transfer CRC-16 (not stored in flash): the bootloader's RequestTransferExit (0x37)
      answer and RoutineControl 0xFF01 return CRC-16/CCITT-FALSE (poly 0x1021, init 0xFFFF)
      over the block *as transferred*. Bytes for 0x0C000..0x5FFFF travel through the boot's
      byte cipher, bytes outside that range travel plain. transfer_crc() reproduces the value
      the ECU reports for an address range of a plain image; the cipher comes from the image's
      own boot block (image_secrets.py), it is not stored here.

Usage:
  fix_checksums.py IMAGE                 verify, exit status 0 if everything matches
  fix_checksums.py IMAGE --fix OUT       recompute 1-3 (and restore 4), write OUT
  fix_checksums.py IMAGE --xfer ADDR LEN print the transfer CRC-16 for a range (hex args)
"""
# ruff: noqa: UP031  (vendored: kept line for line with the library it came from)
import struct

SIZE = 0x60000
CRC_BLOCKS = ((0x0C000, 0x10000, 0x1FFE0), (0x10000, 0x1FFE0, 0x1FFE4))  # start, end(excl), where
CRC_RESIDUE = 0xC704DD7B
SUM_START, SUM_END, SUM_AT = 0x0C000, 0x5FF80, 0x5FF80  # end exclusive
VALID_LO_AT, VALID_HI_AT, VALID = 0x0C000, 0x5FFFE, 0x4837
SCR_LO, SCR_HI = 0x0C000, 0x60000  # address window that travels through the cipher

_T = []
for _i in range(256):
  _c = _i << 24
  for _ in range(8):
    _c = ((_c << 1) ^ 0x04C11DB7) & 0xFFFFFFFF if _c & 0x80000000 else (_c << 1) & 0xFFFFFFFF
  _T.append(_c)


def crc32_raw(data, crc=0xFFFFFFFF):
  """CRC-32/MPEG-2 register value (no final xor)."""
  for b in data:
    crc = ((crc << 8) & 0xFFFFFFFF) ^ _T[(crc >> 24) ^ b]
  return crc


def crc32_stored(img, start, end):
  return crc32_raw(img[start:end]) ^ 0xFFFFFFFF


def sum16(img, start=SUM_START, end=SUM_END):
  n = (end - start) // 2
  return sum(struct.unpack_from('>%dH' % n, img, start)) & 0xFFFF


def crc16_ccitt(data, crc=0xFFFF):
  for b in data:
    crc ^= b << 8
    for _ in range(8):
      crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
  return crc


def transfer_bytes(img, addr, length, enc=None):
  """Bytes as they travel for img[addr:addr+length]. enc: flash->file byte function (default: from img's boot)."""
  if enc is None:
    raise ValueError('enc (the boot flash->file byte routine) is required')
  return bytes(enc(img[a]) if SCR_LO <= a < SCR_HI else img[a] for a in range(addr, addr + length))


def transfer_crc(img, addr, length, enc=None):
  return crc16_ccitt(transfer_bytes(img, addr, length, enc))


def report(img):
  """Returns list of (name, stored, computed, ok)."""
  out = []
  for start, end, at in CRC_BLOCKS:
    stored = struct.unpack_from('>I', img, at)[0]
    calc = crc32_stored(img, start, end)
    residue = crc32_raw(img[at:at + 4], crc32_raw(img[start:end]))
    out.append(('CRC-32 0x%05X-0x%05X @0x%05X' % (start, end - 1, at), stored, calc,
                stored == calc and residue == CRC_RESIDUE))
  stored = struct.unpack_from('>H', img, SUM_AT)[0]
  calc = sum16(img)
  out.append(('SUM-16 0x%05X-0x%05X @0x%05X' % (SUM_START, SUM_END - 1, SUM_AT), stored, calc, stored == calc))
  lo = struct.unpack_from('>H', img, VALID_LO_AT)[0]
  hi = struct.unpack_from('>H', img, VALID_HI_AT)[0]
  out.append(('VALID 0x%05X/0x%05X' % (VALID_LO_AT, VALID_HI_AT), (lo << 16) | hi, (VALID << 16) | (0xFFFF - VALID),
              lo == VALID and (lo + hi == 0xFFFF or hi == VALID)))
  return out


def fix(img):
  img = bytearray(img)
  struct.pack_into('>H', img, VALID_LO_AT, VALID)
  struct.pack_into('>H', img, VALID_HI_AT, 0xFFFF - VALID)
  for start, end, at in CRC_BLOCKS:  # block B does not contain either CRC word; A does not either
    struct.pack_into('>I', img, at, crc32_stored(img, start, end))
  struct.pack_into('>H', img, SUM_AT, sum16(img))  # last: the sum covers both CRC words
  return bytes(img)
