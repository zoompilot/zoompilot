import math

import numpy as np

from opendbc.car.interfaces import ACCEL_MIN, ACCEL_MAX
from openpilot.common.realtime import DT_MDL
from openpilot.common.swaglog import cloudlog

STOP_VELOCITY_THRESHOLD = 0.5
STOP_CONFIRMATION_SAMPLES = 3
# Plant fitted from rlogs: ~0.15 s dead time + ~0.15 s first-order lag. actuator_delay covers the dead time,
# so only the response lag is added here (was 0.3, which over-compensated and braked too early).
ACTUATOR_LAG = 0.15
# Keep using the last good stop estimate (dead-reckoned) when detection briefly drops out.
STOP_HOLD_TIME = 1.0
# Below this speed the model's stop estimate collapses toward the car (it predicts "I'll stop about here"
# as soon as it is slow), which made the car stop 3-6 m before the real line. From here on the stop point is
# latched in world coordinates: it may move further away (model extends it) but never closer. This only
# affects how hard the patch brakes; the planner/model accel is still min()'d in, so a genuinely closer
# obstacle is still braked for by them.
STOP_FREEZE_SPEED = 6.0
# The lag term may not eat more than this fraction of the remaining distance, otherwise at low speed
# available_distance goes <= 0 and the patch slams max decel for the last metres.
MAX_LAG_DISTANCE_FRACTION = 0.5

PROFILE_GENTLE = 0
PROFILE_NORMAL = 1
PROFILE_SPORTY = 2

# profile: (max decel the patch may request in m/s^2,
#           buffer before the stop point in m (0 = aim exactly at the model's stop point; negative = aim past it),
#           taper alpha (0 = constant decel, higher = more front-loaded, keep < 0.7),
#           onset jerk limit in m/s^3 (how fast braking may build),
#           release jerk limit in m/s^3 (how fast braking may ease off))
STOP_PROFILES = {
  PROFILE_GENTLE: (2.0, 0.0, 0.5, 3.0, 1.5),
  PROFILE_NORMAL: (3.0, 0.0, 0.5, 4.0, 2.0),
  PROFILE_SPORTY: (abs(ACCEL_MIN), 0.0, 0.3, 8.0, 3.0),
}


class PlannedStopBraking:
  def __init__(self, actuator_delay: float):
    self.actuator_delay = max(0.0, actuator_delay) + ACTUATOR_LAG
    self._invalid_trajectory_logged = False
    self._held_distance: float | None = None
    self._hold_frames_left = 0
    self._prev_accel: float | None = None

  def _reset(self) -> None:
    self._held_distance = None
    self._hold_frames_left = 0
    self._prev_accel = None

  def update(self, model, v_ego: float, model_accel: float, planner_accel: float,
             enabled: bool, longitudinal_enabled: bool, has_lead: bool,
             profile: int = PROFILE_NORMAL) -> tuple[float, bool]:
    if not enabled or not longitudinal_enabled or has_lead:
      self._reset()
      return planner_accel, False

    inputs_finite = all(math.isfinite(value) for value in (v_ego, model_accel, planner_accel))
    if not inputs_finite or v_ego <= STOP_VELOCITY_THRESHOLD:
      self._reset()
      return planner_accel, False

    # dead-reckon the held stop point by the distance driven since the last frame
    if self._held_distance is not None:
      self._held_distance -= v_ego * DT_MDL

    stop_distance = self._infer_stop_distance(model)
    if stop_distance is not None:
      if v_ego < STOP_FREEZE_SPEED and self._held_distance is not None:
        # latch: low-speed model estimates only ever shrink toward the car, so never accept a closer stop point
        stop_distance = max(stop_distance, self._held_distance)
      self._held_distance = stop_distance
      self._hold_frames_left = round(STOP_HOLD_TIME / DT_MDL)
    elif self._held_distance is not None and self._hold_frames_left > 0:
      # detection dropped out: reuse the last (already dead-reckoned) estimate
      self._hold_frames_left -= 1
      stop_distance = self._held_distance
    else:
      self._reset()
      return planner_accel, False

    max_decel, buffer, alpha, onset_jerk, release_jerk = STOP_PROFILES.get(profile, STOP_PROFILES[PROFILE_NORMAL])
    max_decel = min(max_decel, abs(ACCEL_MIN))

    # Front-loaded stop: decel ~ v^alpha. Same stopping distance as constant decel,
    # but starts harder and tapers off so the stop ends softly.
    lag_distance = min(v_ego * self.actuator_delay, MAX_LAG_DISTANCE_FRACTION * max(stop_distance, 0.0))
    available_distance = stop_distance - buffer - lag_distance
    out_of_distance = available_distance <= 0.0
    if out_of_distance:
      required_accel = -max_decel
    else:
      required_accel = max(-(v_ego ** 2) / ((2.0 - alpha) * available_distance), -max_decel)

    requested_accel = min(planner_accel, model_accel, required_accel)

    # Smooth brake onset and release. Skipped when we are out of distance so a late stop is never softened.
    if self._prev_accel is None:
      self._prev_accel = min(planner_accel, 0.0)
    if not out_of_distance:
      if requested_accel < self._prev_accel:
        limited_accel = max(requested_accel, self._prev_accel - onset_jerk * DT_MDL)
        # never brake less than the planner itself wants
        requested_accel = min(limited_accel, planner_accel)
      else:
        requested_accel = min(requested_accel, self._prev_accel + release_jerk * DT_MDL)

    requested_accel = float(np.clip(requested_accel, ACCEL_MIN, ACCEL_MAX))
    self._prev_accel = requested_accel
    return requested_accel, True

  def _infer_stop_distance(self, model) -> float | None:
    position = np.asarray(model.position.x, dtype=float)
    velocity = np.asarray(model.velocity.x, dtype=float)

    bad_shape = (
      position.ndim != 1
      or velocity.ndim != 1
      or len(position) != len(velocity)
      or len(position) < STOP_CONFIRMATION_SAMPLES + 1
    )
    if bad_shape:
      self._log_invalid_trajectory()
      return None
    if not np.all(np.isfinite(position)) or not np.all(np.isfinite(velocity)):
      self._log_invalid_trajectory()
      return None

    for i in range(1, len(velocity) - STOP_CONFIRMATION_SAMPLES + 1):
      sustained_stop = velocity[i:i + STOP_CONFIRMATION_SAMPLES] <= STOP_VELOCITY_THRESHOLD
      if velocity[i - 1] > STOP_VELOCITY_THRESHOLD and np.all(sustained_stop):
        velocity_delta = velocity[i - 1] - velocity[i]
        if velocity_delta <= 0.0:
          continue
        fraction = (velocity[i - 1] - STOP_VELOCITY_THRESHOLD) / velocity_delta
        distance = position[i - 1] + fraction * (position[i] - position[i - 1])
        if math.isfinite(distance) and distance > 0.0:
          return float(distance)
        break

    return None

  def _log_invalid_trajectory(self) -> None:
    if not self._invalid_trajectory_logged:
      cloudlog.warning(
        "PlannedStopBraking: invalid model position/velocity trajectory; skipping stop adjustment"
      )
      self._invalid_trajectory_logged = True

