"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The steering delay of the EPS firmware on the car, for lagd. An angle EPS's delay depends on the law its
firmware runs, and one fingerprint covers them all: CarParams.steerActuatorDelay is the longest, and the
car side reports the firmware's own once the EPS has named it (carStateSP.zoompilot.angleEps). lagd then
starts from that delay, and an estimate learnt on one firmware is never restored on another.

The delay a firmware is told with is part of what an estimate was learnt under: the model plans with it.
So the tag carries it, and an estimate learnt under another delay is not restored: lagd starts again from
the new one. That is also what makes a new delay for the same firmware take effect on a car whose estimate
is already learnt. Tags written before the delay was part of them match nothing and are dropped once.

A cache from before firmwares were reported carries no tag. Until then every firmware that could steer
ran under the CarParams delay of that time, stored beside the estimate, so a firmware with that delay
keeps it and any other starts afresh (not today's CarParams delay, which follows the firmware table).
A car that never reports a firmware behaves as before: no tag is read or written.
"""
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.livedelay.lag_cache import read_cached_steer_delay, read_firmware_tag

UNTAGGED = "untagged"


def firmware_tag(build: int, cal_id: int, delay: float) -> str:
  return f"{build:02x}:{cal_id:04x}:{round(delay * 1000)}"


class FirmwareLag:
  def __init__(self, params, CP, restored: bool):
    """restored: lagd started from a cached estimate"""
    self.default_delay = CP.steerActuatorDelay
    self.stored_tag = read_firmware_tag(params, CP)
    self.cached_delay = read_cached_steer_delay(params, CP) if restored else None
    # whose estimate the learner holds: a firmware's tag, UNTAGGED, or None for a fresh start
    self.owner: str | None = (self.stored_tag or UNTAGGED) if restored else None
    self.tag: str | None = None
    self.delay: float | None = None

  def update(self, angle_eps) -> tuple[float, bool] | None:
    """On a firmware not seen before in this drive: its delay, and whether the learner's estimate is its own.
    None otherwise, and while the delay is unknown (lagd stays on the CarParams delay, the longest)"""
    delay = float(angle_eps.steerActuatorDelay)
    if delay <= 0.0:
      return None
    tag = firmware_tag(angle_eps.firmwareBuild, angle_eps.firmwareCalId, delay)
    if tag == self.tag:
      return None
    if self.owner == UNTAGGED:
      own = self.cached_delay is not None and abs(delay - self.cached_delay) < 1e-3
    else:
      own = self.owner == tag or (self.owner is None and abs(delay - self.default_delay) < 1e-3)
    cloudlog.event("lagd firmware", firmware=tag, steer_actuator_delay=delay, car_params_delay=self.default_delay,
                   estimate_from=self.owner, kept=own)
    self.tag, self.delay, self.owner = tag, delay, tag
    return delay, own

  def may_write(self) -> bool:
    """A drive that never saw the firmware does not overwrite an estimate tagged with one"""
    return self.tag is not None or self.stored_tag is None
