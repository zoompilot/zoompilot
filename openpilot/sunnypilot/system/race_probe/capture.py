#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What a car's PCM did with the radar race's read requests, from its rlogs, as a capture for the panda's
measurement tests (panda tests/race_captures/*.json, tests/test_race_cal.py): how many echo frames in a row
showed one value while the echo followed the requests, and what the panda measured.

  capture.py <rlog> [<rlog> ...] > panda/tests/race_captures/<pcm>.json
"""
import collections
import json
import sys

from opendbc.car.mazda.mazdacan import crz_info_accel
from openpilot.sunnypilot.system.race_probe.car import CRZ_INFO
from openpilot.sunnypilot.system.race_probe.telemetry import CAL_DONE, CAL_WHY, READ_BURST, READ_NONE, READ_TIMED, parse
from openpilot.tools.lib.logreader import LogReader

CRZ_EVENTS = 0x21F
RECENT = 8   # the echo shows one of our last frames, this far back (panda race_read.h)
KINDS = {READ_BURST: "burst", READ_TIMED: "timed", READ_NONE: "none"}


def capture(paths: list[str]) -> dict:
  runs: collections.Counter = collections.Counter()
  ours: collections.deque = collections.deque(maxlen=RECENT)
  requests, run, prev, followed = 0, 0, None, False
  pcm = car = read = None
  why: collections.Counter = collections.Counter()
  seen_runs = 0
  for msg in LogReader(paths):
    which = msg.which()
    if which == "carParams":
      car = msg.carParams.carFingerprint
      pcm = next((bytes(f.fwVersion).rstrip(b"\x00").decode(errors="replace") for f in msg.carParams.carFw if str(f.ecu) == "engine"), None)
    elif which == "customReservedRawData0":
      tel = parse(bytes(msg.customReservedRawData0))
      if tel is not None and tel.get("cal_runs", 0) != seen_runs:
        seen_runs = tel["cal_runs"]
        if tel["cal_state"] == CAL_DONE:
          read = {"kind": KINDS.get(tel["read"]), "phase": tel["read_phase"], "lo": tel["cal_lo"], "width": tel["cal_width"], "renew": tel["cal_renew"]}
        else:
          why[CAL_WHY[tel["cal_why"]] if tel["cal_why"] < len(CAL_WHY) else str(tel["cal_why"])] += 1
    elif which == "can":
      for c in msg.can:
        if c.address == CRZ_INFO and c.src == 128 and not c.dat[4] & 0x02:   # a read request: ACC_ACTIVE clear
          requests += 1
          ours.append(round((crz_info_accel(c.dat) + 4) * 31.75))
        elif c.address == CRZ_EVENTS and c.src == 0 and ours:
          value = c.dat[3]
          if value == prev:
            run += 1
          else:
            if followed and run:
              runs[run] += 1
            followed = any(abs(value - o) <= 1 for o in ours)   # it moved to one of ours
            run, prev = 1, value
  if not requests:
    raise SystemExit("no read requests in these logs")
  return {"pcm": pcm, "car": car, "drive": ", ".join(paths), "frame_us": 20000, "requests": requests,
          "echo_runs": {str(k): v for k, v in sorted(runs.items())}, "read": read and read["kind"], "measured": read, "gave_up": dict(why)}


if __name__ == "__main__":
  print(json.dumps(capture(sys.argv[1:]), indent=2))
