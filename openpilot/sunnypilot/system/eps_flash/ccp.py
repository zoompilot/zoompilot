"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Read-only, keyless CCP backup of the KSD5 EPS through its running application (CRO 0x6B0, DTO 0x6B1),
after sh2a-eps-emu mazda/flash/tools/ccp_eps_backup.py and the restart rule of ccp/eps_ccp_flash.py
(ea4a458). Commands sent: CONNECT, GET_VERSION, EXCHANGE_ID, SET_MTA, UPLOAD, SHORT_UP, DISCONNECT. Every frame
goes through CcpReader.send, which refuses any other command code (READ_ONLY).

Every session ends with a permanent DISCONNECT (disconnect()). The app keeps its connected bit (0xFFF80010 0x20) until
DISCONNECT or power-off, and EPS firmware V5.3 hands steering back to stock while it is set (its SERVICE flag): without
it a backup leaves angle steering off for the rest of that ignition. In the app's slave (KSD5 FUN_00039dfa, case 7)
DISCONNECT always clears 0x20; type 0 (temporary) sets 0x10, any other type stops DAQ and re-locks.

Reads are sequential UPLOADs of 5 bytes, two in flight (upload_run). The application takes one CRO per 4 ms pass (one mailbox,
polled right before the slave runs, 0x216BC) and answers it in that pass, so what a read costs is the round trip:
- the UPLOADs of a run differ in their counter only. One that lands on another in the mailbox is lost unread, and the reply
  to the later one carries the bytes the first would have: every reply is the next 5 bytes;
- a reply is lost in the EPS when a third UPLOAD is read while one reply waits for the bus and another for that one
  (0x39ABA holds one). Never more than two in flight, and after a reply one pass for the waiting one to leave (HOLD_S);
- a reply lost on the comma's side leaves a gap. After each run MTA0 must be where the bytes received end; if not, the run is
  a gap, the read goes on from MTA0, and the gaps are read at the end.

SET_MTA is only sent where the application does not translate it (emulator, integration/ccp/RESULTS.md step 1):
- 0x10000-0x3FFFF: with CAL locked the app turns SET_MTA there into 0x5xxxx; restart at 0xFF00 and read
  through (sequential UPLOAD does not translate);
- 0x5FC00-0x5FDFF: SET_MTA there yields a RAM pointer; restart at 0x5FB00 and read through.
Every SET_MTA is followed by a SHORT_UP of the app's MTA0 word (0xFFF80014), which must read back the
address that was set.
"""
import collections

CRO_ID, DTO_ID = 0x6B0, 0x6B1
STATION = 0x1711
CONNECT, SET_MTA, UPLOAD, SHORT_UP, EXCHANGE_ID, GET_VERSION = 0x01, 0x02, 0x04, 0x0F, 0x17, 0x1B
DISCONNECT, DISCONNECT_END = 0x07, 0x01   # DISCONNECT, end of session (permanent): writes nothing
READ_ONLY = frozenset({CONNECT, SET_MTA, UPLOAD, SHORT_UP, EXCHANGE_ID, GET_VERSION, DISCONNECT})
RAM_MTA0 = 0xFFF80014
UPLOAD_BYTES = 5          # the most one UPLOAD returns: an 8-byte DTO less PID, ERR and CTR
ALIAS_LO, ALIAS_HI, ALIAS_RESTART = 0x10000, 0x40000, 0xFF00
INDIRECT_LO, INDIRECT_HI, INDIRECT_RESTART = 0x5FC00, 0x5FE00, 0x5FB00
CODE = (0x0, 0x60000)
DATA = (0x80100000, 0x8000)
DF_BLOCK = 0x800
IN_FLIGHT = 2
PACE_S = HOLD_S = 0.004   # one pass of the application
RUN_UPLOADS = 512         # UPLOADs between two looks at MTA0, about 3 s: a quarter of it after a gap, twice after a run without one
RUN_MIN = 16              # fewer go one at a time


class CcpError(Exception):
  pass


class NoResponse(CcpError):
  pass


class Cancelled(CcpError):
  pass


def without(gaps, lo: int, hi: int) -> list:
  """The gaps, sorted (start, end), less [lo, hi)."""
  return [(a, b) for g in gaps for a, b in ((g[0], min(g[1], lo)), (max(g[0], hi), g[1])) if a < b]


def restart_address(want: int) -> int:
  """Where a read that must continue at `want` may SET_MTA."""
  if ALIAS_LO <= want < ALIAS_HI:
    return ALIAS_RESTART
  if INDIRECT_LO <= want < INDIRECT_HI:
    return INDIRECT_RESTART
  return want


class CcpReader:
  def __init__(self, transport, timeout_s: float = 0.1, retries: int = 3, log=None, cancelled=None):
    self.t = transport
    self.timeout_s, self.retries = timeout_s, retries
    self.ctr = 0
    self.log = log or (lambda msg: None)
    self.cancelled = cancelled or (lambda: False)
    self.restarts = 0          # gaps
    self.run = RUN_UPLOADS

  def send(self, body: bytes) -> int:
    while self.t.recv(0) is not None:   # drain stale replies
      pass
    return self._put(body)

  def _put(self, body) -> int:
    frame = bytearray((bytes(body) + bytes(8))[:8])
    if frame[0] not in READ_ONLY:
      raise CcpError(f"refusing CCP command {frame[0]:#04x}: this client is read-only")
    if frame[0] in (UPLOAD, SHORT_UP) and frame[2] > UPLOAD_BYTES:
      raise CcpError("UPLOAD size > 5")
    if frame[0] == DISCONNECT and frame[2] != DISCONNECT_END:
      raise CcpError("DISCONNECT is only sent as end of session")
    self.ctr = (self.ctr + 1) & 0xFF
    frame[1] = self.ctr
    self.t.send(CRO_ID, bytes(frame))
    return self.ctr

  def xfer(self, body, retries=None, cancellable=True) -> bytes:
    """One CRO, its CRM. retries: resend with a new counter after a timeout (idempotent commands only)."""
    for _ in range(self.retries if retries is None else retries):
      if cancellable and self.cancelled():
        raise Cancelled("cancelled")
      c = self.send(body)
      deadline = self.t.now() + self.timeout_s
      while True:
        left = deadline - self.t.now()
        if left <= 0:
          break
        r = self.t.recv(left)
        if r is None:
          break
        arb, d = r
        if arb != DTO_ID or len(d) < 3 or d[0] != 0xFF or d[2] != c:
          continue
        if d[1] != 0:
          raise CcpError(f"CCP command {body[0]:#04x} error {d[1]:#04x}")
        return bytes(d)
    raise NoResponse(f"no reply to CCP command {body[0]:#04x}")

  def connect(self) -> None:
    self.xfer([CONNECT, 0, STATION & 0xFF, STATION >> 8], retries=4)

  def disconnect(self) -> bool:
    """End the session (DISCONNECT, end of session). Sent however the session ended, a cancel included; never
    raises. True when the slave acknowledged it."""
    try:
      self.xfer([DISCONNECT, 0, DISCONNECT_END, 0, STATION & 0xFF, STATION >> 8], retries=4, cancellable=False)
      return True
    except Exception as e:   # in a finally: never hide what ended the session
      self.log(f"CCP DISCONNECT: {e}")
      return False

  def version(self):
    d = self.xfer([GET_VERSION, 0, 2, 1])
    return d[3], d[4]

  def mta0(self) -> int:
    """Where the next UPLOAD reads. SHORT_UP goes through MTA1 and leaves MTA0 alone."""
    return int.from_bytes(self.xfer([SHORT_UP, 0, 4, 0, *RAM_MTA0.to_bytes(4, "big")])[3:7], "big")

  def set_mta(self, addr: int) -> None:
    self.xfer([SET_MTA, 0, 0, 0, *addr.to_bytes(4, "big")])
    got = self.mta0()
    if got != addr:
      raise CcpError(f"MTA0 reads back {got:#x} after SET_MTA {addr:#x}: address translation active")

  def upload_run(self, n: int) -> bytes:
    """Up to n UPLOADs of 5 bytes, two in flight: the bytes of every reply, in order. Ends early when no reply comes for
    timeout_s. Never more than n are sent, so MTA0 cannot pass the end whatever is lost."""
    while self.t.recv(0) is not None:
      pass
    sent: collections.deque = collections.deque()
    out = bytearray()
    due = last = self.t.now()
    stop = False
    while n or sent:
      now = self.t.now()
      free = n > 0 and len(sent) < IN_FLIGHT
      if free and now >= due:
        stop = self.cancelled()
        if stop:
          n = 0            # what is in flight is still answered: nothing may follow it into the mailbox
          continue
        sent.append(self._put([UPLOAD, 0, UPLOAD_BYTES]))
        n -= 1
        last, due = now, now + PACE_S
        continue
      left = (due if free else last + self.timeout_s) - now
      if left <= 0:
        break
      r = self.t.recv(left)
      if r is None:
        continue
      arb, d = r
      if arb != DTO_ID or len(d) < 8 or d[0] != 0xFF or d[2] not in sent:
        continue
      if d[1] != 0:
        raise CcpError(f"CCP command {UPLOAD:#04x} error {d[1]:#04x}")
      while sent.popleft() != d[2]:     # an earlier one never answered was overwritten in the mailbox
        pass
      out += d[3:8]
      due = max(due, self.t.now() + HOLD_S) if sent else self.t.now()
    if stop:
      raise Cancelled("cancelled")
    return bytes(out)

  def _upload_some(self, at: int, end: int) -> tuple[bytes, int]:
    """(bytes received from `at` on, MTA0 after them)."""
    n = min((end - at) // UPLOAD_BYTES, self.run)
    if n >= RUN_MIN:
      return self.upload_run(n), self.mta0()
    if self.cancelled():
      raise Cancelled("cancelled")
    k = min(UPLOAD_BYTES, end - at)
    try:
      return self.xfer([UPLOAD, 0, k], retries=1)[3:3 + k], at + k
    except NoResponse:
      return b"", self.mta0()

  def read(self, start: int, length: int, progress=None, max_restarts: int = 50) -> bytes:
    """[start, start + length). progress(done, total) after every run."""
    out = bytearray(length)
    gaps = [(start, start + length)]
    while gaps:
      first, end = gaps[0]
      at = restart_address(first)
      if at != first:      # only a read from below gets there: one goes on to the last gap it can reach
        end = max(b for a, b in gaps if restart_address(a) == at)
      self.set_mta(at)
      while at < end:
        got, mta = self._upload_some(at, end)
        if got and mta == at + len(got):
          lo, hi = max(at, start), min(mta, start + length)
          if lo < hi:
            out[lo - start:hi - start] = got[lo - at:hi - at]
            gaps = without(gaps, lo, hi)
            if progress and len(got) > UPLOAD_BYTES:
              progress(length - sum(b - a for a, b in gaps), length)
          if len(got) > UPLOAD_BYTES:
            self.run = min(RUN_UPLOADS, 2 * self.run)
          at = mta
          continue
        self.restarts += 1
        self.run = max(RUN_MIN, self.run // 4)
        self.log(f"CCP: lost UPLOAD reply {self.restarts} after {at:#x}: {len(got)} bytes received, MTA0 {mta:#x}")
        if self.restarts > max_restarts:
          raise NoResponse(f"{self.restarts} UPLOAD replies lost")
        if not at <= mta <= end:
          break            # not where any of ours can have left it: SET_MTA again
        at = mta
    if progress:
      progress(length, length)
    return bytes(out)
