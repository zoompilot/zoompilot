"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from openpilot.cereal import log, messaging
from opendbc.car import structs
from opendbc.car.mazda.values import MazdaFlags
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.selfdrive.car.car_specific import MAZDA_OWN_CANCEL_FRAMES, CarSpecificEventsSP
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import ET

EventName = log.OnroadEvent.EventName
ButtonType = structs.CarState.ButtonEvent.Type


def _car_events(op_long=True, teardown=False) -> CarSpecificEventsSP:
  CP = structs.CarParams()
  CP.brand = 'mazda'
  CP.openpilotLongitudinalControl = op_long
  CP.flags = MazdaFlags.RADAR_TEARDOWN.value if teardown else 0
  return CarSpecificEventsSP(CP, structs.CarParamsSP())


def _cs(enabled=True, brake=False, available=True, cancel=False) -> structs.CarState:
  cs = structs.CarState()
  cs.cruiseState.enabled = enabled
  cs.cruiseState.available = available
  cs.brakePressed = brake
  if cancel:
    cs.buttonEvents = [structs.CarState.ButtonEvent(pressed=True, type=ButtonType.cancel)]
  return cs


def _run(car_events, frames) -> list[Events]:
  out = []
  for cs in frames:
    events = Events()
    car_events.update(cs, events, messaging.new_message('carStateSP').carStateSP)
    out.append(events)
  return out


class TestMazdaCruiseDropEvent:
  """Under openpilot longitudinal the car leaving cruise by itself gets the immediate-disable
  alert; a drop the driver caused stays the quiet pcmDisable."""

  def test_the_cars_own_drop_alerts(self):
    out = _run(_car_events(), [_cs()] * (MAZDA_OWN_CANCEL_FRAMES + 1) + [_cs(enabled=False)] * 2)
    assert out[-2].has(EventName.cruiseDisabled) and out[-2].contains(ET.IMMEDIATE_DISABLE)
    # the edge only
    assert not out[-1].has(EventName.cruiseDisabled)
    assert not any(e.has(EventName.cruiseDisabled) for e in out[:-2])

  def test_a_driver_caused_drop_does_not(self):
    for cause in ({"brake": True}, {"cancel": True}, {"available": False}):
      steady = [_cs()] * (MAZDA_OWN_CANCEL_FRAMES + 1)
      # the brake or the button lands up to half a second before cruise falls
      out = _run(_car_events(), steady + [_cs(**cause)] + [_cs()] * (MAZDA_OWN_CANCEL_FRAMES - 1) + [_cs(enabled=False)])
      assert not any(e.has(EventName.cruiseDisabled) for e in out), cause

  def test_stock_longitudinal_keeps_upstreams_events(self):
    out = _run(_car_events(op_long=False), [_cs()] * (MAZDA_OWN_CANCEL_FRAMES + 1) + [_cs(enabled=False)])
    assert not any(e.has(EventName.cruiseDisabled) for e in out)

  def test_radar_teardown_keeps_upstreams_events(self):
    out = _run(_car_events(teardown=True), [_cs()] * (MAZDA_OWN_CANCEL_FRAMES + 1) + [_cs(enabled=False)])
    assert not any(e.has(EventName.cruiseDisabled) for e in out)
