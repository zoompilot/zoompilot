"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The flasher's CAN transport on the device: frames go out through pandad (`sendcan`) and come back
through `can`, as card's firmware query does. pandad owns the panda; during a session it holds the
panda in ELM327 safety (pandad.cc, EpsFlashSession), which lets 8-byte frames out on 0x600-0x7FF.
This transport narrows that to exactly what the flash needs, before anything reaches pandad:
UDS 0x730 and CCP 0x6B0, DLC 8, on the EPS's bus. It returns only 0x738 and 0x6B1 from that bus.
"""
import collections
import time

TX_ALLOWED = frozenset({0x730, 0x6B0})       # UDS request (KJ01 boot and application), CCP CRO
RX_IDS = frozenset({0x738, 0x6B1, 0x6B3})    # UDS response, CCP DTO, angle-EPS IDENT (receive only)
EPS_BUS = 0                                  # Mazda: the EPS answers its UDS firmware query on bus 0 (values.FW_QUERY_CONFIG)


class TxRefused(Exception):
  pass


def check_tx(arb_id: int, data: bytes, bus: int, eps_bus: int = EPS_BUS) -> None:
  if arb_id not in TX_ALLOWED:
    raise TxRefused(f"refusing TX on {arb_id:#x}: only 0x730 and 0x6B0 are sent")
  if len(data) != 8:
    raise TxRefused(f"refusing TX of {len(data)} bytes: the boot and the CCP need DLC 8")
  if bus != eps_bus:
    raise TxRefused(f"refusing TX on bus {bus}")


class CerealTransport:
  """eps_flash Transport (send / recv / now / sleep) over pandad. Opened in the thread that uses it."""
  hardware = True

  def __init__(self, bus: int = EPS_BUS):
    from openpilot.cereal import messaging
    from openpilot.selfdrive.pandad import can_list_to_can_capnp
    self._pack = can_list_to_can_capnp
    self.bus = bus
    self.pm = messaging.PubMaster(["sendcan"])
    self.sock = messaging.sub_sock("can", timeout=1)
    self._drain_all = messaging.drain_sock_raw
    self.q: collections.deque = collections.deque()
    self.sent = 0

  def send(self, arb_id, data):
    data = bytes(data)
    check_tx(arb_id, data, self.bus, self.bus)
    self.pm.send("sendcan", self._pack([(arb_id, data, self.bus)], msgtype="sendcan"))
    self.sent += 1

  def _pull(self):
    from openpilot.selfdrive.pandad import can_capnp_to_list
    for _, frames in can_capnp_to_list(self._drain_all(self.sock)):
      for addr, dat, src in frames:
        if src == self.bus and addr in RX_IDS:
          self.q.append((addr, bytes(dat)))

  def recv(self, timeout_s):
    end = time.monotonic() + max(0.0, timeout_s)
    while True:
      if self.q:
        return self.q.popleft()
      self._pull()
      if self.q:
        continue
      if time.monotonic() >= end:
        return None
      time.sleep(0.0005)

  def now(self):
    return time.monotonic()

  def sleep(self, s):
    time.sleep(max(0.0, s))

  def listen(self, ids, seconds):
    end = time.monotonic() + seconds
    out = []
    while time.monotonic() < end:
      r = self.recv(end - time.monotonic())
      if r is None:
        break
      if r[0] in ids:
        out.append(r)
    return out


class GuardedTransport:
  """Wraps any transport (the emulator's fake panda included) with the same TX rules as CerealTransport."""

  def __init__(self, inner, bus: int = EPS_BUS):
    self.inner, self.bus = inner, bus
    self.hardware = getattr(inner, "hardware", True)

  def send(self, arb_id, data):
    check_tx(arb_id, bytes(data), self.bus, self.bus)
    self.inner.send(arb_id, data)

  def recv(self, timeout_s):
    return self.inner.recv(timeout_s)

  def now(self):
    return self.inner.now()

  def sleep(self, s):
    self.inner.sleep(s)

  def listen(self, ids, seconds):
    return self.inner.listen(ids, seconds)
