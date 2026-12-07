"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Vendored from sh2a-eps-emu mazda/flash/container/eps_vbf.py (ea4a458). Changes: the key and cipher come
from boot_secrets (no emulator core on the device); part_number() reads the F188 separator byte, so the
angle image's KSD5+3210X+C+00 is named as it reports itself; only the production and guard drivers are
allow-listed (the only two shipped); no CLI.

Build VBF containers for the KSD5 EPS (app KSD5-3210X-x-00, boot KJ01-3210X-A-00). Offline only.

  eps_vbf.py app  SOURCE.bin TARGET.bin OUT.vbf [--mode minimal|full]
  eps_vbf.py driver DRIVER.bin OUT.vbf [--part-number NAME]
  eps_vbf.py show FILE.vbf

SOURCE is what the ECU holds now (a full read of the unit), TARGET what it should hold afterwards; both
are yours. SOURCE -> TARGET gives the update, TARGET -> SOURCE the restore container; the code path is
the same.

Block data is stored in file form, the bytes that travel in TransferData: passed through the boot's
flash->file byte routine (0xA34 in KJ01) for targets 0xC000..0x5FFFF, plain for 0x8000..0xBFFF and for
the RAM driver. Each block carries CRC-16/CCITT-FALSE over its file form, which is what the boot reports
after `37` and `FF01`. The byte routines are not stored here: image_secrets.py runs them from the source
image's own boot block (use_image), so building or flashing needs the image.

Block order (see README.md, "Interruption states"): the block holding the validity word 0x5FFFE
(0x50000-0x5FFFF, the "guard" block) is erased first and written last. Minimal mode always includes it.
"""
# ruff: noqa: UP031, UP032, B904, B905, ISC002, RUF007  (vendored: kept line for line with the library it came from)
import functools
import hashlib
import re
import struct
import zlib

from openpilot.sunnypilot.system.eps_flash import checksums as fc
from openpilot.sunnypilot.system.eps_flash import boot_secrets

SIZE = 0x60000
# Boot memory table at 0x5AA0, end exclusive.
MEM_TABLE = ((0x08000, 0x0A000), (0x0A000, 0x0C000), (0x0C000, 0x0E000), (0x0E000, 0x10000),
             (0x10000, 0x20000), (0x20000, 0x30000), (0x30000, 0x40000), (0x40000, 0x50000),
             (0x50000, 0x60000))
BOOT_END = 0x8000
OBF_LO, OBF_HI = 0x0C000, 0x60000
VALID_LO_AT, VALID_HI_AT, VALID_WORD = 0x0C000, 0x5FFFE, 0x4837
GUARD = (0x50000, 0x60000)          # table entry 8, holds 0x5FFFE and the 0x5FF80 sum
FULL_RANGE = (0x0C000, 0x60000)
MAX_DATA_DOWNLOADS = 7              # 8 x 34/35 per session, one is the driver
DRIVER_ADDR, DRIVER_MAX = 0xFFF80000, 0x800
PN_AT = 0x37F17                     # immediate of `mov #0x43,r0` (opcode byte 0xE0 at 0x37F16) in did_F188
SEP_AT = 0x37ED7                    # immediate of `mov #0x2d,r2` (opcode byte 0xE2 at 0x37ED6): F188 separators

# Key and byte cipher of the image being worked on, from that image's boot block (image_secrets.py). Kept in memory
# only, per boot block.
_SECRETS = {}
_CURRENT = [None]


def use_image(img):
    """Make img's boot block the source of the cipher and key for what follows. Returns its ImageSecrets."""
    h = hashlib.sha256(bytes(img[:BOOT_END])).hexdigest()
    if h not in _SECRETS:
        try:
            _SECRETS[h] = boot_secrets.BootSecrets(bytes(img))
        except boot_secrets.SecretsError as e:
            raise BuildError('cannot read the boot key/cipher from the image: %s' % e)
    _CURRENT[0] = _SECRETS[h]
    return _CURRENT[0]


def secrets():
    if _CURRENT[0] is None:
        raise BuildError('no image loaded: call eps_vbf.use_image(source_image) first')
    return _CURRENT[0]


_CRC_T = []
for _i in range(256):
    _c = _i << 8
    for _ in range(8):
        _c = ((_c << 1) ^ 0x1021) & 0xFFFF if _c & 0x8000 else (_c << 1) & 0xFFFF
    _CRC_T.append(_c)


@functools.lru_cache(maxsize=256)
def _crc16_cached(data):
    crc = 0xFFFF
    t = _CRC_T
    for b in data:
        crc = ((crc << 8) & 0xFFFF) ^ t[(crc >> 8) ^ b]
    return crc


def crc16(data):
    """CRC-16/CCITT-FALSE, poly 0x1021, init 0xFFFF (boot 0x371C, VBF block CRC)."""
    return _crc16_cached(bytes(data))


class BuildError(Exception):
    pass


def _split(addr, data):
    """Yield (start_offset, end_offset, obfuscated) runs of data at addr split at OBF_LO / OBF_HI."""
    cuts = sorted({0, len(data)} | {c - addr for c in (OBF_LO, OBF_HI) if addr < c < addr + len(data)})
    for a, b in zip(cuts, cuts[1:]):
        yield a, b, OBF_LO <= addr + a < OBF_HI


def to_file_form(addr, flash_bytes, sec=None):
    sec = sec or secrets()
    out = bytearray()
    for a, b, obf in _split(addr, flash_bytes):
        chunk = bytes(flash_bytes[a:b])
        out += sec.enc_bytes(chunk) if obf else chunk
    return bytes(out)


def to_flash_form(addr, file_bytes, sec=None):
    sec = sec or secrets()
    out = bytearray()
    for a, b, obf in _split(addr, file_bytes):
        chunk = bytes(file_bytes[a:b])
        out += sec.dec_bytes(chunk) if obf else chunk
    return bytes(out)


def table_index(addr):
    for i, (a, b) in enumerate(MEM_TABLE):
        if a <= addr < b:
            return i
    return -1


def is_table_entry(addr, length):
    return (addr, addr + length) in MEM_TABLE


def image_problems(img, name):
    """Integrity checks of a whole image (fix_checksums logic, verify only)."""
    p = []
    if len(img) != SIZE:
        return ['%s: size 0x%X, want 0x%X' % (name, len(img), SIZE)]
    for what, stored, calc, ok in fc.report(img):
        if not ok:
            p.append('%s: %s stored %08X computed %08X' % (name, what, stored, calc))
    lo = struct.unpack_from('>H', img, VALID_LO_AT)[0]
    hi = struct.unpack_from('>H', img, VALID_HI_AT)[0]
    if lo != VALID_WORD:
        p.append('%s: word 0xC000 = %04X, must be 4837' % (name, lo))
    if hi not in (0xFFFF - VALID_WORD, VALID_WORD):
        p.append('%s: word 0x5FFFE = %04X, must be B7C8 or 4837' % (name, hi))
    return p


def part_number(img):
    if img[PN_AT - 1] != 0xE0 or not (0x41 <= img[PN_AT] <= 0x5A):
        raise BuildError('F188 revision immediate at 0x%05X not as expected' % PN_AT)
    if img[SEP_AT - 1] != 0xE2 or img[SEP_AT] not in (0x2D, 0x2B):
        raise BuildError('F188 separator immediate at 0x%05X not as expected' % SEP_AT)
    s = chr(img[SEP_AT])
    return 'KSD5{s}3210X{s}{r}{s}00'.format(s=s, r=chr(img[PN_AT]))


def diff_entries(src, dst):
    return [(a, b) for a, b in MEM_TABLE if src[a:b] != dst[a:b]]


def plan(src, dst, mode='minimal', allow_ccp_block=False, blocks=None):
    """Validate the image pair and return (erase_order, data_order), lists of (start, end).
    blocks: explicit table entries to rewrite (start addresses) for a same-content rehearsal (FIRST_CONTACT.md);
    src may then equal dst; the guard block 0x50000 is always added (erased first, written last)."""
    probs = image_problems(src, 'source') + image_problems(dst, 'target')
    if probs:
        raise BuildError('; '.join(probs))
    if src[:BOOT_END] != dst[:BOOT_END]:
        raise BuildError('images differ in the boot block 0x0-0x7FFF')
    diffs = diff_entries(src, dst)
    if blocks is not None:
        sel = {e for e in MEM_TABLE if e[0] in set(blocks)} | {GUARD}
        if len(sel) != len(set(blocks) | {GUARD[0]}):
            raise BuildError('blocks %s are not all memory-table entry starts' % [hex(x) for x in blocks])
        missing = [e for e in diffs if e not in sel]
        if missing:
            raise BuildError('images also differ at %s, outside the requested blocks' % missing)
    elif not diffs:
        raise BuildError('source and target are identical')
    elif mode == 'minimal':
        sel = set(diffs) | {GUARD}
    elif mode == 'full':
        sel = {e for e in MEM_TABLE if FULL_RANGE[0] <= e[0] and e[1] <= FULL_RANGE[1]}
        outside = [e for e in diffs if e not in sel]
        if outside:
            raise BuildError('full mode covers 0xC000-0x5FFFF but images also differ at %s' % outside)
    else:
        raise BuildError('mode must be minimal or full')
    for a, b in sel:
        if a < BOOT_END:
            raise BuildError('block 0x%05X touches the boot block' % a)
        if a < OBF_LO and not allow_ccp_block:
            raise BuildError('block 0x%05X is the CCP kernel area 0x8000-0xBFFF (use --allow-ccp-block)' % a)
        if (a, b) not in MEM_TABLE:
            raise BuildError('block 0x%05X-0x%05X is not a memory-table entry' % (a, b - 1))
    if len(sel) > MAX_DATA_DOWNLOADS:
        raise BuildError('%d data downloads needed, the boot allows %d per session' % (len(sel), MAX_DATA_DOWNLOADS))
    others = sorted(e for e in sel if e != GUARD)
    return [GUARD] + others, others + [GUARD]


# --- VBF writing / reading -------------------------------------------------------------------------

def _header(fields, comments):
    L = ['vbf_version = 2.4;', '', 'header {']
    L += ['    // ' + c for c in comments]
    L.append('')
    for k, v in fields:
        L.append('    %s = %s;' % (k, v))
        L.append('')
    return L


def _assemble(lines, blocks):
    body = b''.join(struct.pack('>II', a, len(d)) + d + struct.pack('>H', crc16(d)) for a, d in blocks)
    lines = lines + ['    file_checksum = 0x%08X;' % zlib.crc32(body), '}']
    return '\r\n'.join(lines).encode('ascii') + body


def build_app_vbf(src, dst, mode='minimal', allow_ccp_block=False, blocks=None):
    src, dst = bytes(src), bytes(dst)
    erase, data = plan(src, dst, mode, allow_ccp_block, blocks)
    use_image(src)
    pn = part_number(dst)
    blocks = [(a, to_file_form(a, dst[a:b])) for a, b in data]
    for (a, d), (_, b) in zip(blocks, data):
        if to_flash_form(a, d) != dst[a:b]:
            raise BuildError('file form does not round-trip at 0x%05X' % a)
    sha_s, sha_d = hashlib.sha256(src).hexdigest(), hashlib.sha256(dst).hexdigest()
    erase_s = '{ ' + ',\r\n              '.join('{ 0x%08X, 0x%08X }' % (a, b - a) for a, b in erase) + ' }'
    desc = '{ ' + ', '.join('"%s"' % s for s in (
        'KSD5 EPS application data, %s mode' % mode,
        'from %s sha256 %s' % (part_number(src), sha_s),
        'to %s sha256 %s' % (pn, sha_d),
        'erase in listed order, download in block order')) + ' }'
    comments = [
        'Built by sh2a-eps-emu mazda/flash/container/eps_vbf.py. Not a Mazda or Volvo tool output.',
        'Blocks are in download order: the block holding 0x5FFFE is erased first and written last.',
        'Data for 0xC000..0x5FFFF is in file form (boot flash->file byte routine); block CRC-16 over file form.',
        'Blocks: %d  Bytes: %d' % (len(blocks), sum(len(d) for _, d in blocks)),
    ]
    fields = [('description', desc), ('sw_part_number', '"%s"' % pn), ('sw_part_type', 'EXE'),
              ('data_format_identifier', '0x00'), ('network', 'CAN_HS'),
              ('ecu_address', '0x730'), ('frame_format', 'CAN_STANDARD'), ('erase', erase_s)]
    return _assemble(_header(fields, comments), blocks)


# L4 (review): only these driver blobs may be packaged or sent. sha256 -> (file name, role, VBF part number).
# Built by ../driver/build.py from one source; this table must equal ../driver/SHA256SUMS (test_review_fixes.py), and
# test_build.py checks every rebuild against SHA256SUMS, so a change to any byte fails until both are updated on purpose.
# Roles: 'production' (normal flashing), 'guard' (init also erases 0x50000; no write; only for a resume whose marker
# words read valid over damaged content), 'diag:K' (init-only diagnostic, stage K; no erase/write code; never FF00),
# 'diag:pim7' / 'diag:pim8' (init passes only if the product-MAT device name is R5F72A07 / R5F72A08; no erase/write).
# Driver v1.2 (manual review G2 VBR, G4/G7 FSTATR1 latch, PIM variants).
DRIVER_ALLOW = {
    'cabd6ea99e61190171e4c219c5f1c35d241284c700788b57010a71730ab6073f': ('flashdrv.bin', 'production', 'ZP01-EPSFD-C'),
    'acab5e39b6da69602c3a2c3cad75818350d3bfebb41282b05c4bb4978fa0fcd1': ('flashdrv_guard.bin', 'guard', 'ZP01-EPSFG-C'),
}


def driver_role(blob, test_only=False):
    """'production' | 'guard' | 'diag:K' for an allow-listed blob; 'test' for anything else when test_only
    (emulator stub, header-only dummy: never for hardware); None otherwise."""
    e = DRIVER_ALLOW.get(hashlib.sha256(bytes(blob)).hexdigest())
    if e:
        return e[1]
    return 'test' if test_only else None


def driver_problems(blob, test_only=False):
    p = []
    if driver_role(blob, test_only) is None:
        p.append('driver sha256 %s is not on the allow-list (DRIVER_ALLOW); the emulator stub and the dummy '
                 'are test-only' % hashlib.sha256(bytes(blob)).hexdigest()[:16])
    if not 0x14 <= len(blob) <= DRIVER_MAX:
        p.append('driver size 0x%X, must be 0x14..0x%X' % (len(blob), DRIVER_MAX))
    if len(blob) >= 4 and (blob[0], blob[2], blob[3]) != (0x01, 0x50, 0x22):
        p.append('driver header %s, boot wants 01 xx 50 22' % blob[:4].hex())
    if len(blob) >= 0x14:
        for off in (4, 8, 0xC, 0x10):
            ptr = struct.unpack_from('>I', blob, off)[0]
            if not DRIVER_ADDR <= ptr < DRIVER_ADDR + len(blob):
                p.append('driver entry +0x%X = %08X points outside the blob' % (off, ptr))
    return p


def build_driver_vbf(blob, part=None, test_only=False):
    blob = bytes(blob)
    p = driver_problems(blob, test_only)
    if p:
        raise BuildError('; '.join(p))
    e = DRIVER_ALLOW.get(hashlib.sha256(blob).hexdigest())
    part = part or (e[2] if e else 'TEST-ONLY-NOT-FOR-HW')
    comments = ['Built by sh2a-eps-emu mazda/flash/container/eps_vbf.py. Not a Mazda or Volvo tool output.',
                'HIS flash driver for the KJ01 boot: RAM 0xFFF80000, plain (RAM targets are not obfuscated).',
                'Bytes: %d  sha256 %s  role %s' % (len(blob), hashlib.sha256(blob).hexdigest(),
                                                   e[1] + ' (' + e[0] + ')' if e else 'TEST ONLY, never for hardware')]
    fields = [('description', '{ "KSD5 EPS RAM flash driver" }'), ('sw_part_number', '"%s"' % part),
              ('sw_part_type', 'SBL'), ('data_format_identifier', '0x00'), ('network', 'CAN_HS'),
              ('ecu_address', '0x730'), ('frame_format', 'CAN_STANDARD'), ('call', '0x%08X' % DRIVER_ADDR)]
    return _assemble(_header(fields, comments), [(DRIVER_ADDR, blob)])


class Vbf:
    def __init__(self, header_text, fields, blocks):
        self.header_text, self.fields, self.blocks = header_text, fields, blocks

    @property
    def part(self):
        return self.fields.get('sw_part_number', '').strip('"')

    @property
    def part_type(self):
        return self.fields.get('sw_part_type', '')

    def erase_list(self):
        s = self.fields.get('erase')
        if not s:
            return []
        return [(int(a, 16), int(a, 16) + int(n, 16))
                for a, n in re.findall(r'\{\s*(0x[0-9A-Fa-f]+)\s*,\s*(0x[0-9A-Fa-f]+)\s*\}', s)]

    def description(self):
        return re.findall(r'"([^"]*)"', self.fields.get('description', ''))

    def sha(self, which):
        for d in self.description():
            m = re.match(r'%s \S+ sha256 ([0-9a-f]{64})$' % which, d)
            if m:
                return m.group(1)
        return None


def parse_vbf(b):
    """Parse and verify a VBF (file_checksum and every block CRC). Raises BuildError."""
    m = re.search(rb'\bfile_checksum\s*=\s*(0x[0-9A-Fa-f]+)\s*;\s*\}', b)
    if not m:
        raise BuildError('no header end')
    text = b[:m.end()].decode('latin1')
    body = b[m.end():]
    if zlib.crc32(body) != int(m.group(1), 16):
        raise BuildError('file_checksum mismatch')
    stripped = re.sub(r'//[^\n]*', '', text)
    fields = {k: v.strip() for k, v in re.findall(r'(\w+)\s*=\s*(\{[^{}]*\}|\{\s*\{.*?\}\s*\}|[^;{}]+);', stripped, re.S)}
    blocks, p = [], 0
    while p < len(body):
        if p + 10 > len(body):
            raise BuildError('truncated block header')
        a, n = struct.unpack_from('>II', body, p)
        if p + 10 + n > len(body):
            raise BuildError('truncated block at 0x%08X' % a)
        d = body[p + 8:p + 8 + n]
        c = struct.unpack_from('>H', body, p + 8 + n)[0]
        if crc16(d) != c:
            raise BuildError('block 0x%08X CRC %04X != stored %04X' % (a, crc16(d), c))
        blocks.append((a, d, c))
        p += 10 + n
    return Vbf(text, fields, blocks)
