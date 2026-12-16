# Steering excitation mode

Open-loop steering torque runs for measuring the steering plant: torque in, wheel angle out, up to the
whole of what the EPS delivers. Torque steering only (on the angle EPS: Steer by Angle off).

**Empty, straight, flat road with a free lane on both sides. Hands just off the wheel, ready to take it.**
Touching the wheel, the brake or a blinker ends a run at once and steering goes back to normal.

## Drive

1. Offroad: Settings > Developer > "steering excitation" (or `echo -n 1 > /data/params/d/LateralExcitationMode`).
   The setting clears itself when the car is switched off.
2. Start the car, engage, and hold one of the speeds on screen with cruise: 30, 50, 70, 90, 110 km/h
   (19, 31, 43, 56, 68 mph). Any order; the screen lists the speeds that still have runs left.
3. After 2 s of straight, steady driving (under 0.3 m/s² of lateral acceleration, at any speed) a run starts by itself: "Active step 50% L". Between runs
   openpilot steers normally and brings the car back to the lane centre.
4. Each speed takes 4 to 5 minutes (23 to 29 runs). A run that is stopped is tried again, three times at most.
5. "Excitation finished": pull over, switch off, upload the route with all logs.

## Runs, per speed, weakest first

| Shape | What | Levels |
|---|---|---|
| step | +level, then -level once the projected path says turn back; left-first and right-first, twice each | 25, 50, 75, 100 % of the EPS ceiling |
| sine | 3 to 5 periods under a Hann window at 0.25, 0.5, 1 Hz and at the fastest frequency the EPS's slew still reaches the level | up to 100 % at 0.21 Hz from 50 km/h |
| sweep | 0.4 to 3 Hz in 8 s | 25, 50 % (higher levels are slew limited to the same thing) |

The ceiling is 1117 counts up to 30 km/h and 622 from 50 km/h (`opendbc/car/mazda/eps_model.py`). Under
40 km/h a full-ceiling sine would need more than a lane, so there the ceiling is only touched by the steps.

## Limits

ISO 11270 allows 3 m/s² of lateral acceleration and 5 m/s³ of lateral jerk (0.5 s average). A run ends at
2.8 m/s², at 4.5 m/s³, or 1.3 m from the line the car was on; a step turns back at 2.4 m/s² or when its
projected path reaches 0.8 m. Lateral acceleration here is steering-angle curvature times speed squared,
which leads the car's own; the shape, the jerk and the path use the change since the run started, and the
2.8 m/s² limit also applies to the whole value, taking the larger of the steering angle's and the yaw rate
times speed (the angle offset can absorb a sustained turn). `test_lateral_excitation.py` plays every run against cars up to 4 times as
responsive as this one and checks the limits hold.

Expect up to about 1 m of sideways movement on the strongest steps and 1.3 m on the 0.21 Hz sine.
