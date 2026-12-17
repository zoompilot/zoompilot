"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Where the PCM reads the radar's frame, kept between drives (the radar race; panda board/drivers/race_cal.h).

The panda times its bus hold to the PCM's read. It measures the read itself, on the frames a stopped car's
radar sends with its cruise off, which takes a few seconds and needs openpilot to ask (CarControlSP.raceReadMeasure).
The PCM may place its read anew at power-up, so every drive measures. This is card's side of that:

- a measured read is stored against the PCM's part number, sent to zoomlink, and handed to the panda at the start
  of the next drive (RaceReadSeed, which pandad sends with the safety mode) to race on until that drive has measured
- a car with nothing stored has nothing to race on: openpilot longitudinal waits for the measurement and the radar
  keeps the car (CarControlSP.raceReadNeeded). That is a car's first drive with the race.
- a stored read the race then had to move is dropped, so the next drive waits again

It fails open. A panda that does not report the measurement (older firmware, no telemetry) or that gave up on it
races as it did before, on the burst's hold and the echo's backstop (panda race_read.h).
"""
import collections

from openpilot.cereal import messaging
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.system.race_probe.telemetry import (CAL_DONE, CAL_FAILED, CAL_NEEDED, CAL_SWEEP, CAL_WHY, DRIVE_FIELDS, READ_BURST,
                                                             READ_NONE, READ_TIMED, SRC_MEASURED, SRC_NONE, parse)
from openpilot.sunnypilot.zoomlink import outbox

KIND_NAMES = {READ_BURST: "burst", READ_TIMED: "timed", READ_NONE: "none"}
STORE_KEY = "RaceRead"
SEED_KEY = "RaceReadSeed"
SILENT_FRAMES = 500   # 5 s of card's frames without the panda's telemetry: nothing to wait for
# The drive's own answer to "did a radar frame get through": the panda's counts since it took the race up, reported
# with the PCM every DRIVE_EVERY of card's frames raced, within DRIVE_SOON of an echo that was not ours, and with
# every measurement. The last one of a drive is the drive's.
DRIVE_REPORT = ("holds", "hold_hits", "hold_misses", "bus_errors", "read_moves") + DRIVE_FIELDS[:-1]   # less the padding
DRIVE_EVERY = 30000   # 5 min
DRIVE_SOON = 3000     # 30 s


def drive_totals(tel: dict) -> dict | None:
  """The drive's counts; None from a firmware that keeps none."""
  return {k: tel[k] for k in DRIVE_REPORT} if "echo_frames" in tel else None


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


def seed_value(record: dict) -> int:
  """The stored read as request 0xad's two 16-bit values in one int: the phase, then the kind under the half-width / 8."""
  half = min(record["width"] // 16, 0xFF) if record["kind"] == READ_TIMED else 0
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
    if stored is not None:
      params.put(SEED_KEY, seed_value(stored))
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
    return "waiting" if self.needed else "measured" if self.ready else "none"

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
    self.measure = state in (CAL_NEEDED, CAL_SWEEP)   # again at each stop: the panda asks, openpilot sends
    self.resolved = self.resolved or state in (CAL_DONE, CAL_FAILED)
    self.needed = self.measure and tel["cal_source"] == SRC_NONE and not self.resolved
    if self.moves is None:
      self.moves = tel["read_moves"]
    runs = tel.get("cal_runs", int(state in (CAL_DONE, CAL_FAILED)))
    if runs != self.runs and state in (CAL_DONE, CAL_FAILED):
      self.runs = runs
      if state == CAL_FAILED:
        self.results.append(("failed", tel))
      elif tel["cal_source"] == SRC_MEASURED:
        self.ready = self.ready or waited
        self.results.append(("measured", tel))
    if tel["read_moves"] != self.moves:
      self.moves = tel["read_moves"]
      self.results.append(("moved", tel))
    if self.drive.due(self.frames, tel):
      self.results.append(("drive", tel | {"s": self.frames // 100}))

  def flush(self) -> None:
    """The storing and reporting of what handle() saw. On card's params thread: none of it changes what is sent."""
    while self.results:
      result, tel = self.results.popleft()
      body = {"pcm": self.pcm, "radar": self.radar, "car": self.car, "kind": KIND_NAMES.get(tel["read"], tel["read"]),
              "phase": tel["read_phase"]}
      if result == "drive":
        outbox.report("race_drive", body | {"source": tel["cal_source"], "runs": tel["cal_runs"], "s": tel["s"]} | drive_totals(tel))
        continue
      body |= {"result": result, "lo": tel["cal_lo"], "width": tel["cal_width"], "lag": tel["cal_lag"],
              "seen": bool(tel["cal_seen"]), "steps": tel["cal_steps"], "tries": tel["cal_tries"], "why": why_name(tel),
              "sender_per": round(tel["sender_per_q8"] / 256, 1), "beacon_per": round(tel["beacon_per_q8"] / 256, 1),
              "renew": tel.get("cal_renew"), "run": tel.get("cal_runs"), "drive": drive_totals(tel)}
      was = self.stored
      if result == "measured":
        record = {"pcm": self.pcm, "kind": tel["read"], "phase": tel["read_phase"], "lo": tel["cal_lo"], "width": tel["cal_width"],
                  "lag": tel["cal_lag"], "seen": bool(tel["cal_seen"])}
        if self.pcm is not None:
          self.params.put(STORE_KEY, record)
        cloudlog.warning(f"race read: measured {record}")
        # what the last stop or drive measured rides along: whether a PCM keeps its read is the open question
        body["was"] = was
      elif result == "failed":
        cloudlog.error(f"race read: measurement gave up ({why_name(tel)}), racing unmeasured")
      elif was is None:
        continue   # the race moved a read that was never stored: nothing to drop
      else:
        # the race lost to the stored read and moved it: it is not this car's read
        self.params.remove(STORE_KEY)
        cloudlog.error(f"race read: stored read moved by the race, dropped ({was})")
        body["was"] = was
      outbox.report("race_read", body)
