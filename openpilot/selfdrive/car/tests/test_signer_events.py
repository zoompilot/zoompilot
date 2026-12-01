from openpilot.cereal import log
from opendbc.car.structs import car
from opendbc.car.toyota.values import CAR

from openpilot.selfdrive.car.car_events import CarEvents
from openpilot.selfdrive.selfdrived.events import ET


EventName = log.OnroadEvent.EventName
ButtonType = car.CarState.ButtonEvent.Type


def car_events():
  cp = car.CarParams.new_message(brand="toyota", carFingerprint=CAR.TOYOTA_COROLLA_TSS3)
  return CarEvents(cp)


def car_state(**kwargs):
  state = car.CarState.new_message(
    canValid=True,
    gearShifter="drive",
    cruiseState={"available": True, "enabled": True},
    signerUnavailable=True,
  )
  for field, value in kwargs.items():
    setattr(state, field, value)
  return state


def test_unexpected_active_signer_loss_is_critical():
  events = car_events().update(car_state(), car_state(signerUnavailable=False), car.CarControl.new_message(enabled=True))

  assert events.has(EventName.signerUnavailable)
  assert events.has(EventName.signerLost)
  assert events.contains(ET.NO_ENTRY)
  assert events.contains(ET.IMMEDIATE_DISABLE)


def test_disabled_signer_loss_only_blocks_entry():
  events = car_events().update(car_state(), car_state(signerUnavailable=False), car.CarControl.new_message())

  assert events.has(EventName.signerUnavailable)
  assert not events.has(EventName.signerLost)
  assert events.contains(ET.NO_ENTRY)
  assert not events.contains(ET.IMMEDIATE_DISABLE)


def test_intentional_disengagement_does_not_raise_critical_signer_alert():
  scenarios = (
    {"brakePressed": True},
    {"steeringDisengage": True},
    {"steeringPressed": True},
    {"cruiseState": {"available": True, "enabled": False}},
    {"buttonEvents": [{"type": ButtonType.cancel, "pressed": True}]},
  )

  for scenario in scenarios:
    events = car_events().update(car_state(**scenario), car_state(signerUnavailable=False),
                                 car.CarControl.new_message(enabled=True))
    assert events.has(EventName.signerUnavailable)
    assert not events.has(EventName.signerLost)
    assert not events.contains(ET.IMMEDIATE_DISABLE)
