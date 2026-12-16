"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A parked Mazda as its raw main-bus frames show it: engine, gear, speed, MRCC. Shared by raceprobed and epsflashd,
whose pages both close when the car leaves park.
"""
CRZ_INFO, ENGINE_DATA, GEAR, PCM_BEACON = 0x21B, 0x202, 0x228, 0xFD
GEAR_PARK = 1
ENGINE_RUNNING_RPM = 300.0
LIVE_S = 0.5                            # a frame older than this is gone


class Car:
  """What the test needs of the car, from raw frames on the main bus."""

  def __init__(self, live_s: float = LIVE_S):
    self.live_s = live_s
    self.seen: dict[int, float] = {}
    self.rpm = 0.0
    self.speed = 0.0
    self.gear = 0
    self.acc_active = False

  def update(self, t: float, addr: int, dat: bytes) -> None:
    if len(dat) != 8:
      return
    self.seen[addr] = t
    if addr == ENGINE_DATA:
      self.rpm = ((dat[0] << 8) | dat[1]) * 0.25
      self.speed = ((dat[2] << 8) | dat[3]) * 0.01
    elif addr == GEAR:
      self.gear = dat[0] & 0x07
    elif addr == CRZ_INFO:
      self.acc_active = bool((dat[4] >> 1) & 1)

  def live(self, addr: int, now: float) -> bool:
    return now - self.seen.get(addr, -1e9) < self.live_s

  def driving(self, now: float) -> bool:
    """Out of park or rolling: the page closes, so the device goes onroad."""
    return (self.live(GEAR, now) and self.gear != GEAR_PARK) or (self.live(ENGINE_DATA, now) and self.speed > 0.0)

  def blocker(self, now: float) -> str | None:
    """Why the race may not run, or None. The order is the order the driver fixes them in."""
    if not (self.live(PCM_BEACON, now) and self.live(ENGINE_DATA, now)):
      return "ignition"
    if self.rpm < ENGINE_RUNNING_RPM:
      return "engine"
    if not self.live(GEAR, now) or self.gear != GEAR_PARK:
      return "park"
    if self.speed > 0.0:
      return "moving"
    if not self.live(CRZ_INFO, now):
      return "radar"
    if self.acc_active:
      return "mrcc"
    return None
