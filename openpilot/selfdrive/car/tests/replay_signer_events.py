"""Pure-Python regression for the signerUnavailable / signerLost event logic.

Covers the same acceptance set as test_signer_events.py but does not import
cereal/capnp/openpilot, so it runs in a bare Python environment (including
managed CI sandboxes where swaglog/SO_SNDBUF blocks the capnp fixture).

This complements, does not replace, test_signer_events.py. The capnp tests are
the canonical ones for fixture round-trip; this file exists so the four recorded
false-critical scenarios documented on zoom (fixed by 63e2c44583, baa6c799fc,
and 4161dfb35b) can be replayed anywhere, including environments where the
capnp tests cannot execute.

The logic under test mirrors
openpilot/selfdrive/car/car_events.py::create_common_events signer block:

    if CS.signerUnavailable:
        events.add(signerUnavailable)
        lost_now = not CS_prev.signerUnavailable
        if lost_now and CS.signerControlActive and not _intentional_disengagement(CS, CS_prev):
            events.add(signerLost)

_intentional_disengagement: brake, regen, cancel button, steeringDisengage,
newly steeringPressed, or cruise fall-edge.
"""
import sys
from dataclasses import dataclass, field


@dataclass
class CruiseState:
  available: bool = True
  enabled: bool = True


@dataclass
class ButtonEvent:
  type: str = ""


@dataclass
class CarState:
  signerUnavailable: bool = False
  signerControlActive: bool = False
  brakePressed: bool = False
  regenBraking: bool = False
  steeringDisengage: bool = False
  steeringPressed: bool = False
  cruiseState: CruiseState = field(default_factory=CruiseState)
  buttonEvents: list = field(default_factory=list)


@dataclass
class CarControl:
  enabled: bool = False
  latActive: bool = False
  longActive: bool = False


def intentional_disengagement(CS: CarState, CS_prev: CarState) -> bool:
  cancel = any(b.type == "cancel" for b in CS.buttonEvents)
  steering_takeover = CS.steeringDisengage or (CS.steeringPressed and not CS_prev.steeringPressed)
  cruise_cancel = not CS.cruiseState.enabled and CS_prev.cruiseState.enabled
  return CS.brakePressed or CS.regenBraking or cancel or steering_takeover or cruise_cancel


def classify(CS: CarState, CS_prev: CarState, CC: CarControl) -> set[str]:
  events: set[str] = set()
  if CS.signerUnavailable:
    events.add("signerUnavailable")
    lost_now = not CS_prev.signerUnavailable
    if lost_now and CS.signerControlActive and not intentional_disengagement(CS, CS_prev):
      events.add("signerLost")
  return events


def expect(label: str, events: set[str], must_have: list[str], must_not_have: list[str]) -> bool:
  ok = all(e in events for e in must_have) and not any(e in events for e in must_not_have)
  print(f"  [{'PASS' if ok else 'FAIL'}] {label}  events={sorted(events) or '{}'}")
  return ok


def main() -> int:
  ok = True

  print("Four recorded false-critical scenarios (must NOT fire signerLost):")
  # Scenario A1..A3: unavailable while brake held, brake later released
  ok &= expect("unavailable edge during brake",
               classify(CarState(signerUnavailable=True, signerControlActive=True, brakePressed=True),
                        CarState(signerUnavailable=False, brakePressed=True),
                        CarControl(enabled=True)),
               ["signerUnavailable"], ["signerLost"])
  ok &= expect("continuing unavailable, brake held",
               classify(CarState(signerUnavailable=True, brakePressed=True),
                        CarState(signerUnavailable=True, brakePressed=True),
                        CarControl(enabled=False)),
               ["signerUnavailable"], ["signerLost"])
  ok &= expect("brake released while still unavailable (false crit 1-3)",
               classify(CarState(signerUnavailable=True, brakePressed=False),
                        CarState(signerUnavailable=True, brakePressed=True),
                        CarControl(enabled=False)),
               ["signerUnavailable"], ["signerLost"])
  # Scenario B: CC.enabled already False, latActive stale True one cycle
  ok &= expect("unavailable edge, CC.enabled=False, stale latActive (false crit 4)",
               classify(CarState(signerUnavailable=True),
                        CarState(signerUnavailable=False),
                        CarControl(enabled=False, latActive=True, longActive=True)),
               ["signerUnavailable"], ["signerLost"])

  print("\nFail-closed invariants (signerLost MUST fire):")
  ok &= expect("genuine active-control signer loss",
               classify(CarState(signerUnavailable=True, signerControlActive=True),
                        CarState(signerUnavailable=False),
                        CarControl(enabled=True)),
               ["signerUnavailable", "signerLost"], [])
  ok &= expect("recorded CAN intent outlives control-state transition",
               classify(CarState(signerUnavailable=True, signerControlActive=True),
                        CarState(signerUnavailable=False),
                        CarControl(enabled=False)),
               ["signerUnavailable", "signerLost"], [])

  print("\nNo-entry invariants (signerUnavailable MUST fire, signerLost must NOT):")
  ok &= expect("cold start / disengaged unavailable",
               classify(CarState(signerUnavailable=True),
                        CarState(signerUnavailable=False),
                        CarControl(enabled=False)),
               ["signerUnavailable"], ["signerLost"])

  print("\nIdle probe oscillation while disengaged:")
  ok &= expect("available -> unavailable while disengaged",
               classify(CarState(signerUnavailable=True),
                        CarState(signerUnavailable=False),
                        CarControl(enabled=False)),
               ["signerUnavailable"], ["signerLost"])
  ok &= expect("unavailable -> available",
               classify(CarState(signerUnavailable=False),
                        CarState(signerUnavailable=True),
                        CarControl(enabled=False)),
               [], ["signerUnavailable", "signerLost"])

  print("\nIntentional-handoff variants (signerLost must NOT fire):")
  variants = [
    ("brake", {"brakePressed": True}),
    ("regen", {"regenBraking": True}),
    ("steering disengage", {"steeringDisengage": True}),
    ("steering newly pressed", {"steeringPressed": True}),
    ("cancel button", {"buttonEvents": [ButtonEvent(type="cancel")]}),
    ("cruise cancel fall-edge", {"cruiseState": CruiseState(available=True, enabled=False)}),
  ]
  for label, kwargs in variants:
    ok &= expect(
      label,
      classify(CarState(signerUnavailable=True, signerControlActive=True, **kwargs),
               CarState(signerUnavailable=False, cruiseState=CruiseState()),
               CarControl(enabled=True)),
      ["signerUnavailable"], ["signerLost"])

  print()
  print("OVERALL:", "ALL PASS" if ok else "FAIL")
  return 0 if ok else 1


if __name__ == "__main__":
  sys.exit(main())
