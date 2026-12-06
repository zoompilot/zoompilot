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
  learner's output. From opendbc spec 2.4 the angle EPS has no torque `lateralTuning` either.
- `lagd`: brand-agnostic. It correlates desired lateral accel (desiredCurvature v^2) with the
  yaw rate's (yaw rate v) above 50 mph, skips latActive off, steeringPressed and
  `lateralControlState.<which>.saturated` (angleState here), and starts from
  `steerActuatorDelay + 0.2` (0.35 s with opendbc's 0.15). Nothing in it assumes torque. One
  carry-over: `retrieve_initial_lag` keys the stored estimate on `carFingerprint` only, so a car
  that drove on the torque EPS starts from that estimate after the flash (the owner's torque
  median, 0.355 s, is close to the angle prior).
- NNLC, torque tune v0/v1/v2, the steer-limit classifier, the settings UI: already gated on
  `steerControlType == torque`.
- The steer-to-zero torque seed (`mazda_torque_seed.py`) now skips the angle EPS, so the same car
  back on a stock EPS is still seeded on its first drive.

## Saturation

Mazda is in `latcontrol_angle`'s `use_steer_limited_by_safety`, beside Tesla and Hyundai: the car
side limits the target itself (`apply_steer_angle_limits_vm`, the EPS's own clamp, the engage
fade, STANDBY at the wheel), so carOutput differs from the plan by more than 2.5 deg exactly when
openpilot's command was limited. Saturation now means "the command was limited for 0.8 s"
(`steerLimitTimer`), not "the wheel is 2.5 deg from the plan for 0.8 s".

What changes in `steerSaturated` ("Turn Exceeds Steering Limit"; selfdrived also needs an
undershooting turn over 1 m/s^2 and no steeringPressed for 2 s):

- no longer raised when the EPS runs behind a command that went out as asked: the angle loop's
  lag in a curve entry, the EPS's own authority table (AUTH_CLIP), an output that is stuck. The
  tuned loop runs 6 to 16 deg short of a 30 deg turn at 8 m/s for seconds (opendbc rev24 item 7a,
  simulated); with the old rule that was a "Turn Exceeds Steering Limit" in an ordinary turn.
- still raised when the rate limits, the EPS clamp or STANDBY hold the command back from a
  turning plan (on opendbc's stop-and-go pull-away into a 90 deg plan, both rules saturate on the
  same frame).
- a stuck output is told by `angleEpsTracking` instead (below). AUTH_CLIP has no alert of its own
  now: it is logged (`angleEps.authorityLimited`).

`test_angle_saturation.py`.

## Events

The angle EPS also carries `STEER_TO_ZERO_EPS`, so the fork's swap of `steerTempUnavailable` for
`steerTempUnavailableSilent` (`car_specific.py`) applies to it: a steerFaultTemporary is a small
"Steering Assist Temporarily Unavailable" banner with one chime, a WARNING (shown only while
engaged), no soft disable and no no-entry. controlsd still drops latActive on it.

| cause (`angle.Cause`) | car side | what the driver sees |
|---|---|---|
| noTelemetry, epsFault, angleInvalid, speedInvalid, speedUnknown, speedMismatch, build (no IDENT yet) | steerFaultTemporary after 1 s at 12 mph or more, outside the stock gate | silent banner |
| refPending | the same after 5 s | silent banner |
| refCheck | steerFaultTemporary at once, any speed | silent banner; after 5 s `angleEpsRestartRequired` "Steering Unavailable / Restart the car to steer again" |
| buildOld | steerFaultPermanent | `steerUnavailable` (disable, no entry) with `angleEpsBuildOld` over its text: "EPS Firmware Older Than openpilot / Flash the matching EPS build" |
| buildNew | steerFaultPermanent | the same, `angleEpsBuildNew`: "openpilot Older Than EPS Firmware / Update openpilot" |
| calUnknown | steerFaultPermanent | the same, `angleEpsCalUnknown`: "Unknown EPS Calibration / Flash a supported EPS calibration" |
| tracking | none (STANDBY, 1 s block, retries about every 3.5 s) | `angleEpsTracking` "Take Control / Steering Is Not Following", held 5 s from each trip, so a stuck output is one alert and one chime |
| pandaRefused, notRunning, targetClamp | none (retries) | three within 10 s: `angleEpsNotSteering` "Take Control / EPS Is Not Accepting Steering", held until 10 s pass without one |
| stateFault | steerFaultTemporary only if it outlasts 1 s | `angleEpsStateFault` "EPS Reset Its Steering / Steering resumes on its own", once per occurrence |
| callGap | as stateFault | logged only |
| any, below 12 mph or in the stock gate (a stop, the 3 s re-arm after it, a driver override) | no fault | nothing |

The fork's events key on the sender's or the feedback's causes, none of which the stock gate
produces: `TestStopAndGo` runs opendbc's stop-and-go (the real interface, the stand-in EPS with
the stock gate, controlsd's latActive gating) through card's fill, CarEvents and
CarSpecificEventsSP, and checks that no event of any kind is raised from the first DRIVE on.

## Logging

`carStateSP.zoompilot.angleEps`, written by card (`card_ext.fill_angle_eps`) from the Mazda
carstate's and carcontroller's attributes, as `lkasArming` is:

| field | meaning |
|---|---|
| `cause` | why the controller is not sending DRIVE while lateral is active (`CI.CC.angle_sender.cause`); none while steering or inactive, otherwise the reason the last DRIVE ended until DRIVE resumes |
| `feedbackCause` | why DRIVE would not be available on the feedback's side alone, whatever latActive is |
| `epsReason` | the EPS's raw REASON from its latest 0x6B2 |
| `authorityLimited` | AUTH_CLIP held for about 0.5 s |

Causes map by name, so a cause opendbc adds before the schema names it is logged as `other`, and
the raw `epsReason` carries any new EPS reason code from spec 2.4 on as it is.

## To do

- opendbc pin bump to the angle branch; nothing here works on the current pin (the tests that need
  it skip).
- No process replay route and no car-model test route exists with the angle EPS.
