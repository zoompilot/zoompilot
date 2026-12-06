# Mazda angle EPS: the openpilot side

Status: written and unit-tested only. Nothing here has run on a car, a comma device or a CAN bus,
and the EPS firmware it talks to is research firmware that has never been on a car.

The car side (detection, the 0x243 angle frame, the telemetry interlock, the reference check, the
panda rules) lives in opendbc: `opendbc/car/mazda/angle.py` and `docs/mazda-eps-angle-m1.md` there.
This page covers what openpilot itself does for a Mazda whose CarParams say
`steerControlType = angle` (flag `MazdaFlags.ANGLE_EPS`).

## Lateral controller

controlsd picks `LatControlAngle` from `steerControlType`, as for every angle car. The Mazda
interface still fills a torque `lateralTuning` for this car, and the fork's tune resolver
(`ControlsLateralZP.initialize_lateral_control`) used to key on that union: it built a torque
controller (v0 with Enforce Torque Control off, which `_cleanup_unsupported_params` forces on a
non-torque car) and handed it back in place of `LatControlAngle`. controlsd's publish then raised
on the first frame (a `LateralTorqueState` written into `angleState`), so controlsd crashed on the
car. The resolver and the speed-bin dispatch now key on `steerControlType`; an angle or curvature
car keeps the controller controlsd chose. `test_angle_lateral_selection.py`.

Untouched, and why:

- `torqued` / `torqued_ext`: Mazda is not in upstream's `ALLOWED_CARS`, and the cleanup removes
  Enforce Torque Control on a non-torque car, so `useParams` stays off and nothing reads the
  learner's output. It still runs on a torque `lateralTuning`; the fix for that is in opendbc (do
  not configure the torque tune for the angle EPS).
- `lagd`: brand-agnostic, learns the delay from desired against actual curvature. Its prior is
  `steerActuatorDelay`, which opendbc still sets to the torque path's 0.14 s (see To do).
- NNLC, torque tune v0/v1/v2, the steer-limit classifier, the settings UI: already gated on
  `steerControlType == torque`.
- The steer-to-zero torque seed (`mazda_torque_seed.py`) now skips the angle EPS, so the same car
  back on a stock EPS is still seeded on its first drive.

## Saturation

`latcontrol_angle` judges saturation by the angle error (2.5 deg for `steerLimitTimer`, 0.8 s on
Mazda), not by carOutput, because Mazda is not in `use_steer_limited_by_safety`. That is the right
signal here: the car side limits the target with the vehicle model like Tesla does, but the EPS
can still fall short on its own (its authority table, AUTH_CLIP; its stock limit table), which
carOutput cannot see. Upstream's `steerSaturated` text, "Turn Exceeds Steering Limit", is what
AUTH_CLIP means, so no separate alert. Open: the simulated angle-loop lag (0.3 to 0.55 s,
zoompilot-research `eps_angle/control/rev3`) may hold the error above 2.5 deg through ordinary
curve entries; check `angleState.saturated` against `angleEps.authorityLimited` on the first logs.

## Events

| car side | openpilot |
|---|---|
| `steerFaultTemporary` (no DRIVE for 1 s at 12 mph or more; the reference check) | upstream `steerTempUnavailable`, swapped for `steerTempUnavailableSilent` on this EPS family as for the torque path (`car_specific.py`) |
| `steerFaultPermanent` (a build or layout this code does not speak, `CAL_INVALID`, `LKAS_FAULT`) | upstream `steerUnavailable` |
| AUTH_CLIP for 0.5 s, angle error over 2.5 deg | upstream `steerSaturated` |
| the reference check refusing DRIVE for 5 s in a row | `angleEpsRestartRequired` (zoompilot): "Steering Unavailable / Restart the car to steer again" |

The last one is the only new event. A latched reference beyond the gate clears only with a new
reference, which takes a restart; a transient trip clears within a fraction of a second once the
wheel moves, hence the 5 s.

## Logging

`carStateSP.zoompilot.angleEps`, written by card (`card_ext.fill_angle_eps`) from the Mazda
carstate's attributes, as `lkasArming` is:

| field | meaning |
|---|---|
| `cause` | why the controller is not sending DRIVE while lateral is active (`angle.Cause`); none while steering or inactive |
| `feedbackCause` | why DRIVE would not be available on the feedback's side alone, whatever latActive is |
| `epsReason` | the EPS's raw REASON from its latest 0x6B2 |
| `authorityLimited` | AUTH_CLIP held for about 0.5 s |

Causes map by name, so a cause opendbc adds before the schema names it is logged as `other`, and
the raw `epsReason` carries any new EPS reason code from spec 2.4 on as it is.

## To do

- opendbc pin bump to the angle branch; nothing here works on the current pin (the tests that need
  it skip).
- No process replay route and no car-model test route exists with the angle EPS.
