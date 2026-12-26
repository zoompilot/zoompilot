"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the tire readout knows, apart from any drawing: the pressures the car published
(CarStateZP.tpms), which tire is low, and the car picture the owner chose. The settings pages
(tire_card.py) and the onroad alert (onroad/tire_alert.py) both read the TireMonitor in ui_state.

The module's values come in DID order. Until opendbc's DID_TO_WHEEL says which wheel each one
reads, nothing here names a wheel: `wheels` is None and the readout shows the four numbers unplaced.
"""
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from opendbc.car.vin import is_valid_vin
from opendbc.sunnypilot.car.mazda.tpms import DID_TO_WHEEL, DIDS, PRESSURE_DIDS, SLOTS, TEMP_DIDS

KPA_TO_PSI = 0.145037738
# 20% under the 35 psi of the CX-5 2022's 19 in placard, for the 17 in cars' 34 too
LOW_PSI = 28
# or this far under the lowest of the other three: a leak shows here before it reaches LOW_PSI
OUTLIER_PSI = 5
# the poller asks for the whole set every 30 s, so three sets have gone unanswered
STALE_S = 90.0

WHEELS = ("fl", "fr", "rl", "rr")


class Status(StrEnum):
  NONE = "none"  # no reading
  OK = "ok"
  LOW = "low"


@dataclass(frozen=True)
class CarColor:
  name: str
  asset: str
  swatch: tuple[int, int, int]


# The param TireCarColor is an index into this list, so only ever add to its end. The first is the
# default: the car cannot tell its paint, the VIN does not carry it. The 2022's eight colors, then the
# line drawing.
CAR_COLORS = (
  CarColor("Machine Gray", "machine_gray", (92, 96, 103)),
  CarColor("Soul Red", "soul_red", (184, 24, 36)),
  CarColor("Polymetal Gray", "polymetal_gray", (118, 131, 142)),
  CarColor("Sonic Silver", "sonic_silver", (178, 183, 189)),
  CarColor("Snowflake White", "snowflake_white", (240, 241, 243)),
  CarColor("Jet Black", "jet_black", (24, 25, 29)),
  CarColor("Deep Crystal Blue", "deep_crystal_blue", (34, 62, 112)),
  CarColor("Eternal Blue", "eternal_blue", (42, 112, 176)),
  CarColor("Line drawing", "line", (0, 0, 0)),
)
LINE_DRAWING = len(CAR_COLORS) - 1


def car_color(index: int | None) -> int:
  """A stored index as one that exists: a backup from a later version may hold one that does not."""
  return index if index is not None and 0 <= index < len(CAR_COLORS) else 0


def wheel_slots(dids: tuple[int, ...], mapping: dict[int, str] | None) -> tuple[int, ...] | None:
  """The slot that holds each of WHEELS, or None unless the mapping places all four."""
  by_wheel = {(mapping or {}).get(did): slot for slot, did in enumerate(dids)}
  return tuple(by_wheel[w] for w in WHEELS) if all(w in by_wheel for w in WHEELS) else None


@dataclass(frozen=True)
class TireState:
  """The four tires, in WHEELS order when `placed`, else in the module's own order."""
  car_on: bool = False
  complete: bool = False  # every value has been asked for at least once this drive
  placed: bool = False
  pressures_kpa: tuple[float, ...] = (0.0,) * SLOTS
  temps_c: tuple[float, ...] | None = None  # None while it is not known which tire each belongs to
  age_s: float = 0.0  # since the last reply

  @property
  def stale(self) -> bool:
    return self.car_on and self.complete and self.age_s > STALE_S

  @property
  def statuses(self) -> tuple[Status, ...]:
    return tuple(tire_status(self.pressures_kpa, i) for i in range(SLOTS))

  @property
  def low(self) -> tuple[int, ...]:
    # not from half a set: the other three decide whether one is an outlier
    return tuple(i for i, s in enumerate(self.statuses) if s == Status.LOW) if self.complete else ()

  @property
  def reading(self) -> tuple[int, ...]:
    return tuple(i for i, kpa in enumerate(self.pressures_kpa) if kpa > 0)


def psi(kpa: float) -> int:
  """As shown. The rule below works on these, so a tire is never marked at odds with its number."""
  return round(kpa * KPA_TO_PSI)


def tire_status(pressures_kpa: tuple[float, ...], i: int) -> Status:
  if pressures_kpa[i] <= 0:
    return Status.NONE
  mine = psi(pressures_kpa[i])
  others = [psi(p) for j, p in enumerate(pressures_kpa) if j != i and p > 0]
  outlier = len(others) == SLOTS - 1 and mine <= min(others) - OUTLIER_PSI
  return Status.LOW if mine <= LOW_PSI or outlier else Status.OK


class TireMonitor:
  """The TireState for this frame, from carStateSP."""

  def __init__(self, mapping: dict[int, str] | None = DID_TO_WHEEL):
    self.state = TireState()
    self._pressure_slots = wheel_slots(PRESSURE_DIDS, mapping)
    self._temp_slots = wheel_slots(TEMP_DIDS, mapping)
    self._read_count = 0
    self._read_at = 0.0

  def update(self, tpms: Callable[[], object] | None, now: float) -> None:
    """tpms gives this drive's CarStateZP.tpms, and is None while the car is off or has not sent one."""
    if tpms is None:
      self._read_count = 0
      self.state = TireState()
      return

    t = tpms()
    if t.readCount != self._read_count:
      self._read_count, self._read_at = t.readCount, now
    pressures, temps = tuple(t.pressuresKpa), tuple(t.tempsC)
    if self._read_count == 0 or len(pressures) != SLOTS or len(temps) != SLOTS:
      self.state = TireState(car_on=True)
      return

    place = self._pressure_slots or tuple(range(SLOTS))
    self.state = TireState(
      car_on=True,
      complete=self._read_count >= len(DIDS),
      placed=self._pressure_slots is not None,
      pressures_kpa=tuple(pressures[s] for s in place),
      temps_c=tuple(temps[s] for s in self._temp_slots) if self._pressure_slots and self._temp_slots else None,
      age_s=now - self._read_at,
    )


def sensor_car(CP) -> str:
  """Which car TireSensorsCar remembers: its VIN, or the platform when the VIN could not be read."""
  if CP is None:
    return ""
  return CP.carVin if is_valid_vin(CP.carVin) else str(CP.carFingerprint)
