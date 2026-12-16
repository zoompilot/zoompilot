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
  events = car_events().update(car_state(signerControlActive=True), car_state(signerUnavailable=False),
                               car.CarControl.new_message(enabled=True))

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


def test_stale_active_fields_after_disable_do_not_raise_critical_alert():
  control = car.CarControl.new_message(enabled=False, latActive=True, longActive=True)
  events = car_events().update(car_state(), car_state(signerUnavailable=False), control)

  assert events.has(EventName.signerUnavailable)
  assert not events.has(EventName.signerLost)
  assert not events.contains(ET.IMMEDIATE_DISABLE)


def test_control_enabled_without_signed_can_intent_is_not_critical():
  events = car_events().update(car_state(signerControlActive=False), car_state(signerUnavailable=False),
                               car.CarControl.new_message(enabled=True))

  assert events.has(EventName.signerUnavailable)
  assert not events.has(EventName.signerLost)
  assert not events.contains(ET.IMMEDIATE_DISABLE)


def test_signed_can_intent_detects_loss_even_if_control_state_already_disabled():
  events = car_events().update(car_state(signerControlActive=True), car_state(signerUnavailable=False),
                               car.CarControl.new_message(enabled=False))

  assert events.has(EventName.signerUnavailable)
  assert events.has(EventName.signerLost)
  assert events.contains(ET.IMMEDIATE_DISABLE)


def test_existing_unavailability_does_not_become_critical_after_handoff():
  # The signer can become unavailable while the brake is held. Releasing the
  # brake later is not a new active signer loss, even if CarControl is one cycle behind.
  current = car_state(brakePressed=False)
  previous = car_state(brakePressed=True)
  events = car_events().update(current, previous, car.CarControl.new_message(enabled=True))

  assert events.has(EventName.signerUnavailable)
  assert not events.has(EventName.signerLost)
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
    events = car_events().update(car_state(signerControlActive=True, **scenario), car_state(signerUnavailable=False),
                                 car.CarControl.new_message(enabled=True))
    assert events.has(EventName.signerUnavailable)
    assert not events.has(EventName.signerLost)
    assert not events.contains(ET.IMMEDIATE_DISABLE)
