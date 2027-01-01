# Chevrolet Volt 2017-18 steering

The Volt's EPS turns a lane-keep request into steering force through its power-assist curve, so the
same extra 0.1 Nm does 3 to 8 times more near the 3 Nm limit than near zero. openpilot commands the
steering force and the carcontroller inverts the curve. Code: `opendbc/car/gm/eps_model.py`.
**Not driven on a car yet.**

## From the firmware

OS 42692392, calibration 84076332 (2017 Volt). Two Infineon XC2000 processors; this is the first one.

| Step | Address |
|---|---|
| `0x180` parsed, checksum checked | `C5AEE0` |
| Limit 3.0 Nm at every speed, slew 10 Nm/s to 60 km/h, 6.5 at 120 | `C4B3B8` |
| Request added to hand torque | `C82636` |
| Assist curve: three slopes, two parabolas, by speed | `C2DCB4` |
| Request added again 1:1 | `C5E1EC` |

`0x184` LKATorqueDelivered is taken before the curve. It follows the request at 0.98 to 1.

## From public drives

1130 one-minute segments of 30 Volts (comma's commaCarSegments), openpilot steering in 403 of the
minutes. Lateral acceleration is speed x yaw rate; the car's own acceleration signal does not match
the steering geometry.

- Hand and request torque added together follow one curve, whoever steers.
- Torque needed for a lateral acceleration, on cars left out of the fit: the inverse curve is within
  0.1 Nm on average at every level, a straight line within 0.2. Scatter 0.38 and 0.43 Nm rms. Below
  35 km/h the inverse is up to 0.3 Nm low.
- The PID tune this replaces had a good feedforward, within about 0.3 Nm. What it lacked: an
  integrator, learning, a friction term, and a correction that moves the car the same amount anywhere
  on the curve.
- openpilot's 3.3 Nm/s ramp holds the request for one frame at a time as a rule (90% of the time three
  or fewer), and 0.2% of frames sit at 3 Nm. The panda's limits are unchanged.

## Simulated

Real curvature from the drives, the real controllers, and a plant with friction, delay and a push the
controller does not know about. Error in lateral acceleration in curves, m/s2:

| Car | PID before | Now (v0 tune) |
|---|---|---|
| As modelled | 0.24 | 0.07 |
| The rare assist tune | 0.25 | 0.12 |
| 25% stronger, another tune | 0.28 | 0.11 |
| 20% weaker, slow | 0.15 | 0.11 |
| 25% weaker, rare tune, much friction | 0.13 | 0.21, then 0.10 once learned |

## Open

- Which assist tune a car runs. All but one have the same shape within 4%.
- A clamp at `[3D2E]` after the limiter, whose value was not found.
- The EPS's damping and return terms, and its motor limits.
- Whether other years and GM cars share the curve. Only `CHEVROLET_VOLT` uses it.
- The neural lateral model for this car was trained on the request, so it is off here.
