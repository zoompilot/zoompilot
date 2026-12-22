"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A car's first drives under the radar race, which decide whether it keeps the race.

The race is openpilot longitudinal's default on whole platforms (opendbc car/mazda values.RACE_PLATFORMS), on any
engine part not known to fail on it. Whether it works on a part nobody has driven shows in its first drives: the
one part it does not work on lost 18 races in 159 km (SHBT, zoomlink e35248afdcdb8f0f), while 17 cars on 13 other
parts lost none in 1,800 km (2026-12-20). The panda's measurement of the PCM's read does not tell them apart: it
gave up on one stop in five on cars that never lost a race, and measured the failing part four times in five.

So the car's own race monitor is the test (Mazda carstate.update_race: the PCM's echo showing the radar's command,
or frozen). A car that loses TRIAL_LOSSES races within its first TRIAL_M under the race is taken off it:

- openpilot disengages on that loss, saying so (raceOff)
- for the rest of the drive the race is off and the car's own cruise is the driver's to set (CarControlSP.raceOff)
- from the next start the car is on the alpha long interface with the radar teardown (long_mode.HOLD_RACE_FAILED,
  the alpha switch on, RADAR_MODE_TEARDOWN): no radar tracks and no radar emergency braking, which is why the
  switch there says so
- zoomlink hears of it ("race_demoted"), so the part can go on the deny list for every car

The trial is over then: a driver who picks the race again under alpha long keeps it, whatever it loses, and the
settings go on saying it failed here. The PCM's own cruise inhibit is not counted: it latches for reasons the race does not cause.
"""
from opendbc.sunnypilot.car.mazda.long_mode import HOLD_PARAM, HOLD_RACE_FAILED, RADAR_MODE_PARAM, RADAR_MODE_TEARDOWN
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.selfdrive.car.race_read import RaceRead
from openpilot.sunnypilot.zoomlink import outbox

STORE_KEY = "MazdaRaceTrial"
TRIAL_M = 100_000          # the trial's length, driven with openpilot holding the speed
TRIAL_LOSSES = 2           # one stray loss does not take a car off the race
RACE_LOSSES = ("radarTaken", "frozen")
LOSS_APART_FRAMES = 500    # 5 s: a loss that flickers on its way out is one loss
SAVE_M = 1000              # the distance is kept every km, so a drive's end loses less than that


class RaceTrial:
  def __init__(self, read: RaceRead) -> None:
    """On the race's read (race_read.py): the same car, engine part and params."""
    self.read = read
    self.off = False           # taken off the race this drive: CarControlSP.raceOff from here on
    self.lost = False          # the monitor's word at the last frame
    self.since_loss = LOSS_APART_FRAMES
    self.m = 0.
    self.losses = 0
    record = read.params.get(STORE_KEY) if read.race else None
    if isinstance(record, dict) and record.get("pcm") == read.pcm:   # another engine's trial is nothing
      self.m, self.losses = float(record.get("m", 0)), int(record.get("losses", 0))
    self.saved = (self.m, self.losses)
    self.over = not read.race or self.m >= TRIAL_M or self.losses >= TRIAL_LOSSES

  def update(self, long_active: bool, v_ego: float, lost_cause: str) -> None:
    """Once per frame as the car's state is read, before it is published."""
    if self.over:
      return
    if long_active:
      self.m += max(v_ego, 0.) * DT_CTRL
    lost = lost_cause in RACE_LOSSES
    self.since_loss = 0 if self.lost else min(self.since_loss + 1, LOSS_APART_FRAMES)
    if lost and not self.lost and self.since_loss >= LOSS_APART_FRAMES:
      self.losses += 1
    self.lost = lost
    self.off = self.losses >= TRIAL_LOSSES
    self.over = self.off or self.m >= TRIAL_M

  def apply(self, CC_SP) -> None:
    """Once per control frame, on the CarControlSP the controller is about to get."""
    if self.off:
      # the car's own cruise from here: nothing to measure or wait for
      CC_SP.raceOff, CC_SP.raceReadNeeded, CC_SP.raceReadMeasure = True, False, False

  def flush(self) -> None:
    """The storing and reporting. On card's params thread: none of it changes what is sent."""
    m, losses = self.m, self.losses
    if losses == self.saved[1] and m - self.saved[0] < SAVE_M and not (self.over and m > self.saved[0]):
      return
    params, read = self.read.params, self.read
    record = {"pcm": read.pcm, "m": round(m), "losses": losses}
    params.put(STORE_KEY, record)
    if losses >= TRIAL_LOSSES > self.saved[1]:
      params.put(HOLD_PARAM, HOLD_RACE_FAILED)
      params.put_bool("AlphaLongitudinalEnabled", True)
      params.put(RADAR_MODE_PARAM, RADAR_MODE_TEARDOWN)
      cloudlog.error(f"race trial: {losses} races lost in {m / 1000:.1f} km, the car goes to the radar teardown ({read.pcm})")
      outbox.report("race_demoted", record | {"radar": read.radar, "car": read.car} | read.build())
    self.saved = (m, losses)
