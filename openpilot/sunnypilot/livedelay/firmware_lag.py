"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The steering delay of the EPS firmware on the car, for lagd. An angle EPS's delay depends on the law its
firmware runs, and one fingerprint covers them all: CarParams.steerActuatorDelay is the longest, and the
car side reports the firmware's own once the EPS has named it (carStateSP.zoompilot.angleEps). lagd then
starts from that delay, and an estimate learnt on one firmware is never restored on another.

The delay a firmware is told with is part of what an estimate was learnt under: the model plans with it,
and the car side can change it for one firmware (the angle EPS's plan lead, param MazdaEpsAnglePlanLead).
So the tag carries it, and an estimate learnt under another delay is not restored: lagd starts again from
the new one. That is also what makes that switch take effect on a car whose estimate is already learnt.
Tags written before the delay was part of them match nothing and are dropped once.

Switched on (param MazdaEpsAngleSpeedLead, off by default, read once here; it needs the plan lead itself,
MazdaEpsAnglePlanLead), the model is told more delay still above a speed, on the firmwares the car side
lists with a plan lead (PLAN_LEAD_HIGH_* below, the swing study's speed band): speed_lead() is what lagd adds
to the delay it publishes (published_and_cached), on top of the estimate or the starting value alike, ramped
in over the last km/h below the band so the plan never steps. It is not part of the tag or of the cached
message, so the estimate and its cache are the same with the band on or off.

A cache from before firmwares were reported carries no tag. Until then every firmware that could steer
ran under the CarParams delay of that time, stored beside the estimate, so a firmware with that delay
keeps it and any other starts afresh (not today's CarParams delay, which follows the firmware table).
A car that never reports a firmware behaves as before: no tag is read or written.
"""
from opendbc.car.mazda.angle import PLAN_LEAD_FIRMWARES, PLAN_LEAD_S
from openpilot.cereal import log
from openpilot.common.swaglog import cloudlog
from openpilot.sunnypilot.livedelay.lag_cache import read_cached_steer_delay, read_firmware_tag

UNTAGGED = "untagged"

# The speed band (drive3_plans SWING_REPORT section 4): above PLAN_LEAD_HIGH_KPH the plan leads by PLAN_LEAD_HIGH_S in
# all, PLAN_LEAD_HIGH_EXTRA_S more than the car side's PLAN_LEAD_S, ramped in over PLAN_LEAD_HIGH_RAMP_KPH below it, on the
# firmwares with a plan lead
PLAN_LEAD_HIGH_S = 0.25
PLAN_LEAD_HIGH_EXTRA_S = PLAN_LEAD_HIGH_S - PLAN_LEAD_S
PLAN_LEAD_HIGH_KPH = 45.
PLAN_LEAD_HIGH_RAMP_KPH = 3.
PLAN_LEAD_HIGH_FIRMWARES = PLAN_LEAD_FIRMWARES


def _switch(params, key: str, default: bool) -> bool:
  """A trial switch, default when the param store does not know the key or holds nothing"""
  try:
    value = params.get(key)
  except Exception:
    return default
  if value is None:
    return default
  return value if isinstance(value, bool) else str(value.decode() if isinstance(value, bytes) else value).strip() not in ("0", "False", "false", "")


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
    self.firmware: tuple[int, int] | None = None
    self.speed_lead_on = _switch(params, "MazdaEpsAnglePlanLead", True) and _switch(params, "MazdaEpsAngleSpeedLead", False)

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
    self.firmware = (int(angle_eps.firmwareBuild), int(angle_eps.firmwareCalId))
    return delay, own

  def speed_lead(self, v_ego: float) -> float:
    """s to add to the published delay at this speed: PLAN_LEAD_HIGH_EXTRA_S from PLAN_LEAD_HIGH_KPH up, linearly less
    over the PLAN_LEAD_HIGH_RAMP_KPH below it (a function of the speed alone: no step, no state), on a firmware the car
    side lists; 0 on any other, before one is known, and switched off (the default)"""
    if not self.speed_lead_on or self.firmware not in PLAN_LEAD_HIGH_FIRMWARES:
      return 0.0
    share = (v_ego * 3.6 - (PLAN_LEAD_HIGH_KPH - PLAN_LEAD_HIGH_RAMP_KPH)) / PLAN_LEAD_HIGH_RAMP_KPH
    return PLAN_LEAD_HIGH_EXTRA_S * min(max(share, 0.0), 1.0)

  @staticmethod
  def published_and_cached(lag_msg, speed_lead: float) -> tuple[bytes, bytes]:
    """lagd's lateralDelay message as published (the lead added to lateralDelay, lag_msg changed in place) and as cached
    (without it): the estimate that is stored and restored never carries the lead"""
    cached = lag_msg.to_bytes()
    if not speed_lead:
      return cached, cached
    # (a second message built from the bytes: one builder is serialised once)
    with log.Event.from_bytes(cached) as m:
      published = m.as_builder()
    published.lateralDelay.lateralDelay += speed_lead
    lag_msg.lateralDelay.lateralDelay += speed_lead
    return published.to_bytes(), cached

  def may_write(self) -> bool:
    """A drive that never saw the firmware does not overwrite an estimate tagged with one"""
    return self.tag is not None or self.stored_tag is None
