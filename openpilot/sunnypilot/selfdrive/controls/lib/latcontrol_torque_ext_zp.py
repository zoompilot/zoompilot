"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
import numpy as np

from openpilot.common.filter_simple import FirstOrderFilter
from opendbc.sunnypilot.car.lateral_tune import get_low_speed_kp_scale, get_steer_rail_schedule, get_tune_scale, get_wheel_stop_model


# The request arrives in 20 Hz steps: its rate is read through this, s.
TARGET_RATE_TAU = 0.1


def pid_output_with_d(pid, d: float) -> float:
  """The PIDController's output with its derivative term replaced: its own sum and clip, re-run.
  With d unchanged this is pid.update()'s return (test_latcontrol_torque_wheel_stop.py pins it)."""
  pid.d = d
  pid.control = min(max(pid.p + pid.i + pid.d + pid.f, pid.neg_limit), pid.pos_limit)
  return pid.control


def scale_gain_schedule(schedule, scale):
  """A PIDController gain table (speeds, gains) times a (speeds, factors) schedule. The product of
  two piecewise-linear schedules is sampled every 0.25 m/s across the scale's span."""
  speeds, gains = schedule
  lo, hi = scale[0][0], scale[0][-1]
  bp = sorted({float(x) for x in speeds} | {float(x) for x in np.arange(lo, hi + 1e-9, 0.25)})
  return bp, [float(np.interp(x, speeds, gains) * np.interp(x, scale[0], scale[1])) for x in bp]


class LatControlTorqueExtZP:
  """zoompilot's layer on LatControlTorqueExt, first in its bases: the EPS rail as steer_max,
  speed-dependent torque, the manual override on the car's tune scale, the record the
  steer-limit classifier reads, and the switch a tune uses to turn off the output overrides
  (jerk-aware, NNLC). See docs/zoompilot/lateral-tune.md."""

  def __init__(self, CP):
    # cached at the override's 3 s poll; preloaded so the values are valid from frame 0
    self._override_lat_accel_factor = float(self.params.get("TorqueParamsOverrideLatAccelFactor", return_default=True))
    self._override_friction = float(self.params.get("TorqueParamsOverrideFriction", return_default=True))

    # speed-dep state, set by update_speed_dep_torque
    self._speed_dep_active = False
    self._speed_dep_speed_bp = []
    self._speed_dep_lat_accel_factor_bp = []
    self._speed_dep_friction_bp = []
    self._last_vego = 0.0

    # The manual override is typed on the scale upstream's tunes use (TUNE_STEER_MAX), which is
    # off the Mazda EPS envelope's STEER_MAX by its TUNE_SCALE; 1.0 everywhere else.
    self._tune_scale = get_tune_scale(CP)

    self._output_overrides_disabled = False
    # EPS ceiling as a fraction of the carcontroller's scale, by speed (None: full scale
    # everywhere). Applied to the host as steer_max, so every tune's own update_limits() and
    # saturation test land on the rail with no tune changes. See docs/zoompilot/lateral-tune.md.
    self.steer_rail_schedule = get_steer_rail_schedule(CP)
    # The car's low-speed scale on every tune's proportional gain, the torque-space override PID's too.
    # Runs inside the host's __init__ after it built its PID: a tune that sets _k_p after creating the
    # extension would lose it (test_latcontrol_torque_low_speed_kp.py checks every tune).
    kp_scale = get_low_speed_kp_scale(CP)
    if kp_scale is not None:
      for pid in (self.lac_torque.pid, self._pid):
        pid._k_p = scale_gain_schedule(pid._k_p, kp_scale)
    # Where the wheel will stop, for the proportional term (None: where it is, as upstream).
    self._wheel_stop = get_wheel_stop_model(CP)
    self._target_curvature_prev = 0.0
    self._target_curvature_rate = FirstOrderFilter(0.0, TARGET_RATE_TAU, self.lac_torque.dt)
    # this frame's command, for controls_lateral_zp: update() only runs on active frames, so the
    # per-frame update_override_torque_params call clears the mark and update() sets it
    self._commanded = False
    self._commanded_prev = False

  def rail_scale_at(self, v_ego: float) -> float:
    if self.steer_rail_schedule is None:
      return 1.0
    return float(np.interp(v_ego, self.steer_rail_schedule[0], self.steer_rail_schedule[1]))

  @property
  def commanded_torque(self) -> float:
    """This frame's CC.actuators.torque, in the actuator's sign convention: the tunes
    return -output_torque and controlsd publishes that; a frame the tune ran inactive
    commanded 0.0."""
    return -self._output_torque if self._commanded else 0.0

  @property
  def last_error(self) -> float:
    """pid_log.error of the frame just computed (the tune sets it before calling update())."""
    return float(self._pid_log.error) if self._pid_log is not None else 0.0

  @property
  def integrator(self) -> float:
    """The integrator of the PID that drove this frame: an override controller's own, else the tune's."""
    return float((self._pid if self.overrides_output else self.lac_torque.pid).i)

  @staticmethod
  def _write_torque_params(torque_params, prev, lat_accel_factor: float, friction: float) -> bool:
    # torque_params is a capnp Float32 builder: compare in float32 or update_limits runs every frame
    lat_accel_factor = float(np.float32(lat_accel_factor))
    friction = float(np.float32(friction))
    torque_params.latAccelFactor = lat_accel_factor
    torque_params.friction = friction
    return not (lat_accel_factor == prev[0] and friction == prev[1])

  def update_override_torque_params(self, torque_params) -> bool:
    self._commanded_prev = self._commanded
    self._commanded = False
    prev = (torque_params.latAccelFactor, torque_params.friction)
    # upstream's override: the frame count, the 3 s poll and its write on the poll frame,
    # which the scaled values below replace
    super().update_override_torque_params(torque_params)
    changed = False

    # Manual override first: it must own the params on every frame, or the speed-dep interp
    # below out-writes it between the 3 s polls. The cached values apply each frame.
    if self.enforce_torque_control_toggle and self.torque_override_enabled:
      if self.frame % 300 == 0:
        self._override_lat_accel_factor = float(self.params.get("TorqueParamsOverrideLatAccelFactor", return_default=True))
        self._override_friction = float(self.params.get("TorqueParamsOverrideFriction", return_default=True))
      changed = self._write_torque_params(torque_params, prev, self._override_lat_accel_factor * self._tune_scale,
                                          self._override_friction / self._tune_scale)

    # Speed-dep latAccelFactor and friction, interpolated by speed each frame.
    elif self._speed_dep_active and self._speed_dep_speed_bp:
      new_lat_accel_factor = float(np.interp(self._last_vego, self._speed_dep_speed_bp, self._speed_dep_lat_accel_factor_bp))
      new_fric = float(np.interp(self._last_vego, self._speed_dep_speed_bp, self._speed_dep_friction_bp))
      changed = self._write_torque_params(torque_params, prev, new_lat_accel_factor, new_fric)

    if self.steer_rail_schedule is not None:
      # _last_vego is the previous active frame's speed, like the speed-dep interp. The host's
      # limits scale linearly in steer_max only for a linear lateral_accel_from_torque; a
      # non-linear interface (NNLC-style torque models) would need its own rail handling.
      rail = self.rail_scale_at(self._last_vego)
      if rail != self.lac_torque.steer_max:
        self.lac_torque.steer_max = rail
        changed = True
    return changed

  def disable_output_overrides(self):
    """Permanently neutralize the override controllers (jerk-aware, NNLC) for a host that owns
    its own friction shaping and integrator policy. Speed-dependent torque is unaffected. The
    caller must re-run the host's update_limits(): an override controller may already have
    retuned its PID's limits at construction."""
    self._output_overrides_disabled = True

  @property
  def overrides_output(self) -> bool:
    return not self._output_overrides_disabled and super().overrides_output

  def update_limits(self):
    # the extension's only limit work is the override controllers' torque-space retune
    if self._output_overrides_disabled:
      return
    super().update_limits()

  def _update_target_curvature_rate(self) -> float:
    """The request's own rate, read on every commanded frame so the first one in range, or after
    the driver lets go, has it; it starts over after a frame that did not steer."""
    if not self._commanded_prev:
      self._target_curvature_prev = self._desired_curvature
      self._target_curvature_rate.x = 0.0
    rate = (self._desired_curvature - self._target_curvature_prev) / self.lac_torque.dt
    self._target_curvature_prev = self._desired_curvature
    return self._target_curvature_rate.update(rate)

  def apply_wheel_stop_prediction(self, CS, VM):
    """Re-run the tune's PID sum with the proportional term on the angle the wheel will stop at
    (WheelStopModel). The EPS slews torque off no faster than it builds it, so a command that
    reverses only as the wheel arrives leaves the torque that carries it past. The term is the
    tune's own kp on the predicted travel and takes the place of the tune's derivative, which is
    the same brake sized by hand, over the model's speed range; logged as the PID's derivative.
    The integrator keeps the measured error. Not with the driver turning the wheel."""
    model = self._wheel_stop
    if model is None:
      return
    target_curvature_rate = self._update_target_curvature_rate()
    v_ego = CS.vEgo
    if v_ego >= model.speed_fade[0][-1] or CS.steeringPressed or self.overrides_output:
      return
    curvature_per_deg = VM.calc_curvature(math.radians(1.0), v_ego, 0.0)
    if curvature_per_deg == 0.0:
      return
    deg_to_lat_accel = curvature_per_deg * v_ego ** 2
    # torque per degree of wheel: what the tune holds a degree's lateral acceleration with, and
    # never under the tyres' own scrub, which is all that is left of it at a crawl
    spring = max(model.spring_min, abs(self.lac_torque.torque_from_lateral_accel(deg_to_lat_accel, self.torque_params)))
    damping = float(np.interp(v_ego, model.damping[0], model.damping[1]))
    # On the rate the wheel closes on its target: one keeping pace with a moving request is where
    # it should be, and a request leaving a held wheel opens the same gap. Desired curvature is
    # the controller's sign, the wheel's reversed.
    travel = model.travel(CS.steeringRateDeg + target_curvature_rate / abs(curvature_per_deg), spring, damping)
    weight = float(np.interp(v_ego, model.speed_fade[0], model.speed_fade[1]))
    pid = self.lac_torque.pid
    # measurement = -curvature(angle) v^2, so the travel moves it by -curvature(travel) v^2
    lead = pid.k_p * travel * deg_to_lat_accel
    control = pid_output_with_d(pid, (1.0 - weight) * pid.d + weight * lead)
    self._output_torque = self.lac_torque.torque_from_lateral_accel(control, self.torque_params)

  def update_calculations(self, CS, VM, desired_lateral_accel):
    # the first of the extension's steps in update(), which runs on active frames only:
    # vEgo for the next frame's interp and rail, and the mark that this frame commanded
    self._last_vego = CS.vEgo
    self._commanded = True
    self.apply_wheel_stop_prediction(CS, VM)
    if self._output_overrides_disabled:
      return
    super().update_calculations(CS, VM, desired_lateral_accel)

  def update_jerk_aware_torque_control(self, CS, roll_compensation, gravity_adjusted_lateral_accel):
    if self._output_overrides_disabled:
      return
    super().update_jerk_aware_torque_control(CS, roll_compensation, gravity_adjusted_lateral_accel)

  def update_neural_network_feedforward(self, CS, params, calibrated_pose) -> None:
    if self._output_overrides_disabled:
      return
    super().update_neural_network_feedforward(CS, params, calibrated_pose)

  def disable_speed_dep_torque(self):
    """The single speed-dep deactivation path. Restores the CP tune so the controller does not
    keep running on the last interpolated values, as upstream does when useParams is false."""
    if not self._speed_dep_active:
      return
    self._speed_dep_active = False
    tune = self.CP.lateralTuning.torque
    self.lac_torque.torque_params.latAccelFactor = tune.latAccelFactor
    self.lac_torque.torque_params.latAccelOffset = tune.latAccelOffset
    self.lac_torque.torque_params.friction = tune.friction
    self.lac_torque.update_limits()

  def update_speed_dep_torque(self, tp, tp_sp):
    """Apply torqued's per-bin values as published: the learner filters a bin only once it is
    valid, so a bin short of points still carries its seed (the car's TOML entry, else the
    offline global) or the value restored from its cache. tp is upstream's
    lateralTorqueParameters (the globals and useParams), tp_sp the fork's
    liveTorqueParametersSP published beside it (the bins), or None when that service has not
    checked out. useParams off, no fork message or no bins all mean torqued no longer stands
    behind the values (the manual override flips useParams mid-drive), and each deactivates
    through disable_speed_dep_torque rather than leaving stale tables."""
    if not tp.useParams or tp_sp is None or not tp_sp.speedBinCenters:
      self.disable_speed_dep_torque()
      return

    self._speed_dep_active = True
    self._speed_dep_speed_bp = list(tp_sp.speedBinCenters)
    self._speed_dep_lat_accel_factor_bp = list(tp_sp.speedBinLatAccelFactors)
    self._speed_dep_friction_bp = list(tp_sp.speedBinFrictions)

    # global filtered values as the PID-limits baseline; the per-frame interp overwrites next frame
    self.lac_torque.torque_params.latAccelFactor = tp.latAccelFactorFiltered
    self.lac_torque.torque_params.latAccelOffset = tp.latAccelOffsetFiltered
    self.lac_torque.torque_params.friction = tp.frictionCoefficientFiltered
    self.lac_torque.update_limits()
