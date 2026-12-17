"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A log segment's events of a few services, cheaply: the zstd is decompressed as a stream (memory stays at a chunk plus
one message) and each message's time and service are read from its capnp header, so a message nobody asked for is
neither copied nor parsed. tools/lib/logreader reads and parses the whole file, which is what the device can't afford.
"""
import struct

import zstandard

CHUNK = 1 << 20
PAST_RUN = 500   # messages in a row past `until` (~0.25 s of rlog, the log being in arrival order give or take) to stop


class Services:
  """The services an events() pass yields; set() changes them for the messages still to come (a caller that learns
  from carParams which it needs)."""

  def __init__(self, names):
    self.set(names)

  def set(self, names) -> None:
    from openpilot.cereal import log
    fields = log.Event.schema.fields
    self.ids = frozenset(fields[s].proto.discriminantValue for s in names)


def _heads():
  """Structs for a message's start: the segment count and segment 0's size; and, after that table, the root pointer,
  logMonoTime (data word 0) and the union discriminant where the root's data follows its pointer (offset 0, as capnp
  writes nearly every message); and the last two alone, for any other layout."""
  from openpilot.cereal import log
  pad = log.Event.schema.node.struct.discriminantOffset * 2 - 8
  return struct.Struct("<II"), struct.Struct(f"<QQ{pad}xH"), struct.Struct(f"<Q{pad}xH")


def events(path: str, services, since: int = 0, until: int | None = None):
  """The segment's events of these services (names, or a Services) with since <= logMonoTime <= until, in log order.
  Each is valid only until the next is asked for. Reading stops a little past `until`."""
  from openpilot.cereal import log
  wanted = services if isinstance(services, Services) else Services(services)
  table, fast, data_head = _heads()
  end_t = until if until is not None else 1 << 64
  buf = bytearray()
  off = past = 0
  with open(path, "rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as r:
    while True:
      avail = len(buf) - off
      size = 0
      if avail >= 8:
        n, seg0 = table.unpack_from(buf, off)
        head = 4 + 4 * (n + 1)
        head += head % 8
        if avail >= head:
          size = head + 8 * (seg0 if n == 0 else sum(struct.unpack_from(f"<{n + 1}I", buf, off + 4)))
      if not size or avail < size:
        chunk = r.read(CHUNK)
        if not chunk:
          return
        del buf[:off]
        off = 0
        buf += chunk
        continue

      ptr, t, which = fast.unpack_from(buf, off + head) if size >= head + fast.size else (0, 0, 0)
      words = (ptr >> 32) & 0xFFFF
      if ptr & 0xFFFFFFFF or 8 * words < data_head.size:   # not the usual layout
        data = off + head + 8 + 8 * (((ptr & 0xFFFFFFFF) >> 2) - ((ptr & 0x80000000) >> 1))   # signed 30-bit offset
        t, which = data_head.unpack_from(buf, data) if 8 * words >= data_head.size else (0, 0)

      start, off = off, off + size
      if t > end_t:
        past += 1
        if past > PAST_RUN:
          return
        continue
      past = 0
      if which in wanted.ids and t >= since:
        with log.Event.from_bytes(bytes(memoryview(buf)[start:start + size])) as e:
          yield e
