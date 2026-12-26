"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The tire rules, without a window: how a message becomes a TireState, which tire is low, that no
wheel is named before the DIDs are matched, and when the onroad banner shows.
"""
import pytest

from opendbc.sunnypilot.car.mazda.tpms import DIDS, PRESSURE_DIDS, TEMP_DIDS
from openpilot.cereal import messaging
from openpilot.selfdrive.ui.sunnypilot.tires import (
  CAR_COLORS, KPA_TO_PSI, LINE_DRAWING, STALE_S, Status, TireMonitor, TireState, car_color, tire_status, wheel_slots,
)

SET = len(DIDS)

# a made-up order, unlike the DIDs' own, so a test that ignored it would fail
MAPPING = dict(zip(PRESSURE_DIDS + TEMP_DIDS, ("rr", "fl", "rl", "fr", "fl", "fr", "rl", "rr"), strict=True))


def kpa(*psi: float) -> tuple[float, ...]:
  return tuple(p / KPA_TO_PSI for p in psi)


def tpms(psi=(35, 35, 35, 35), temps=(18., 18., 18., 18.), count=SET):
  msg = messaging.new_message('carStateSP').carStateSP
  msg.zoompilot.tpms.pressuresKpa = list(kpa(*psi))
  msg.zoompilot.tpms.tempsC = list(temps)
  msg.zoompilot.tpms.readCount = count
  return lambda: msg.as_reader().zoompilot.tpms


@pytest.mark.parametrize(("psi", "low"), [
  ((35, 35, 35, 35), ()),
  ((29, 29, 29, 29), ()),
  ((28, 29, 29, 29), (0,)),       # at the mark
  ((28, 28, 28, 28), (0, 1, 2, 3)),
  ((36, 36, 35, 31), ()),         # 4 under the lowest of the others
  ((36, 36, 35, 30), (3,)),       # 5 under: a leak, still above the mark
  ((36, 38, 40, 42), ()),         # the drive that matches the wheels
  ((0, 36, 36, 30), ()),          # with a sensor silent nothing is an outlier
  ((0, 36, 36, 27), (3,)),
])
def test_which_tires_are_low(psi, low):
  assert TireState(car_on=True, complete=True, pressures_kpa=kpa(*psi)).low == low


def test_the_mark_agrees_with_the_number_shown():
  # 28.4 shows as 28 and is low, 28.6 shows as 29 and is not
  assert tire_status(kpa(28.4, 30, 30, 30), 0) == Status.LOW
  assert tire_status(kpa(28.6, 30, 30, 30), 0) == Status.OK


def test_nothing_is_low_from_half_a_set():
  m = TireMonitor(None)
  m.update(tpms((20, 0, 0, 0), count=SET - 1), 0.0)
  assert not m.state.complete and m.state.low == ()
  m.update(tpms((20, 35, 35, 35)), 1.0)
  assert m.state.low == (0,)


def test_unmatched_values_name_no_wheel_and_pair_no_temperature():
  m = TireMonitor(None)
  m.update(tpms((36, 36, 28, 35)), 0.0)
  assert not m.state.placed and m.state.temps_c is None
  assert m.state.low == (2,)


def test_a_mapping_puts_each_value_on_its_wheel():
  m = TireMonitor(MAPPING)
  m.update(tpms((41, 42, 43, 44), (1., 2., 3., 4.)), 0.0)
  assert m.state.placed
  assert [round(p * KPA_TO_PSI) for p in m.state.pressures_kpa] == [42, 44, 43, 41]
  assert m.state.temps_c == (1., 2., 3., 4.)


def test_a_mapping_short_of_a_wheel_places_nothing():
  short = {k: v for k, v in MAPPING.items() if k != PRESSURE_DIDS[0]}
  assert wheel_slots(PRESSURE_DIDS, short) is None
  assert wheel_slots(PRESSURE_DIDS, None) is None


def test_age_follows_the_read_count():
  m = TireMonitor(None)
  m.update(tpms(), 100.0)
  m.update(tpms(), 100.0 + STALE_S)
  assert not m.state.stale
  m.update(tpms(), 101.0 + STALE_S)
  assert m.state.stale and m.state.age_s == pytest.approx(STALE_S + 1)
  m.update(tpms(count=SET + 1), 102.0 + STALE_S)
  assert not m.state.stale and m.state.age_s == 0


def test_a_new_drive_starts_empty():
  m = TireMonitor(None)
  m.update(tpms(), 0.0)
  m.update(None, 1.0)
  assert m.state == TireState()
  # a car without the reads leaves the struct at its defaults: empty lists
  m.update(lambda: messaging.new_message('carStateSP').carStateSP.zoompilot.tpms, 2.0)
  assert m.state == TireState(car_on=True)


def test_a_stored_color_that_does_not_exist_falls_back():
  assert [car_color(i) for i in (None, -1, len(CAR_COLORS))] == [0, 0, 0]
  assert car_color(LINE_DRAWING) == LINE_DRAWING
