"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import pytest

from opendbc.car import structs
from openpilot.sunnypilot.selfdrive.car import race_read
from openpilot.sunnypilot.selfdrive.car.race_read import SEED_KEY, SILENT_FRAMES, STORE_KEY, RaceRead, seed_value
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams
from openpilot.sunnypilot.system.race_probe.telemetry import (BASE, DRIVE, GUARD, KEEP, MAGIC, MORE, OPEN, READ, RHYTHM, SHADOW, CAL_DONE as DONE,
                                                             CAL_FAILED as FAILED,
                                                             CAL_NEEDED as NEEDED, CAL_SWEEP as SWEEP, READ_BURST as BURST,
                                                             READ_EVERY as EVERY, READ_NONE as NONE, READ_TIMED as TIMED, SRC_ECHO as ECHO,
                                                             SRC_MEASURED as MEASURED, SRC_SEED as SEED)

PCM = b"PX2G-188K2-H\x00\x00"


def car_params(pcm=PCM):
  CP = structs.CarParams()
  CP.carFingerprint = "MAZDA_CX5_2022"
  fw = structs.CarParams.CarFw()
  fw.ecu, fw.fwVersion = structs.CarParams.Ecu.engine, pcm
  CP.carFw = [fw]
  return CP


def telemetry(state=NEEDED, source=0, kind=BURST, phase=0, lo=0, width=0, seen=0, moves=0, why=0, old=False, runs=None,
              echoes=None, stale=0, sender_at=0):
  base = [0] * 23
  base[11], base[12], base[22] = 20000 * 256, 20001 * 256, kind
  base[5], base[8] = 1000, (1000 - sender_at) & 0xFFFFFFFF   # the radar's frame's start, and 0xFD's
  raw = MAGIC + BASE.pack(*base)
  runs = int(state in (DONE, FAILED)) if runs is None else runs   # measurements ended so far this drive
  if old:
    return raw
  raw += READ.pack(moves, phase, state, source, why, 1, lo, width, 10, 4, seen) + RHYTHM.pack(3, runs, 0)
  return raw if echoes is None else raw + DRIVE.pack(echoes, stale, 2, 300, 400, 460, 5, 600, 3900, 0)


def more(answer=TIMED, pending=0, gaps=(0, 0, 0, 0)):
  """What a firmware that says what each measurement answered appends to telemetry(echoes=...)."""
  return GUARD.pack(0, 0, 0, 0) + KEEP.pack(0, 0, 0, 0) + MORE.pack(*gaps, answer + 1, pending)


class Link:
  def __init__(self, race=True, pcm=PCM, **stored):
    self.params = FakeParams(**stored)
    self.queue: list[bytes] = []
    self.read = RaceRead(car_params(pcm), self.params, race, recv=lambda: self.queue.pop(0) if self.queue else None)

  def step(self, *raw):
    """(the panda wants requests, longitudinal waits) after these telemetry frames."""
    self.queue.extend(raw)
    CC_SP = structs.CarControlSP()
    for _ in range(max(len(raw), 1)):
      self.read.update(CC_SP)
    self.read.flush()   # card's params thread
    return CC_SP.raceReadMeasure, CC_SP.raceReadNeeded


RECORD = {"pcm": "PX2G-188K2-H", "kind": TIMED, "phase": 16113, "lo": 16064, "width": 98, "lag": 4, "seen": True, "drives": 1}
KEPT = {**RECORD, "drives": 3}   # the same read, drive after drive
MEASURED_TEL = {"state": DONE, "source": MEASURED, "kind": TIMED, "phase": 16113, "lo": 16064, "width": 98, "seen": 1}


@pytest.fixture(autouse=True)
def reports(monkeypatch):
  sent = []
  monkeypatch.setattr(race_read.outbox, "report", lambda kind, body: sent.append((kind, body)))
  return sent


def test_a_car_that_does_not_race_waits_for_nothing():
  link = Link(race=False)
  assert link.step() == (False, False)
  assert SEED_KEY not in link.params.values


def test_a_first_drive_waits_until_the_panda_has_measured(reports):
  link = Link()
  assert SEED_KEY not in link.params.values
  assert link.step() == (True, True)                    # before the panda's first word
  assert link.read.state == "waiting"
  assert link.step(telemetry(NEEDED), telemetry(SWEEP)) == (True, True)
  assert link.read.state == "waiting"
  assert link.step(telemetry(**MEASURED_TEL)) == (False, False)
  assert link.read.state == "measured"                  # the wait ended by measuring: the driver is told
  assert link.params.get(STORE_KEY) == RECORD
  kind, body = reports[-1]
  assert kind == "race_read" and body["result"] == "measured" and body["was"] is None
  assert (body["pcm"], body["kind"], body["phase"], body["sender_per"]) == ("PX2G-188K2-H", "timed", 16113, 20000.0)
  # stored and reported once
  link.step(telemetry(**MEASURED_TEL))
  assert len(reports) == 1


def test_with_a_stored_read_only_the_pandas_first_word_is_waited_for():
  link = Link(**{STORE_KEY: KEPT})
  assert link.step() == (True, True)   # longitudinal waits; the driver is not told to
  assert link.read.state == "linking"
  # the panda came up without the seed: this drive has to measure after all
  assert link.step(telemetry(NEEDED)) == (True, True)
  assert link.read.state == "waiting"


def test_a_read_that_has_stayed_put_is_raced_on_and_measured_without_waiting(reports):
  link = Link(**{STORE_KEY: KEPT})
  seed = link.params.get(SEED_KEY)
  assert (seed & 0xFFFF, (seed >> 16) & 0xFF, seed >> 24) == (16113, TIMED, 6)
  # the panda has the seed and still wants to measure: requests, no wait
  assert link.step(telemetry(NEEDED, SEED, TIMED, phase=16113, width=96)) == (True, False)
  assert link.step(telemetry(SWEEP, SEED, TIMED, phase=16113, width=96)) == (True, False)
  assert link.params.get(STORE_KEY) == KEPT
  # this drive's answer replaces it, and says what it replaced: another read, so the next drive waits
  assert link.step(telemetry(DONE, MEASURED, TIMED, phase=11070, lo=11020, width=100, seen=1)) == (False, False)
  assert (link.params.get(STORE_KEY)["phase"], link.params.get(STORE_KEY)["drives"]) == (11070, 1)
  assert link.read.state == "none"                      # nothing waited: nothing to tell
  assert reports[-1][1]["was"] == KEPT and reports[-1][1]["phase"] == 11070


def test_only_the_first_drive_waits_and_drives_with_the_same_read_are_counted(reports):
  store = {}
  for drive in range(1, 4):
    link = Link(**store)
    wait = drive == 1
    source = SEED if drive > 1 else 0
    assert link.step(telemetry(NEEDED, source, TIMED, phase=16113)) == (True, wait), drive
    assert link.read.state == ("waiting" if wait else "none")
    # within 1.5 ms is the same read
    assert link.step(telemetry(DONE, MEASURED, TIMED, phase=16113 + 100 * drive, lo=16064, width=98, seen=1, runs=1)) == (False, False)
    # a second stop that agrees is the same drive still
    link.step(telemetry(DONE, MEASURED, TIMED, phase=16113, lo=16064, width=98, seen=1, runs=2))
    store = {STORE_KEY: link.params.get(STORE_KEY)}
    assert store[STORE_KEY]["drives"] == drive
  # a drive that measures another read starts the count again, and the next still does not wait
  link = Link(**store)
  link.step(telemetry(DONE, MEASURED, BURST, runs=1))
  assert link.params.get(STORE_KEY)["drives"] == 1
  assert Link(**{STORE_KEY: link.params.get(STORE_KEY)}).step(telemetry(NEEDED, SEED, BURST)) == (True, False)


def test_a_read_stored_before_drives_were_counted_is_not_waited_for():
  old = {k: v for k, v in RECORD.items() if k != "drives"}
  assert Link(**{STORE_KEY: old}).step(telemetry(NEEDED, SEED, TIMED, phase=16113)) == (True, False)


def test_a_denso_pcm_is_not_waited_for(reports):
  # by its part number, from its first drive: it checks every frame, there is no read to hold for and none to look for
  for pcm in (b"PX2H-188K2-H\x00", b"PX2D-188K2-H", b"PW8G-188K2-\x00\x00", b"SH32-188K2-B\x00"):
    link = Link(pcm=pcm)
    assert link.params.get(SEED_KEY) == EVERY << 16
    for state in (NEEDED, SWEEP, NEEDED):   # the panda starts one at each stop and gives up on it, never asked for a frame
      assert link.step(telemetry(state, SEED, EVERY)) == (False, False)
    assert link.read.state == "none"
    assert reports == [] and link.params.get(STORE_KEY) is None
    # nor for what an older drive stored
    kept = {"pcm": pcm.rstrip(b"\x00").decode(), "kind": EVERY, "phase": 0, "lo": 7018, "width": 405, "lag": 4, "seen": True, "drives": 1}
    assert Link(pcm=pcm, **{STORE_KEY: kept}).step(telemetry(NEEDED, SEED, EVERY)) == (False, False)


def test_a_pcm_found_to_check_every_frame_is_not_waited_for_again(reports):
  # an unlisted part: its first stop answers with a read, its second with another, which the panda takes for none
  link = Link(pcm=b"PX9Z-188K2-A")
  assert link.step(telemetry(NEEDED)) == (True, True)
  link.step(telemetry(DONE, MEASURED, TIMED, phase=7121, lo=6930, width=382, seen=1, runs=1))
  link.step(telemetry(DONE, MEASURED, EVERY, lo=17065, width=188, seen=1, runs=2, sender_at=7600))
  # kept, and reported with the radar's place
  kept = link.params.get(STORE_KEY)
  assert (kept["kind"], kept["lo"]) == (EVERY, 17065)
  assert (reports[-1][1]["kind"], reports[-1][1]["sender_at"]) == ("every", 7600)
  assert Link(pcm=b"PX9Z-188K2-A", **{STORE_KEY: kept}).step(telemetry(NEEDED, SEED, EVERY)) == (True, False)


def test_a_denso_that_loses_a_race_has_a_read_from_then_on(reports):
  # the part number was wrong about it: the read the echo placed is kept, and the next drive waits to measure
  for store in ({}, {STORE_KEY: {"pcm": "PX2H-188K2-H", "kind": EVERY, "phase": 0, "lo": 7018, "width": 405, "lag": 4, "seen": True, "drives": 1}}):
    link = Link(pcm=b"PX2H-188K2-H", **store)
    link.step(telemetry(NEEDED, SEED, EVERY))
    link.step(telemetry(NEEDED, ECHO, TIMED, phase=16070, moves=1))
    assert link.step(telemetry(NEEDED, ECHO, TIMED, phase=16070, moves=1)) == (True, False)   # measured from here on, this drive too
    kept = link.params.get(STORE_KEY)
    assert (kept["kind"], kept["phase"], kept["drives"]) == (TIMED, 16070, 0)
    assert reports[-1][1]["result"] == "moved"
    nxt = Link(pcm=b"PX2H-188K2-H", **{STORE_KEY: kept})
    assert nxt.params.get(SEED_KEY) & 0xFFFF == 16070
    assert nxt.step(telemetry(NEEDED, SEED, TIMED, phase=16070)) == (True, True)


def test_a_denso_pcm_is_not_held_for_over_what_an_older_drive_stored(reports):
  # a firmware before Every stored each stop's check as a read (tester's PX2H: timed 7121, burst, timed 17159...):
  # the part number says there is no read, and the next drive starts without a hold
  for kind, phase in ((TIMED, 16036), (BURST, 0)):
    stored = {"pcm": "PX2H-188K2-H", "kind": kind, "phase": phase, "lo": phase, "width": 400, "lag": 4, "seen": True, "drives": 1}
    link = Link(pcm=b"PX2H-188K2-H", **{STORE_KEY: stored})
    assert link.params.get(SEED_KEY) == EVERY << 16
    assert link.step(telemetry(NEEDED, SEED, EVERY)) == (False, False)
  # but not once it has lost a race under Every: that read is kept, measured, and the part number is not asked again
  link = Link(pcm=b"PX2H-188K2-H")
  link.step(telemetry(NEEDED, SEED, EVERY))
  link.step(telemetry(NEEDED, ECHO, TIMED, phase=16070, moves=1))
  link = Link(pcm=b"PX2H-188K2-H", **{STORE_KEY: link.params.get(STORE_KEY)})
  assert link.params.get(SEED_KEY) & 0xFFFF == 16070
  link.step(telemetry(NEEDED, SEED, TIMED, phase=16070))
  link.step(telemetry(DONE, MEASURED, TIMED, phase=16070, lo=16020, width=100, seen=1))
  link = Link(pcm=b"PX2H-188K2-H", **{STORE_KEY: link.params.get(STORE_KEY)})
  assert link.params.get(SEED_KEY) & 0xFFFF == 16070


def test_an_answer_the_panda_did_not_take_is_reported_and_the_read_kept(reports):
  # the owner's PX2G, drive 00000200: read at 11.0 ms, one stop answered 9135 with the radar's frame there. The panda
  # keeps its hold where it was (race_cal.h) and says so: the answer goes to zoomlink, the stored read stays
  kept = {**KEPT, "phase": 11051}
  link = Link(**{STORE_KEY: kept, "CurrentRoute": "00000200--62376edc74", "GitCommit": "3b6c53852f0123456789"})
  link.step(telemetry(NEEDED, SEED, TIMED, phase=11051, echoes=0) + more(BURST - 1))
  assert link.step(telemetry(DONE, SEED, TIMED, phase=11051, lo=8973, width=324, seen=1, echoes=0) + more(TIMED, 1)) == (False, False)
  assert link.params.get(STORE_KEY) == kept
  body = reports[-1][1]
  assert (body["result"], body["kind"], body["phase"], body["answer"], body["pending"]) == ("measured", "timed", 11051, "timed", True)
  assert (body["lo"], body["width"], body["was"]) == (8973, 324, kept)
  assert (body["route"], body["git_commit"]) == ("00000200--62376edc74", "3b6c53852f")   # which drive, which build
  # the next stop's answer is the read again: stored, and counted as the same read's next drive
  link.step(telemetry(NEEDED, SEED, TIMED, phase=11051, runs=1, echoes=0) + more(TIMED, 1))
  link.step(telemetry(DONE, MEASURED, TIMED, phase=11121, lo=10844, width=555, seen=1, runs=2, echoes=0) + more(TIMED))
  assert (link.params.get(STORE_KEY)["phase"], link.params.get(STORE_KEY)["drives"]) == (11121, 4)
  assert (reports[-1][1]["answer"], reports[-1][1]["pending"]) == ("timed", False)


def test_a_firmware_that_does_not_say_what_it_answered_reports_none(reports):
  link = Link()
  link.step(telemetry(**MEASURED_TEL))
  assert (reports[-1][1]["answer"], reports[-1][1]["pending"], reports[-1][1]["route"]) == (None, False, None)
  assert link.params.get(STORE_KEY) == RECORD


def test_a_first_drive_starts_from_where_that_part_has_read_on_other_cars(reports):
  # nothing stored, and the first measurement gives up (10 of the fleet's 115 did; a PW67 and a PXM7 with nothing stored
  # then raced on the burst's hold, which is not where they read): the hold is where every measurement of that part
  # has put it. The first drive still waits for its own measurement, and its own answer still decides
  for pcm, phase in ((b"PXFG-188K2-C", 15984), (b"PXM7-188K2-E", 15984), (b"PX2K-188K2-B", 15984), (b"PYKB-188K2-B", 5984)):
    link = Link(pcm=pcm)
    seed = link.params.get(SEED_KEY)
    assert seed is not None and (seed & 0xFFFF, (seed >> 16) & 0xFF) == (phase, TIMED), pcm
    assert link.step(telemetry(NEEDED, SEED, TIMED, phase=phase)) == (True, True)
    assert link.read.state == "waiting"
    assert link.step(telemetry(FAILED, SEED, TIMED, phase=phase, why=3)) == (False, False)
    assert STORE_KEY not in link.params.values      # nothing measured: nothing kept as this car's
  # a part with no such record starts from nothing, as before
  assert SEED_KEY not in Link(pcm=b"PW67-188K2-E").params.values
  # and this car's own stored read comes first
  link = Link(pcm=b"PXFG-188K2-C", **{STORE_KEY: {**RECORD, "pcm": "PXFG-188K2-C", "kind": BURST, "phase": 0}})
  assert link.params.get(SEED_KEY) == BURST << 16


def test_a_pcm_that_reads_anew_at_every_power_up_waits_every_drive(reports):
  # the SHBT-188K2-F read 6.7 ms after 0xFD on one drive and 13.8 on the next: the last drive's read is not handed over,
  # so the drive waits and its first answer is the hold's
  stored = {**RECORD, "pcm": "SHBT-188K2-F", "phase": 6710, "lo": 6506, "width": 409, "drives": 2}
  link = Link(pcm=b"SHBT-188K2-F", **{STORE_KEY: stored})
  assert SEED_KEY not in link.params.values
  assert link.step() == (True, True)
  assert link.read.state == "waiting"
  assert link.step(telemetry(NEEDED)) == (True, True)
  assert link.step(telemetry(DONE, MEASURED, TIMED, phase=13837, lo=13705, width=264, seen=1)) == (False, False)
  assert link.read.state == "measured"
  assert link.params.get(STORE_KEY)["phase"] == 13837   # still kept and reported, for what the last drive found
  assert reports[-1][1]["was"] == stored


def test_the_pcms_on_the_same_code_are_handed_nothing_either():
  for pcm in ("SH07-188K2-W", "SH08-188K2-W"):
    link = Link(pcm=pcm.encode(), **{STORE_KEY: {**RECORD, "pcm": pcm, "phase": 6710, "drives": 2}})
    assert SEED_KEY not in link.params.values


def test_another_pcms_read_is_not_this_cars():
  link = Link(**{STORE_KEY: {**RECORD, "pcm": "PXM7-188K2-E"}, SEED_KEY: 5})
  assert SEED_KEY not in link.params.values
  assert link.step(telemetry(NEEDED)) == (True, True)


def test_the_seed():
  assert seed_value({"kind": BURST, "phase": 0, "width": 1932}) == BURST << 16
  assert seed_value({"kind": NONE, "phase": 11070, "width": 585}) == 11070 | ((NONE | (36 << 8)) << 16)
  assert seed_value({"kind": NONE, "phase": 0, "width": 0}) == NONE << 16
  assert seed_value({"kind": EVERY, "phase": 0}) == EVERY << 16
  assert seed_value({"kind": TIMED, "phase": 19999, "width": 8000}) == 19999 | ((TIMED | (0xFF << 8)) << 16)


def test_a_wide_answer_is_handed_over_as_wide_as_it_was(reports):
  # an open bus behind 0xFD (panda race_open.h): the panda holds for the middle and has to know how far off the read may be
  tel = telemetry(DONE, MEASURED, TIMED, phase=3237, lo=1571, width=3333, seen=1, runs=1)
  link = Link()
  link.step(tel)
  stored = link.params.get(STORE_KEY)
  assert (stored["phase"], stored["width"]) == (3237, 3333)
  assert Link(**{STORE_KEY: stored}).params.values[SEED_KEY] == 3237 | ((TIMED | (208 << 8)) << 16)   # 208 x 8 = 1664 us
  # one that only agreed with the closer read in use says nothing of how close that is
  link.step(telemetry(DONE, MEASURED, TIMED, phase=1600, lo=1571, width=3333, seen=1, runs=2))
  stored = link.params.get(STORE_KEY)
  assert (stored["phase"], stored["width"]) == (1600, 600)


def test_a_stored_read_the_race_moved_is_dropped(reports):
  link = Link(**{STORE_KEY: KEPT})
  link.step(telemetry(NEEDED, SEED, TIMED, phase=16113))
  assert link.step(telemetry(NEEDED, ECHO, BURST, moves=1)) == (True, False)   # the echo placed one: nothing waits
  assert STORE_KEY not in link.params.values
  assert reports[-1][1]["result"] == "moved" and reports[-1][1]["was"] == KEPT
  link.step(telemetry(NEEDED, ECHO, BURST, moves=1))
  assert len(reports) == 1


def test_a_measurement_the_panda_gave_up_on_does_not_hold_the_car(reports):
  link = Link()
  assert link.step(telemetry(FAILED, why=1)) == (False, False)
  assert link.read.state == "none"
  assert reports[-1][1]["result"] == "failed" and reports[-1][1]["why"] == "noEcho"
  assert STORE_KEY not in link.params.values
  link.step(telemetry(FAILED, why=1))
  assert len(reports) == 1


def test_a_panda_that_does_not_measure_does_not_hold_the_car():
  assert Link().step(telemetry(old=True)) == (False, False)   # older firmware: the first 80 bytes only
  assert Link().step(telemetry(state=0)) == (False, False)    # a slot with no echo
  link = Link()                                               # no telemetry at all
  for _ in range(SILENT_FRAMES):
    assert link.step() == (True, True)
  assert link.step() == (False, False)


def test_every_stop_is_measured_and_reported_and_only_the_first_is_waited_for(reports):
  link = Link()
  assert link.step(telemetry(SWEEP)) == (True, True)
  assert link.step(telemetry(**MEASURED_TEL)) == (False, False)
  assert link.read.state == "measured"
  # the car drove off: the panda measures again at the next stop, on the read it has
  assert link.step(telemetry(NEEDED, MEASURED, TIMED, phase=16113, runs=1)) == (True, False)
  assert link.step(telemetry(SWEEP, MEASURED, TIMED, phase=16113, runs=1)) == (True, False)
  assert link.step(telemetry(DONE, MEASURED, TIMED, phase=11070, lo=11020, width=100, seen=1, runs=2)) == (False, False)
  link.step(telemetry(DONE, MEASURED, TIMED, phase=11070, lo=11020, width=100, seen=1, runs=2))
  assert [(b["result"], b["phase"], b["run"], b["renew"]) for _, b in reports] == [("measured", 16113, 1, 3), ("measured", 11070, 2, 3)]
  assert reports[1][1]["was"]["phase"] == 16113       # the stop before: the read moved within the drive
  assert link.params.get(STORE_KEY)["phase"] == 11070


def test_a_stop_that_gave_up_is_tried_again_at_the_next_without_holding_the_car(reports):
  link = Link()
  assert link.step(telemetry(FAILED, why=1)) == (False, False)
  assert link.step(telemetry(NEEDED, runs=1)) == (True, False)    # unmeasured still, and not waited for again
  assert link.step(telemetry(**MEASURED_TEL, runs=2)) == (False, False)
  assert [b["result"] for _, b in reports] == ["failed", "measured"]
  assert link.read.state == "none"                                # nothing was waited for when it landed


def test_a_drive_reports_whether_every_echo_was_ours(reports):
  link = Link(RaceRead=dict(RECORD))
  racing = dict(MEASURED_TEL, runs=1)
  link.step(telemetry(**racing, echoes=0))
  assert [body["drive"]["echo_frames"] for _, body in reports] == [0]   # the measurement's report carries the counts
  for n in range(race_read.DRIVE_EVERY // 100):
    link.step(*[telemetry(**racing, echoes=n * 50 + 50)] * 100)
  drive = [body for kind, body in reports if kind == "race_drive"]
  assert len(drive) == 1
  assert (drive[0]["pcm"], drive[0]["kind"], drive[0]["echo_stale"], drive[0]["hold_slips"]) == ("PX2G-188K2-H", "timed", 0, 2)
  assert drive[0]["echo_frames"] > 0 and drive[0]["gap_max"] == 460
  # an echo that was not ours is not kept for five minutes
  for _ in range(race_read.DRIVE_SOON // 100):
    link.step(*[telemetry(**racing, echoes=20000, stale=3)] * 100)
  drive = [body for kind, body in reports if kind == "race_drive"]
  assert [d["echo_stale"] for d in drive] == [0, 3]


def test_a_drive_reports_the_guard_and_the_kept_frames_when_the_firmware_counts_them(reports):
  link = Link(RaceRead=dict(RECORD))
  racing = dict(MEASURED_TEL, runs=1)
  tail = GUARD.pack(1, 0, 2, 3) + KEEP.pack(40, 2, 0, 7)
  for n in range(race_read.DRIVE_EVERY // 100 + 1):
    link.step(*[telemetry(**racing, echoes=n * 50 + 50) + tail] * 100)
  drive = [body for kind, body in reports if kind == "race_drive"]
  assert drive and (drive[-1]["guard_skips"], drive[-1]["keep_waits"], drive[-1]["keep_late"], drive[-1]["keep_yields"]) == (1, 40, 2, 7)


def test_a_drive_reports_how_far_behind_the_radars_frame_ours_ended(reports):
  # what the hold's reach (hold_gap_us) has to cover on this car: cycles no hold ran in, and those with ours over 1 ms,
  # 2 ms and the reach behind
  link = Link(RaceRead=dict(RECORD))
  racing = dict(MEASURED_TEL, runs=1)
  for n in range(race_read.DRIVE_EVERY // 100 + 1):
    link.step(*[telemetry(**racing, echoes=n * 50 + 50) + more(gaps=(12000, 40, 5, 1))] * 100)
  drive = [body for kind, body in reports if kind == "race_drive"]
  assert drive and (drive[-1]["gap_free"], drive[-1]["gap_1ms"], drive[-1]["gap_2ms"], drive[-1]["gap_over"]) == (12000, 40, 5, 1)


def test_a_drive_reports_how_long_the_dash_leads_copy_trailed_the_radars_frame(reports):
  # each cycle the radar's CRZ_CTRL is the newest on the bus until the panda's copy has left it: copies sent, the us
  # summed, those over 1 and 2 ms, the longest, and the ones that never went. A firmware without the counts reports none.
  link = Link(RaceRead=dict(RECORD))
  racing = dict(MEASURED_TEL, runs=1)
  for n in range(race_read.DRIVE_EVERY // 100 + 1):
    link.step(*[telemetry(**racing, echoes=n * 50 + 50) + more() + SHADOW.pack(1837, 830000, 60, 4, 2700, 1)] * 100)
  drive = [body for kind, body in reports if kind == "race_drive"]
  assert drive and [drive[-1][k] for k in ("shadow_sent", "shadow_us", "shadow_1ms", "shadow_2ms", "shadow_max", "shadow_lost")] == \
    [1837, 830000, 60, 4, 2700, 1]
  reports.clear()
  link = Link(RaceRead=dict(RECORD))
  for n in range(race_read.DRIVE_EVERY // 100 + 1):
    link.step(*[telemetry(**racing, echoes=n * 50 + 50) + more()] * 100)
  assert all("shadow_sent" not in body for kind, body in reports if kind == "race_drive")


def test_the_drive_reports_whether_the_bus_is_open_behind_0xfd(reports):
  racing = dict(MEASURED_TEL, runs=1)
  shadow = SHADOW.pack(1837, 830000, 60, 4, 2700, 1)
  for sends, reported in ((OPEN.pack(0x80 | 38), 0x80 | 38), (OPEN.pack(0), 0), (b"", None)):   # the last: a firmware from before
    reports.clear()
    link = Link(RaceRead=dict(RECORD))
    for n in range(race_read.DRIVE_EVERY // 100 + 1):
      link.step(*[telemetry(**racing, echoes=n * 50 + 50) + more() + shadow + sends] * 100)
    drive = [body for kind, body in reports if kind == "race_drive"]
    assert drive and drive[-1].get("bus_open") == reported and drive[-1]["shadow_lost"] == 1


def test_a_firmware_that_counts_nothing_reports_no_drive(reports):
  link = Link(RaceRead=dict(RECORD))
  link.step(*[telemetry(**MEASURED_TEL, runs=1)] * (race_read.DRIVE_EVERY + 10))
  assert [kind for kind, _ in reports if kind == "race_drive"] == []
