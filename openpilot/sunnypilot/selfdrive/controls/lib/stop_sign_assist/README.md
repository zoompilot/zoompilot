# Stop Sign Assist

Full stops at stop signs, at the line, where the driving model only plans a rolling stop.

**Settings:** Cruise → *Full Stop at Stop Signs* on the comma 3X and comma four, and in sunnylink.
- It's one picker: **Off**, then a **Stop Position** from −3 ft (creeps 3 ft past the line) to +5 ft (stops 5 ft short of it).
- Params:
  - `StopSignAssist` (bool, default off);
  - `StopSignDistance` (int ft, default 0).
- It needs openpilot longitudinal control. ICBM can't hold a car at a standstill, so the control is greyed out there.
- It's active below 49 mph (79 km/h).

## What it does

- **Stop signs:**
  - It follows the model's own slowdown and takes over in the last feet, where the model would roll through at 2–4 mph.
  - It stops at the line, offset by your Stop Position.
  - After a full stop it hands back to the model once the model's plan pulls away (at least 0.5 s), or after 2 s.
  - The stop is remembered after the sign leaves the camera's view.
- **Red lights:** the model already stops for these. This only shapes the last ~14 ft (where the car ends up and how it settles), and it lets go the moment the model plans to go.
- **Behind a car at a sign:**
  - It waits behind the car; the lead planner handles that.
  - Once the car leaves, it pulls up to the line and stops. If the plan doesn't show the line, where that car's front bumper stopped stands in for the plan's slowest point, and gets the same 6 ft (`SIGN_FORWARD`).
- **Queues (under 9 mph, behind a stopped or creeping car):** openpilot's lead planner stops ~4 m (13 ft) behind a stopped car, which reads as a large gap in a queue. With the Queue Gap setting on (its own toggle, default on; a change only applies while the car is stopped), it's shortened to about 2.5 m (8 ft). It only closes while moving, never creeping forward from a stop, and eases in and out. openpilot's forward-collision check keeps the true distance.
- **The driver decides:**
  - Gas before braking starts is a *catch-up*: the stop is kept.
  - Gas while it's braking or holding *skips* the stop.
  - Gas under 5 mph after slowing for the stop is a *creep* (to see past something, or to close up behind a car), so the stop is kept. Going back over 5 mph skips it.
  - Brake or cancel disengages as usual, and the stop is forgotten.

It adds a braking candidate, and the planner takes the minimum of all candidates, so cruise and the e2e plan work as before and a car ahead always wins. It changes the others in two narrow ways: it may ease the model's own braking at the end of a stop (below), and in slow queues it shortens the lead planner's standstill gap (above).

## How it works

The driving model has no stop-sign or stop-line output. It does have a planned trajectory (`modelV2.position` and `modelV2.velocity`, 33 points over 10 s) learned from people. At a stop sign people roll through slowly, so the plan shows a speed *dip*, and its slowest point is about the line. Everything is inferred from that plan, the radar's lead car and the car's own speed.

| Step | Where | What |
|---|---|---|
| Detect | `find_stop_dip` | A dip under 6.7 mph and under 60% of the current speed, 3–120 m ahead. It must not be a tight turn (yaw rate at the dip), and not explained by a car ahead that isn't pulling away. The dip's shape names it: the plan speeds back up afterwards (a rolling stop, **SIGN**), or stays stopped (a full stop, **LIGHT**). |
| Latch | `_detect` | After 0.3 s of frames, the first point of the plan's slowest section is stored as an **odometer position**, less the Stop Position setting. For a sign, the stop ends 6 ft past that point (`SIGN_FORWARD`): the plan's slowest point sits about that far before the line. A stop first seen too close to make under 3 m/s² is left to the model. |
| Track | `_update` | While the dip is visible, the point is refined with a low-pass filter (~0.5 s). Closer estimates used to be trusted more (0.5 a frame), but that passed the estimate's frame-to-frame jitter straight into the braking ask: a pulse at the end of most stops (drives 00000044/45). After that, the odometer (dead reckoning on `vEgo`) carries it. Once a SIGN's stop is being braked for, the point can still move further but comes closer only as far as a 1.6 m/s² curve still reaches. Followed all the way, the model's usual 1–3 m pull-back in the last 20 m picked curves up to 2.3 m/s² (a grab, then the tail's let-off). Held to the gentle 1.2 m/s² curve (drive 00000044), only the forward moves stuck: the point ratcheted 5–15 m on with the estimate's noise and stops ran over the line. A SIGN is kept once the sign leaves view. A LIGHT is let go as soon as the model stops planning a stop. |
| Brake | `stop_profile` | The model drives the approach. This takes over only once the car is faster than a **speed-for-distance curve** allows:<br>• **Main phase:** 1.2 m/s² down to 6 mph, ~14 ft out.<br>• **Tail:** the braking tapers with speed, from 1.0 m/s² down to 0.65 m/s² at standstill, and carries straight into the hold.<br>• **Lag:** the car is steered onto the curve from where it will be once the command lands (`CP.longitudinalActuatorDelay`).<br>• **Slower than the curve:** it brakes just enough to stop at the point from there, a steady ask. Speed feedback alone eased off toward nothing, and the car (answering ~0.35 s late) fell back onto the curve and got grabbed again: a pulse every second over the last few feet (drive 00000044).<br>• **Slow arrival:** still rolling in the last feet but slower than the tail, it keeps at least what stops the car within half a foot of the point (never more than the hold's 0.65 m/s²) instead of letting go to creep it in; that rolled a foot and was grabbed by the hold (drive 00000046).<br>• **Spotted late:** a stop first braked for already over the curve (drive 00000045: 75 ft out at 19 mph) asks what reaching 6 mph at the tail needs from there, a steady squeeze, instead of a firmer curve plus feedback, which swung −1.9, −1.3, −1.9, −0.8.<br>• **Jerk:** braking firms at 1.5 m/s³ and eases at 3 m/s³. |
| Hold | | It holds at −0.65 m/s² (the tail's own end), then ignores this intersection for the next 20 m. A sign's hold ends once the plan pulls away (0.3 s in a row, after at least 0.5 s), or after 2 s: a light about to change can plan a rolling stop and be taken for a sign, and was held 2 s after it turned green (drive 0000001d). A red light that turns green during the hold is let go at once. |
| Ease | `soften_model` | At the stop's end (the last ~20 ft, or the hold), the model's own braking may be eased toward this curve by at most 1 m/s². Only braking is ever eased, and only toward this feature's braking: it never makes the model's request positive, and leaves the model's `shouldStop` alone unless it actually eases. It doesn't ease: when the model brakes harder than 2 m/s², when this feature is creeping forward, under `forceDecel`, or with either radar lead (`leadOne`/`leadTwo`) before the stop. The model also brakes for people, bikes and things no lead track shows, so easing is off for the rest of the stop the moment the model plans to stay stopped, or slows to a crawl more than 1.5 m before where this stop expects its slowdown (a light's: before this stop's point). `stopSign.softenLocked` logs it. The lead planner is never touched. |

Telemetry is in `longitudinalPlanSP.zoompilot.stopSign`, which is in qlogs: state, kind, distance left, aTarget, whether the dip is visible, whether it's easing the model, and whether easing is locked out for this stop.

### Files

- `controller.py`: all the logic, as pure Python on duck-typed inputs.
- `tests/test_controller.py`: 77 tests of the controller (one of them on the real lead MPC), and `tests/test_planner_integration.py`: 5 tests of it inside the real `LongitudinalPlanner` (described under Testing below).
- `selfdrive/controls/lib/longitudinal_mpc_lib/long_mpc.py`: `gap_shorten` (0 by default), the queue gap.
- `sunnypilot/.../longitudinal_planner.py`: holds the controller, adds its candidate, and fills the telemetry.
- `selfdrive/controls/lib/longitudinal_planner.py`: the host planner. It appends the candidate to the minimum, and applies the easing before the candidates are built.
- The UI on both devices (`layouts/settings/cruise.py`, `mici/layouts/cruise.py`, and tests for each).
- sunnylink (`cruise.yaml`, `settings_ui.json`).
- `params_keys.h` and `custom.capnp`.

## How it got here

It was developed over about a week of drives on a VW ID.4. The ID.4 answers a braking command ~0.35 s late with ~86% of what was asked. There was also a 100-segment replay study. Each change below came from a specific logged drive.

### Kept

- **A curve to follow, not a deceleration recomputed from the distance left.**
  - The first version asked for `v²/2d` every frame.
  - On the ID.4, the lag meant the car was always a little behind. The needed deceleration then grew as the distance shrank, and the ending snowballed to the −2.5 m/s² limit.
  - Tracking a speed-for-distance curve from the predicted state lets an error build gradually and get corrected along the way.
  - While moving on the tail it never asks for positive acceleration: on a 0.5 s-delay car (Mazda, Hyundai, Honda, GM), the predicted speed reaches zero a few inches out while the curve's doesn't, and feedback would throttle into the stop. Only a car that stopped short creeps forward.
- **A tail that ends firm.**
  - Easing the brake to zero a few inches out made the car roll, then get grabbed again by the hold: a dip-and-rebound right at the stop.
  - The tail now tapers from 1.0 to 0.65 m/s² and carries straight into the hold. It aims 0.3 m past the point, so it settles on it.
  - eyezenheim2's stop-line assist (`planted_steering2_yolo`) settled on the same shape, about 1.6 down to 0.7 m/s² over the last 7 mph. That was a useful confirmation.
- **Following the model until the stop needs it.**
  - Fixed takeover distances (50/75/100 ft by speed) braked on our curve while the model's own slowdown was still fine, so it felt early.
  - Now it takes over only when the car is faster than the curve allows, allowing for the braking still to build. With the model slowing normally, that's the last few feet.
- **Picking a firmer curve when it joins late.**
  - Feedback chasing the gentle curve from well above it asked for the limit for 3 s, then eased off.
  - When it's over the curve, it now picks the curve that makes the stop from here, capped at 2.3 m/s², and builds braking at twice the normal jerk rate.
- **Lights: only the tail.**
  - The model stops for red lights itself. Adding this curve on top at 28 mph made the combined braking surge 1.3–1.8 m/s² and back.
  - Lights now get only the last ~14 ft, and are never remembered, so a light that turns green is let go.
- **Easing the model's braking.**
  - The planner takes the firmest of all requests. So the model's own ~1.2 m/s² over the last feet would otherwise set the end of every stop, however soft this curve is.
  - It's capped, with no easing behind a car and no easing of hard braking. This was eyezenheim2's idea, kept within those limits.
- **The driver-intent rules for the gas.**
  - openpilot drivers often tap the gas to catch up when the model leaves a gap or reacts slowly. So a press before braking starts keeps the stop.
  - The stop is still detected during the press. A press while the model was slowing early used to lose a stop whose sign then left the plan.
  - The 5 mph creep threshold came from creeping up behind a stopped car, or to see past something, without losing the stop.
- **Queues behind a car at a sign.**
  - The model slows for the car ahead, so the remembered point is often that car's rear bumper. Once it leaves, the stop moves up to where that car stopped (its front bumper, about the line), or to the line the plan shows.
  - The plan's guess is capped at two car lengths past the remembered point, and the point never moves back.
  - Only a car that was ahead while the stop was still well back (over 12 m) counts. A crossing car that appeared 34 ft ahead, 14 ft from the line, once moved the stop into the intersection.
- **A closer gap in queues** (`QUEUE_GAP_SHORTEN`). Seven cars back at a stop sign, openpilot's ~13 ft standstill gap felt like it was holding up traffic. The lead planner's obstacle for a slow, close car is moved 2 m on (the MPC settles ~80% of it: ~4 m becomes ~2.5 m), only under 9 mph, only while moving. Tested on the real MPC: no firmer braking, no collision warning.
- **Yielding to the car ahead.** While a stopped or creeping car is before the stop point, the feature waits and the lead planner stops for it. Before this, it once held the car 2 s behind another car at a green light. A car driving on through the intersection isn't waited for: the lead planner only follows it, and once rolled the car toward a red light behind a turning car.

### Tried and dropped

- **Camera confirmation of the sign (YOLOX-Nano on the road cameras, from eyezenheim2's branch).**
  - A small daemon ran a COCO stop-sign detector on the narrow and wide cameras, set itself up with no SSH needed, and the feature braked only for confirmed signs.
  - In daylight it was good. It blocked false triggers and confirmed real signs a few seconds out.
  - At night and in rain, the signs were small, dark and wet. It confirmed few of them, or only ~20 ft out, which meant a skipped stop or a 2.2 m/s² one.
  - Plans that started as a full stop at a red light and then became a crawl were held back as unconfirmed signs.
  - Supporting it grew a second system: confirmation memory by distance, queue arming, and exceptions for lights. It was removed. The cost is false stops in parking lots and driveways (see Limitations).
- **Fixed takeover distances by speed** (50 ft under 30 mph, 75 ft to 45, 100 ft above). Dropped for following the model, see above.
- **Deceleration from the distance left** (`v²/2d`). Dropped for the curve, see above.
- **A gentle fade to zero at the end.** Dropped for the firm tail, see above.
- **Keeping a stop that started as a light labeled as a light.**
  - This would stop red lights that turn green from being treated as signs.
  - But 13 of the 21 camera-confirmed signs in the replay study also started as a full stop in the plan. That fix would lose most real signs, so it wasn't made.

### Bugs worth knowing about

- **Leads were invisible.**
  - develop renamed `radarState.leadOne.status` to `present`. `getattr(lead, 'status', False)` quietly read False, so for most of development the feature never saw a car ahead, and the tests used fake leads that still had `status`.
  - `lead_present()` now reads `present`, and a test uses a real `radarState` message so a rename can't hide leads again.
- **A crash opening Cruise on the comma four.** `BigParamOption` has no `set_superseded`. Regression tests for both devices' Cruise screens cover it.
- **Found in review of PR #37**, each fixed with a test that fails on the code before it:
  - Easing the model's braking could turn a model holding the car stopped into +0.5 m/s² while this feature crept forward, clear the model's `shouldStop`, and run 20+ m out, under `forceDecel` or behind `leadTwo`.
  - On 0.5 s-delay cars the tail could ask for up to +0.3 m/s², and the jerk limit carried it into the hold.
  - A light that turned green during the hold was held the full 2 s.
  - An abandoned stop left its last braking as the next stop's jerk-limit start.
  - One non-finite speed poisoned the odometer for the rest of the drive.
  - A vision phantom lead at `dRel <= 0` dropped the braking mid-stop.
  - A late join just outside the tail read ~1 mph of noise as needing 2.3 m/s².
  - The comma 3X didn't follow the toggle when it was changed in sunnylink.

## Testing

**Unit and closed-loop tests:** `pytest sunnypilot/selfdrive/controls/lib/stop_sign_assist`. They use a simulated ID.4 (0.35 s lag, 86% of the command), and 0.5 s-delay cars (as a transport delay and as a first-order lag), and cover:
- replays of stops from logged drives (smoothness, where it stops, peak braking and jerk);
- every Stop Position setting;
- gas used as catch-up, creep or skip;
- queues, crossing traffic and stop-and-go traffic;
- lights turning green;
- easing the model's braking;
- a real `radarState` message;
- non-finite inputs and phantom leads;
- inside the real `LongitudinalPlanner`: its candidate in the minimum, easing (and `forceDecel`, `leadTwo`, a model holding the car stopped), and the `stopSign` report.

**Also run:**
- the SP planner tests;
- `selfdrive/test/longitudinal_maneuvers` (254 scenarios, unchanged);
- sunnylink settings;
- both devices' Cruise screen tests.

**Replay study.**
- The current build was run on 100 randomly chosen one-minute segments of real rlogs (94 from the ID.4, 6 from a Mazda CX-5, day and night).
- Each segment's recorded model plan, radar and speed were fed in as if the feature were on.
- Every stop it braked for was checked against the dashcam video, with an offline stop-sign detector as a second opinion.

| Braked for | Count |
|---|---|
| Stop signs the detector found on video | 21 of 21 |
| Other real stops: night signs the detector missed, red lights | 12 |
| Right turn on red | 1 |
| Unneeded: parking lots, driveways, an intersection with no sign | 12 |
| A red light that had turned green | 2 |

None of the places where the logged car came to a stop without the feature picking it up were stop signs.

**On the road (VW ID.4, comma four):** stops land accurately at the chosen Stop Position, with or without a car ahead.

## Limitations

- **No sign is seen, only the model's plan.**
  - Wherever the model plans a crawl, it stops. In parking lots, driveways and some uncontrolled intersections that's about once every 8 minutes of driving in the replay study.
  - Gas over 5 mph cancels it.
- **A red light that turns green just as the car arrives can be treated as a sign,** and stopped at, when the model's plan changes from a full stop to a crawl.
- **Behind a car that's slower than you, the slowdown is left to the lead planner.**
  - That's what keeps stop-and-go traffic from being taken for stop signs.
  - So a stop sign is only picked up once that car has gone and the plan shows it.
- **Above 49 mph it does nothing,** and it doesn't work with ICBM (stock-ACC button control).
- **Tuned on one car.**
  - The braking was tuned on a VW ID.4. The lag comes from each car's `longitudinalActuatorDelay`.
  - Other cars' brake response may want a different tail.
