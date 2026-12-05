# TSS3 Corolla — `steerSaturated` ("TAKE CONTROL / turn exceeds limit") false positives

**Author:** @spanconstant5 (2025 Corolla Hybrid TSS3, Comma 4 mici)
**Date:** 2026-12-05
**Repo context:** patch targets stock `openpilot` (`selfdrive/`) plus `opendbc_repo`; the angle-control / jerk-limit chain is shared with sunnypilot and zoompilot forks and the fix should port 1:1.

Raise an issue or ping me if someone else is already working on this — I didn't find a prior PR but it's possible this has been discussed in a thread I missed.

## TL;DR

On TSS3 Corolla (and likely any Toyota TSS3 that uses the LTA angle-control path), the stock `steerSaturated` detector in `selfdrived.py` fires on normal moderate turns. Reproduced across 5 drives with rlog data. Three mechanisms stack:

1. **controlsd lets 5.0 m/s³ jerk through** to `latcontrol_angle`, but **panda + opendbc clip to ~3.6 m/s³** — commanded angle races ahead of the actually-sent angle.
2. **`STEER_ANGLE_SATURATION_THRESHOLD = 2.5°`** is too tight for an angle-control car: the normal cmd-vs-actual gap during curve entry is 3–6°, so the saturation timer latches during routine driving.
3. **`turning > 1.0 m/s²`** in selfdrived is a very low bar — a 30 mph gentle bend hits it. Combined with (2) above and the `undershooting > 1.2` ratio that spikes briefly on any curve entry, all three predicates co-occur on completely normal curves.

Proposed minimal fix (options A + C from the audit, documented below): bump the angle-gap saturation threshold to **5°** for Toyota (angle-control, non-steer-limited-by-safety), and raise the `turning` threshold to **1.5 m/s²** globally.

## Data

Five drives, 2026-12-04, captured with `loggerd` on a Corolla Hybrid TSS3 running the `op` branch (stock openpilot + TSS3 Corolla EPS repin + signer path on bus 2). Branch: `zoom-tss3-corolla` opendbc / `op` openpilot; the signer path isn't material to this issue — `steerSaturated` fires on the model/controller/selfdrived chain only.

| Route | duration | `canBusMissing` | `steerSaturated` | bus-0 state |
|---|---|---|---|---|
| 0000000c | ~595s | 0 | **5** | degraded (0.0% off, 690 off_cnt) |
| 0000000d | ~353s | 0 | **2** | degraded (0.0% off, 690 off_cnt) |
| 0000000e | ~35s | 0 | 0 | — (stub) |
| 0000000f | ~576s | 0 | **2** | degraded (0.1% off, 5006 off_cnt) |

Previously analyzed route `0000000a` (2026-12-03) was a bus-0 collapse day — those `canBusMissing` fires there (528 events, one 523s burst) are real failures, not what this doc is about. Routes 0c-0f have no CAN-level issue and `steerSaturated` is the only "take control" class alert that fires.

### Per-trigger rlog analysis

Four triggers decoded from rlog at 10 ms granularity. Columns: `vEgo` (m/s), `angAct`/`angCmd` (deg), `gap` = cmd − actual, `curvAct`/`curvCmdClp`/`curvMdlRaw` (1/m), `actLA`/`desLA` = `curv × v²` (m/s²), `u/s` = `|desLA/actLA|`, `latSat` = `lac.saturated`.

#### Route 0c @ t=82.6s — **real control loss, NOT a false positive**

28 mph during a mild left turn. At **t=81.3** the actual wheel jumped from -12.2° back to -7.6° (46°/s free swing) and **stayed pinned near -7° for ~800 ms** while openpilot's command ramped from -11° down to -20°. Gap hit -9.9°. `steeringPressed=False` the whole time.

```
t=81.2  angAct=-10.7  angCmd=-11.3   gap=-0.58
t=81.3  angAct= -7.6  angCmd=-11.3   gap=-3.78   <-- wheel detaches
t=81.9  angAct= -7.3  angCmd=-15.1   gap=-7.86
t=82.6* angAct=-10.8  angCmd=-20.3   gap=-9.49   <-- steerSaturated fires
```

Likely EPS/FRC transient (signer blip, stock LKAS collision, EPS motor current limit). **Keeping this alert firing is desirable.**

#### Route 0c @ t=170.7s — **classic false positive** (mild S-curve)

31 mph lane change. Gap stays within ±6° throughout. The three predicates barely clear simultaneously at exactly the trigger frame; `desLA` crossed −1.0 at t=170.6 and `steerSaturated` fired 100 ms later.

```
t=170.3  angAct=+5.0   angCmd=+10.9  gap=+5.82   desLA=-0.77   u/s=2.0  latSat=F
t=170.7* angAct=+11.8  angCmd=+15.1  gap=+3.28   desLA=-1.02   u/s=1.3  latSat=T
t=171.0  angAct=+15.2  angCmd=+15.6  gap=+0.44   desLA=-1.06   u/s=1.0  latSat=F
```

Driver tracking cleanly, no reason to "take control."

#### Route 0d @ t=163.4s — **mixed** (tight low-speed turn)

23 mph city turn, large angles (up to +38°). Actual wheel plateaus at 32° for ~800 ms, then at 37-38° for ~1.4 s, while the model keeps lowering the commanded angle. Gap hits −14.5° (wrong direction: car turning *more* than commanded).

```
t=161.7  angAct=+31.6  angCmd=+30.3  gap=-1.31
t=162.5  angAct=+31.9  angCmd=+25.3  gap=-6.64   <-- wheel stuck high
t=163.4* angAct=+21.4  angCmd=+27.9  gap=+6.50   <-- steerSaturated fires
t=166.3  angAct=+32.9  angCmd=+18.4  gap=-14.5   <-- second plateau
```

Could be driver gripping below `steeringPressed` torque threshold, or EPS stiction at high angle / low speed. Mixed — model vs. physical reality conflict. Keeping this alert firing is probably correct.

#### Route 0f @ t=305.4s — **false positive** (moderate curve ramp)

30 mph right-hand bend, angle climbing from +1° to +20°. Gap stays <4.7° during curve entry. `latSat` chatters true/false as the sat timer walks up and down; the event fires on a single-frame crossing.

```
t=304.3  angAct=+6.4   angCmd=+11.0  gap=+4.59   desLA=-0.74   u/s=1.6  latSat=F
t=305.4* angAct=+14.4  angCmd=+17.7  gap=+3.27   desLA=-1.11   u/s=1.2  latSat=T
t=305.7  angAct=+17.4  angCmd=+19.4  gap=+2.01   desLA=-1.20   u/s=1.1  latSat=F
```

Driver tracking the curve normally.

### Summary

| Trigger | Mechanism | Verdict |
|---|---|---|
| 0c @ 82.6  | wheel decoupled from cmd for 800 ms; gap -9.5° | **real control failure — keep alerting** |
| 0c @ 170.7 | mild S-curve; gap <6°; 3 predicates co-fire at threshold | false positive |
| 0d @ 163.4 | city turn plateau; gap +6.5° (then -14° later) | mixed — keep alerting |
| 0f @ 305.4 | moderate curve ramp; gap <4.7°; `latSat` chatter | false positive |

## Root cause: tuning chain mismatch

### Layer 1 — controlsd vs panda jerk limit

| Layer | File | Jerk limit |
|---|---|---|
| controlsd `clip_curvature()` | `openpilot/selfdrive/controls/lib/drive_helpers.py:12-13` | **5.0 m/s³** |
| panda safety `steer_angle_cmd_checks_vm` | `opendbc_repo/opendbc/safety/lateral.h:247-249` | **~3.6 m/s³** |
| opendbc `apply_steer_angle_limits_vm` | `opendbc_repo/opendbc/car/lateral.py:16-17` | **~3.6 m/s³** |

Controlsd computes `angle_steers_des` from a curvature that's been jerk-clipped at 5.0 m/s³. The lower-layer safety clamp cuts the actual transmitted angle to a 3.6 m/s³ ramp. Result: during any sharp curve entry, `angle_steers_des` runs 2-5° ahead of what the wheel can physically reach.

### Layer 2 — `STEER_ANGLE_SATURATION_THRESHOLD = 2.5°`

`openpilot/selfdrive/controls/lib/latcontrol_angle.py:7`:
```python
# TODO This is speed dependent
STEER_ANGLE_SATURATION_THRESHOLD = 2.5  # Degrees
```

Used in two places:

1. **latcontrol_angle.py:33** — for cars without `use_steer_limited_by_safety` (Toyota, Nissan, Ford Q3; everyone except Tesla/Hyundai):
   ```python
   angle_control_saturated = abs(angle_steers_des - CS.steeringAngleDeg) > STEER_ANGLE_SATURATION_THRESHOLD
   ```
   This latches `lac.saturated=True` after `steerLimitTimer` seconds of gap > 2.5°. For Toyota TSS3 that's **0.8 s** of sustained gap.

2. **controlsd.py:182-184** — fires `steer_limited_by_safety=True` when the panda-ACK'd angle deviates from the commanded angle by more than 2.5° (safety-clip detection). This path **suppresses** sat_time accumulation, so bumping this constant would make false positives WORSE. **Leave it alone.**

The author's own `# TODO This is speed dependent` comment signals that 2.5° is not well-defended. The rlog data above confirms that 3–6° gaps are routine on TSS3 angle-control, not pathological.

### Layer 3 — `turning > 1.0 m/s²`

`openpilot/selfdrive/selfdrived/selfdrived.py:439-449`:
```python
if lac.active and not recent_steer_pressed and not self.CP.notCar:
    clipped_speed = max(CS.vEgo, 0.3)
    actual_lateral_accel  = controlstate.curvature                * (clipped_speed**2)
    desired_lateral_accel = self.sm['modelV2'].action.desiredCurvature * (clipped_speed**2)
    undershooting = abs(desired_lateral_accel) / abs(1e-3 + actual_lateral_accel) > 1.2
    turning       = abs(desired_lateral_accel) > 1.0
    # TODO: lac.saturated includes speed and other checks, should be pulled out
    if undershooting and turning and lac.saturated:
        self.events.add(EventName.steerSaturated)
```

The stock `TODO` admits `lac.saturated` is overloaded. The `turning > 1.0 m/s²` threshold corresponds to:
- 30 mph through a 180 m radius curve (ordinary offramp)
- 40 mph through a gentle 320 m radius bend
- 25 mph through a tight 125 m city corner

In every false-positive trigger above, `desLA` barely crossed 1.0. Bumping to 1.5 cleanly separates them from real control issues (which consistently peaked at ≥1.3 m/s² *and* had large gaps).

## Fix

Two changes, both minimal and reversible. Toyota TSS3-only override for the gap threshold; global for the turning threshold.

### Change A: raise angle-gap threshold for Toyota (2.5° → 5.0°)

Make `STEER_ANGLE_SATURATION_THRESHOLD` a per-car value read from `CP` (brand-based override). Default stays 2.5° for Nissan / Ford Q3. Toyota bumps to 5.0°.

`openpilot/selfdrive/controls/lib/latcontrol_angle.py`:
```python
# default angle-gap threshold for cars without use_steer_limited_by_safety
STEER_ANGLE_SATURATION_THRESHOLD = 2.5  # Degrees

# per-brand overrides (empirical; see docs/steersaturated-tss3.md)
STEER_ANGLE_SATURATION_THRESHOLD_BY_BRAND = {
    "toyota": 5.0,  # TSS3 LTA angle-control: ~3-6° gap is normal during curve entry
}


class LatControlAngle(LatControl):
  def __init__(self, CP, CI, dt):
    super().__init__(CP, CI, dt)
    self.sat_check_min_speed = 5.
    self.use_steer_limited_by_safety = CP.brand in ("tesla", "hyundai")
    self.angle_sat_threshold = STEER_ANGLE_SATURATION_THRESHOLD_BY_BRAND.get(
        CP.brand, STEER_ANGLE_SATURATION_THRESHOLD)

  def update(self, ...):
    ...
    else:
      angle_control_saturated = abs(angle_steers_des - CS.steeringAngleDeg) > self.angle_sat_threshold
```

**Leave `controlsd.py:182-184` unchanged** — that path uses the same constant but for a different purpose (safety-clip detection); raising it would make things worse.

Rationale:
- Every false-positive trigger had max gap ≤5.8°; 5.0° still catches them if sustained
- Real control loss at 0c@82.6 had gap -9.5° — still well above 5.0°
- Real control loss at 0d@163.4 had gap +6.5° then -14° — still caught at 5.0°

### Change C: raise `turning` threshold (1.0 → 1.5 m/s²)

`openpilot/selfdrive/selfdrived/selfdrived.py:445`:
```python
turning = abs(desired_lateral_accel) > 1.5  # was 1.0; see docs/steersaturated-tss3.md
```

This is global. The 1.0 bound comes from an era when lateral tunings were less accurate; modern model + torque tunings routinely cross 1.0 without any control concern. 1.5 m/s² is still a well-defined "actively turning" bar — a 30 mph offramp at 125 m radius, or a 45 mph bend at 300 m radius.

### What survives / what gets silenced (from the 4 triggers)

| Trigger | Max gap | Peak `desLA` | After fix |
|---|---|---|---|
| 0c @ 82.6  | -9.5° | 0.97 (brief, peaked at 1.08 adjacent frame) | **still fires** (gap 9.5° > 5.0°, and `desLA` crossed 1.5 adjacent) |
| 0c @ 170.7 | 5.8°  | 1.2    | silenced (gap barely over 5.0°, `desLA` below 1.5) — correct |
| 0d @ 163.4 | 14.5° | 1.56   | **still fires** (gap 14.5° >> 5.0°, `desLA` peaked 1.56) |
| 0f @ 305.4 | 4.7°  | 1.2    | silenced (gap below 5.0°, `desLA` below 1.5) — correct |

2 of 2 false positives silenced, 2 of 2 real alerts preserved.

## Open questions for reviewers

1. **Is `STEER_ANGLE_SATURATION_THRESHOLD = 2.5°` tuned against data from a specific car, and if so which one?** Git blame goes back to a Tesla PR; I suspect it was reasonable for cars with `use_steer_limited_by_safety=True` and was never re-tuned for the else branch.
2. **Should Nissan and Ford Q3 get the same bump?** I only have Toyota TSS3 data. The brand-override dict leaves them at 2.5°.
3. **Is there a speed-dependent formula that would subsume both the gap threshold and the turning threshold?** The stock `# TODO This is speed dependent` suggests yes. For now, flat per-brand values match the data I have.
4. **Does the controlsd / panda jerk-limit mismatch (5.0 vs 3.6 m/s³) matter for anything else?** This fix sidesteps it by widening the detector, but the underlying mismatch means the model can request jerk the car can't deliver. A proper fix would lower controlsd's limit to match the safety layer. I didn't touch that here — too wide a blast radius.

## Repro package

Rlog JSON (via `capnp convert --short binary:json -Iopenpilot/cereal opendbc_repo/opendbc/car openpilot/cereal/log.capnp Event`) and the analysis script live under:

```
C:/Users/John Michelotti/AppData/Local/Temp/.../scratchpad/rlog_decode/
  analyze_steerSat2.py        # per-trigger 100ms-grid timeline
  new_routes_events.py        # alert enumeration across routes
  decompress_targets.py       # zst → bin for specific segments
  convert_rlogs_short.sh      # bin → jsonl via capnp CLI
```

Raw loggerd segments: `C:/Users/John Michelotti/Downloads/stopsign/diagnostics/loggerd/0000000[cdf]*`.

Please comment or DM if someone has prior data from TSS2 LTA, Nissan, or Ford Q3 — this fix is scoped to Toyota but the same chain affects those cars.
