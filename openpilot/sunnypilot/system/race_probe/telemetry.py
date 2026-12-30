"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The panda's race telemetry as pandad publishes it (customReservedRawData0 = "RCT1" + race_telemetry_t, panda
board/drivers/race_declarations.h), under the struct's own field names. Every firmware sends the first 80 bytes;
one that measures the receiver's read (race_cal.h) appends the read's fields. Imports nothing heavy: card reads it.
"""
import struct

MAGIC = b"RCT1"
BASE = struct.Struct("<19I4B")
BASE_FIELDS = ("seq", "fires", "holds", "hold_hits", "hold_misses", "sender_start", "sender_end", "ours_end",
               "beacon_start", "sender_next", "beacon_next", "sender_per_q8", "beacon_per_q8", "gap_us",
               "hold_frames", "hold_done", "bus_errors", "hold_t0", "hold_last", "hold_due", "hold_paused",
               "probe", "read")
READ = struct.Struct("<II4BIIHBB")
READ_FIELDS = ("read_moves", "read_phase", "cal_state", "cal_source", "cal_why", "cal_tries", "cal_lo", "cal_width",
               "cal_steps", "cal_lag", "cal_seen")
RHYTHM = struct.Struct("<BBH")   # appended once more: a firmware that measures at every stop. read_over was padding: 0 on an older one
RHYTHM_FIELDS = ("cal_renew", "cal_runs", "read_over")
DRIVE = struct.Struct("<IIHHHHHHHH")   # and once more: what the drive did, since the panda took the race up
DRIVE_FIELDS = ("echo_frames", "echo_stale", "hold_slips", "sender_early", "sender_jitter", "gap_max", "hold_cut",
                "hold_lead", "hold_span_max", "hold_far")
GUARD = struct.Struct("<4H")   # and once more: the angle EPS feedback guard (race_bus_hold.h)
GUARD_FIELDS = ("guard_skips", "guard_kept", "guard_late", "guard_gap_max")
KEEP = struct.Struct("<4H")    # and once more: frames a hold keeps in their place (race_bus_hold.h keep_addrs)
KEEP_FIELDS = ("keep_waits", "keep_late", "keep_caught", "keep_yields")
MORE = struct.Struct("<IHHHBB")   # and once more: how long behind the sender's frame ours ended unheld, and the last answer (race_cal.h)
GAP_FIELDS = ("gap_free", "gap_1ms", "gap_2ms", "gap_over")
ANSWER_FIELDS = ("cal_answer", "cal_pending")
SHADOW = struct.Struct("<IIHHHH")   # and once more: the dash lead's copy, and how long behind the radar's CRZ_CTRL it left the bus (race_shadow.h)
SHADOW_FIELDS = ("shadow_sent", "shadow_us", "shadow_1ms", "shadow_2ms", "shadow_max", "shadow_lost")
OPEN = struct.Struct("<B")   # and once more: whether the bus is open behind 0xFD (0x80), and the open cycles in the last 100 (race_open.h)
OPEN_FIELDS = ("bus_open",)
FEW = struct.Struct("<II")   # and once more: holds left out and echoes behind ours, where a hold waits for a missed frame (slot hold_every)
FEW_FIELDS = ("hold_spared", "echo_behind")
PARTS = ((BASE, BASE_FIELDS), (READ, READ_FIELDS), (RHYTHM, RHYTHM_FIELDS), (DRIVE, DRIVE_FIELDS), (GUARD, GUARD_FIELDS),
         (KEEP, KEEP_FIELDS), (MORE, GAP_FIELDS + ANSWER_FIELDS), (SHADOW, SHADOW_FIELDS), (OPEN, OPEN_FIELDS),
         (FEW, FEW_FIELDS))

CAL_NEEDED, CAL_SWEEP, CAL_DONE, CAL_FAILED = 1, 2, 3, 4      # RACE_CAL_*: the measurement
SRC_NONE, SRC_MEASURED, SRC_SEED, SRC_ECHO = 0, 1, 2, 3       # RACE_CAL_SRC_*: who placed the read in use
READ_BURST, READ_TIMED, READ_NONE, READ_EVERY = 0, 1, 2, 3    # RACE_READ_*: the read in use
CAL_WHY = ("none", "noEcho", "inconsistent", "unresolved", "interrupted")   # RACE_CAL_WHY_*


def parse(raw: bytes) -> dict | None:
  """The message's fields: as many of the struct's parts as this firmware sends (look for cal_state, echo_frames)."""
  if not raw.startswith(MAGIC) or len(raw) < len(MAGIC) + BASE.size:
    return None
  tel: dict = {}
  at = len(MAGIC)
  for part, fields in PARTS:
    if len(raw) < at + part.size:
      break
    tel.update(zip(fields, part.unpack_from(raw, at), strict=True))
    at += part.size
  return tel
