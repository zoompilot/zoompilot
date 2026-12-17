"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A log segment's events of a few services, cheaply: the zstd is decompressed as a stream (memory stays at a chunk plus
one message) and each message's time and service are read from its capnp header, so a message nobody asked for is
neither copied nor parsed. tools/lib/logreader reads and parses the whole file, which is what the device can't afford.
"""
import struct
from collections.abc import Iterator

import zstandard

CHUNK = 1 << 20
PAST_RUN = 500   # messages in a row past `until` (~0.25 s of rlog, the log being in arrival order give or take) to stop


def _which_ids(services) -> dict[int, str]:
  from openpilot.cereal import log
  fields = log.Event.schema.fields
  return {fields[s].proto.discriminantValue: s for s in services}


def _disc_byte() -> int:
  from openpilot.cereal import log
  return log.Event.schema.node.struct.discriminantOffset * 2


def _messages(path: str) -> Iterator[tuple[bytearray, int, int]]:
  """(buffer, offset, size) of each capnp message in the file; valid until the next one."""
  buf = bytearray()
  off = 0
  with open(path, "rb") as f, zstandard.ZstdDecompressor().stream_reader(f) as r:
    eof = False
    while True:
      if len(buf) - off >= 4:
        n = struct.unpack_from("<I", buf, off)[0] + 1
        head = 4 + 4 * n
        head += head % 8
        if len(buf) - off >= head:
          size = head + 8 * sum(struct.unpack_from(f"<{n}I", buf, off + 4))
          if len(buf) - off >= size:
            yield buf, off, size
            off += size
            continue
      if eof:
        return
      chunk = r.read(CHUNK)
      if not chunk:
        eof = True
        continue
      del buf[:off]
      off = 0
      buf += chunk


def events(path: str, services, since: int = 0, until: int | None = None):
  """The segment's events of these services with since <= logMonoTime <= until, in log order. Each is valid only until
  the next is asked for. Reading stops a little past `until`."""
  from openpilot.cereal import log
  ids = _which_ids(services)
  disc = _disc_byte()
  past = 0
  for buf, off, size in _messages(path):
    n = struct.unpack_from("<I", buf, off)[0] + 1
    root = off + 4 + 4 * n + (4 + 4 * n) % 8          # segment 0, whose first word is the root struct pointer
    ptr = struct.unpack_from("<Q", buf, root)[0]
    data = root + 8 + 8 * (((ptr & 0xFFFFFFFF) >> 2) - ((ptr & 0x80000000) >> 1))   # signed 30-bit word offset
    words = (ptr >> 32) & 0xFFFF
    t = struct.unpack_from("<Q", buf, data)[0] if words else 0
    if until is not None:
      past = past + 1 if t > until else 0
      if past > PAST_RUN:
        return
    which = struct.unpack_from("<H", buf, data + disc)[0] if 8 * words > disc else 0
    if which not in ids or t < since or (until is not None and t > until):
      continue
    with log.Event.from_bytes(bytes(buf[off:off + size])) as e:
      yield e
