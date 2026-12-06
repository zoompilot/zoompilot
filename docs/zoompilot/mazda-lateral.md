# Mazda lateral on the 2022 EPS: evidence and design notes

This is the measurement record behind the steering side of the Mazda port: the 2022 CX-5 EPS
detection, the 1650/10/10 request envelope, delivered-torque control, the EPS firmware model,
the LKAS_BLOCK non-delivery latch and the history of the camera's ERR_BIT_1 fault. The code is in
`opendbc/car/mazda/{values,interface,carcontroller,carstate}.py` and the panda envelope in
`opendbc/safety/modes/mazda.h`. Route ids are the dongle-side segment names in
`tools/mazda_long/test_data/`. 0x241 is STEER_RATE, the EPS's own 12 ms (83 Hz) report, which carries
LKAS_REQUEST (the request it received), LKAS_EFFECTIVE (what it applied) and LKAS_BLOCK.

## 2022 EPS detection and the STEER_TO_ZERO_EPS flag

Older Mazda EPS firmware locks steering out after about 5 s of hands-off and below 45 kph
(LKAS_LIMITS: disabled going down through 45 kph, re-enabled going up through 52 kph, and the
LKAS_BLOCK bit lags the speed on the way up). That is a property of the EPS, not of the car.
Upstream keeps those cars dashcam only; here every Mazda platform steers above the floor and a
lockout surfaces as `steerFaultTemporary`. No stock CX-5 KE EPS has been logged yet, so the first
stock KE install shows whether it steers at all. The 2022 CX-5 EPS can steer to zero and has no
hands-off lockout, so a car with that EPS swapped in loses the floor too.

`MazdaFlags.STEER_TO_ZERO_EPS` is therefore set from the EPS firmware (`STEER_TO_ZERO_EPS_FW`:
KBST-3210X-A-00 and KSD5-3210X-C-00, the CX-5 2022 EPS block in fingerprints.py) or from the
CX-5 2022 platform itself, and it keys the whole 2022 EPS block together: the higher-authority
`CarControllerParams` tune, carstate's fault handling, `minSteerSpeed = 0`, the alpha-long
availability rule (see mazda-longitudinal.md). The panda's torque envelope follows the hardware
instead: the interface sets `MazdaSafetyFlags.EPS_HW` on every Mazda, and the panda enforces the
1650/10/10 request envelope (35 a frame inside the map's flat zone, below). Without the bit it
enforces upstream's 800/10/25.

`steerActuatorDelay` is 0.14 s: lagd starts from it plus 0.2 s, and CX-5 drives learn 0.30 to
0.34 s (30 routes, 2026-10-10 to 10-30). Of that, 10 ms is our 0x243 to the EPS's echo and 60 ms (p75 110) the echo
to LKAS_EFFECTIVE (96 windows, 60 dynamic segments, 2026-10-20). The CX-5 2022 `steerRatio` of 18.1 comes from the paramsd
learner over 2.9M samples; 15.5 is the factory spec.

## The request envelope: 1650 / 10 / 10

### STEER_STEP and the rate limit are per unit time

The stock camera commands CAM_LKAS at 16.6 Hz (60 ms). Openpilot sends at 100 Hz (`STEER_STEP`
= 1). The EPS rate limit is per unit time, not per received frame: whatever the command cadence,
the EPS steps LKAS_EFFECTIVE at most 12 counts per 0x241 frame, and 0x241 is a 12 ms frame (4997
per 60 s segment, median over 4788), so the hardware slews about 1000 counts/s. Slope fits on 1157
saturated ramps (request at least 60 counts ahead for 300 ms or more) give 921 p50 and 934 p90
counts/s, identical up and down and at every speed from 8 to 40 m/s; the per-frame steps are 12
(61%), 8 (17%) and 0. `STEER_DELTA_UP` / `STEER_DELTA_DOWN` are per 10 ms control frame, which
makes `STEER_STEP` load-bearing: 10 counts x 100 frames/s = 1000 counts/s. Changing `STEER_STEP`
without rescaling `STEER_DELTA_UP` by the same factor silently cuts the commanded slew rate.

Until 2026-10-20 the deltas were 12, read as 12 counts per 10 ms. That was the 12 ms frame read as
10 ms: the command slewed at 1200 counts/s against the EPS's 1000, sat on its own slew limit in 49%
of engaged frames, and ran up to 270 counts/s ahead of what the EPS applied. A model of our command
rate-limited to 9.33 a frame and delayed 60 ms reproduces LKAS_EFFECTIVE at 44 counts rms, against
59 for the 12-a-frame command itself. The lead is not harmless: a reversal waits for the command
to come back past what the EPS is applying before the EPS turns.

### The slew is symmetric

Over 11.7M clean 0x241 frames the delivered step |dLKAS_EFFECTIVE| has p99 and p99.9 of 12 at
every speed, for the stock camera and for openpilot alike, and stays there when the request
jumps 40 to 100 counts in a frame (mean delivery 8.2). On a CX-9 2021 the stock camera's requests
never moved LKAS_EFFECTIVE more than 12 over 62k samples and 750 request-drop events; openpilot
on a CX-5 2022 shows p99.9 of 12 over 318k samples.

A winddown above 12 therefore buys no faster release at the wheel; the EPS still walks at 12. It
only lets the command run ahead of where the wheel actually is (p99 of that gap was 700 to 800
counts below 20 mph, max 1400), so the command can cross zero while the wheel is still turned and
the P term keeps building against a measurement that has not responded yet. Hence
`STEER_DELTA_UP` = `STEER_DELTA_DOWN` = 10 and, in the panda, `max_rate_up` = `max_rate_down` =
10 with `max_rt_delta` = 320.

### The controller's rate-down must equal the panda's

`driver_limit_check` in the panda demands a retreat of at least `max_rate_down` per frame once
the driver bound is below the last command, so a controller retreating by less has every frame
rejected until |cmd| <= `max_rate_up`. With the panda at 25 and the controller at 12, route
00000148 seg 10 lost 171 consecutive frames that way (the first rejection exactly last - 12),
a 1.7 s hole in LKAS delivery, and the camera latched its LKAS fault. A panda `max_rate_down`
above `STEER_DELTA_DOWN` is not a looser backstop; it rejects every frame of a driver-override
winddown. The fix (2026-09-01, opendbc 95d5ff56c4) set both to 12, param-gated on the EPS bit.

### The flat zone: 35 a frame between requests of 660 and 1320

The EPS maps the request to torque through a table with two bends (`eps_model.py`). Up to a
request of 660 a count is worth 1.41 delivered counts (0.94 from 50 km/h); from 660 to 1320 it is
worth 0.28 (0.19); the stock rows are flat past 1320. At 10 a frame the request needs 0.66 s to
cross that zone for the last 186 delivered counts, a rate of 2.8 delivered counts a frame against
the EPS's own 9.33. So since 2026-12-05 a count inside the zone weighs 2/7 in the panda's rate and
real-time checks: a step may be `(70 + 5 * counts of the step inside the zone) / 7`, which is 35 a
frame inside it and 10 outside, in both directions (`mazda_flat_span` in `mazda.h`,
`CarControllerParams.request_delta` on the car side; `TestMazdaEpsSafety` proves the two equal at
every request). The delivered rate stays at the EPS's slew either way; only the dead time goes.
A full-torque step at 20 km/h reaches 90% in 1.15 s instead of 1.27 s (closed loop against
`tests/eps_sim.py`). `max_rt_delta` is 320 plus the same 5/7 of the counts inside the zone.

The retreat the panda demands under driver override follows the same rule, so the controller's
winddown is 35 a frame there too.

### The authority-patched EPS (KSD5-3210X-Z-00)

`eps_patch.py --authority` (zoompilot-research `tools/mazda_re/`) changes two tables in
KSD5-3210X-C and the revision letter it reports: the speed limit keeps its 30 km/h value up the
speed range, and the map rows for 50, 60 and 140 km/h reach the low-speed plateau at a request of
1650. Requests up to 1320 map exactly as stock, the slew is stock, and stock-camera and openpilot
replays through the emulator are bit-identical to the stock image. The ceiling becomes 1117
delivered counts at every speed (622 from 50 km/h on stock). Emulated only as of 2026-12-05, not
flashed.

The interface sets `MazdaFlags.AUTHORITY_EPS` only when the EPS reports revision Z, and
`eps_model` then uses the patched tables (`AUTHORITY_MAP_ROWS`, `AUTHORITY_LIMIT_UNITS`). The panda
envelope is the same for both: on a stock EPS a request past 1320 delivers nothing more, and the
controller never asks past the request that first reaches the ceiling. With the learned response
(`speed_dependent.toml`, 2.55 m/s2 per 1200 counts at 37 m/s) the patched ceiling is about
2.4 m/s2 at 133 km/h, inside ISO 11270's 3 m/s2, and the 933 counts/s slew is about 2 m/s3
against its 5.

### Driver-torque headroom

The headroom is not the override. Its line is drawn from the 1200 rail, so under the 620 highway
ceiling a driver needs 54 counts before it cuts anything, against a p99 push of 34. Overrides were
pure muscle above 13 m/s. `STEER_OVERRIDE_BP` scales the command by the opposing driver torque
instead (15 counts keeps all of it, 50 none), the same share at every speed, before the headroom
limit runs.

The command may not exceed `STEER_MAX + (STEER_DRIVER_ALLOWANCE + driver_torque) *
STEER_DRIVER_MULTIPLIER`, with `STEER_DRIVER_MULTIPLIER` = 15 on this EPS (upstream's value is 1).
The panda enforces the same envelope, but from the min/max of its own last 6 samples
(`MAX_SAMPLE_VALS` in safety/declarations.h), while the controller sees one sample that is already
a control cycle old. At a multiplier of 15 one count of driver torque moves the ceiling by 15, so
when the driver fights hard enough to pin the command against it, a few counts of staleness put
every frame over the panda's line: route 00000148 seg 10 lost 171 consecutive frames (t+648.59 to
t+650.31, a 1721 ms hole in LKAS delivery) and the starved EPS dropped out of LKAS entirely.

So the controller bounds the ceiling with the most adverse driver torque in a window that spans
the panda's (`STEER_DRIVER_SAMPLES` = 10), instead of the newest single sample. The panda's max
over its window is at least the oldest sample in it, which this window also contains, so the
controller's ceiling can only sit at or below the panda's. It costs authority solely while the
driver is actively fighting, which is where yielding is the intent anyway. Only the bound on the
side being commanded can bind (`apply_driver_steer_torque_limits` clamps the opposite one to
zero), so the adverse extreme is the low end of the window when pushing positive and the high end
when pushing negative.

The overlap argument runs out once the controller falls a full panda window behind, and a longer
window cannot rescue that: replayed over the two fault routes, 70 ms of staleness breaks the
invariant for every window from 6 to 24 samples. So a small fixed margin in driver-torque counts
is carried as well (`STEER_DRIVER_MARGIN` = 2). Replay says 2 is what it takes: over 36,195
commanded frames, a margin of 0 leaves 7 frames above the panda's ceiling at 50 ms of staleness
and 1 at a margin of 1, while 2 leaves none at either 30 or 50 ms. It costs 30 counts of ceiling,
which widens the frames the ceiling actually trims from 2.1% to 3.0% on those two
driver-fighting routes.

## STEER_MAX: the controller commands delivered torque

Since 2026-12-05 `actuators.torque x STEER_MAX` (1200) is the LKAS_EFFECTIVE the controller
wants, not the 0x243 request. The carcontroller, per frame:

1. clips it to the delivered ceiling at ENGINE_DATA speed (`EPS_CEILING_LOOKUP`: the map's
   1117-count plateau to 30 km/h, 995 at 40, 622 from 50),
2. gives up the driver-override share (`STEER_OVERRIDE_BP` / `_V`),
3. slews it at the EPS's own 933 counts/s (`EPS_SLEW`, 9.33 a frame), from the torque the last
   request commands (settled; faded only while the request is making up the fade-in), so the
   command never leads what the wheel gets and a block's fade-out never erodes the command,
4. divides by the fade estimate while the EPS fades in after LKAS_BLOCK falls, so torque arrives
   in about 1 s instead of 2 s (`eps_model.FadeEstimate`, started 30 ms ahead of the block's edge
   so it never trails the EPS), but never past the map's knee (`eps_model.linear_limit`: above it
   the request moves 3.6 counts per delivered count and the panda's 10 a frame cannot follow the
   fade back down), and never while blocked, so a fading EPS is not chased with a growing request,
5. inverts the map into the request (`eps_model.request_for`), then the panda's request-space
   limits (`EPS_STEER_MAX` 1650, 10 a frame and 35 inside the flat zone, the driver window),
6. reports what the EPS applies for that request, settled and with its fade, as
   `actuatorsOutput.torque`.

So the torque controller, torqued, the saturation test and the UI bar all see the torque the
wheel gets, at every speed. Before, the request was the scale and the EPS's gain (1.41 delivered
per requested count below 40 km/h, 0.94 from 50) sat inside the plant, where the speed-binned
LAF had to absorb it. The friction term (31 counts the way the request last moved) is left to the
learned friction: correcting for it would flip its own sign. It applies to every Mazda EPS: the
legacy firmware shares the tune and adds only its 45 kph floor.

Tunes fitted on upstream's 800 requested counts (params.toml, the manual override) convert by one
constant, `TUNE_SCALE` = 1200 / (800 x 0.94), the highway gain where those single-number tunes are
fitted; the speed-dep seeds, delivered from version 4 (CX-9 2021 version 2), cover the rest of the
range. NNLC models were trained on request counts with the gain step inside, so they would run
about 1.5x strong below 40 km/h; NNLC is not used on Mazda.

Tested in closed loop against the dynamic model (`tests/eps_sim.py`, `TestClosedLoop`): fade-in
at 20 and 80 km/h, a 0.3 s block at 80 km/h, a speed sweep through the 40-50 km/h blend, and
random commands against the compiled panda safety. Open-loop replay of 69 logged segments
(2026-12-05): tracking error 64.6 -> 49.0 counts rms with the slew reference and knee cap above,
worst overshoot after a block 721 -> 231. Tried and not worth it: lead compensation of the 55 ms
input filter (10 ms less lag, no less error) and a panda rate rule past the knee (no gain).

## The EPS firmware model

`opendbc/car/mazda/eps_model.py` is the camera-torque path of `KSD5-3210X-C-00`, read from a
full flash image on 2026-12-05 (analysis archive on the Transcend drive,
`mazda_re/work/eps_fw_ksd5/`, summary `reports/eps_ksd5_firmware.md`). Per 4 ms tick: request x
1.43, a 55 ms low-pass, a 17-point odd-symmetric map interpolated over 10 speed rows, +-31 counts
of friction keyed to the sign of the request's change (0.64 s low-pass), an 18 ms low-pass, a 2 s
fade-in on every entry to torque (and a 2 s decay on leaving it), the 933 counts/s slew, then the
speed limit (1244 counts to 20 km/h, 1120 at 30, 995 at 40, 622 from 50).

Replayed against 0x241 LKAS_EFFECTIVE it is exact to the signal's resolution: 4.0 counts rms,
bias 0.8, over 507,513 active frames from 176 segments, every speed band within 6.2 rms (first
3 s of each segment excluded, where the model starts cold).

What it settles:
- The map gives 1.41 delivered counts per requested count up to 660 below 40 km/h, then 0.28
  to a plateau at 1320; 0.94 from 50 km/h, pinned at 622 by the limit. Between the two the rows
  blend linearly. This is the gain step the speed-binned LAF seeds were absorbing.
- There is no dead band. Zero delivery for a real request is the fade-in after LKAS_BLOCK falls,
  and partial delivery while LKAS_BLOCK is set is the fade-out (LKAS_BLOCK is 1 in every state
  but the torque state).
- There is no angle path: the 0x243 angle field feeds a disabled learner.

## LKAS_BLOCK and the non-delivery latch

### LKAS_BLOCK is not all-or-nothing on this EPS

On the pre-2022 EPS LKAS_BLOCK means low speed or hands off, and `steerFaultTemporary` follows it
once LKAS has been allowed. On the 2022 EPS the block is graded: above about 4 m/s a blocked EPS
still delivers a third to a half of the request (median LKAS_EFFECTIVE / LKAS_REQUEST 0.35 to
0.45), and under about 4 m/s applying nothing is simply what the car does while it is being
rolled around. LKAS_BLOCK alone cannot tell those apart; LKAS_EFFECTIVE can. Zero delivery
separates cleanly from normal operation: across 96k unblocked frames with |request| > 200 the
longest run of LKAS_EFFECTIVE == 0 is 2 frames, while blocked runs reach 183 frames.

### The latch

The camera latches CAM_LKAS.ERR_BIT_1 ("LKAS Fault: Restart the Car", `steerFaultPermanent`)
when it watches a request go nowhere for long enough. Both captured faults sat at the top of the
non-delivery distribution: routes 00000139 seg 14 and 00000148 seg 10 rank 1 and 2 of 92 segments
by non-delivery budget (1755 and 3552 count-seconds, against zero for 78 of them), so that is the
right quantity to bound even though the camera's exact predicate is still unknown.

`update_steer_undelivered` counts frames where the EPS reports LKAS_EFFECTIVE == 0 against a
request above `STEER_UNDELIVERED_MIN` (200 counts, well clear of the 4-count resolution).
After `STEER_UNDELIVERED_FRAMES` (20 frames, 200 ms, an order of magnitude clear of both the
2-frame benign tail and the 183-frame blocked runs) the carcontroller zeroes the command so the
camera stops accumulating whatever it accumulates. `apply_torque_last` follows the zero, so
delivery coming back ramps from zero at `STEER_DELTA_UP` (about 1 s to full) instead of stepping
into a request the EPS has not seen. That is the cost of the latch, and it is paid in the speed
range where the EPS was applying nothing anyway. Derivation:
`tools/mazda_long/analyze_lkas_nondelivery.py`.

The latch releases on LKAS_BLOCK clearing rather than on delivery returning, because once the
command is zero there is no request left to observe delivery of; keying the exit off our own
output would ramp back into the block and limit-cycle. The block bit is the EPS's own statement
that it is accepting LKAS again, and the entry condition already established that this particular
block is total.

`steeringPressed` does not gate entry. On route 00000148 seg 10 the driver steered with the
request through a whole 203-frame blocked run, so same-direction driver torque never unwound the
command (it walked to saturation) and the run spent the budget the latch was written to protect.
A driver fighting the request unwinds it below `STEER_UNDELIVERED_MIN` through
`apply_driver_steer_torque_limits`, so that case already cannot latch.

### Scope: defense in depth, not the primary protection

In both captures the EPS was applying nothing because it had been starved of 0x243 entirely: the
panda rejected every frame for 1.7 s (route 148, the rate-down mismatch and driver-torque
staleness above) or lateral was never armed panda-side (routes 116/117, the radar-silent guard
ordering in mazda-longitudinal.md). The controller, blind to that, ramped to the rail and held it
into a dead EPS. The starvation is the cause, and as of 2026-09-06 it is known to be sufficient
on its own: the EPS raises `LKAS_FAULT` about 0.6 s into the break and the camera faults 5.3 s
later whatever is requested afterwards (see below). The latch does not prevent that; it bounds
what the EPS is asked for while blocked. The stream itself is now kept alive by the panda's own
rejection report, read in carstate and acted on in the controller.

### Tried and rejected: a per-ignition cumulative budget

An earlier reading of route 139 blamed a per-ignition cumulative budget and normal MADS wind-up.
That is falsified in both directions: route 00000031 reached 6705 non-delivery frames with no
fault, and 148 faulted on roughly a third of 139's spend. Do not restore it.

### Telling the driver

Telling the driver is a slower decision than protecting the camera. The latch fires in 200 ms
because every frame past it spends the camera's budget, but a banner and a chime that fast turn
every rolling manoeuvre into noise. On the 2022 EPS `steerFaultTemporary` is
`steer_undelivered_alert`, which arms only when the latch has held for a further
`STEER_UNDELIVERED_ALERT_FRAMES` (80 frames, one second all-in) and the car is at or above
`STEER_UNDELIVERED_ALERT_MIN_SPEED` (12 mph) and the EPS is not flagging the block as its own
low-speed standby (`LKAS_TRACK_STATE`, below). Upstream turns `steerFaultTemporary` into
"Steering Assist Temporarily Unavailable" as a warning while the driver is on the wheel and a
soft disable hands-off: "TAKE CONTROL IMMEDIATELY", the loud chime, and under MADS the loss of
lateral 3 s later. On this EPS the sunnypilot car-specific hook (`car_specific.py`) swaps the
event for its `steerTempUnavailableSilent` form before the state machine sees it, so the driver
gets the small banner and one prompt chime and keeps whatever control state they were in. The
latch has already zeroed the command, so a soft disable would protect nothing the latch does not;
on the launches that armed it the block released within 0.7 s, well inside the 3 s soft-disable
timer, so all the escalation ever did was shout. The trade is that with ACC engaged the car
keeps its longitudinal through a road-speed steering dropout on the strength of the banner; on
the corpus that case is the three real blocks below, two of them followed by the camera's own
permanent fault. The banner clears with the latch when the block ends.

Below manoeuvring speed nothing is reported: an EPS applying nothing there is normal (77% of all
LKAS_BLOCK duty sits under 2 m/s, and 91.5% of the standstill and creep block under 1 m/s), the
driver's hands are on the wheel, and there is no lane keeping to have lost. This follows Honda,
which suppresses the same `steerFaultTemporary` for an expected LOW_SPEED_LOCKOUT below its own
minimum. `minSteerSpeed` cannot carry the threshold because this EPS has no lockout and it stays
0, so the speed lives in `CarControllerParams`. 12 mph sits inside the 2 to 15 mph range Honda's
per-car minimums span, and it is under the 4.6 m/s where route 148's block began.

The speed gate alone is not enough, and it was first drawn as if it were. A block the EPS carries
from standstill does not release on speed: over 605 launches in the corpus it releases about a
second after the car passes 3 m/s (median 1.09 s, p90 1.71 s), so the release speed is roughly
3 m/s plus a second of whatever the launch is pulling. 12% of launches release above 12 mph
overall, 22% at 1.5 to 2 m/s2 and 57% at 2 to 3 m/s2. Routes 0000014f (segs 14, 16) and 00000150
(seg 9) each armed the alert that way at 5.4 to 5.9 m/s on an ordinary launch, 0.4 to 0.7 s
before the block released at 6.3 to 6.5 m/s, with the driver on the gas and not one rejected
0x243 frame. The earlier "release band max 5.39 m/s" was a 38-episode subset.

The EPS's own `LKAS_TRACK_STATE` separates most of them. It is set through a block that began
at standstill (the low-speed standby; `TRACK_STATE = 1` implies `LKAS_BLOCK = 1` over 16k frames
with no exception) and clear for a block that began at speed, which is an EPS that dropped LKAS
mid-delivery: route 148's fault block (began at 4.6 m/s, `TRACK_STATE = 0` throughout), route
139's (set on its first frame only), the permanent fault on 00000013 seg 0 and an EPS dropout at
17 m/s on 00000102 seg 0. The alert therefore requires `TRACK_STATE` clear, read at arming like
the speed. The latch itself is unchanged: the command is still zeroed through a launch block,
only the banner is withheld.

`TRACK_STATE` is not enough on its own, and the first replay that said it was (51 firings over
3980 segments, 48 launches all with the bit set throughout) was wrong. Replaying the shipped
state machine itself over every captured drive (`tools/mazda_long/replay_undelivered_alert.py`,
4005 CX-5 2022 segments, 64 h, the mirror checked frame for frame against `carstate.py`) gives
12 armings with the `TRACK_STATE` gate: the 3 real blocks above and 9 more that are not. Those
nine all began at 0.0 to 0.1 m/s and lasted 13 to 44 s while the car crawled at up to 5.5 to
7.2 m/s, a standby the EPS carried from a stop through slow traffic, and in each the bit
cleared with the block still on. None has a rejected 0x243 frame or a camera fault anywhere near
it. What separates them from the three real blocks without exception is where the block began:
the real ones at 4.6, 17.3 and 20.3 m/s, the standbys at a stop. Of the 1915 `LKAS_BLOCK`
episodes in the corpus, 1660 begin below 0.5 m/s (a stop, read through wheel-speed
quantisation), 57 between 0.5 and 3 m/s (none of which ever latched) and every latched block
that began above 3 m/s and reached the alert was a fault. The alert therefore also requires the
block to have begun at or above `STEER_UNDELIVERED_ALERT_ORIGIN_SPEED` (1 m/s), the speed read
on the block's first frame and held until it releases. With it, the corpus arms 3 times in 64 h,
each one a real dropout, and the same 3 whether the hold is 1, 2 or 3 s or the `TRACK_STATE`
gate is kept or dropped (it is kept). Longer holds or higher speed gates alone do not get there:
3 s still lets one crawl through and 20 mph loses route 148. The cost is a block that began at a
stop and then really did die mid-drive, which stays a silent latch until the camera's ERR_BIT_1
reports it.

Above that speed a total block is already abnormal, so the hold only has to clear the transients:
over the corpus, non-delivery runs above 10 mph reach 30 frames (0.35 s) on every route that never
faulted, against 315 frames (3.71 s) on the two that did. One second all-in sits about 3x clear
of the benign tail and about 4x inside the fault, the same separation the 20-frame latch is drawn
from. The speed is read once, when the alert arms, so a car accelerating out of a block that
never lets go still gets told (route 00000148 crossed 5.9 to 7.6 m/s with zero delivery), while
one hovering at the threshold does not flicker.

## The car's own lane keep switched off (built 2026-10-03, on-car pending)

The EPS applies no LKAS torque while the car's lane keep is off, so with MADS on that state is
`stockLkasOff` (from `invalidLkasSetting`: CAM_SETTINGS both intervention bits clear, or
CAM_LANEINFO LANE_LINES 0). On a CX-5 2022 the LAS switch is the LANE_LINES path: every one of
16 edges on routes 0000024d, 00000251 and 0000027c came 0.02 to 0.05 s after a press on 0x9e
MSG_05 byte 1 bit 0, and across 66 h of drives LANE_LINES never read 0 without such a press or
without ERR_BIT (faded lanes read 1). The CAM_SETTINGS path is the one route 00000105 showed,
toggled by the wheel's TJA button.

A faulted camera also sends LANE_LINES 0, so LANE_LINES 0 with CAM_LANEINFO ERR_BIT or CAM_LKAS
ERR_BIT_1 set is not the switch. Read as one, it put mici's standing "LKAS is off" over the
camera fault's "LKAS Fault: Restart the car to engage" (route 55b9388c74f60c82/00000157, an AU
CX-5 2022 faulted from power-on).

**It pauses lateral, it does not disable it.** The first build (2026-09-25) disabled MADS. The
panda then dropped its own lateral three heartbeats later (`mads_heartbeat_engaged_check`, fed
`selfdriveStateSP.mads.enabled`) and only re-arms on an ACC main, MADS button or cruise-engage
rising edge, so a software resume would be refused and the only way back was a cruise cycle.
Now `mads.py update_stock_lkas` pauses an enabled MADS (`silentLkasDisable`), cruise engaged or
not. MADS stays enabled, the panda keeps lateral allowed, and `stockLkasOff` sits in
`GEARS_ALLOW_PAUSED_SILENT`, which blocks the paused state's silent resume while it holds. LKA
back on clears it and the paused state resumes on its own, with no cruise cycle and no button. A
request for lateral while LKA is off (MADS button, main-on, unified engagement) enters paused the
same way and is refused aloud ("Lateral Disabled / LKAS is off"), so it starts when LKA does. A
disable in the same frame (the MADS button, main off, the brake under disengage-on-brake) wins
over the pause, and so does a later one, because a paused MADS is still enabled.

**Telling the driver.** mici shows a standing "Lateral Disabled / LKAS is off" alert (PERMANENT,
`Priority.LOW`, silent) for as long as LKA is off. tizi has no alert: its border already shows
lateral off. MADS publishes the hold as `selfdriveStateSP.zoompilot.madsLateralHeld` and
`UIStateSP.update_status` reads it as MADS off, so the border (and mici's status dot) stays
purple under cruise and blue without, not the override grey of a brake pause.

**The EPS re-arms.** When LKA comes back on, the EPS holds LKAS_BLOCK with TRACK_STATE (byte 6
0x14) for 3.00 to 3.08 s from the edge, then takes torque 0.02 to 0.38 s later. That is 7 edges:
routes 0000024d and 00000105, plus the camera's ERR recovery on 00000043, which re-arms the same
way. The timer ran with a zero request (0000024d, latched through it) and was not restarted by a
second edge inside it. An ordinary engagement at speed has no such block: 1 of 41 first
engagements above 15 m/s had one, and delivery took a 0.05 s median.

Carstate's `lkas_arming` is set on the edge and ends when the block reads clear at
`LKAS_REARM_T` (3.0 s) or later, or when the EPS delivers anything sooner. A clear block before
3 s is only the gap before the block rises (00000105: clear while off, set 0.02 s after the
edge). Delivery alone would be a poor end, because the EPS rounds requests under
`STEER_UNDELIVERED_MIN` to nothing on a straight road. Card publishes the flag as
`CarStateZP.lkasArming`. While MADS is enabled it raises `stockLkasArming`, which on mici is
"Lateral Disabled / Waiting for steering", and `madsLateralHeld` stays set until it clears. Lateral itself resumes at the edge, because the EPS only lifts the block with our frames
reaching it. While openpilot was not steering, the block stayed up (0x04) until it did, or until
the camera read LANE_LINES 2. Through the re-arm the 2022 latch zeroes the request and stays
silent (TRACK_STATE). The older EPS reports LKAS_BLOCK at road speed as `steerFaultTemporary`,
a soft disable that would cost MADS the lateral it is handing back, so `steerFaultTemporary` is
held false for `LKAS_REARM_FAULT_T` (4 s) from the edge. After that, a block is a fault again.
The older EPS's re-arm is not in the corpus.

## What LKAS_REQUEST is

The camera's lateral model works in radians and Mazda's labels call the field 0.005 deg per count,
but the EPS treats it like a torque command. The steering angle per count falls about threefold
with speed for openpilot on our CX-5 (0.027 deg at 8 to 15 m/s, 0.0086 at 30 to 40) and for the
stock camera's TJA on a CX-9 2021 (0.032 at 3 to 8, 0.0098 at 30 to 40); an angle target at
0.005 deg per count would give a constant gain. An angle-error model explains about 3% of motor
torque. Correlational (the request also rises in curves), but two cars and two controllers agree.

STEER_ANGLE_RATE stays at the DBC's 0.25 deg/s per count. The camera's firmware reads it at 0.3,
but on our logs d(steeringAngleDeg)/dt is 1.08 x the reported rate (r 0.985), and the angle
itself reads high if anything (learned steerRatio 18.1 against the 15.5 spec), which points the
other way from 0.3.

## LKAS_FAULT and the camera's ERR_BIT_1

The camera's ERR_BIT_1 ("LKAS Fault: Restart the Car", the cluster's "Front Camera Sensor System
Malfunction" once the HUD frame forwards ERR_BIT) follows a bit the EPS raises first:
`STEER_RATE.LKAS_FAULT`, byte 6 bit 5, decoded since 2026-09-06. Over 64 h and 16 camera faults
it is set before 15 of them, the camera follows 5.25 to 5.55 s after every known onset, and it
never clears (57 runs). The camera is reacting to the EPS, not to our request: `000001bb` had
commanded zero for 5.25 s when it faulted, and the March lateral-only drive_02 faulted at 16 m/s
on zero requests. The bit is decoded for the log and tooling; the driver-facing fault stays the
camera's own.

The 2026-10-20 corpus pass (4788 segments) holds the same shape everywhere: no LKAS_FAULT run
shorter than 0.5 s, none that cleared (the three apparent recoveries are segment boundaries), and
in every run that started inside a segment the camera latched ERR_BIT_1 + ERR_BIT_2 4.6 to 5.5 s
after the onset. ERR_BIT_1 never appears without ERR_BIT_2 (0 episodes), so the
`steerFaultPermanent` mapping on ERR_BIT_1 sees only the latch. Static analysis of the camera's
own firmware (FSC 67XK2, the dealer images) agrees: its LKA fail-safe latch trips on LKAS_FAULT
held 5 s, on 0x240/0x241 timeouts and counter or checksum errors, or on monitored vehicle frames
going bad, and clears only at power-up. Routes 00000263 to 00000265 start with the bit already
set: a device restart inside an ignition cycle inherits the EPS's fault. There is nothing to
recover once the bit is up; prevention is the only defense, which is what the rejection report
below is for.

What raises it, on the eleven onsets captured: a break in the 0x243 stream of about 0.6 s (ten,
counting three comma restarts), and twice a ramping request into a zero-delivery standby at a crawl
from a stop, which 406 near-identical stretches in the corpus did not reproduce (the
first-activation hold below). The breaks were all panda rejection bursts (routes 00000116/00000117:
MADS armed before the panda's radar-silent guard; 00000139 and 00000148: the 25-versus-12 rate-down
and driver-torque staleness; drive_02 and 00000013 in March and July: commands past the 800-count
limit of the time). Each cause was fixed in turn, but the mechanism behind all of them is the
panda's own: a rejection resets its rate-limit reference to zero, so a controller that keeps
ramping is rejected on every later frame. The panda reports the fact directly: every transmit its
tx hook refuses goes back on the `can` stream with `src = bus + 0xC0` (192 for bus 0), and a third
parser in `get_can_parsers` (`Bus.loopback`, `CAM_LKAS` at nan frequency so it never touches
`canValid`) counts our refused torque requests each cycle as `lkas_rejected`. A nonzero count
restarts the controller's ramp from zero, which is the one command the panda accepts after a reset;
the report lands one or two card cycles behind the refusal. Refused zero-torque frames are not
counted: the tx hook refuses every LKA frame while the panda is not controlling, and a zero the
controller already sent carries nothing it needs. The closed-loop test in
`opendbc/car/mazda/tests/test_mazda_steering.py` runs the real controller through the compiled safety model
with the report delayed one, two and three cycles and bounds the outage at the driver-sample
staleness plus that delay (route 148's stale sample) and at exactly the delay for a lone reference
reset, against the EPS's 60 frames; the same scenario starves the EPS for the rest of the run
without the report.

Byte 6 of `STEER_RATE` takes five values: `00` free, `04` block (no lane lines, or nothing
arriving), `08` hands-off, `14` block with `LKAS_TRACK_STATE` (standby from a stop, the 3 s
hands-on timer), `24` block with `LKAS_FAULT`. The cluster warning became visible with opendbc
`ebfefb47b6` (2026-08-26, `ERR_BIT` forwarded in the HUD frame; reverting it would hide the
car's own detector) and more frequent with `80bb222e8b` (2026-08-29, `STEER_DELTA_DOWN` 25 to 12
with the panda left at 25: routes 00000139, 00000148), matched panda-side on 2026-09-01. Not yet
run: the EPS/FSC DTC read (`tools/scripts/car/read_dtc_status.py`, parked, before clearing).
Full investigation: zoompilot-research notes/mazda-camera-fault-2026-09-06.md.

### The first-activation hold

The crawl onsets (0000001a, 000001bb seg 1, and 000001e8 seg 0 on 2026-09-08 at 0.41 m/s: no
0x243 gap over 22 ms, no rejection) are each the EPS's first LKAS activation of the ignition
cycle, in standby (`14`), delivering nothing, with the driver holding 9+ counts against the
request; the bit follows 0.25 to 0.30 s after the first nonzero frame. No other of 106 cached
first activations combines those, and the same combination later in a drive never faults. The
0x243 status bytes are identical in faulting and clean windows. carstate (steer-to-zero EPS) holds
`steer_first_engage_hold` until the first nonzero `LKAS_EFFECTIVE` of the cycle while BLOCK and
TRACK are set below `STEER_UNDELIVERED_ALERT_ORIGIN_SPEED` (1.0 m/s), and the controller zeroes
the command. Over 84 seg-0 logs it spans all three request-to-fault windows and no delivered
frame. Full investigation: zoompilot-research notes/mazda-lkas-startup-2026-09-09.md.

## The camera's own TJA/CTS state

Some gen1 trims carry a physical TJA button on the wheel, CRZ_BTNS bit 11 (byte 1, bit 3), and
the camera runs its own lane-centering state machine behind it: 0x440 `TJA` reads 0 off, 2
armed, 3/4/5 active, and 0x243 from the camera carries a real torque request whenever it is
active. Upstream never sees any of this: it statically blocks the camera's 0x243/0x440 for the
life of the safety mode, so stock LKAS, TJA and CTS are dead with a panda fitted and the dash
only ever shows openpilot's HUD frame. We pass the camera through instead (`mazda_fwd_hook`),
so disengaged driving is stock, and that makes the handover matter.

Ownership rule as of 2026-09-08: the camera owns 0x243/0x440 whenever openpilot is not steering.
`mazda_openpilot_controlling` is `controls_allowed_lateral`, or `controls_allowed` only when the
panda's MADS is off (then lateral follows cruise). Before that it was either axis, and under
stock long cruise alone claimed the addresses: route 00000018--5655da2c1c seg 15 had MADS off,
MRCC on, the camera's CTS active and requesting up to 640 counts, our idle zeros at the EPS and
no icon on the dash, for 35 s at 27 to 40 mph.

What the logs show when the camera is armed while openpilot steers (routes
f0ffadc70bb6477d/0000007b, 06d95d85cae87470/00000018): the camera requests torque on most
frames, the panda drops every one, the EPS executes ours, and the camera's byte 3 churns
(`TJA_TRANSITION`, dropped 4 to 3 to 2 around lane loss and overrides). No fault bit, no nag,
no rejection. The actuation is safe; the risks are the camera's internal state and stock CTS
taking the wheel the instant MADS lateral drops with cruise off. One owner reports the cluster's
camera warning at that cadence; it is not in the CAN log.

### The button on this car (route 00000018 seg 12, frame level)

A TJA press with MRCC off arms MRCC (CRZ_AVAILABLE 0 to 1, PEDALS ACC_OFF 1) 80 ms later and the
camera reads TJA 2. A press with MRCC armed only toggles the camera (seg 11: 2 to 0, MRCC stays
armed). The wheel's MRCC master is CRZ_BTNS `BIT1`, active low (0 = pressed, seg 12 t=21.88): it
disarms MRCC and the camera's TJA drops to 0 with it. The camera's lane-centering state is a
sub-state of MRCC armed. On tja_cts_route_29 a press is 2 or 3 wire frames with bit 11 set, the
camera's 0x440 `TJA` changing 21 ms after the FIRST set frame, from any state: it acts on the
press edge and toggles.

### The TJA button as the MADS switch, second attempt (built 2026-09-09, on-car pending)

The first attempt (2026-09-03 to 09-08) failed because every press also toggled the camera, so
MADS and the camera's TJA were in phase or out of phase by luck. The fix is to own the camera's
state ourselves: whenever we steer, the camera is pressed off on its own bus. Then the button has
one meaning, it alternates the two lane-centering systems:

| Press from | Result |
| --- | --- |
| MADS off, camera off (or armed) | MADS on; the press arms the camera (and MRCC, stock); we press the camera off within 1 s |
| MADS on, camera off | MADS off; the press arms the camera; we press it off within 1 s, so nobody steers until the driver presses again |
| any, MRCC button (BIT1 low) | stock: MRCC and the camera both off; MADS untouched |

The second row changed on 2026-09-09 after a user report on the first build: TJA press, MRCC
button, TJA press left MADS off with the camera armed, and stock TJA engaged a few seconds later
because the camera owns 0x243 when we do not steer. The camera is never needed with a panda
fitted, so the press is no longer gated on lateral: any time 0x440 `TJA` reads nonzero the
camera is pressed off, steering or not. The panda accepts the byte-exact bus-2 frame in every
state (it only reaches the camera and can only toggle its lane centering). The stockLkas
warning still fires only while openpilot steers.

MRCC becoming armed on the first press is the button's stock behaviour. It is armed, not
engaged; SET still has to be pressed. From 2026-09-18 the controller also undoes the arm when
MRCC was off before the press (below): the arm is a side effect of a button the driver declared
as the lateral switch, and it starves the white wheel of its cruise-off window.

**REMOVED 2026-09-25 (opendbc a02b4a5415).** The bus-2 press is the car's own lane-keep switch:
route 7c735af5fce56485/00000105 (2026-09-12) drove with CAM_SETTINGS `LKAS_INERVENTION_ON1` 0
after the controller pressed the camera's button, and the EPS applied none of our request with
no block and no fault. openpilot now never writes CRZ_BTNS on bus 2 (the panda refuses it), and
the setting is read into `invalidLkasSetting` (both intervention bits clear, or LANE_LINES 0).
With MADS on that holds lateral only (`stockLkasOff`, paused until LKA is back: "The car's own
lane keep switched off" above); with MADS off it stays upstream's whole-system no-entry. The design below is kept as history;
its leftovers (`stock_tja`, `Buttons.TJA`, and their tests) went on 2026-10-10.

**1. Camera press on bus 2** (`CarController.update_camera_tja`, opendbc b697d69be6, removed). Carstate
reads `stock_tja` live off the parsed 0x440 (0 when the camera is stale, never latched: the
camera drops its own arm, seg 9 +470 ms). Whenever `stock_tja != 0`, ONE CRZ_BTNS
on bus 2 with `TJA_BUTTON` set, `CTR = crz_btns_counter + 1`, every other byte the wheel's idle
pattern (`00 09 ff Cx 00 00 00 00`), `create_button_cmd(bus=2, Buttons.TJA)`. The forwarded
real stream supplies the release. `TJA_PRESS_INTERVAL_T` 1 s between presses (0x440 period
0.563 s plus parser latency), `TJA_PRESS_MAX` 3 per arming episode, reset when the field reads
0, so a driver re-arming it under us is handled again. Not gated on the declaration: any Mazda
that ends up steering with the camera armed (route 7b, feature off) gets the same press.
Panda: `{MAZDA_CRZ_BTNS, MAZDA_CAM, 8, .check_relay = false}` in both TX lists (skipped by the
relay watchdog and static blocking, so the wheel's 0x09d keeps forwarding); the tx hook accepts
the bus-2 frame only while `mazda_openpilot_controlling()` and byte-exact
(`mazda_cam_tja_press_msg_valid`: bit 11 plus the idle pattern, any counter, no other button);
bit 11 on bus 0 is refused outright. Fwd hook untouched.

**2. If the camera does not clear.** One interval after the third press with `stock_tja` still
nonzero: keep steering (the panda blocks the camera, actuation is safe) and set
`CS.stock_cts_stuck` once per episode. Carstate consumes it into a `STOCK_CTS_ALERT_T` (0.1 s)
`stockLkas` pulse and the Mazda hook in `car_specific.py` swaps upstream's no-entry for
`mazdaStockCtsActive` (never raised by the code; dropped from the schema 2026-10), a 4 s WARNING ("Stock CTS Is Still On / Press the TJA button to switch
it off"), no NO_ENTRY, no disable. It fires only on this failure, never on a healthy
engagement, which was the 09-08 objection to the permanent banner.

**3. Declaration** (restored: main 10c7367925 + d2242a1365 via the revert of 43223ce41b,
opendbc caf74ae8bb + 68bf13d185 by hand). `MazdaTjaButton` toggle, `MazdaFlagsSP.TJA_BUTTON`,
the safety param bit, `mazda_tja_button` driving `mads_button_press` from bit 11,
`button_owns_lateral` in mads.py (`allow_always`, `no_main_cruise`, UEM blocked), carstate's
lkas button event. The MRCC-main guard is KEPT in the panda, against the earlier draft of this
plan: `acc_main_on` is never written when declared. The panda's MADS
(`mads.h m_update_control_state`) exits lateral on the acc_main falling edge unconditionally,
so with MRCC still on the main edge the MRCC master button would kill the panda's lateral while
the software's MADS stayed on (a controls mismatch, our torque refused), and the table's third
row would be false. Undeclared cars stay byte-identical (`TestMazdaTjaMads`, the mads.py A/B
tests).

**4. White HUD.** Built 2026-09-18 on the decision's terms (below): `TJA = 2` only, under
`mads.enabled` with the camera idle and no visual alert, never 3 to 5, with chinna244's
finding as the load-bearing constraint — the body reads the field, so the frame allowlist and
the fail-closed default are the design, not belt-and-suspenders.

**5. Handover checks on the car.** MADS off by the button with cruise engaged at speed: our
0x243 is vetoed the frame lateral falls and the camera's flows; measure the EPS echo across the
switch for a torque step (the camera starts from its own ramp). MADS on with the camera armed:
up to 1 s of blocked camera requests before the press lands; nothing reaches the EPS but ours.

**Order of work.** Bench on the CX-9 (engine running, panda controlling): (a) one bus-2 frame
flips 0x440 `TJA`, wheel-side counter untouched; (b) the duplicated counter (ours at n+1, the
next real frame at n+1) is accepted, else two frames 30 to 70 ms apart at n+1, n+2; (c) toggling
active CTS at speed shows nothing on the cluster. Then drive with the camera armed at start:
`stock_tja` reads 0 within 1 s of every engagement, `mazdaStockCtsActive` never shows. The
declaration is a toggle, default off, so it lands with the press; declare it only after the
press is proven. Fallback if the camera ignores a panda-originated frame: 2 becomes a NO_ENTRY
and the toggle stays off.

Tests: `[0x09d, 2]` in `TX_MSGS`; `test_cam_tja_press` over the eight MADS/cruise/lateral states
of `test_stock_passthrough`, exact payload accepted only while steering, every other bus-2
button bit refused in every state; `test_tja_button_never_pressed_on_the_car_side`;
`TestMazdaTjaMads` (both main edges guarded when declared, incl. the PEDALS path under alpha
long); carstate `TestStockTja` (live, stale, the one-shot pulse) and `TestTjaButtonEvents`;
`test_mazda_tja_press.py` (press cadence, cap, reset, a lateral pause not resetting, alpha
long); `test_camera_tja_press_bytes`; the golden tx unchanged; mads `TestMadsTjaButton`;
`TestMazdaStockCtsEvents` (WARNING only).

### The press-induced MRCC arm and the undo (built 2026-09-18, merged 2026-09-25, opendbc 74fdc8686f)

The undo and the white wheel below live in `opendbc/sunnypilot/car/mazda/mads.py`
(`MadsCarController` on the controller, `MadsCarState` decoding the TJA and MRCC buttons and the
raw PEDALS arm, and the two frames' builders), as sunnypilot's other brands keep their MADS code.

The arm cannot be prevented: the wheel's TJA frame reaches every bus-0 ECU directly, and PEDALS
reflects it ~80 ms after the press edge. Left standing, it is cruise armed by a button the
driver declared as the lateral switch, and it holds `mrcc off` false so the white wheel below
never displays after the first press. When MRCC was OFF before the press, the controller
answers with the driver's own MRCC master press. The pre-press sample is carstate's previous
stable state, because PEDALS can show the arm in the same cycle as the edge.

- The frame is the wheel's exact master-press shape: every button idle, `BIT1` low, byte
  signature `00 81 fe Cx` with only `CTR` variable (`create_mrcc_off_cmd`). The panda accepts
  it only on a declared car while the live arm is up (`mazda_acc_armed`: CRZ_CTRL bit 17 stock,
  PEDALS bits after teardown). A lookalike that is not the exact shape is refused in every
  state, so a composite command cannot borrow the cancel exception.
- One press per 200 ms slot, at most three per unreconciled arm. 200 ms is both the body's
  discrete-press ceiling (icbm.md: taps past ~5 Hz are dropped) and the stand-down pace: the
  disarm reaches PEDALS ~80 ms after a press plus the 50 ms confirm, so the next slot reads the
  cleared state. Nothing sends while PEDALS reads disarmed, where a master press would arm
  instead of disarm.
- Stand-downs: any wheel button (the driver's own cruise presses own the stream), the held TJA
  press, a radar or stock-ECU session transition, and openpilot's own cancel or resume (waited
  out, not aborted). Five raw-off frames confirm the arm is gone. If no arm ever appears, the
  undo gives up after 1 s of brake-free time — PEDALS holds both cruise bits low under braking,
  so the clock runs brake-free cycles only.
- ICBM stays suppressed for the whole TJA hold: the wheel's press pattern owns the CRZ_BTNS
  counter stream until release. The physical master press also publishes as a `mainCruise`
  button event (latched against the parser's startup zeros), which the ICBM readiness gate in
  the openpilot tree consumes: a held master press freezes ICBM's synthesized presses.

Undeclared cars ship byte-identical: no parse, no undo, no safety exception. Tests:
`TestMrccUndo` and `TestMrccUndoShipsDark` in `test_mazda_tja_press.py`,
`TestMrccButtonEvent`, and `TestMazdaMrccOffCleanup` on the safety side.

### The white wheel (built 2026-09-18, merged 2026-09-25, opendbc dbd88fa682)

With the camera's own TJA off the dash has no steering telltale while openpilot steers: the
camera's 0x440 TJA reads 0, and ours stays 0. The white wheel draws it again on the camera's
own HUD frame. At the 2 Hz alert cadence, when the camera's current CAM_LANEINFO payload is
exactly an allowlisted idle base, `TJA = 2` is XORed in (`apply_mads_white_hud`). Anything
else — an unknown or stale camera frame, a payload off the allowlist — passes through
untouched.

Display needs all of: `MazdaTjaButton` declared, MADS active, the camera frame live, no active
visual alert, no wheel button activity (TJA, the MRCC master, SET+/-, RES, DISTANCE, ICBM's
synthesized presses, openpilot's cancel/resume), and cruise verifiably off — raw PEDALS low,
the filtered available and enabled low, and no radar or stock-ECU session transition — held
for 0.5 s (`MADS_WHITE_HUD_OFF_CONFIRM_FRAMES`). A state that turns unsafe is withdrawn on the
spot, outside the cadence. TJA 2 is not display-only; the body reads the same frame, which is
why the allowlist and the fail-closed default are the design (chinna244's finding, kept from
the 2026-09-09 note above).

The MRCC undo above is what makes the window reachable: without it, the press-induced arm
keeps cruise-off false after the first press. Tests: `TestShipsDark`, `TestWhiteWheelGate` and
the allowlist tests in `test_mazda_mads_white_wheel.py`, plus the interface raw-latch tests.

### The hands-on-wheel frame (mapped on the car 2026-09-30, route 00000267)

Every alert with the `steerRequired` icon (saturation, driver monitoring, the quiet EPS-standby
banner, the disable alerts) also goes to the car's own dash as the hands-on-wheel code in
0x440, at the 2 Hz alert cadence and only above the LKAS speed floor. Which bits draw the text
was mapped by cycling four codes under cruise at 28-47 mph, 6 s on and 6 s off, and matching
the driver's clock against the frames in the rlog:

| 0x440 code | radar echo (`CRZ_CTRL`) | cluster |
| --- | --- | --- |
| `HANDS_WARN_3_BITS=7` + `HANDS_ON_STEER_WARN` + `HANDS_ON_STEER_WARN_2` (the frame since March) | `HANDS_OFF_STEERING=1`, nibble 9 | text, 4 of 4 |
| `HANDS_ON_STEER_WARN` + `HANDS_ON_STEER_WARN_2` | nibble 9, no hands-off | nothing |
| `HANDS_WARN_3_BITS=7` + `HANDS_ON_STEER_WARN` | hands-off, nibble 1 | nothing |
| `HANDS_ON_STEER_WARN_2` alone | nibble 8 | nothing |
| `HANDS_ON_STEER_WARN` alone (shipped 09-29 to 09-30) | nibble 1 | nothing, route 00000260 |

The radar copies 0x440 byte 7's low nibble into `CRZ_CTRL.HANDS_ON_STEER_WARN` and raises
`HANDS_OFF_STEERING` on the 0b111 code; the text needs the code and bit 59 together, so the
radar's hands-off state comes with it. It is a status flag: across 115 logged runs with it set
the radar's accel command never dropped, cruise never cancelled and the master cylinder never
moved. The camera's own frames with `HANDS_ON_STEER_WARN` are lane-departure warnings, not a
hands-off warning: bit 57 and bit 58 are `LDW_WARN_LL` / `LDW_WARN_RL` as the DBC says (79 of 79
left-bit onsets 0.9 m from the left line, 63 of 63 right-bit onsets from the right). Nothing in
the corpus shows a stock hands-off frame, so the frame above is the only one known to draw.

Two traps for anyone repeating this. The panda drops our 0x243/0x440 and forwards the camera's
own whenever openpilot is not controlling (`mazda_openpilot_controlling`), so a parked injection
with card stopped puts nothing on the bus and the src 128 echoes are the camera's frames.
Parked, the radar also reports cruise unavailable and mirrors nothing. The map has to be
driven, with cruise or MADS lateral on.

`DashSteerWarning` (carcontroller.py) decides when the frame goes out. The device alert is the
primary channel and is untouched. The dash mirrors it under cruise and under MADS-only alike,
with three rules from the corpus (264 warning windows). It goes out only while openpilot is
steering (`latActive`), which already keeps it off the dash at a standstill and through an EPS
block, where openpilot drops lateral for the banner's duration. It never starts inside the 2 s
quiet window after lateral or cruise comes on: the driver is on the button, and the EPS-standby
banner outlives the block that raised it, which is how it reached the dash on about 1 in 25
engagements. And once the driver cancels or touches the brake while the alert is up it is
withdrawn at once and stays down until the alert clears. Anything the last frame asserted
comes down outside the cadence, the same path as the white wheel. Tests:
`test_mazda_dash_warning.py`; the golden capture moved one frame (the slot inside the window of
the engaged steer ramp). Open: whether the cluster chime is louder with cruise off than on;
logs cannot record it, and the four mapped alerts were all under cruise.

**Only on a car with the head-up display (2026-11-28).** The text is drawn on the Active Driving
Display. A cluster without one chimes on the frame and shows nothing, so the frame goes out only
when `CarState.hud_fitted` is set. That reads `HUD_TYPE` in the cluster's display frame 0x4F3
(`CLUSTER_DISPLAY`, opendbc's old `MSG_10`, car bus, 10 Hz, byte 7 bits 4-3). The infotainment firmware reads the same field as
`MULTIDISPLD_HUD_TYPE`, next to `HUD_ACTIVE_B` (byte 6 bit 3): the VIP packs both out of 0x4F3
into its message 0x134 and `VBS_BUS_CAN_HEC_DispControl_Group` names them. Seven cars:

| Car | `HUD_TYPE` | `HUD_ACTIVE` driving | tilt status (byte 3 >> 3) |
| --- | --- | --- | --- |
| CX-5 2023 Premium Plus (ours, has the display) | 2 | 1 | 13, later 16 |
| CX-5 2024 Turbo Signature | 2 | 1 | 14 |
| CX-5 2025 Turbo Premium | 2 | 1 | 18 |
| CX-9 (`JM7` VIN) | 2 | 1 | 18 |
| CX-5 (`JM0` VIN) | 2 | 1 | 12 |
| CX-5 2025 Select | 0 | 0 | 0 |
| CX-5 2016 | 0 | 0 | 0 |

The type is an equipment report, not a setting: it is the same in every one of 130 logs of our
car from the first frame, while the tilt and brightness the driver picks (also echoed by the
infotainment unit in 0x4F2) move, and `HUD_ACTIVE` drops in park at the end of a drive.
Only our car is owner-confirmed; the rest are labelled from trim. A missing frame reads as no
display, so such a car loses the dash text and keeps the device alert. The radar's hands-off
pair under openpilot longitudinal follows the frame, so it is gated too. Dead ends: the as-built
pages on 0x40A carry no display bit (BF03 byte 5 is the headlights), and a VIN trim table only
decodes North American VINs. Tests: `TestHudFitted` in `test_mazda_carstate.py`, the `no_hud`
cases in `test_mazda_dash_warning.py`.

## Constants

| Constant | Value | Measurement | Routes |
| --- | --- | --- | --- |
| `STEER_STEP` | 1 (100 Hz) | EPS slews 12 counts per 12 ms 0x241 frame whatever the command cadence | stock camera drive census |
| `STEER_MAX` | 1200 delivered counts at every speed | scale of normalized torque to LKAS_EFFECTIVE; LAF seeds depend on it | design |
| `EPS_STEER_MAX` | 1320 request counts | the map's plateau below 40 km/h; the panda's `max_torque` | firmware |
| `EPS_SLEW` | 9.33 delivered counts a frame | the firmware's 933 counts/s; measured 921 p50 / 934 p90 on 1157 saturated ramps | firmware, 60 segments |
| `TUNE_STEER_MAX` / `TUNE_SCALE` | 800 / 1.596 | upstream's request scale at the highway gain 0.94: params.toml tunes, manual override | firmware |
| `STEER_DELTA_UP` / `STEER_DELTA_DOWN` | 10 / 10 request counts | the panda's rate; above the EPS slew at the 1.41 gain, so it never binds before it | design |
| `max_rt_delta` (panda) | 320 | 32 x max_rate_up, upstream's ratio | derived |
| `STEER_DRIVER_MULTIPLIER` | 15 | tuned for the 2022 EPS (upstream 1) | on-car tuning |
| `STEER_DRIVER_ALLOWANCE` | 15 | upstream | upstream |
| `STEER_OVERRIDE_BP` / `_V` | 15 to 50 counts against the command keeps 100% to 0% of it | the headroom above is on the 1200 rail and cut 0% of pressed frames above 13 m/s (620 ceiling) vs 6% below 5; this cuts 11-15% at every speed, 0.01% of unpressed frames | 408 segments, 2026-10-30 |
| `STEER_DRIVER_SAMPLES` | 10 | must span the panda's 6-sample window plus one control cycle | 00000148 replay |
| `STEER_DRIVER_MARGIN` | 2 counts | 0 frames over the panda ceiling at 30 or 50 ms staleness, 36,195 frames | 00000139, 00000148 |
| `EPS_CEILING_LOOKUP` | delivered ceiling, every gen1 EPS: 1117 to 30 km/h, 995 at 40, 622 from 50 | model 4.0 counts rms on 507k frames | firmware, corpus |
| `STEER_UNDELIVERED_MIN` | 200 counts | a request the EPS clearly should deliver; the firmware has no dead band, small zero runs are the fade-in | corpus, firmware |
| `STEER_UNDELIVERED_FRAMES` | 20 (200 ms) | benign zero-delivery runs max 2 frames, blocked runs 183 | 96k unblocked frames |
| `STEER_UNDELIVERED_ALERT_FRAMES` | 80 (0.8 s on top of the latch) | benign runs above 10 mph max 30 frames, faults 315 | corpus |
| `STEER_UNDELIVERED_ALERT_MIN_SPEED` | 12 mph (5.36 m/s) | block release median 3.13, p90 4.97, max 5.39 m/s (38 episodes); fault began at 5.9 | 00000148 |
| `STEER_UNDELIVERED_ALERT_ORIGIN_SPEED` | 1.0 m/s | 1660 of 1915 blocks begin below 0.5 m/s; every latched block that began above and armed was a fault, slowest 4.6 | corpus, replay_undelivered_alert.py |
| `steerActuatorDelay` | 0.14 s | lagd starts at 0.34; CX-5 drives learn 0.30 to 0.34 | 30 CX-5 routes, 10-10 to 10-30 |
| `steerRatio` (CX-5 2022) | 18.1 | paramsd learner, 2.9M samples | corpus |
| `LKAS_LIMITS.DISABLE_SPEED` / `ENABLE_SPEED` | 45 / 52 kph | pre-2022 EPS lockout hysteresis | upstream |
| `DASH_STEER_WARNING_QUIET_FRAMES` | 200 (2 s) | the EPS-standby banner at engagement lasts 1.8 s; 38 of 65 warning windows with a state change inside were it | corpus, 264 windows |

## Tried and rejected

- A winddown faster than the EPS's slew: the EPS still walks at 12 per 12 ms frame, the command
  just runs ahead of the wheel (gap p99 700 to 800 counts below 20 mph, max 1400).
- 12 counts per 10 ms frame (1200 counts/s): the same lead in miniature, on every ramp (until
  2026-10-20).
- A panda `max_rate_down` looser than the controller's: rejects every frame of a driver-override
  winddown (route 00000148).
- Scaling `STEER_MAX` down at speed to model the EPS ceiling: rescales every sub-saturation
  command and invalidates the LAF seeds; the ceiling is a separate clamp instead.
- Gating non-delivery on the LKAS_BLOCK bit alone: throws away the third to a half the EPS still
  delivers above 4 m/s.
- Releasing the latch on delivery returning: limit-cycles, because a zeroed command has no
  delivery to observe.
- Gating latch entry on `steeringPressed`: route 00000148 seg 10 spent 203 frames blocked with
  the driver steering along with the request.
- A per-ignition cumulative non-delivery budget: falsified by route 00000031 (6705 frames, no
  fault) and route 148 (faulted on a third of 139's spend).
- Alerting the moment the latch fires: every rolling manoeuvre becomes a chime.
- Withholding requests at a crawl until LKAS_BLOCK clears: over 757 startup blocks it withheld
  32,263 frames the EPS did deliver. Keying the first-activation hold on driver torque instead
  covered only the last 50-60 ms of route 000001e8, whose opposition built inside the window.
- The physical TJA button as the MADS lateral switch without owning the camera's state
  (`MazdaTjaButton`, first attempt, 2026-09-03 to 09-08): the same CRZ_BTNS frame reached the
  camera, so every press toggled our MADS and the camera's TJA together and their parity was
  luck (route 00000018: in phase on segs 7-9 and 15, out of phase after seg 12). A forwarded
  frame cannot be rewritten and dropping it opens a counter gap the camera validates. Rebuilt
  2026-09-09 on top of the bus-2 camera press (above).
- Keeping `acc_main_on` on MRCC with the button declared (the 09-09 draft plan): the panda's
  MADS exits lateral on the acc_main falling edge, so the MRCC master button would have killed
  the panda's lateral under a still-engaged software MADS. The guard stays.
- Inferring a panda rejection from the EPS's echo of the last request (`STEER_RATE.LKAS_REQUEST`
  matching none of the recent commands, shipped 2026-09-06 as `recover_from_rejection`): correct
  at the logged timing but latency-bound. The echo lands 10 ms after the command at the median
  and 20 ms at p90; a four-command history misfired 158 times over the 64 h corpus with 20 ms of
  extra latency and 25,000 times with 30 ms, each a drop to zero and a re-ramp. It also assumed
  every Mazda EPS echoes the request, unverified on the legacy units. The panda's own rejection
  report (above) is ground truth with no history window and no EPS assumption.
