"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Vendored from sh2a-eps-emu mazda/flash/container/eps_uds_flash.py (ea4a458). Changes: imports;
APP_PARTS holds the stock and the angle image's F188 (the library's -Z- stand-in is dropped); progress events
(EpsFlasher.on_event) for the developer page; no dry-run CLI. The flashing logic is the library's.

UDS flasher for the KSD5 EPS through the KJ01 boot. Library + dry run.

Nothing in this file opens a CAN interface. The caller hands in a Transport. The only hardware
transport is transport_panda.py, which refuses to start without EPS_FLASH_I_HAVE_A_BENCH_UNIT=1.

  eps_uds_flash.py --dry-run --vbf APP.vbf --source SOURCE.bin --target-dump UNIT.bin (--driver-vbf DRV.vbf | --dummy-driver)
  eps_uds_flash.py --dry-run-recover

--dry-run runs the real code path against boot_model.BootModel (a pure-Python model of the boot,
primed with SOURCE) and prints every CAN frame both ways plus every UDS request/response.

Sequence (EpsFlasher.flash):
  offline  parse + verify both VBFs, rebuild the target image, check CRC-32s / sum / validity words;
           the unit's own dump must equal the VBF source in every block that will be erased
  1  22 F188 (+F111) in the application: must be the source part number (or, with allow_resume,
     the boot's KJ01 id because a previous flash was interrupted)
  2  10 02  -> 50 02 00 19 01 F4 (answered by the boot after the application's reset)
  3  22 F188 / F170 / D100 in the boot: KJ01-3210X-A-00, 05 03 00, 02
  4  27 01 / 27 02 key
  5  34 driver, 36.., 37 (CRC checked), 31 01 03 01
  6  31 01 FF 01 over all 9 table entries: blocks outside the VBF must equal the source (= target)
     there; blocks inside it must equal the source too unless allow_resume. Nothing erased before this.
     Plus FF01 over the two validity words (0xC000, 0x5FFFE; a 2-byte CRC-16 is a bijection, so it reads the
     word). Review M1: an FF00 is sent only if the words read invalid or every entry holds one complete
     image (all source or all target). Valid words over damaged content -> 10 02, guard driver, whose init
     erases 0x50000 without touching data flash, then check 0x5FFFE = FFFF (needs guard_driver_vbf).
  7  31 01 FF 00 per erase entry, in the VBF's erase order (guard block 0x50000 first); before every FF00
     after the first, 0x5FFFE must read FFFF; after every FF00, FF01 of the neighbouring table entries
     must be unchanged (review M2), else abort with "Writ" set
  8  per block: 34, 36 x n, 37 (CRC must equal the VBF block CRC, else abort with "Writ" set)
  9  31 01 FF 01 over all 9 entries again: must equal the target image
  10 31 01 03 04 -> must be 10 02 (valid)
  11 11 01, then read F188 from the application (warning only)
"""
# ruff: noqa: UP031, B904, ISC002  (vendored: kept line for line with the library it came from)
import hashlib
import json
import os
import struct

from openpilot.sunnypilot.system.eps_flash import vbf as V

TX_ID, RX_ID, FUNC_ID = 0x730, 0x738, 0x7DF
BOOT_F188 = b'KJ01-3210X-A-00' + bytes(9)
BOOT_F170 = bytes([0x05, 0x03, 0x00])
APP_F111 = b'KSD5-3210X-A-' + bytes(11)
# stock, the angle image (one byte turns every F188 separator into '+'), and V6 (another its letter: V6 never steers by torque, opendbc
# values.V6_EPS_FW)
APP_PARTS = (b'KSD5-3210X-C-00' + bytes(9), b'KSD5+3210X+C+00' + bytes(9), b'KSD5+3210X+D+00' + bytes(9))
RECOVERY_FRAME = bytes([0x02, 0x10, 0x02, 0, 0, 0, 0, 0])


class Transport:
    """Interface the emulator and the hardware transports implement. Keep it exactly like this.
    `hardware`: True unless a simulated transport says otherwise (fail-safe). Test-only drivers (emulator stub,
    dummy) are refused on any transport with hardware = True (review L4)."""
    hardware = True

    def send(self, arb_id: int, data: bytes) -> None:
        raise NotImplementedError

    def recv(self, timeout_s: float):
        """Next frame as (arb_id, data), or None after timeout_s."""
        raise NotImplementedError

    def now(self) -> float:
        raise NotImplementedError

    def sleep(self, s: float) -> None:
        raise NotImplementedError


class FlashError(Exception):
    """Abort. `erased` tells whether any erase had been issued (ECU then sits in boot with "Writ")."""
    erased = False


class Timeout(FlashError):
    pass


class NegativeResponse(FlashError):
    def __init__(self, sid, nrc, msg=''):
        super().__init__('NRC 0x%02X to SID 0x%02X %s' % (nrc, sid, msg))
        self.sid, self.nrc = sid, nrc


def hx(b):
    return ' '.join('%02X' % x for x in b)


class Log:
    def __init__(self, sink=None, frames=False):
        self.sink, self.frames, self.lines = sink, frames, []

    def __call__(self, t, msg):
        line = '%9.4f %s' % (t, msg)
        self.lines.append(line)
        if self.sink:
            self.sink(line)

    def frame(self, t, d, arb_id, data):
        if self.frames:
            self(t, '  %s %03X  %s' % (d, arb_id, hx(data)))


class IsoTp:
    """ISO 15765-2 normal addressing, 8-byte frames padded with `pad` (the boot requires DLC 8)."""

    def __init__(self, tr, log, tx_id=TX_ID, rx_id=RX_ID, pad=0x00, cf_gap_s=0.001, n_bs_s=1.0, n_cr_s=1.0):
        self.tr, self.log = tr, log
        self.tx_id, self.rx_id, self.pad = tx_id, rx_id, pad
        self.cf_gap_s, self.n_bs_s, self.n_cr_s = cf_gap_s, n_bs_s, n_cr_s

    def _tx(self, arb_id, data):
        f = bytes(data) + bytes([self.pad]) * (8 - len(data))
        self.log.frame(self.tr.now(), 'TX', arb_id, f)
        self.tr.send(arb_id, f)

    def _rx(self, deadline):
        while True:
            left = deadline - self.tr.now()
            if left <= 0:
                return None
            r = self.tr.recv(left)
            if r is None:
                return None
            arb_id, data = r
            if arb_id == self.rx_id:
                self.log.frame(self.tr.now(), 'RX', arb_id, data)
                return bytes(data)

    def send_func(self, payload):
        """Functional single frame on 0x7DF."""
        assert len(payload) <= 7
        self._tx(FUNC_ID, bytes([len(payload)]) + bytes(payload))

    def send(self, payload):
        n = len(payload)
        if n <= 7:
            self._tx(self.tx_id, bytes([n]) + bytes(payload))
            return
        if n > 0xFFF:
            raise FlashError('ISO-TP payload too long')
        self._tx(self.tx_id, bytes([0x10 | (n >> 8), n & 0xFF]) + bytes(payload[:6]))
        idx, sn = 6, 1
        while idx < n:
            bs, stmin = self._wait_fc()
            gap = max(self.cf_gap_s, stmin / 1000.0 if stmin <= 0x7F else (stmin - 0xF0) / 10000.0 if 0xF1 <= stmin <= 0xF9 else 0.127)
            sent = 0
            while idx < n and (bs == 0 or sent < bs):
                self.tr.sleep(gap)
                self._tx(self.tx_id, bytes([0x20 | sn]) + bytes(payload[idx:idx + 7]))
                idx += 7
                sn = (sn + 1) & 0xF
                sent += 1

    def _wait_fc(self):
        deadline = self.tr.now() + self.n_bs_s
        waits = 0
        while True:
            f = self._rx(deadline)
            if f is None:
                raise Timeout('no flow control from 0x%03X' % self.rx_id)
            if f[0] >> 4 != 3:
                raise FlashError('expected flow control, got %s' % hx(f))
            if f[0] == 0x30:
                return f[1], f[2]
            if f[0] == 0x31:
                waits += 1
                if waits > 10:
                    raise FlashError('too many FC WAIT')
                deadline = self.tr.now() + self.n_bs_s
                continue
            raise FlashError('flow control overflow/abort %s' % hx(f))

    def recv(self, timeout_s):
        deadline = self.tr.now() + timeout_s
        while True:
            f = self._rx(deadline)
            if f is None:
                return None
            pci = f[0] >> 4
            if pci == 0:
                n = f[0] & 0xF
                if 1 <= n <= 7:
                    return f[1:1 + n]
            elif pci == 1:
                n = ((f[0] & 0xF) << 8) | f[1]
                buf = bytearray(f[2:8])
                self._tx(self.tx_id, bytes([0x30, 0x00, 0x00]))
                sn = 1
                while len(buf) < n:
                    c = self._rx(self.tr.now() + self.n_cr_s)
                    if c is None:
                        raise Timeout('consecutive frame timeout')
                    if c[0] != (0x20 | sn):
                        raise FlashError('consecutive frame sequence %s' % hx(c[:1]))
                    buf += c[1:8]
                    sn = (sn + 1) & 0xF
                return bytes(buf[:n])
            # stray CF/FC from the ECU: ignore


class Uds:
    def __init__(self, tr, log, cf_gap_s=0.001, p2_s=0.5, p2star_s=4.0, max_pending_s=180.0, keepalive_s=2.0):
        # p2star_s (review M5): wait per response-pending window. The boot repeats 7F xx 78 every 2.5 s while busy
        # (tick_service 0x4A88-0x4A9E: counter 0xFFF80DEC reloaded to 5000 ticks, frame resent below 0x9C4) and S3
        # (5000 ticks, 0xFFF80C8E) is reloaded only by the final response (0x234E) and does not run while the boot
        # is busy in the driver. 4.0 s > 2.5 s x 1.5 (a tick up to 60 % slow is not a false timeout) and < 5 s, so a
        # lost final response is noticed >= 1 s before S3 expires and an idempotent request can be resent in time.
        # max_pending_s (overall cap per request) is unchanged.
        self.tr, self.log = tr, log
        self.tp = IsoTp(tr, log, cf_gap_s=cf_gap_s)
        self.p2_s, self.p2star_s, self.max_pending_s, self.keepalive_s = p2_s, p2star_s, max_pending_s, keepalive_s
        self.last = tr.now()
        self.keepalive_on = False      # set once the ECU is in a session with an S3 timer

    def request(self, req, p2_s=None, quiet=False, retries=0):
        """retries: resend the identical request after a timeout (lost CAN frame or lost response). Only for
        requests the KJ01 boot handles idempotently: 22, 3E, 31 FF01, and 36 (a repeated block sequence counter is
        re-acknowledged without writing, up to 3 times) [tested on the real boot code in the emulator]."""
        req = bytes(req)
        if self.keepalive_on and self.tr.now() - self.last >= self.keepalive_s:
            self._tester_present()
        while True:
            try:
                return self._request(req, p2_s or self.p2_s, quiet)
            except Timeout:
                if retries <= 0:
                    raise
                retries -= 1
                self.log(self.tr.now(), 'timeout, resending %s (%d retries left)' % (hx(req[:4]), retries))
                self.tr.sleep(0.3)     # let the boot's ISO-TP receiver drop a partial message (N_Cr)

    def _request(self, req, p2_s, quiet=False):
        t0 = self.tr.now()
        if not quiet:
            self.log(t0, 'REQ %s' % (hx(req) if len(req) <= 16 else hx(req[:16]) + ' ... (%d bytes)' % len(req)))
        self.tp.send(req)
        deadline = self.tr.now() + p2_s
        hard = self.tr.now() + self.max_pending_s
        while True:
            r = self.tp.recv(max(0.0, min(deadline, hard) - self.tr.now()))
            if r is None:
                raise Timeout('no response to %s' % hx(req[:4]))
            self.last = self.tr.now()
            if r[0] == 0x7F and len(r) >= 3 and r[1] == req[0]:
                if r[2] == 0x78:
                    if not quiet:
                        self.log(self.tr.now(), 'RSP 7F %02X 78 (pending)' % req[0])
                    deadline = self.tr.now() + self.p2star_s
                    continue
                self.log(self.tr.now(), 'RSP %s  NEGATIVE' % hx(r))
                raise NegativeResponse(r[1], r[2])
            if r[0] == (req[0] + 0x40) & 0xFF:
                if not quiet:
                    self.log(self.tr.now(), 'RSP %s' % (hx(r) if len(r) <= 16 else hx(r[:16]) + ' ...'))
                return r
            self.log(self.tr.now(), 'RSP %s  unexpected, ignored' % hx(r))

    def _tester_present(self):
        self._request(b'\x3E\x00', self.p2_s)

    def idle(self, seconds, period_s=1.5):
        """Wait while keeping the boot's S3 (5 s) alive."""
        end = self.tr.now() + seconds
        while self.tr.now() < end:
            self.tr.sleep(min(period_s, end - self.tr.now()))
            if self.keepalive_on:
                self._tester_present()


def expect(resp, prefix, what):
    if resp[:len(prefix)] != bytes(prefix):
        raise FlashError('%s: got %s, want %s..' % (what, hx(resp), hx(prefix)))


class Plan:
    """Everything the flash needs, verified offline before any frame is sent."""

    def __init__(self, vbf_bytes, driver_vbf_bytes, source_img, test_only=False, guard_vbf_bytes=None):
        self.vbf = V.parse_vbf(vbf_bytes)
        self.drv = V.parse_vbf(driver_vbf_bytes)
        self.guard = V.parse_vbf(guard_vbf_bytes) if guard_vbf_bytes else None
        src = bytes(source_img)
        p = V.image_problems(src, 'source')
        if p:
            raise FlashError('; '.join(p))
        try:
            self.secrets = V.use_image(src)      # key and byte cipher from the source image's boot block
        except V.BuildError as e:
            raise FlashError(str(e))
        if self.vbf.sha('from') and self.vbf.sha('from') != hashlib.sha256(src).hexdigest():
            raise FlashError('source image is not the one this VBF was built from')
        if int(self.vbf.fields.get('ecu_address', '0'), 16) != TX_ID:
            raise FlashError('VBF ecu_address is not 0x730')
        # driver
        if len(self.drv.blocks) != 1 or self.drv.blocks[0][0] != V.DRIVER_ADDR:
            raise FlashError('driver VBF must hold one block at 0xFFF80000')
        dp = V.driver_problems(self.drv.blocks[0][1], test_only)
        if dp:
            raise FlashError('; '.join(dp))
        self.drv_role = V.driver_role(self.drv.blocks[0][1], test_only)
        if self.drv_role not in ('production', 'test'):
            raise FlashError('flash() needs the production driver, got role %r' % self.drv_role)
        self.guard_role = None
        if self.guard:
            if len(self.guard.blocks) != 1 or self.guard.blocks[0][0] != V.DRIVER_ADDR:
                raise FlashError('guard driver VBF must hold one block at 0xFFF80000')
            gp = V.driver_problems(self.guard.blocks[0][1], test_only)
            if gp:
                raise FlashError('; '.join(gp))
            self.guard_role = V.driver_role(self.guard.blocks[0][1], test_only)
            if self.guard_role not in ('guard', 'test'):
                raise FlashError('guard_driver_vbf has role %r, want guard' % self.guard_role)
        # application blocks
        blocks = self.vbf.blocks
        if not 1 <= len(blocks) <= V.MAX_DATA_DOWNLOADS:
            raise FlashError('%d data blocks; 1..%d allowed' % (len(blocks), V.MAX_DATA_DOWNLOADS))
        tgt = bytearray(src)
        for a, d, _ in blocks:
            if not V.is_table_entry(a, len(d)):
                raise FlashError('block 0x%X+0x%X is not exactly one memory-table entry' % (a, len(d)))
            if a < V.OBF_LO:
                raise FlashError('block 0x%X is below 0xC000' % a)
            tgt[a:a + len(d)] = V.to_flash_form(a, d)
        if len({a for a, _, _ in blocks}) != len(blocks):
            raise FlashError('duplicate blocks')
        erase = self.vbf.erase_list()
        data = [(a, a + len(d)) for a, d, _ in blocks]
        if sorted(erase) != sorted(data):
            raise FlashError('erase list does not match the data blocks')
        if erase[0] != V.GUARD or data[-1] != V.GUARD:
            raise FlashError('block 0x50000-0x5FFFF (validity word 0x5FFFE) must be erased first and written last')
        tgt = bytes(tgt)
        p = V.image_problems(tgt, 'target')
        if p:
            raise FlashError('; '.join(p))
        if src[:V.BOOT_END] != tgt[:V.BOOT_END]:
            raise FlashError('internal: boot block differs')
        if self.vbf.sha('to') and self.vbf.sha('to') != hashlib.sha256(tgt).hexdigest():
            raise FlashError('rebuilt target does not match the VBF target sha256')
        if V.part_number(tgt) != self.vbf.part:
            raise FlashError('VBF part number %s != target image %s' % (self.vbf.part, V.part_number(tgt)))
        self.src, self.tgt = src, tgt
        self.src_pn, self.tgt_pn = V.part_number(src), V.part_number(tgt)
        self.erase, self.data = erase, data
        self.src_crc = {e: V.crc16(V.to_file_form(e[0], src[e[0]:e[1]])) for e in V.MEM_TABLE}
        self.tgt_crc = {e: V.crc16(V.to_file_form(e[0], tgt[e[0]:e[1]])) for e in V.MEM_TABLE}


def dump_problems(plan, dump):
    """Offline check of the unit's own dump against the plan. Empty list = OK."""
    if dump is None:
        return ['no target dump: a full read of this unit is required']
    dump = bytes(dump)
    if len(dump) != V.SIZE:
        return ['target dump is 0x%X bytes, want 0x%X' % (len(dump), V.SIZE)]
    out = ['target dump: %s' % x for x in V.image_problems(dump, 'dump')]
    for a, b in plan.erase:
        if dump[a:b] != plan.src[a:b]:
            n = sum(1 for i in range(a, b) if dump[i] != plan.src[i])
            out.append('target dump differs from the VBF source in 0x%05X-0x%05X (%d bytes): rebuild the '
                       'VBF from the dump (eps_vbf.py app DUMP TARGET)' % (a, b - 1, n))
    return out


_ERASED_CRC = {}
_WORD_AT = {}


def erased_crc(e):
    """FF01 CRC of an erased table entry. The file form depends on the image's byte cipher, so this is per image."""
    k = (V.secrets(), e)
    if k not in _ERASED_CRC:
        _ERASED_CRC[k] = V.crc16(V.to_file_form(e[0], b'\xFF' * (e[1] - e[0])))
    return _ERASED_CRC[k]


def _word_table(addr):
    """CRC-16 of the 2-byte file form at addr -> flash word. CRC-16 over 16 bits is a bijection."""
    k = (V.secrets(), addr)
    if k not in _WORD_AT:
        _WORD_AT[k] = {V.crc16(V.to_file_form(addr, struct.pack('>H', w))): w for w in range(0x10000)}
        assert len(_WORD_AT[k]) == 0x10000
    return _WORD_AT[k]


def markers_valid(w_c000, w_5fffe):
    """boot app_valid_check 0x2102, code-flash part: 0xC000 == 4837 and 0x5FFFE in {B7C8, 4837}."""
    return w_c000 == V.VALID_WORD and w_5fffe in (0xFFFF - V.VALID_WORD, V.VALID_WORD)


class EpsFlasher:
    def __init__(self, transport, log_sink=print, frames=False, cf_gap_s=0.001, allow_test_driver=False,
                 manifest_path=None, max_cycles=90, image=None, on_event=None):
        """manifest_path: JSON file with this unit's erase count per block (manual p.1109: 100 program/erase cycles
        guaranteed). Every FF00 and guard erase is counted before it is sent; an erase that would take a block past
        max_cycles is refused. Keep one manifest per physical unit.
        image: the unit's own code flash dump; its boot block gives the key for steps that unlock without a source
        image (diagnose_init, identify_device). flash() and release_writ_unchanged() use their source image."""
        self.tr = transport
        self.on_event = on_event or (lambda kind, **kw: None)   # progress for the developer page
        if image is not None:
            V.use_image(image)
        if allow_test_driver and getattr(transport, 'hardware', True):
            raise FlashError('allow_test_driver is for simulated transports only; this transport is hardware')
        self.allow_test_driver = allow_test_driver
        self.log = Log(log_sink, frames)
        self.uds = Uds(transport, self.log, cf_gap_s=cf_gap_s)
        self.erased = False
        self.driver_role = None         # role of the driver initialised in this session (None = none)
        self.erased_session = set()     # table entries erased in the current boot session (manual review G6)
        self.manifest_path, self.max_cycles = manifest_path, max_cycles
        self.cycles = {}
        if manifest_path and os.path.exists(manifest_path):
            self.cycles = {int(k, 16): v for k, v in json.load(open(manifest_path))['erase_cycles'].items()}

    def say(self, msg):
        self.log(self.tr.now(), '== ' + msg)
        self.on_event('log', msg=msg)

    def _fail(self, msg):
        e = FlashError(msg)
        e.erased = self.erased
        self.say('ABORT: %s%s' % (msg, ' (erase done: ECU stays in boot, "Writ" set; power-cycle it, then re-run '
                                        'with allow_resume)' if self.erased else ' (nothing erased)'))
        raise e

    def read_did(self, did, n=None):
        r = self.uds.request(bytes([0x22, did >> 8, did & 0xFF]))
        expect(r, [0x62, did >> 8, did & 0xFF], 'DID %04X' % did)
        return r[3:]

    def identify(self):
        """Returns ('app', part) or ('boot', None)."""
        f188 = self.read_did(0xF188)
        if f188 == BOOT_F188:
            return 'boot', None
        if f188 in APP_PARTS:
            f111 = self.read_did(0xF111)
            if f111 != APP_F111:
                self._fail('application F111 %r, want %r' % (f111, APP_F111))
            return 'app', f188.rstrip(b'\0').decode()
        self._fail('unknown F188 %r' % f188)

    # A tester's EPS answered NRC 0x22 (conditionsNotCorrect) to a direct 10 02 (2026-12-07). Retries (owner OK):
    # through the extended session, then once more from the default session after a pause. A retry only asks for
    # the session; nothing else is sent unless one is accepted.
    PROG_RETRIES = (('extended', 0.2), ('default after a pause', 2.0))

    def enter_programming(self):
        try:
            r = self.uds.request(b'\x10\x02', p2_s=5.0)   # app resets; the boot answers 50 02 after start-up
        except NegativeResponse as e:
            if e.nrc != 0x22:
                raise
            r = self._retry_programming(e)
        expect(r, [0x50, 0x02, 0x00, 0x19, 0x01, 0xF4], '10 02')
        self.uds.keepalive_on = True

    def _retry_programming(self, first):
        last = first
        for how, wait_s in self.PROG_RETRIES:
            self.say(f'10 02 refused (NRC 0x{last.nrc:02X}): retry {how}')
            try:
                if how == 'extended':
                    x = self.uds.request(b'\x10\x03', p2_s=1.0)
                    if x[:2] != b'\x50\x03':
                        continue
                else:
                    self.uds.request(b'\x10\x01', p2_s=1.0)
                self.tr.sleep(wait_s)
                return self.uds.request(b'\x10\x02', p2_s=5.0)
            except NegativeResponse as e:
                if e.nrc not in (0x22, 0x7E, 0x12):
                    raise
                last = e
        try:
            self.uds.request(b'\x10\x01', p2_s=1.0)     # leave any extended session: the application runs on
        except FlashError:
            pass
        self.say('10 02 refused on every retry')
        raise first     # the first refusal names the case for the page (NRC 0x22 to 10 02)

    def check_boot(self):
        if self.read_did(0xF188) != BOOT_F188:
            self._fail('not in the KJ01 boot after 10 02')
        if self.read_did(0xF170) != BOOT_F170:
            self._fail('boot version F170 is not 05 03 00')
        if self.read_did(0xD100) != b'\x02':
            self._fail('boot not in the programming session')

    def unlock(self):
        r = self.uds.request(b'\x27\x01')
        expect(r, [0x67, 0x01], '27 01')
        seed = r[2:5]
        if len(seed) != 3:
            self._fail('seed length')
        if seed == b'\0\0\0':
            return
        key = V.secrets().key(seed)
        r = self.uds.request(b'\x27\x02' + key)
        expect(r, [0x67, 0x02], '27 02')

    def count_erase(self, a):
        """Manual review G5 / p.1109: log and persist the running erase count of block a before erasing it."""
        n = self.cycles.get(a, 0) + 1
        if n > self.max_cycles:
            self._fail('block 0x%05X would reach %d erase cycles (limit %d; manual guarantees 100)' % (a, n, self.max_cycles))
        self.cycles[a] = n
        self.say('P/E cycles: 0x%05X erase #%d' % (a, n))
        self.on_event('erase_count', block=a, n=n)
        if self.manifest_path:
            tmp = self.manifest_path + '.tmp'
            json.dump({'erase_cycles': {'0x%05X' % k: v for k, v in sorted(self.cycles.items())},
                       'note': 'erase count per block of this unit, counted before each erase is sent'},
                      open(tmp, 'w'), indent=1)
            os.replace(tmp, self.manifest_path)

    def load_driver(self, drv_vbf_parsed, role):
        """34/36/37 + 31 01 0301. Raises NegativeResponse(0x22) if init fails (driver error code stays in RAM)."""
        drv_addr, drv, drv_crc = drv_vbf_parsed.blocks[0]
        self.erased_session = set()
        self.download(drv_addr, drv, drv_crc, 'driver (%s)' % role)
        self.driver_role = None
        if role == 'guard':
            self.count_erase(V.GUARD[0])            # the guard variant's init erases 0x50000
        r = self.uds.request(b'\x31\x01\x03\x01\x00\x00\x00\x00')
        expect(r, [0x71, 0x01, 0x03, 0x01, 0x10], '0301 driver init')
        self.driver_role = role

    def restart_session(self):
        """10 02 inside the boot: no reset, driver wiped, segment count 0, security relocked."""
        self.driver_role = None
        r = self.uds.request(b'\x10\x02')
        expect(r, [0x50, 0x02], '10 02 (in boot)')
        self.check_boot()
        self.unlock()

    def read_word(self, addr):
        return _word_table(addr)[self.range_crc(addr, addr + 2)]

    def read_markers(self):
        return self.read_word(0xC000), self.read_word(0x5FFFE)

    def ff00(self, a, b):
        """The only place an FF00 is sent. Refused with a diagnostic (or no) driver: the boot programs "Writ"
        before it calls the driver, so even a refused FF00 leaves the unit in boot (RESULTS D2)."""
        if self.driver_role != 'production' and not (self.driver_role == 'test' and self.allow_test_driver):
            self._fail('FF00 refused: driver in this session is %r, not the production driver' % self.driver_role)
        self.count_erase(a)
        self.erased = True
        self.on_event('erase', block=a)
        r = self.uds.request(b'\x31\x01\xFF\x00' + struct.pack('>II', a, b - a))
        expect(r, [0x71, 0x01, 0xFF, 0x00, 0x10], 'FF00 erase')
        self.erased_session.add(a)
        self.on_event('erased', block=a)

    def download(self, addr, data, crc_expect, what):
        if addr < V.DRIVER_ADDR:
            # manual review G6 / p.981: never program a page twice. A page whose program was cut (reset, power loss,
            # 0x3004) can read all FF, so blankness proves nothing: every block is written only after an FF00 of
            # it in this same boot session (a resumed flash re-erases every block it writes).
            e = V.MEM_TABLE[V.table_index(addr)]
            if e[0] not in self.erased_session:
                self._fail('refusing 34 to 0x%05X: block not erased in this session' % addr)
        r = self.uds.request(b'\x34\x00\x44' + struct.pack('>II', addr, len(data)))
        expect(r, [0x74], '34 ' + what)
        lfi = r[1] >> 4
        if not 1 <= lfi <= 4 or len(r) < 2 + lfi:
            self._fail('bad 74 response')
        maxlen = int.from_bytes(r[2:2 + lfi], 'big')
        chunk = min(0x400, maxlen - 2)
        chunk -= chunk % 0x100      # every 36 payload must start on a page boundary
        if chunk <= 0:
            self._fail('maxNumberOfBlockLength %d too small' % maxlen)
        seq = 1
        self.on_event('download', block=addr, done=0, total=len(data))
        for off in range(0, len(data), chunk):
            # Any negative response to 36 ends the boot's transfer (later 36 -> NRC 0x24), so only timeouts are retried.
            r = self.uds.request(bytes([0x36, seq]) + data[off:off + chunk], retries=2)
            expect(r, [0x76, seq], '36 %s seq %d' % (what, seq))
            seq = (seq + 1) & 0xFF
            self.on_event('download', block=addr, done=min(off + chunk, len(data)), total=len(data))
        try:
            r = self.uds.request(b'\x37')
        except Timeout:
            # Either the 37 was lost (transfer still open: a resend is answered) or only its response was lost
            # (transfer closed: a resend gets 7F 37 24). In the second case verify the block by FF01.
            self.say('%s: 37 timed out, resending' % what)
            try:
                r = self.uds.request(b'\x37')
            except NegativeResponse as e:
                if e.nrc != 0x24 or addr == V.DRIVER_ADDR:
                    raise
                crc = self.range_crc(addr, addr + len(data))
                self.say('%s: transfer already closed; FF01 CRC-16 %04X, expected %04X' % (what, crc, crc_expect))
                self.on_event('crc', block=addr, got=crc, want=crc_expect)
                if crc != crc_expect:
                    self._fail('%s: transfer CRC mismatch' % what)
                return
        expect(r, [0x77], '37 ' + what)
        crc = struct.unpack('>H', r[1:3])[0]
        self.say('%s: ECU CRC-16 %04X, expected %04X' % (what, crc, crc_expect))
        self.on_event('crc', block=addr, got=crc, want=crc_expect)
        if crc != crc_expect:
            self._fail('%s: transfer CRC mismatch' % what)

    def range_crc(self, a, b):
        r = self.uds.request(b'\x31\x01\xFF\x01' + struct.pack('>II', a, b - a), retries=1)
        expect(r, [0x71, 0x01, 0xFF, 0x01, 0x10], 'FF01')
        return struct.unpack('>H', r[5:7])[0]

    def _call_keeping_session(self, fn, *args):
        """Run fn (e.g. the operator's confirm prompt) while S3 is kept alive. On a hardware transport fn runs in
        a worker thread and this thread sends 3E 00 every 1.5 s (only this thread touches the transport). On a
        simulated transport no time passes while fn runs, so it is called directly."""
        if not getattr(self.tr, 'hardware', True):
            return fn(*args)
        import threading
        box = {}
        th = threading.Thread(target=lambda: box.setdefault('r', fn(*args)), daemon=True)
        th.start()
        while th.is_alive():
            self.uds.idle(1.5)
            th.join(0.0)
        return box.get('r')

    def _entry_states(self, p):
        """FF01 over all 9 entries -> {entry: crc}."""
        return {e: self.range_crc(*e) for e in V.MEM_TABLE}

    def _check_neighbours(self, p, entry, crcs, erased_so_far):
        """Review M2: after FF00 of `entry`, the adjacent table entries must be what they were (pre-flight CRC),
        or erased if this run already erased them. Catches an erase block larger than the table entry."""
        i = V.MEM_TABLE.index(entry)
        for j in (i - 1, i + 1):
            if not 0 <= j < len(V.MEM_TABLE):
                continue
            n = V.MEM_TABLE[j]
            want = erased_crc(n) if n in erased_so_far else crcs[n]
            got = self.range_crc(*n)
            if got != want:
                self._fail('after FF00 0x%05X: neighbour 0x%05X-0x%05X changed (CRC %04X, want %04X): erase block '
                           'larger than the table entry? Stopping before any download' % (entry[0], n[0], n[1] - 1, got, want))
            self.say('M2: neighbour 0x%05X unchanged after FF00 0x%05X' % (n[0], entry[0]))

    def flash(self, vbf_bytes, driver_vbf_bytes, source_img, target_dump, allow_resume=False, confirm=None,
              guard_driver_vbf=None, recovered=False):
        """Flash. `target_dump` is a full 384 KB read of this very unit (CCP), mandatory: every block
        that will be erased must be identical in the dump and in the VBF's source image, because those
        blocks are rewritten whole from an image that may come from another car. `confirm(plan)` is
        called after the pre-flight checks and before the first erase; it must return True or the flash
        stops there (nothing erased); S3 is kept alive while it runs.
        guard_driver_vbf: the guard variant (flashdrv_guard.bin), needed only when a resume finds valid marker
        words over damaged content (review M1). recovered=True: the caller has just entered the boot through
        the start-up window (recover()), i.e. right after a reset."""
        p = Plan(vbf_bytes, driver_vbf_bytes, source_img, test_only=self.allow_test_driver,
                 guard_vbf_bytes=guard_driver_vbf)
        for msg in dump_problems(p, target_dump):
            self._fail(msg)
        self.say('target dump sha256 %s matches the source in every block to be erased'
                 % hashlib.sha256(bytes(target_dump)).hexdigest()[:16])
        self.say('plan: %s -> %s, blocks %s, erase order %s' % (
            p.src_pn, p.tgt_pn, ', '.join('0x%05X' % a for a, _ in p.data), ', '.join('0x%05X' % a for a, _ in p.erase)))
        where, part = self.identify()
        if where == 'app':
            self.say('application reports %s' % part)
            if part != p.src_pn:
                self._fail('ECU reports %s, this VBF expects %s' % (part, p.src_pn))
        else:
            self.say('ECU is already in the boot (KJ01): earlier flash interrupted?')
            if not allow_resume:
                self._fail('ECU in boot; use allow_resume after checking why')
            # review L1: a driver error (FCU reset) in an earlier run may leave the FCU un-notified until the next
            # MCU reset. A reset always ends in the boot's default session (D100 = 01) unless the window was used.
            if not recovered and self.read_did(0xD100) != b'\x01':
                self._fail('ECU is still in the programming session of an earlier run: power-cycle it (or let S3 '
                           'expire, > 5 s without requests) so the boot restarts the FCU, then resume')
        self.enter_programming()
        self.check_boot()
        self.unlock()
        self.load_driver(p.drv, p.drv_role)
        # pre-flight over the whole erasable flash, before any erase
        written = set(p.data)
        crcs = self._entry_states(p)
        state = {}
        for e in V.MEM_TABLE:
            c = crcs[e]
            state[e] = 'S' if c == p.src_crc[e] else 'T' if c == p.tgt_crc[e] else 'E' if c == erased_crc(e) else 'U'
            if e not in written:
                if c != p.src_crc[e]:
                    self._fail('0x%05X-0x%05X holds unexpected content (CRC %04X, want %04X); refusing' % (e[0], e[1] - 1, c, p.src_crc[e]))
            elif c != p.src_crc[e]:
                if not allow_resume:
                    self._fail('0x%05X-0x%05X is not the source image (%s content)' % (e[0], e[1] - 1, state[e]))
                self.say('resume: 0x%05X-0x%05X holds %s content, will be rewritten'
                         % (e[0], e[1] - 1, {'T': 'target', 'E': 'erased', 'U': 'unknown'}[state[e]]))
        # review M1: what would the boot start if "Writ" vanished now (FF00's flag-block erase window)?
        w_c, w_g = self.read_markers()
        valid = markers_valid(w_c, w_g)
        coherent = all(state[e] == 'S' for e in p.data) or all(state[e] == 'T' for e in p.data)
        self.say('M1: words 0xC000=%04X 0x5FFFE=%04X (%s), content %s' % (
            w_c, w_g, 'valid' if valid else 'invalid', ''.join(state[e] for e in p.data) + (' coherent' if coherent else ' NOT coherent')))
        need_guard = valid and not coherent
        if need_guard and p.guard is None:
            self._fail('marker words read valid over damaged content: the first FF00 would open the Writ-less '
                       'window over a startable damaged application. Re-run with guard_driver_vbf '
                       '(flashdrv_guard.bin), which erases 0x50000 without touching data flash')
        self.say('pre-flight passed%s' % (' (guard erase needed before any FF00)' if need_guard else ''))
        if confirm is not None and not self._call_keeping_session(confirm, p):
            self._fail('not confirmed')
        erased = set()
        if need_guard:
            self.say('M1: guard driver: 10 02, download, 0301 erases 0x50000 (data flash and "Writ" untouched)')
            self.restart_session()
            self.erased = True
            self.load_driver(p.guard, p.guard_role)
            w_g = self.read_word(0x5FFFE)
            cg = self.range_crc(*V.GUARD)
            if w_g != 0xFFFF or cg != erased_crc(V.GUARD):
                self._fail('after the guard erase 0x5FFFE reads %04X, block CRC %04X (want FFFF / %04X)' % (w_g, cg, erased_crc(V.GUARD)))
            erased.add(V.GUARD)
            self._check_neighbours(p, V.GUARD, crcs, erased)
            self.say('M1: 0x50000 erased and reads blank; FF00 windows are now harmless')
            self.restart_session()                  # the guard variant has no write: back to the production driver
            self.load_driver(p.drv, p.drv_role)
        for i, (a, b) in enumerate(p.erase):
            if i > 0 or need_guard:
                w = self.read_word(0x5FFFE)
                if w != 0xFFFF:
                    self._fail('before FF00 0x%05X: 0x5FFFE reads %04X, want FFFF (guard block not erased)' % (a, w))
            self.ff00(a, b)
            erased.add((a, b))
            self._check_neighbours(p, (a, b), crcs, erased)
        for (a, d, c) in p.vbf.blocks:
            self.download(a, d, c, 'block 0x%05X' % a)
        for e in V.MEM_TABLE:
            c = self.range_crc(*e)
            if c != p.tgt_crc[e]:
                self._fail('post-verify 0x%05X-0x%05X CRC %04X, want %04X' % (e[0], e[1] - 1, c, p.tgt_crc[e]))
        r = self.uds.request(b'\x31\x01\x03\x04')
        expect(r, [0x71, 0x01, 0x03, 0x04, 0x10], '0304')
        if r[5:6] != b'\x02':
            self._fail('0304 reports the application invalid (%s); not resetting' % hx(r[5:6]))
        r = self.uds.request(b'\x11\x01')
        expect(r, [0x51, 0x01], '11 01')
        self.uds.keepalive_on = False
        self.say('flashed; ECU reset')
        return p

    def diagnose_init(self, diag_vbfs, production_vbf=None):
        """Review M3: identify a failing driver init stage from NRCs alone. diag_vbfs: the diagnostic variants
        flashdrv_diag_s1..s7 in order; production_vbf (optional) is stage 8 (adds the clock notification).
        Each: (10 02 in boot), 27, download, 31 01 0301. Returns (first failing stage or None, [(stage, result)]).
        Sends no FF00 and touches no flash (diag erase/write refuse everything; ff00() refuses them too).
        Unit must already be in the boot programming session (enter_programming) or in the app."""
        ladder = []
        for vb in diag_vbfs:
            d = V.parse_vbf(vb)
            role = V.driver_role(d.blocks[0][1])
            if not role or not role.startswith('diag:') or role.startswith('diag:pim'):
                raise FlashError('diagnose_init: %r is not a stage diagnostic variant' % role)
            ladder.append((int(role[5:]), d, role))
        if production_vbf:
            d = V.parse_vbf(production_vbf)
            if V.driver_role(d.blocks[0][1]) != 'production':
                raise FlashError('diagnose_init: production_vbf is not the production driver')
            ladder.append((8, d, 'production'))
        if [k for k, _, _ in ladder] != sorted(k for k, _, _ in ladder):
            raise FlashError('diagnose_init: variants out of order')
        where, _ = self.identify()
        if where == 'app':
            self.enter_programming()
        else:
            r = self.uds.request(b'\x10\x02')
            expect(r, [0x50, 0x02], '10 02')
            self.uds.keepalive_on = True
        self.check_boot()
        self.unlock()
        out, first = [], None
        for n, (k, d, role) in enumerate(ladder):
            if n:
                self.restart_session()
            try:
                self.load_driver(d, role)
                out.append((k, 'ok'))
                self.say('diag stage %d (%s): init passed' % (k, role))
            except NegativeResponse as e:
                out.append((k, 'NRC %02X' % e.nrc))
                self.say('diag stage %d (%s): init FAILED, NRC %02X' % (k, role, e.nrc))
                if e.nrc == 0x22 and first is None:
                    first = k
                break
        self.restart_session()           # wipes the diagnostic driver; no FF00 was sent, "Writ" untouched
        self.driver_role = None
        return first, out

    def identify_device(self, pim07_vbf, pim08_vbf):
        """Manual review section 6: which MCU is this? Each PIM variant's 0301 is positive only if the product-MAT
        device name is R5F72A07 / R5F72A08. No erase or write code in either. Unit must be in the boot programming
        session (enter_programming / enter_programming_boot). Returns 'R5F72A07', 'R5F72A08' or 'other'."""
        out = 'other'
        for vb, name in ((pim07_vbf, 'R5F72A07'), (pim08_vbf, 'R5F72A08')):
            d = V.parse_vbf(vb)
            role = V.driver_role(d.blocks[0][1])
            if role != 'diag:pim' + name[-1]:
                raise FlashError('identify_device: %r is not the %s variant' % (role, name))
            try:
                self.load_driver(d, role)
                out = name
                self.say('device name reads %s' % name)
            except NegativeResponse as e:
                if e.nrc != 0x22:
                    raise
                self.say('device name is not %s (NRC 22)' % name)
            self.restart_session()
            if out != 'other':
                break
        return out

    def release_writ_unchanged(self, driver_vbf_bytes, source_img):
        """Review L5: the lock-bit escape. After an FF00 that the driver refused (e.g. lock bit, 0x91xx -> NRC 0x72)
        the unit sits in boot with "Writ" set and nothing erased. Clears "Writ" without any erase, but only after
        proving that every table entry still equals the source image and the marker words are valid:
        driver, FF01 x 9 + words, 34 to one entry (segment count 2, no 36), 37 (NRC ignored), 0304 -> 02, 11 01.
        Refuses (nothing changed) if any entry differs: then a normal resume is the way out."""
        src = bytes(source_img)
        if V.image_problems(src, 'source'):
            raise FlashError('; '.join(V.image_problems(src, 'source')))
        V.use_image(src)
        drv = V.parse_vbf(driver_vbf_bytes)
        role = V.driver_role(drv.blocks[0][1], self.allow_test_driver)
        if role not in ('production', 'test'):
            raise FlashError('release_writ_unchanged needs the production driver')
        where, _ = self.identify()
        if where != 'boot':
            self._fail('unit is not in the boot: nothing to release')
        if self.read_did(0xD100) != b'\x01':
            self._fail('unit still in an earlier programming session: power-cycle first')
        self.enter_programming_boot()
        self.load_driver(drv, role)
        for e in V.MEM_TABLE:
            c, want = self.range_crc(*e), V.crc16(V.to_file_form(e[0], src[e[0]:e[1]]))
            if c != want:
                self._fail('0x%05X-0x%05X differs from the source (CRC %04X, want %04X): not releasing; resume the '
                           'flash instead' % (e[0], e[1] - 1, c, want))
        w_c, w_g = self.read_markers()
        if not markers_valid(w_c, w_g):
            self._fail('marker words invalid (%04X %04X): not releasing' % (w_c, w_g))
        self.say('L5: every entry equals the source and the words are valid; releasing "Writ" without erase')
        r = self.uds.request(b'\x34\x00\x44' + struct.pack('>II', V.GUARD[0], V.GUARD[1] - V.GUARD[0]))
        expect(r, [0x74], '34 (segment count only)')
        try:
            self.uds.request(b'\x37')
        except NegativeResponse as e:
            self.say('37 -> NRC %02X (expected: no data sent; transfer closed)' % e.nrc)
        r = self.uds.request(b'\x31\x01\x03\x04')
        expect(r, [0x71, 0x01, 0x03, 0x04, 0x10], '0304')
        if r[5:6] != b'\x02':
            self._fail('0304 reports %s, not valid; not resetting' % hx(r[5:6]))
        r = self.uds.request(b'\x11\x01')
        expect(r, [0x51, 0x01], '11 01')
        self.uds.keepalive_on = False
        self.say('released; ECU reset into the unchanged application')

    def enter_programming_boot(self):
        """10 02 when the unit is already in the boot (default session): answered directly, no reset."""
        r = self.uds.request(b'\x10\x02')
        expect(r, [0x50, 0x02, 0x00, 0x19, 0x01, 0xF4], '10 02')
        self.uds.keepalive_on = True
        self.check_boot()
        self.unlock()

    def check_after(self, part, wait_s=30.0):
        """Poll F188 until the application answers. Warning only: the flash itself is complete."""
        end = self.tr.now() + wait_s
        self.tr.sleep(1.0)            # let the reset happen; the boot may still answer just after 51 01
        while self.tr.now() < end:
            try:
                got = self.read_did(0xF188)
                if got.rstrip(b'\0').decode('latin1') == part:
                    self.say('application reports %s' % part)
                    return True
                self.say('F188 %r' % got)
            except FlashError:
                pass
            self.tr.sleep(1.0)
        self.say('WARNING: application did not report %s within %.0f s' % (part, wait_s))
        return False


def recover(tr, timeout_s=60.0, period_s=0.002, log_sink=print):
    """Spam `02 10 02` on 0x730 while the ECU is power-cycled. Returns True once
    `50 02` arrives; the ECU is then in the boot's programming session (S3 running: continue with
    EpsFlasher.flash(..., allow_resume=True) within 5 s, or call Uds.idle)."""
    log = Log(log_sink)
    log(tr.now(), '== recovery: sending 02 10 02 every %.1f ms for up to %.0f s; power-cycle the EPS now' % (period_s * 1e3, timeout_s))
    end = tr.now() + timeout_s
    n = 0
    while tr.now() < end:
        tr.send(TX_ID, RECOVERY_FRAME)
        n += 1
        slot = tr.now() + period_s
        while True:
            left = slot - tr.now()
            if left <= 0:
                break
            r = tr.recv(left)
            if r is None:
                break
            if r[0] == RX_ID and r[1][:3] == bytes([0x06, 0x50, 0x02]):
                log(tr.now(), '== recovery: %s after %d frames' % (hx(r[1]), n))
                return True
    log(tr.now(), '== recovery: no answer')
    return False
