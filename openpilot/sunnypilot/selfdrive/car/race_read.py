"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Where the PCM reads the radar's frame, kept between drives (the radar race; panda board/drivers/race_cal.h).

The panda times its bus hold to the PCM's read. It measures the read itself, on the frames a stopped car's
radar sends with its cruise off, which takes a few seconds and needs openpilot to ask (CarControlSP.raceReadMeasure).
The PCM may place its read anew at power-up, so every drive measures. This is card's side of that:

- the read the panda's hold is on after a measurement is stored against the PCM's part number, sent to zoomlink, and
  handed to the panda at the start of the next drive (RaceReadSeed, which pandad sends with the safety mode). The panda
  does not take every answer (race_cal.h: one on none of the PCM's known reads waits for a second like it): such an
  answer is reported and nothing is stored
- a stored read is raced on before the drive has measured it: every PCM seen keeps its read from drive to drive
  (fleet, 2026-12-17), each stop measures it again, and the race moves a hold that is wrong (race_read.h).
  With nothing stored openpilot longitudinal waits for the drive's first measurement and the radar keeps the car
  (CarControlSP.raceReadNeeded): a few seconds at the first stop, which is the parked start.
- a PCM that checks every frame it finds has no read to wait for (READ_EVERY, panda race_cal.h): the Denso ones,
  by part number or as the panda found it out. The part number counts for more than a read an older drive stored
  (firmware before Every kept each stop's check as one), until the car loses a race under it. Until then a listed part
  is not measured either: there is no read to find, and an answer that looks like one only puts holds on the bus (ten
  PX2H and PW8G drives in the fleet by 2026-12-21)
- a stored read the race then had to move is dropped, so the next drive waits again

- a part every measurement in the fleet has put at one read starts a car's first drive from there (PART_READS): the
  drive still waits for its own measurement, but one that gives up leaves the hold where that part reads, not on the burst
- a part whose read moves at every power-up (FRESH_PCMS) is handed nothing: each drive waits for its own measurement

It fails open. A panda that does not report the measurement (older firmware, no telemetry) or that gave up on it
races as it did before, on the burst's hold and the echo's backstop (panda race_read.h).
"""
import collections

from openpilot.cereal import messaging
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.system.race_probe.telemetry import (CAL_DONE, CAL_FAILED, CAL_NEEDED, CAL_SWEEP, CAL_WHY, DRIVE_FIELDS, FEW_FIELDS, GAP_FIELDS,
                                                              GUARD_FIELDS, KEEP_FIELDS, OPEN_FIELDS, READ_BURST, READ_EVERY, READ_NONE,
                                                              READ_TIMED, SHADOW_FIELDS, SRC_NONE, parse)
from openpilot.sunnypilot.zoomlink import outbox

KIND_NAMES = {READ_BURST: "burst", READ_TIMED: "timed", READ_NONE: "none", READ_EVERY: "every"}
# Denso PCMs: CRZ_INFO is unpacked every 5 ms and the radar's frame dropped as a repeat of ours (PW8G and PX2H
# firmware, mazda_re reports/race_vs_pcm_PW8G.md). On the cars: PX2D with no hold, no echo lost over a full turn
# of the radar; PX2H, the measurement's answer walking with the radar and no echo lost (zoomlink, 2026-12-17). SH32, two
# race tests with no hold and no echo lost over a full turn each, and three drives with no hold, 56,465 echoes and none
# lost (2026-12-21): it checks every 10 ms, and came out Every on some stops and timed on others.
EVERY_PCMS = ("PX2H-188K2", "PX2D-188K2", "PW8G-188K2", "SH32-188K2")
# Where each of these parts has read on every measurement of it in the fleet (zoomlink race_read reports, 2026-12-18:
# PXFG-C 24 of 24 and PXFG-B 9 of 9 at 15.4-16.1 ms after 0xFD, PXM7-E 8 of 8, PX2K-B 2 of 2; PYKB-B 12 of 12 at
# 5.6-6.1 ms), as the PCM's read slot there (opendbc MAZDA_RACE_READS_US: 4.016 and 14.016 ms before 0xFD). One car
# each, so it is a first drive's starting point and no more: never stored, and not raced on before that drive has
# measured (drives 0). A PX2G places its read anew at power-up (burst on 17 measurements, 9 ms before 0xFD on 4), and
# the burst is where any part starts anyway.
PART_READS = {"PXFG-188K2": 15984, "PXM7-188K2": 15984, "PX2K-188K2": 15984, "PYKB-188K2": 5984}
# Parts that place their read anew at every power-up, on any whole ms against 0xFD and none of the slot's reads
# (SHBT-188K2-F, the SH07-188K2-W code, which SH08-188K2-W shares: mazda_re modules/pcm/race_vs_pcm_SHBT.md; 6.7 ms
# after 0xFD on one drive, 13.8 on the next). A stored read is not this drive's, and handed over it holds back the
# drive's own until a second stop.
FRESH_PCMS = ("SHBT-188K2", "SH07-188K2", "SH08-188K2")
PART_WIDTH = 600      # held for as widely as a seed may be
SAME_US = 1500        # two timed reads this close count as one read measured again (drives in a row, for the report)
PERIOD_US = 20000     # the radar's frame
STORE_KEY = "RaceRead"
SEED_KEY = "RaceReadSeed"
SILENT_FRAMES = 500   # 5 s of card's frames without the panda's telemetry: nothing to wait for
# The drive's own answer to "did a radar frame get through": the panda's counts since it took the race up, reported
# with the PCM every DRIVE_EVERY of card's frames raced, within DRIVE_SOON of an echo that was not ours, and with
# every measurement. The last one of a drive is the drive's.
DRIVE_REPORT = ("holds", "hold_hits", "hold_misses", "bus_errors", "read_moves", "read_over") + DRIVE_FIELDS + GUARD_FIELDS + KEEP_FIELDS + GAP_FIELDS + \
               SHADOW_FIELDS + OPEN_FIELDS + FEW_FIELDS
DRIVE_EVERY = 30000   # 5 min
DRIVE_SOON = 3000     # 30 s


def drive_totals(tel: dict) -> dict | None:
  """The drive's counts; None from a firmware that keeps none."""
  return {k: tel[k] for k in DRIVE_REPORT if k in tel} if "echo_frames" in tel else None


class RaceDrive:
  """When a drive's counts are due a report."""

  def __init__(self) -> None:
    self.frame = self.echoes = self.stale = 0   # at the last report

  def due(self, frame: int, tel: dict) -> bool:
    if "echo_frames" not in tel or tel["echo_frames"] == self.echoes:
      return False   # nothing counted, or nothing raced since
    if frame - self.frame < (DRIVE_SOON if tel["echo_stale"] != self.stale else DRIVE_EVERY):
      return False
    self.frame, self.echoes, self.stale = frame, tel["echo_frames"], tel["echo_stale"]
    return True


def same_read(a: dict, b: dict) -> bool:
  if a["kind"] != b["kind"]:
    return False
  apart = (a["phase"] - b["phase"]) % PERIOD_US
  return a["kind"] != READ_TIMED or min(apart, PERIOD_US - apart) <= SAME_US


def seed_value(record: dict) -> int:
  """The stored read as request 0xad's two 16-bit values in one int: the phase, then the kind under the half-width / 8."""
  # None has a place too: the one the measurement could not look at, held for in case a read is there
  half = min(record.get("width", 0) // 16, 0xFF) if record["kind"] in (READ_TIMED, READ_NONE) else 0
  return (record["phase"] & 0xFFFF) | ((record["kind"] | (half << 8)) << 16)


def why_name(tel: dict) -> str:
  return CAL_WHY[tel["cal_why"]] if tel["cal_why"] < len(CAL_WHY) else str(tel["cal_why"])


def fw_text(CP, ecu: str) -> str | None:
  return next((bytes(f.fwVersion).rstrip(b"\x00").decode(errors="replace") for f in CP.carFw if str(f.ecu) == ecu), None)


class RaceRead:
  def __init__(self, CP, params, race: bool, recv=None) -> None:
    self.params = params
    self.race = race
    self.needed = race      # longitudinal waits: until the panda's first word, then while it has no read
    self.measure = False    # the panda wants openpilot's requests
    self.ready = False      # the wait ended with a measurement
    self.heard = False
    self.frames = 0
    self.resolved = False   # the first measurement ended, or there is none to wait for: no waiting after that
    self.runs = 0           # the panda's measurements this drive (one a stop) already taken in
    self.moves = None       # the panda's count of reads a lost race moved, as first seen
    self.counted = False    # this drive is already in the stored read's count of drives
    self.drive = RaceDrive()
    self.results: collections.deque = collections.deque()   # (what happened, telemetry) for flush(): file work, off the control loop
    self.pcm, self.radar, self.car = fw_text(CP, "engine"), fw_text(CP, "fwdRadar"), CP.carFingerprint
    self.recv = recv        # the panda's newest telemetry, raw, or None
    if not race:
      return
    if self.recv is None:
      sock = messaging.sub_sock("customReservedRawData0", conflate=True)

      def recv():
        msg = messaging.recv_one_or_none(sock)
        return bytes(msg.customReservedRawData0) if msg is not None and msg.which() == "customReservedRawData0" else None
      self.recv = recv
    stored = self.stored
    # by its part number, whatever read an older drive stored, unless the car has lost a race under Every
    self.listed = self.pcm is not None and self.pcm.startswith(EVERY_PCMS) and not (stored or {}).get("lost")
    if self.listed:
      seed = {"kind": READ_EVERY, "phase": 0}
    elif self.pcm is None or self.pcm.startswith(FRESH_PCMS):
      seed = None
    else:
      phase = next((at for part, at in PART_READS.items() if self.pcm.startswith(part)), None)
      seed = stored or (None if phase is None else {"kind": READ_TIMED, "phase": phase, "width": PART_WIDTH, "drives": 0})
    # raced on before this drive has measured: any read but one kept from a lost race (drives 0)
    self.trusted = seed is not None and seed.get("drives", 1) > 0
    if seed is not None:
      params.put(SEED_KEY, seed_value(seed))
    else:
      params.remove(SEED_KEY)

  @property
  def stored(self) -> dict | None:
    """This PCM's read as last measured; another PCM's is nothing."""
    record = self.params.get(STORE_KEY)
    return record if isinstance(record, dict) and self.pcm is not None and record.get("pcm") == self.pcm else None

  @property
  def state(self) -> str:
    """CarStateZP.raceRead: the driver's view."""
    if not self.needed:
      return "measured" if self.ready else "none"
    return "linking" if self.trusted and not self.heard else "waiting"

  def update(self, CC_SP) -> None:
    """Once per control frame, on the CarControlSP the controller is about to get."""
    if not self.race:
      return
    self.frames += 1
    raw = self.recv()
    if raw is not None:
      self.heard = True
      self.handle(parse(raw))
    elif not self.heard and self.needed and self.frames > SILENT_FRAMES:
      cloudlog.warning("race read: no telemetry from the panda, racing unmeasured")
      self.needed = False
      self.resolved = True
    CC_SP.raceReadMeasure, CC_SP.raceReadNeeded = self.measure or self.needed, self.needed

  def handle(self, tel: dict | None) -> None:
    if tel is None or tel.get("cal_state") not in (CAL_NEEDED, CAL_SWEEP, CAL_DONE, CAL_FAILED):
      self.measure = self.needed = False   # a firmware or a slot that measures nothing
      return
    state = tel["cal_state"]
    waited = self.needed
    # again at each stop: the panda asks, openpilot sends
    self.measure = state in (CAL_NEEDED, CAL_SWEEP) and not self.listed
    self.resolved = self.resolved or state in (CAL_DONE, CAL_FAILED)
    self.needed = self.measure and not self.resolved and (tel["cal_source"] == SRC_NONE or not self.trusted)
    if self.moves is None:
      self.moves = tel["read_moves"]
    runs = tel.get("cal_runs", int(state in (CAL_DONE, CAL_FAILED)))
    if runs != self.runs and state in (CAL_DONE, CAL_FAILED):
      self.runs = runs
      if state == CAL_FAILED:
        self.results.append(("failed", tel))
      else:
        self.ready = self.ready or waited
        self.results.append(("measured", tel))
    if tel["read_moves"] != self.moves:
      self.moves = tel["read_moves"]
      self.results.append(("moved", tel))
    if self.drive.due(self.frames, tel):
      self.results.append(("drive", tel | {"s": self.frames // 100}))

  def record(self, tel: dict, **rest) -> dict:
    """The read as it is kept for the car's next drives."""
    return {"pcm": self.pcm, "kind": tel["read"], "phase": tel["read_phase"], "lag": tel["cal_lag"]} | rest

  def build(self) -> dict:
    """Which drive and which software a report is from: a read that moves is a car's, or a build's."""
    commit = self.params.get("GitCommit")
    return {"route": self.params.get("CurrentRoute"), "git_commit": commit[:10] if isinstance(commit, str) else None}

  def flush(self) -> None:
    """The storing and reporting of what handle() saw. On card's params thread: none of it changes what is sent."""
    while self.results:
      result, tel = self.results.popleft()
      body = {"pcm": self.pcm, "radar": self.radar, "car": self.car, "kind": KIND_NAMES.get(tel["read"], tel["read"]),
              "phase": tel["read_phase"]} | self.build()
      if result == "drive":
        outbox.report("race_drive", body | {"source": tel["cal_source"], "runs": tel["cal_runs"], "s": tel["s"]} | drive_totals(tel))
        continue
      body |= {"result": result, "lo": tel["cal_lo"], "width": tel["cal_width"], "lag": tel["cal_lag"],
              "seen": bool(tel["cal_seen"]), "steps": tel["cal_steps"], "tries": tel["cal_tries"], "why": why_name(tel),
              "sender_per": round(tel["sender_per_q8"] / 256, 1), "beacon_per": round(tel["beacon_per_q8"] / 256, 1),
              "renew": tel.get("cal_renew"), "run": tel.get("cal_runs"), "drive": drive_totals(tel),
              # what this measurement answered (lo, width), where kind and phase are the read the hold is on: the panda
              # does not take an answer on none of the PCM's reads until the next agrees
              "answer": KIND_NAMES.get(tel.get("cal_answer", 0) - 1), "pending": bool(tel.get("cal_pending")),
              # where the radar's frame started against 0xFD: an answer just ahead of its next one may be a check, not a read
              "sender_at": ((tel["sender_start"] - tel["beacon_start"]) & 0xFFFFFFFF) % PERIOD_US}
      was = self.stored
      if result == "measured" and body["pending"]:
        cloudlog.warning(f"race read: an answer the panda did not take ({body['answer']} at {tel['cal_lo']} + {tel['cal_width']}), read kept")
        body["was"] = was
      elif result == "measured":
        width = tel["cal_width"]
        if tel["read"] == READ_TIMED and width > PART_WIDTH and tel["read_phase"] != (tel["cal_lo"] + width // 2) % PERIOD_US:
          width = PART_WIDTH   # these bounds only agreed with the read in use, which closer ones placed (panda race_cal_give)
        record = self.record(tel, lo=tel["cal_lo"], width=width, seen=bool(tel["cal_seen"]))
        if (was or {}).get("lost"):
          record["lost"] = True   # once a race was lost under Every, the part number is not asked again
        # drives in a row that measured this read, for the report: one more for this drive's first, one again for another read
        record["drives"] = 1 if was is None or not same_read(was, record) else was.get("drives", 1) + (not self.counted)
        self.counted = True
        if self.pcm is not None:
          self.params.put(STORE_KEY, record)
        cloudlog.warning(f"race read: measured {record}")
        # what the last stop or drive measured rides along: whether a PCM keeps its read is the open question
        body["was"] = was
      elif result == "failed":
        cloudlog.error(f"race read: measurement gave up ({why_name(tel)}), racing unmeasured")
      elif self.listed or (was is not None and (was["kind"] == READ_EVERY or was.get("lost"))):
        # a race lost on a PCM taken to check every frame: it has a read. That is kept, so the part number or
        # the old answer does not say otherwise at the next start, which waits for a measurement again
        record = self.record(tel, lo=tel["read_phase"], width=0, seen=True, drives=0, lost=True)
        self.params.put(STORE_KEY, record)
        self.listed = False
        cloudlog.error(f"race read: a PCM said to check every frame lost a race, read kept ({record})")
        body["was"] = was
      elif was is None:
        continue   # the race moved a read that was never stored: nothing to drop
      else:
        # the race lost to the stored read and moved it: it is not this car's read
        self.params.remove(STORE_KEY)
        cloudlog.error(f"race read: stored read moved by the race, dropped ({was})")
        body["was"] = was
      outbox.report("race_read", body)
