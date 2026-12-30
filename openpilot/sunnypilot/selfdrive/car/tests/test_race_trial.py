"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import pytest

from opendbc.car import structs
from opendbc.sunnypilot.car.mazda.long_mode import HOLD_PARAM, HOLD_RACE_FAILED
from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.selfdrive.car import race_trial
from openpilot.sunnypilot.selfdrive.car.race_read import RaceRead
from openpilot.sunnypilot.selfdrive.car.race_trial import LOSS_APART_FRAMES, SAVE_M, STORE_KEY, TRIAL_LOSSES, TRIAL_M, RaceTrial
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams
from openpilot.sunnypilot.selfdrive.car.tests.test_race_read import car_params

PCM = b"PYFB-188K2-J\x00\x00"
PCM_TEXT = "PYFB-188K2-J"
V = 30.   # m/s


class Drive:
  def __init__(self, monkeypatch, race=True, pcm=PCM, params=None, **stored):
    self.params = params if params is not None else FakeParams(**stored)
    self.sent: list = []
    monkeypatch.setattr(race_trial.outbox, "report", lambda kind, body: self.sent.append((kind, body)))
    self.trial = RaceTrial(RaceRead(car_params(pcm), self.params, race, recv=lambda: None))

  def run(self, frames, cause="none", long_active=True, v=V) -> structs.CarControlSP:
    CC_SP = structs.CarControlSP()
    for _ in range(frames):
      CC_SP = structs.CarControlSP(raceReadNeeded=True, raceReadMeasure=True)   # as the read left it
      self.trial.update(long_active, v, cause)
      self.trial.apply(CC_SP)
    self.trial.flush()
    return CC_SP

  def lose(self, cause="radarTaken") -> structs.CarControlSP:
    """One lost race, and the road after it."""
    self.run(30, cause)
    return self.run(LOSS_APART_FRAMES + 1)


@pytest.fixture
def drive(monkeypatch):
  return Drive(monkeypatch)


def test_a_clean_drive_changes_nothing(drive):
  assert not drive.run(6000).raceOff
  assert drive.params.get(STORE_KEY) == {"pcm": PCM_TEXT, "m": round(6000 * V * DT_CTRL), "losses": 0}
  assert drive.sent == [] and HOLD_PARAM not in drive.params.values


def test_one_lost_race_is_kept_and_no_more(drive):
  CC_SP = drive.lose()
  assert not CC_SP.raceOff and CC_SP.raceReadNeeded and CC_SP.raceReadMeasure
  assert drive.params.get(STORE_KEY)["losses"] == 1
  assert drive.sent == [] and HOLD_PARAM not in drive.params.values


@pytest.mark.parametrize("cause", ["radarTaken", "frozen"])
def test_the_second_lost_race_takes_the_car_off_it(drive, cause):
  drive.lose(cause)
  CC_SP = drive.lose(cause)
  # the car's own cruise for the rest of the drive, with nothing left for the panda to measure
  assert CC_SP.raceOff and not CC_SP.raceReadNeeded and not CC_SP.raceReadMeasure
  # and the alpha interface with the radar teardown from the next start
  assert drive.params.get(HOLD_PARAM) == HOLD_RACE_FAILED and drive.params.get_bool("AlphaLongitudinalEnabled")
  assert drive.params.get("MazdaRadarMode") == 0
  assert drive.params.get(STORE_KEY) == {"pcm": PCM_TEXT, "m": round(drive.trial.m), "losses": TRIAL_LOSSES}
  assert [kind for kind, _ in drive.sent] == ["race_demoted"]
  body = drive.sent[0][1]
  assert body["pcm"] == PCM_TEXT and body["losses"] == TRIAL_LOSSES and body["car"] == "MAZDA_CX5_2022" and "route" in body


def test_the_race_stays_off_for_the_drive(drive):
  drive.lose()
  drive.lose()
  assert drive.run(3000).raceOff
  assert drive.run(30, "radarTaken").raceOff
  assert len(drive.sent) == 1   # said once


def test_a_loss_that_flickers_is_one_loss(drive):
  for _ in range(5):
    drive.run(10, "frozen")
    drive.run(20)
  assert drive.trial.losses == 1 and not drive.trial.off


def test_the_pcm_s_own_inhibit_is_not_a_lost_race(drive):
  for _ in range(4):
    assert not drive.lose("inhibit").raceOff
  assert drive.trial.losses == 0


def test_the_trial_is_distance_under_openpilot_longitudinal(drive):
  drive.run(1000, long_active=False)   # the driver's foot, or the radar's own cruise
  assert drive.trial.m == 0
  drive.run(1000)
  assert drive.trial.m == pytest.approx(1000 * V * DT_CTRL)


def test_the_distance_is_kept_every_km(drive):
  frames = int(SAVE_M / (V * DT_CTRL))
  drive.run(frames - 10)
  assert drive.params.get(STORE_KEY) is None
  drive.run(20)
  assert drive.params.get(STORE_KEY)["m"] >= SAVE_M


def test_a_settled_car_keeps_the_race_whatever_it_loses(monkeypatch):
  drive = Drive(monkeypatch, **{STORE_KEY: {"pcm": PCM_TEXT, "m": TRIAL_M, "losses": 1}})
  for _ in range(3):
    assert not drive.lose().raceOff
  assert drive.sent == [] and HOLD_PARAM not in drive.params.values


def test_the_trial_carries_over_drives(monkeypatch):
  first = Drive(monkeypatch)
  first.lose()
  second = Drive(monkeypatch, params=first.params)
  # the distance since the last km kept goes with the drive
  assert second.trial.losses == 1 and 0 < second.trial.m <= first.trial.m and first.trial.m - second.trial.m < SAVE_M
  assert second.lose().raceOff


def test_another_engine_starts_over(monkeypatch):
  drive = Drive(monkeypatch, **{STORE_KEY: {"pcm": "PX2G-188K2-H", "m": 5000, "losses": 1}})
  assert drive.trial.losses == 0 and drive.trial.m == 0
  assert not drive.lose().raceOff


def test_picking_the_race_again_is_the_driver_s_call(monkeypatch):
  first = Drive(monkeypatch)
  first.lose()
  first.lose()
  # the driver picks Radar Active under alpha long: the race runs, and the trial is over
  first.params.put("MazdaRadarMode", 1)
  again = Drive(monkeypatch, params=first.params)
  for _ in range(3):
    assert not again.lose().raceOff
  assert first.params.get("MazdaRadarMode") == 1 and again.sent == []
  assert first.params.get(HOLD_PARAM) == HOLD_RACE_FAILED   # the settings go on saying it failed here


def test_nothing_without_the_race(monkeypatch):
  drive = Drive(monkeypatch, race=False)
  for _ in range(3):
    assert not drive.lose().raceOff
  assert STORE_KEY not in drive.params.values and drive.sent == []
