"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The KJ01 boot block's security-access secret and download byte cipher, read from the unit's own
dump on the device. Nothing here is stored: both come out of the boot block every time.

The offline flash library (mazda/flash/image_secrets.py) finds the same two things and checks them
by executing the boot's routines on its SH-2A emulator core. The device has no such core, so:
- the boot block must be the one that check was done on (BOOT_SHA256; the unit's dump is refused
  otherwise);
- the secret is read by the same instruction shape (five `mov #imm,r0` / `mov.b r0,@(3..7,Rm)`);
- the two byte routines at 0xA00 (file -> flash) and 0xA34 (flash -> file) are run, for every byte,
  by the small interpreter below, which knows only the instructions those two routines use and
  raises on anything else. The tables must be bijections, each other's inverse, and hash to the
  values the emulator core produced (DEC_SHA256 / ENC_SHA256; tests/test_boot_secrets.py compares
  the whole result with the library when it is available).
"""
import hashlib

BOOT_END = 0x8000
# KJ01-3210X-A-00 boot block of KSD5-3210X-C-00 (stock a7cb3861...6528c); every image built from it keeps it.
BOOT_SHA256 = "2a1e3e4da17bcdefa281bfc8f08bd1648c5007c1233b9d0a3a9ea031440e7d1a"
DEC_ENTRY, ENC_ENTRY = 0xA00, 0xA34
# sha256 of the 256-byte tables, from image_secrets.ImageSecrets on the emulator core (2026-12-06)
DEC_SHA256 = "dd5573bde9e79a384de0f3f0bdc735eb9128554e8edc26b5146fd30d549e5fa9"
ENC_SHA256 = "2d341b7bf12bab2b63ecb6d4d7eef7c29737e1ad450b00e91d3416c966ddbdca"

M32 = 0xFFFFFFFF


class SecretsError(Exception):
  pass


def lfsr_key(seed: bytes, secret: bytes) -> bytes:
  """Generic Ford/Mazda-family 24-bit LFSR seed/key: 3-byte seed + 5-byte secret."""
  buf = bytes(seed) + bytes(secret)
  if len(buf) != 8:
    raise ValueError("seed must be 3 bytes and secret 5 bytes")
  t = 0xC541A9
  for i in range(64):
    c = ((buf[i >> 3] >> (i & 7)) & 1) ^ (t & 1)
    t = (t >> 1) | (c << 23)
    if c:
      t ^= 0x109028
  return bytes([(t >> 4) & 0xFF, ((t >> 8) & 0xF0) | ((t >> 20) & 0x0F), ((t << 4) & 0xF0) | ((t >> 16) & 0x0F)])


def find_secret(img: bytes) -> bytes:
  """The five immediates of the level 01 key routine (same shape rule as image_secrets.find_secret)."""
  ws = [int.from_bytes(img[a:a + 2], "big") for a in range(0, BOOT_END, 2)]
  hits = []
  for i in range(len(ws)):
    got, m, j = [], None, i
    while len(got) < 5 and j < len(ws):
      w = ws[j]
      if w & 0xFF00 != 0xE000:
        break
      imm = w & 0xFF
      k = j + 1
      if k < len(ws) and ws[k] & 0xFF00 != 0x8000:
        k += 1
      if k >= len(ws) or ws[k] & 0xFF00 != 0x8000:
        break
      rm, d = (ws[k] >> 4) & 0xF, ws[k] & 0xF
      if d != 3 + len(got) or (m is not None and rm != m):
        break
      m = rm
      got.append(imm)
      j = k + 1
    if len(got) == 5:
      hits.append(bytes(got))
  if len(hits) != 1:
    raise SecretsError(f"expected one level 01 key routine in the boot block, found {len(hits)}")
  return hits[0]


def _s8(x):
  return x - 0x100 if x & 0x80 else x


def _s12(x):
  return x - 0x1000 if x & 0x800 else x


def _sext32(x):
  return x & M32


class _Interp:
  """Just enough SH-2A to run the boot's two in-place byte routines. Any other encoding raises."""

  def __init__(self, img):
    self.img = img

  def run(self, entry, byte, max_steps=200):
    r = [0] * 16
    mem = {0x1000: byte & 0xFF}
    r[4] = 0x1000
    t = 0
    pc = entry
    pending = None          # branch target after a delay slot
    ret = False
    for _ in range(max_steps):
      w = int.from_bytes(self.img[pc:pc + 2], "big")
      nxt = pc + 2
      n, m, d4, i8 = (w >> 8) & 15, (w >> 4) & 15, w & 15, w & 0xFF
      hi = w >> 12
      branch = None
      delayed = False
      if hi == 0x3 and d4 == 0x1:                     # 32-bit SH-2A: 0011nnnnmmmm0001 + sub-op word
        w2 = int.from_bytes(self.img[pc + 2:pc + 4], "big")
        nxt = pc + 4
        if w2 >> 12 == 0x8:                           # movu.b @(disp12,Rm),Rn
          a = (r[m] + (w2 & 0xFFF)) & M32
          r[n] = mem.get(a, None)
          if r[n] is None:
            raise SecretsError(f"read outside the byte at {pc:#x}")
        else:
          raise SecretsError(f"unsupported 32-bit op {w:04x} {w2:04x} at {pc:#x}")
      elif w == 0x000B:                               # rts
        delayed, ret = True, True
      elif hi == 0x6 and d4 == 0x3:                   # mov Rm,Rn
        r[n] = r[m]
      elif hi == 0x6 and d4 == 0x0:                   # mov.b @Rm,Rn (sign-extended)
        v = mem.get(r[m])
        if v is None:
          raise SecretsError(f"read outside the byte at {pc:#x}")
        r[n] = _sext32(_s8(v))
      elif hi == 0x6 and d4 == 0xC:                   # extu.b Rm,Rn
        r[n] = r[m] & 0xFF
      elif hi == 0x6 and d4 == 0xD:                   # extu.w Rm,Rn
        r[n] = r[m] & 0xFFFF
      elif hi == 0x2 and d4 == 0x0:                   # mov.b Rm,@Rn
        if r[n] != 0x1000:
          raise SecretsError(f"write outside the byte at {pc:#x}")
        mem[r[n]] = r[m] & 0xFF
      elif hi == 0x2 and d4 == 0x8:                   # tst Rm,Rn
        t = int((r[n] & r[m]) == 0)
      elif hi == 0x2 and d4 == 0xB:                   # or Rm,Rn
        r[n] = r[n] | r[m]
      elif hi == 0x3 and d4 == 0x8:                   # sub Rm,Rn
        r[n] = (r[n] - r[m]) & M32
      elif hi == 0x3 and d4 == 0xC:                   # add Rm,Rn
        r[n] = (r[n] + r[m]) & M32
      elif hi == 0x4 and i8 == 0x18:                  # shll8 Rn
        r[n] = (r[n] << 8) & M32
      elif hi == 0x4 and i8 == 0x08:                  # shll2 Rn
        r[n] = (r[n] << 2) & M32
      elif hi == 0x4 and i8 == 0x09:                  # shlr2 Rn
        r[n] = r[n] >> 2
      elif hi == 0x4 and d4 == 0xC:                   # shad Rm,Rn
        s = r[m]
        if not s & 0x80000000:
          r[n] = (r[n] << (s & 0x1F)) & M32
        elif s & 0x1F == 0:
          r[n] = M32 if r[n] & 0x80000000 else 0
        else:
          k = ((~s) & 0x1F) + 1
          v = r[n] - (1 << 32) if r[n] & 0x80000000 else r[n]
          r[n] = (v >> k) & M32
      elif hi == 0x7:                                 # add #imm,Rn
        r[n] = (r[n] + _s8(i8)) & M32
      elif hi == 0xE:                                 # mov #imm,Rn
        r[n] = _sext32(_s8(i8))
      elif hi == 0xC and n == 0x9:                    # and #imm,r0
        r[0] &= i8
      elif hi == 0x8 and n == 0x8:                    # cmp/eq #imm,r0
        t = int(r[0] == _sext32(_s8(i8)))
      elif hi == 0x8 and n in (0x9, 0xB):             # bt / bf (no delay slot)
        if t == (1 if n == 0x9 else 0):
          nxt = pc + 4 + 2 * _s8(i8)
      elif hi == 0xA:                                 # bra disp12
        branch, delayed = pc + 4 + 2 * _s12(w & 0xFFF), True
      else:
        raise SecretsError(f"unsupported instruction {w:04x} at {pc:#x}")

      if pending is not None:
        if delayed:
          raise SecretsError(f"branch in a delay slot at {pc:#x}")
        if pending == "ret":
          return mem[0x1000]
        pc, pending = pending, None
        continue
      if delayed:
        pending = "ret" if ret else branch
      pc = nxt
    raise SecretsError(f"routine at {entry:#x} did not return")


class BootSecrets:
  """Key and byte cipher of a dump whose boot block is BOOT_SHA256. Kept in memory only; repr shows no secret."""

  def __init__(self, img: bytes):
    img = bytes(img)
    if len(img) < BOOT_END:
      raise SecretsError("image shorter than the boot block")
    if hashlib.sha256(img[:BOOT_END]).hexdigest() != BOOT_SHA256:
      raise SecretsError("boot block is not the KJ01 boot this flasher was checked against")
    self._secret = find_secret(img)
    it = _Interp(img)
    dec = bytes(it.run(DEC_ENTRY, b) for b in range(256))
    enc = bytes(it.run(ENC_ENTRY, b) for b in range(256))
    if sorted(dec) != list(range(256)) or any(enc[dec[b]] != b for b in range(256)) or any(dec[enc[b]] != b for b in range(256)):
      raise SecretsError("cipher tables are not mutual inverses")
    if hashlib.sha256(dec).hexdigest() != DEC_SHA256 or hashlib.sha256(enc).hexdigest() != ENC_SHA256:
      raise SecretsError("cipher tables differ from the ones the emulator core produced")
    self._dec_t, self._enc_t = dec, enc

  def __repr__(self):
    return "BootSecrets(KJ01, cipher 0xa00/0xa34)"

  def key(self, seed):
    return lfsr_key(seed, self._secret)

  def dec(self, b):
    return self._dec_t[b]

  def enc(self, b):
    return self._enc_t[b]

  def dec_bytes(self, data):
    return bytes(data).translate(self._dec_t)

  def enc_bytes(self, data):
    return bytes(data).translate(self._enc_t)
