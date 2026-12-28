# Mazda lateral on the 2022 EPS: evidence and design notes

This is the measurement record behind the steering side of the Mazda port: the 2022 CX-5 EPS
detection, the 1320/10/10 request envelope, delivered-torque control, the EPS firmware model,
the EPS's LKAS state machine and what carstate reads from it, low-speed gain, and the history of the camera's ERR_BIT_1 fault. The code is in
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
1320/10/10 request envelope (35 a frame inside the map's flat zone, below). Without the bit it
enforces upstream's 800/10/25.

`steerActuatorDelay` is 0.14 s: lagd starts from it plus 0.2 s, and CX-5 drives learn 0.30 to
0.34 s (30 routes, 2026-10-10 to 10-30). Of that, 10 ms is our 0x243 to the EPS's echo and 60 ms (p75 110) the echo
to LKAS_EFFECTIVE (96 windows, 60 dynamic segments, 2026-10-20). The CX-5 2022 `steerRatio` of 18.1 comes from the paramsd
learner over 2.9M samples; 15.5 is the factory spec.

## The request envelope: 1320 / 10 / 10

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

### Driver-torque headroom

The headroom is not the override. Its line is drawn from the 1200 rail, so under the 620 highway
ceiling a driver needs 54 counts before it cuts anything, against a p99 push of 34. Overrides were
pure muscle above 13 m/s. `STEER_OVERRIDE_BP` scales the command by the opposing driver torque
instead (15 counts keeps all of it, 27 none), the same share at every speed, before the headroom
limit runs. The upper end is the EPS's own: it leaves its torque state for 3 s, then fades back in
over 2 s, once its filtered driver torque passes 768 internal units against its own LKAS torque for
1.5 s, and 0x240 reports that sensor at 10/256, so 30 counts here. With the old 50, 10 of the 36
block onsets in the 16a to 16e drives (2026-12-06) were that exit, all with lateral active and the
driver opposing at 29 to 36 counts: the command was still pushing when the EPS gave up.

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
   limits (`EPS_STEER_MAX` 1320, 10 a frame and 35 inside the flat zone, the driver window),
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

## LKAS_BLOCK and the EPS state machine

Until 2026-12 this section described a non-delivery latch and a first-activation hold drawn from
the logs. The firmware (KSD5-3210X-C-00, zoompilot-research `modules/eps/ksd5/notes/10_lkas_45000.md`)
replaced both with its own rules, and the emulator (`sh2a-eps-emu`, branch `mazda-cx5-flash`)
confirms the two that matter.

### What the EPS does

Its LKAS state machine applies torque only in state 6. `LKAS_BLOCK` (byte 6 bit 2) is every other
state, `LKAS_TRACK_STATE` (bit 4) is the standby states, everything but 4, 5 and 6, and
`LKAS_FAULT` (bit 5) is the latched fault, state 7.

- It drops to standby below 0.5 km/h and re-arms only after 3.0 s continuously above 1 km/h. That
  is the launch block: it releases about a second after the car passes 3 m/s.
- Driver override: its LPF'd driver torque (k = 412) above 768, against the sign of its own LKAS
  torque, for 375 ticks (1.5 s) drops it to standby; then the 3 s gate and a 2 s fade-in.
- Hands-off (byte 6 bit 3) is a flag only. Torque continues.
- Fade: 0 to 1 over 2 s on each entry to state 6, a 2 s decay otherwise. What it applies while
  blocked is fade x map(request), which is the "partial delivery while blocked" of the old notes.
- Start-up check: once the car first moves (above 1 speed unit), the request must read exactly
  zero for 60 ticks (0.24 s), or it latches U053B, state 7, for the ignition cycle. The check must
  pass before states 4 and 6 are reachable at all.
- `LKAS_FAULT` sources, all of them: 0x243 absent 0.6 s, its counter repeated or checksum bad 10
  times, its LDW field 1 or 2 for 1 s, a request step over 2200, the start-up check, and 0x242
  faults. Delivering nothing is not one. The camera latches ERR_BIT_1 on `LKAS_FAULT` held 5 s.

Emulator, drive 00000279 seg 0, first 60 s: a request of 300 sent before the EPS first engaged
latched `LKAS_FAULT` (byte 6 `24`) at 19.0 s, as the car first rolled, and it never steered. A
request of 600 on every one of the 1328 blocked frames after it engaged left every state
transition where the unmodified replay had it, with no fault.

### The start-up hold

carstate's `steer_startup_hold` is set until the EPS has reported `LKAS_BLOCK` clear once since
carstate started, and the controller sends exactly zero while it is. The start-up check passes
before the EPS can first leave standby, so the hold withholds nothing it would have applied: over
257 first segments that start blocked, not one frame was delivered before the first clear. It
is the firmware's own reading of the three crawl faults (0000001a, 000001bb seg 1, 000001e8 seg
0) that the old first-activation hold was drawn around: a ramping request into the first standby
of the cycle, which is exactly the check. A device restart inside an ignition cycle with the EPS
already steering sees the block clear on its first frame and holds nothing.

### No latch

Nothing in the firmware faults on a request it is not applying, so the command rides through a
block unchanged and the fade-out is not cut short. The old latch zeroed it after 200 ms of zero
delivery and ramped back from zero at `STEER_DELTA_UP` when the block lifted, about a second of
lost torque after every launch block, override and re-arm, protecting against nothing. The two
camera faults it was drawn from (routes 00000139 and 00000148) were 0x243 starvation by panda
rejections, now handled by the rejection report below.

### Telling the driver

`steerFaultTemporary` on this EPS is `steer_refused_alert`: `LKAS_BLOCK` with `TRACK_STATE`
clear, so the EPS in state 4 or 5 or faulted rather than in a standby, held
`STEER_REFUSED_ALERT_T` (1.0 s), at `STEER_REFUSED_ALERT_MIN_SPEED` (12 mph) or above when it
arms, with torque asked for since the refusal began: the EPS echoing a nonzero request, or the
panda's rejection report counting a refused one. It holds until the refusal ends. Standby never
alerts: it is a stop, a launch, a driver override or the lane-keep re-arm, and the driver has
either caused it or is about to see it lift.

The ownership term is what makes a refusal ours to report. When the panda refuses our frames the
EPS reads zeros, but the rejection report says we tried (routes 00000116, 00000148). When lateral
switches off at speed the EPS shows the same `04` block with only zeros behind it, which is not a
dropout. The first version asked only for a nonzero request in the 2 s before, and on its first
drive (00000171 seg 13, 2026-12-06) it showed the banner for 7.4 s while the driver took over and
slowed into a car park; the same shape had armed it on 00000183 segs 3 and 8.

Replayed over the cached corpus (3877 segments, 63.3 h, the cache of
`tools/mazda_long/replay_undelivered_alert.py`, rejections counted while lateral was active) it
arms 5 times, each a real dropout beside a camera fault or a rejection burst (00000013, 00000102,
00000116, 00000148, drive_02). The old latch-and-origin-speed rule armed 3 times, on 13, 148 and
102, and the new rule reaches those earlier (9.2 against 16.1 s, 50.3 against 52.2 s, 58.0
against 58.7 s). The old rule needed an origin-speed gate to skip standbys carried from a stop;
`TRACK_STATE` read as the state machine defines it already does.

Upstream turns `steerFaultTemporary` into a soft disable hands-off. On this EPS `car_specific.py`
swaps the event for its `steerTempUnavailableSilent` form, so the driver gets the small banner and
one prompt chime and keeps whatever control state they were in. Below 12 mph nothing is reported,
as Honda does under its LOW_SPEED_LOCKOUT; `minSteerSpeed` stays 0 because this EPS has no
lockout, so the speed lives in `CarControllerParams`.

## Crawl: the low-speed gain

Upstream's torque controller holds a constant ~85 to 105 delivered counts per degree of wheel error
at every speed (`KP_INTERP` falls as the lateral acceleration per degree rises). At a crawl this
wheel does not move below about 450 counts and then slips at 25 to 73 deg/s, and the EPS's slew
(933 counts/s) takes 0.5 to 1 s to back the torque off, so the command limit-cycles: the low-speed
wobble of the 16a to 16e drives. A stick-slip plant fitted to those drives (inertia, viscous,
Coulomb and stiction friction, centring spring, per speed band) driven by the real controller,
carcontroller and EPS model reproduces it: holding a straight wheel at 3 to 4 m/s, 9 to 10 torque
reversals and 12 to 19 deg rms error.

`LOW_SPEED_KP_SCALE_BP` / `_V` scale the torque controller's kp: x0.6 at 2 m/s, x0.4 at 3, back
to x1 at 7.5. `LatControlTorqueExtZP` applies it to whichever tune runs, and to the torque-space
override PID. On the plant it ends the cycling at every speed (0 reversals, 3 to 8 deg error in
place of 12 to 24, a 3 m/s 45 deg turn's late error 20 deg in place of 65), and holds with
friction +-30%, 3x inertia or half the centring spring. A flat x0.4 below 3 m/s left the wheel
stuck 12 deg short at 1 m/s, hence the climb back at 2. Halving the fitted viscous damping still
cycles; adding damping on rate helps only partly and is not shipped. The integrator stays frozen
below 5 m/s, as upstream has it.

## Stopping the wheel on target (built 2026-12-06, simulated, on-car pending)

Route 00000173 (2026-12-06, tune v1, big model): handed back 300 and 420 deg out at 3.6 and
4.9 km/h with the plan near straight, the wheel came back at 304 and 462 deg/s and went 57 and
70 deg past centre. Hands off at 5 to 7 km/h it wound to 179 deg for a request that peaked near
94. After a pegged turn at 13 km/h it fell from 230 to 67 deg against a target near 165.

The cause is the same each time. The controller reverses its command when the error changes
sign, and the EPS takes torque off at 933 counts/s: full torque is still 1064 counts at the
crossing and 612 counts 70 deg later.

**What the firmware allows** (KSD5-3210X-C in the emulator, our own 0x243 request steps on drive
00000279 at 28 km/h, `tools/mazda_long/wheel_stop/emu/fb.py` in zoompilot-research). The slew is
the same in both directions, 931 to 934 counts/s, and applies to torque coming off as much as
going on: a reversal from -972 counts crosses zero 1.04 s later. The output starts to move 12 to
40 ms after the request does. The one term the firmware adds after the slew is the
lateral-acceleration trim that 0x243 ANGLE_ENABLED switches on. With the bit set it is not
rate limited (4700 counts/s seen) and raises no fault, but it is clamped to +-124 counts and
follows the car's lateral-acceleration sensor, not the request (10.5 x ACC_Y against 1.43 x
request): it sat at one clamp or the other for the whole run. It is no way round the slew. On
stock firmware the torque cannot be taken off faster, so the reversal has to start earlier. The
angle firmware (zoompilot-research `eps_angle/`) writes into that same post-slew slot and is the
fix at the source.

**The plant.** Eight routes (16a to 16e, 170, 171, 173), hands off, below 8 m/s, angles to
420 deg: delivered torque = spring x angle + damping x rate + friction, with no inertia worth a
term (the fit puts it at zero). Damping 2.5 counts per deg/s from 1.6 m/s, about 4.5 at walking
pace; spring 3.5 to 12 counts/deg from 2 to 6.75 m/s; Coulomb friction 200 counts, breakaway up
to 450. Driven open loop by the logged LKAS_EFFECTIVE it follows the logged wheel to 13 to 18 deg
rms through 230 deg turns at 2.5 to 5 m/s, and reproduces the two hand-back overshoots (69 and
82 deg for 57 and 70) with the walking-pace band fitted to them.

The angle project's column family (65 h of this car, 13 members, inside +-90 deg,
`eps_angle/plant/REPORT.md`) is the independent check. It also finds no identifiable inertia,
and the same damping in fast motion (its fitted 4.2 to 11.5 counts per deg/s under-predicts peak
rate by 1.3 to 1.7x; halved, it matches). Its spring is three times stiffer (12 to 19
counts/deg): the wheel is stiffer near centre than at 200 deg. And it found that the damping
that best fits one event does not carry to the next (more than 8x spread, not repeatable). So
the prediction is scored against both, with damping from x0.3 to x2.4.

**The term.** With torque coming off at the slew S, d(torque)/dt = -S = spring x rate + damping x
d(rate)/dt, so a wheel turning at w stops after
(damping/spring) x (w - (S/spring) ln(1 + spring w/S)) degrees, plus w x 0.1 s of loop delay.
`WheelStopModel.travel` is that; the torque controller's proportional term acts on the angle the
wheel will stop at rather than the one it is at (`LatControlTorqueExtZP.apply_wheel_stop_prediction`,
logged as the PID's derivative). It uses the measured rate, so a wrong damping moves where the
brake starts, not whether the wheel gets there: too little leaves some of today's overshoot,
too much stops it early and the proportional term carries it in. Three rules keep it out of the
way:

- It works on the rate the wheel closes on its target, wheel rate minus the request's own. A
  wheel keeping pace with a moving request gets nothing; on the wheel's rate alone, tracking a
  turn-in lost 5 to 10 deg rms in the simulation. A request leaving a held wheel counts the
  same way, which starts the unwind out of a pegged turn earlier.
- Full to 3 m/s, gone by 4.5. The drive's failures were all at or below 3.6 m/s. Run to 8 m/s it
  still helped on our plant, but on the angle project's family it cost v2 up to 6.5 deg rms
  following a +-40 deg request at 5.5 to 7 m/s and left v1 short of a 50 deg step at 4.5 to
  5.5 m/s. Replaying the eight routes through the controller, the command is identical on every
  frame from 4.5 m/s up (about 89% of the active time).
- Over that range it takes the place of the tune's derivative (v2's KD), which is the same brake
  sized by hand. Both together stopped the wheel short and stepped it in.

Not while the driver turns the wheel, and not under a torque-space override (jerk-aware, NNLC).

**Every steer-to-zero EPS** (`get_wheel_stop_model` returns the model wherever `minSteerSpeed` is 0). The
slew is the firmware's and the spring is each car's own tune (STEER_MAX x lateral acceleration
per degree / latAccelFactor, floored at 3.5 counts/deg). The damping and that floor are this
CX-5's: a CX-8, a CX-9 or a swapped EPS in an older body runs on them unmeasured.

**Simulation** (real v1 and v2 tunes, the carcontroller's clip, slew and request steps, the EPS
model at its 4 ms tick). On our plant, 99 hand-backs from 90 to 420 deg at 1 to 3 m/s across
damping x0.3 to x2.4, spring x0.5 and x2, friction +-30%, 3x plant lag and 5 deg/s rate noise:

| | overshoot, mean (max) | settled within 10 deg | torque reversals |
|---|---|---|---|
| v1 | 50.8 (138) to 2.0 (24) deg | 5.51 to 1.34 s | 3.2 to 0.2 |
| v2 | 38.8 (130) to 1.9 (24) deg | 4.81 to 1.38 s | 2.8 to 0.2 |

No case overshoots more. Five v2 cases, all at 3 m/s with a wheel lighter or stiffer than
modelled, settle 0.3 to 0.6 s later where there was little overshoot to remove. On the angle
project's family (hand-backs from 45 and 90 deg, 50 deg steps, a +-40 deg sine and a 70 deg ramp
out and back, at 1.5 to 7 m/s, 13 members): v1 is worse in 0 of 325 and better in 95; v2 is
worse in 8 and better in 52, the 8 all at 1.5 or 3 m/s and all by 0.2 to 0.3 s of settling or 1
to 1.5 deg rms. Request shapes on our plant: the turn-in and cut-back of t = 118 s tracks at 36
deg rms for 64 (v1) and 31 for 45 (v2); nothing above 4.5 m/s moves; a straight wheel held at 1
to 6 m/s improves from 12.0 to 10.1 deg rms (v1) and 8.5 to 7.3 (v2).

**What it does not fix.** A wheel pegged at the ceiling does not start back until the torque
has fallen from 1144 to about 800 counts (0.25 to 0.5 s at the slew), and then follows the
slewing torque at about 190 deg/s: straightening from 247 deg at 13 km/h takes about 1.9 s
however it is commanded, and the model asked for it in 1.0 s on route 173 (t = 652 s). The
prediction takes that exit from 87 to 74 deg rms on v1 and 68 to 64 on v2, no more. Only
starting earlier helps (the plan further ahead than lateralDelay), or the slew itself (the angle
firmware). The plant, the closed-loop rig, the family cross-check and the replay are in
zoompilot-research `tools/mazda_long/wheel_stop/`.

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
edge). Delivery alone would be a poor end, because the EPS rounds small requests to nothing on a
straight road. Card publishes the flag as
`CarStateZP.lkasArming`. While MADS is enabled it raises `stockLkasArming`, which on mici is
"Lateral Disabled / Waiting for steering", and `madsLateralHeld` stays set until it clears. Lateral itself resumes at the edge, because the EPS only lifts the block with our frames
reaching it. While openpilot was not steering, the block stayed up (0x04) until it did, or until
the camera read LANE_LINES 2. Through the re-arm the 2022 EPS is in standby (TRACK_STATE) and the
refusal alert stays silent. The older EPS reports LKAS_BLOCK at road speed as `steerFaultTemporary`,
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
Malfunction" once the HUD frame forwards the camera's fault), when it is an EPS fault, follows a bit
the EPS raises first (sun or a blocked view set it too, see the fault class below):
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
from a stop: the EPS's start-up check (the start-up hold above). The breaks were all panda rejection bursts (routes 00000116/00000117:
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

### The camera's fault class

ERR_BIT in CAM_LANEINFO (0x440, bit 40) is only the lowest bit of a 3-bit class, FAULT_CLASS (bits
42 to 40), so ERR_BIT alone neither tells an EPS fault from a camera that cannot see nor shows class
4 at all. From the camera's firmware (GSH7-67XK2-K decompiled; the class masks and timers are the
same in KDD1-A and B61L-P):

| Class | Meaning |
|---|---|
| 1 | a vehicle or EPS frame fault, `LKAS_FAULT` held 5 s among them |
| 2 | a passing condition; the only class that leaves ERR_BIT_1 clear |
| 3 | sun, glare or fog |
| 4 | internal |
| 5 | view blocked or dark (30 s), blurred (600 s) or out of focus (1 s) |
| 7 | any other fault |

Byte 7 bit 5, VIEW_MONITOR, comes on when the camera's view monitor trips. Classes 3 and 5 are
conditions that clear; every class 1 and 4 in the logs with the EPS bit in view followed
`LKAS_FAULT`, and none cleared.

Route 85d88b45455d79b3/00000341, a dark road: VIEW_MONITOR came on at 10.6 m/s with the wheel
straight, class 5 (`030000000005f060`) 31.4 s later and for 104 s, with ERR_BIT_1 and ERR_BIT_2 on
0x243 and no `LKAS_FAULT`. Openpilot steered throughout. The HUD frame then forwarded ERR_BIT only,
so the cluster got class 1. Since 2026-12-26 `create_alert_command` forwards the whole class; class 0
and 1 give the same frame as before. VIEW_MONITOR and byte 6's 0x80 and 0x20 are not forwarded.
Carstate still tells a faulted camera by ERR_BIT and ERR_BIT_1 (the LAS switch above, the FSC settle
gate), and card logs the class and the flag as `CarStateZP.cameraFaultClass` and `cameraViewMonitor`; zoomlink's lateral
report lists the onsets. None of it alerts, disengages or changes the steering.

Limits: three class 5 events in 175 h of logs, the flag 31.4, 31.5 and 174 s ahead; the tester's own
camera image (-S) was not read, what the cluster shows for each class
has not been seen, classes 2 and 7 were never logged, and no log has class 3 or 5 with cruise engaged.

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
| `STEER_OVERRIDE_BP` / `_V` | 15 to 27 counts against the command keeps 100% to 0% of it | all of it given up before the EPS's own override exit at 30 counts (768 internal) held 1.5 s; the 50 of 2026-10-30 left 10 of 36 block onsets to that exit | firmware, 16a to 16e |
| `STEER_DRIVER_SAMPLES` | 10 | must span the panda's 6-sample window plus one control cycle | 00000148 replay |
| `STEER_DRIVER_MARGIN` | 2 counts | 0 frames over the panda ceiling at 30 or 50 ms staleness, 36,195 frames | 00000139, 00000148 |
| `EPS_CEILING_LOOKUP` | delivered ceiling, every gen1 EPS: 1117 to 30 km/h, 995 at 40, 622 from 50 | model 4.0 counts rms on 507k frames | firmware, corpus |
| `STEER_REFUSED_ALERT_T` | 1.0 s | non-delivery runs above 10 mph max 0.35 s on routes that never faulted, 3.7 s on the two that did | corpus |
| `STEER_REFUSED_ALERT_MIN_SPEED` | 12 mph (5.36 m/s) | Honda's per-car minimums span 2 to 15 mph; route 148's fault began at 5.9 | 00000148 |
| `LOW_SPEED_KP_SCALE_BP` / `_V` | x0.6 at 2 m/s, x0.4 at 3, x1 from 7.5 | ends the crawl limit cycle on the fitted stick-slip plant, robust to friction +-30%, 3x inertia | 16a to 16e, 2026-12-06 |
| `WHEEL_STOP_DAMPING_LOOKUP` | 4.5 counts per deg/s at 0.75 m/s, 2.5 from 1.6 | least squares on hands-off moving frames; walking pace from the two hand-backs | 16a to 16e, 170, 171, 173 |
| `WHEEL_STOP_SPRING_MIN` | 3.5 counts/deg | the fitted spring from 1.2 to 3 m/s, where the tune's own falls below it | same |
| `WHEEL_STOP_LAG` | 0.1 s | the firmware answers a reversal in 12 to 40 ms (emulated); the rest is the loop's own delay. 0.08 to 0.12 score alike in simulation | firmware, simulation |
| `WHEEL_STOP_SPEED_FADE` | x1 to 3 m/s, x0 from 4.5 | where both plant sets agree it helps; to 8 m/s it cost v2 tracking on the angle project's family | simulation |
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
- The non-delivery latch (2026-08 to 2026-12): zeroed the command after 200 ms of zero delivery and
  ramped back from zero when the block lifted. Nothing in the firmware faults on an undelivered
  request (emulator, 1328 blocked frames at 600), so it only cost torque after every block.
- Alerting on every block or every non-delivery: the EPS's standby (TRACK_STATE) is a stop, a
  launch, an override or a re-arm.
- Withholding requests at a crawl until LKAS_BLOCK clears, every time: over 757 startup blocks it
  withheld 32,263 frames the EPS did deliver. Only the first clear of the cycle is held, which the
  start-up check makes free.
- A low-speed kp scale of x0.5 or x0.6 at 3 m/s: x0.5 cycles with friction x1.3, x0.6 hunts.
  Damping on steering rate in place of the scale: helps only partly.
- Dropping the fade-in boost: the target is reached in 1.2 to 2.5 s instead of 0.5 to 1.1, for a
  few degrees less overshoot.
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
