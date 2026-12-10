"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Set Speed Assist for experimental mode.

The driving model has no set-speed input and keeps its own following distance. With no lead it
cruises at its own pace, a median 5.5 mph under the set speed in our experimental-mode logs; behind
a lead it followed a median 57 m further back than long_mpc's gap on aggressive. The planner's
min() keeps the car at the model's pace either way.

This lifts the e2e candidate toward what chill mode would do and never lowers it:

  e2e = a_model + lift,  lift -> gain * fade * max(0, floor - a_model)

floor is chill mode's answer, the lower of the planner's own lead MPC and cruise candidates
(upstream's cruise law with SCC and SLA's targets), so with nothing to slow for experimental mode
drives and follows as chill does, closing on the target speed no harder than a production ACC
(approach.py, a step gentler on Relaxed and firmer on Aggressive). gain fades the lift out as
the model eases off, now or over its plan (a stop, a light, a closing lead), and below walking
pace unless a radar lead drives off (lead_launch), and fade as the road bends, now or ahead, at
the current speed. The lifted candidate rises on a comfort jerk (RISE_JERK, LAUNCH_RISE_JERK
behind that lead), from engaging on, and lets go for the model at once. Every slowdown
is the model's: the lift only lets go of it, and a lead that brakes binds through the MPC candidate
at once.

A lift that could go negative made the car pump on a straight road: the plan's far end flickers
by several mph from one frame to the next, and handing back added speed on each flicker
alternated throttle and brake every 15-20 s. The lift reads the plan's speeds only for a slowdown
well past that flicker, and only to let go, so it has no such input to chase. Design and data:
docs/zoompilot/e2e-set-speed.md.
"""
import math

import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import custom, log
from openpilot.common.params import Params
from openpilot.common.realtime import DT_MDL
from openpilot.selfdrive.modeld.constants import ModelConstants
from openpilot.sunnypilot import PARAMS_UPDATE_PERIOD

Inhibit = custom.LongitudinalPlanZP.E2ESetSpeed.Inhibit
LaneChangeState = log.LaneChangeState

PARAM = "ExperimentalModeSetSpeed"

# The lift fades in above walking pace: stop-and-go stays the model's.
MIN_SPEED = 5.0  # m/s
FULL_SPEED = 8.0  # m/s
# Except behind a radar lead the model also sees that drives off: the model starts seconds late
# there, so the lift comes in at any speed, up to the same floor. Not while the model asks for a
# stop or a blinker is on. docs/zoompilot/e2e-set-speed.md, "Launch".
LAUNCH_PROB = 0.5  # modelProb of the radar lead
LAUNCH_V_LEAD_BP = [1.0, 2.0]  # m/s, under way
LAUNCH_V_REL_BP = [0.3, 1.0]  # m/s, pulling away
LAUNCH_A_LEAD_BP = [-0.3, 0.]  # m/s^2, not slowing
LAUNCH_GAP_BP = [4., 5.]  # m to the lead beyond 1 s of travel, whatever the lead MPC says
# The candidate's rise there, stock ACC's limit: RISE_JERK would take 5 s to a floor of 1 m/s^2.
LAUNCH_RISE_JERK = 0.6  # m/s^3

# The model's acceleration wanders +-0.15 m/s^2 below 0.3 Hz in cruise and settles near -0.05..-0.1
# at the set speed, where it pushes back toward its own pace; the gain ramps below both.
GAIN_BP = [-0.3, -0.1]  # m/s^2
# No lift where the road ahead bends harder than this at the current speed.
FADE_LAT_BP = [0.6, 1.0]  # m/s^2
HORIZON = 10.0  # s
# The planned slowdown, read through GAIN_BP as its mean over HORIZON: the plan ending 1-3 m/s under
# the current speed (its far end flickers by about 1 m/s on a straight road), or a lead closing this
# fast. A lead counts in full under 15 s to contact and not at all past 25 s.
LEAD_TTC_BP = [15., 25.]  # s

# The lifted candidate rises at most this fast (LAUNCH_RISE_JERK behind a lead driving off),
# whatever raises it: engaging, the gain or the fade coming back, the floor (a lead pulling away,
# a higher set speed). Stock ACC builds at 0.08 m/s^3
# (median rising jerk, the CX-5's MRCC) to 0.6 (its limit). Faster only as the model's own
# acceleration rises: that is never held back. docs/zoompilot/e2e-set-speed.md, "Rise".
RISE_JERK = 0.2  # m/s^3
# The slowest the lift eases off, e.g. on a lane change or a bend.
LIFT_FALL = 2.4  # m/s^3

# The fade is a comfort gate (curve speed is SCC's, through the floor) read from the path's bends
# over 10 s, which flicker: it falls at most FADE_JERK / gap a second (gap = floor - a_model), so
# the flicker does not drop the lift. Coming back it is the candidate's rise that paces it.
FADE_JERK = 0.3  # m/s^3
MIN_GAP = 0.05  # m/s^2, only to bound the step at a closed gap

T_IDXS = np.asarray(ModelConstants.T_IDXS)
HORIZON_MASK = T_IDXS <= HORIZON


def planned_slowdown(v_ego: float, plan_v: np.ndarray, lead) -> float:
  """m/s the car is set to shed over the horizon: down to the plan's lowest speed, or a closing
  lead's closing speed as it nears contact."""
  drop = v_ego - float(np.min(plan_v[HORIZON_MASK]))
  if lead.present and math.isfinite(lead.vRel) and math.isfinite(lead.dRel) and lead.vRel < 0.:
    ttc = max(lead.dRel, 0.) / -lead.vRel
    drop = max(drop, -lead.vRel * float(np.interp(ttc, LEAD_TTC_BP, [1., 0.])))
  return drop


def lead_launch(lead, v_ego: float) -> float:
  """0..1: a lead both the radar and the model see is driving off with room behind it."""
  if not (lead.present and lead.radar and lead.modelProb >= LAUNCH_PROB and
          all(math.isfinite(x) for x in (lead.dRel, lead.vLead, lead.vRel, lead.aLeadK))):
    return 0.
  return float(min(np.interp(lead.vLead, LAUNCH_V_LEAD_BP, [0., 1.]),
                   np.interp(lead.vRel, LAUNCH_V_REL_BP, [0., 1.]),
                   np.interp(lead.aLeadK, LAUNCH_A_LEAD_BP, [0., 1.]),
                   np.interp(lead.dRel - v_ego, LAUNCH_GAP_BP, [0., 1.])))


class E2ESetSpeedController:
  def __init__(self, params=None, dt: float = DT_MDL):
    self.params = params or Params()
    self.dt = dt
    self.params_frames = int(PARAMS_UPDATE_PERIOD / dt)
    self.frame = -1
    self.enabled = False
    self._refreshed = False
    self._reset(Inhibit.disabled)

  def _reset(self, reason) -> None:
    self.gain = 0.
    self.fade = 0.
    self.plan_fade = 0.
    self.launch = 0.
    self.floor = 0.
    self.lift = 0.
    self.e2e = -math.inf  # nothing to rise from yet: the next frame starts at the model's
    self.inhibit = reason

  def refresh(self) -> None:
    """Advance one planner frame and re-read the toggle on its period. The planner calls this before
    its boost gate reads `enabled`, so a switch reaches the gate and update() on the same frame;
    update() refreshes itself when nothing did."""
    self.frame += 1
    self._refreshed = True
    if self.frame % self.params_frames == 0:
      self.enabled = self.params.get_bool(PARAM)

  def fill(self, msg) -> None:
    """Report into LongitudinalPlanZP.e2eSetSpeed."""
    msg.gain = float(self.gain)
    msg.fade = float(self.fade)
    msg.planFade = float(self.plan_fade)
    msg.launch = float(self.launch)
    msg.floor = float(self.floor)
    msg.boost = float(self.lift)
    msg.inhibit = self.inhibit

  def update(self, sm: messaging.SubMaster, a_model: float, a_chill: float, is_e2e: bool, reset_state: bool,
             steer_lat_accel: float = 0.) -> float:
    """Return the e2e candidate; a_model unchanged whenever the feature is off or idle.
    a_chill: the floor, the lower of the planner's lead MPC and cruise candidates and the approach pace.
    steer_lat_accel: lateral acceleration from the measured steering angle."""
    if not self._refreshed:
      self.refresh()
    self._refreshed = False

    # switched off with a lift on: it eases out below, then the controller idles
    if not self.enabled and self.lift == 0.:
      self._reset(Inhibit.disabled)
      return a_model
    if not is_e2e or reset_state:
      self._reset(Inhibit.inactive)
      return a_model

    md = sm['modelV2']
    cs = sm['carState']
    lead = sm['radarState'].leadOne
    v_ego = cs.vEgo
    vel = np.asarray(md.velocity.x, dtype=float)
    yaw_rate = np.asarray(md.orientationRate.z, dtype=float)
    if (len(vel) != ModelConstants.IDX_N or len(yaw_rate) != ModelConstants.IDX_N or
        not (np.isfinite(vel).all() and np.isfinite(yaw_rate).all()) or
        not all(math.isfinite(x) for x in (v_ego, a_model, a_chill, steer_lat_accel))):
      self._reset(Inhibit.invalid)
      return a_model

    # the road's geometry at the current speed, not the plan's speeds, which flicker. The path
    # reads a sustained bend 10-20% low, so the measured one counts too
    kappa_ahead = float(np.max((np.abs(yaw_rate) / np.maximum(vel, 1.))[HORIZON_MASK]))
    lat_ahead = max(abs(steer_lat_accel), kappa_ahead * v_ego ** 2)

    self.floor = a_chill
    # the model's decision, now and over its plan: a gentle coast toward a stop still lets go
    self.plan_fade = float(np.interp(-planned_slowdown(v_ego, vel, lead) / HORIZON, GAIN_BP, [0., 1.]))
    # stop-and-go stays the model's: the gain fades in above walking pace, or behind a lead driving
    # off, unless the model asks for a stop or the car signals a turn
    at_speed = float(np.interp(v_ego, [MIN_SPEED, FULL_SPEED], [0., 1.]))
    held = at_speed >= 1. or md.action.shouldStop or cs.leftBlinker or cs.rightBlinker
    self.launch = 0. if held else (1. - at_speed) * lead_launch(lead, v_ego)
    self.gain = min(float(np.interp(a_model, GAIN_BP, [0., 1.])), self.plan_fade) * (at_speed + self.launch)
    gap = max(0., self.floor - a_model)
    fade = float(np.interp(lat_ahead, FADE_LAT_BP, [1., 0.]))
    self.fade = max(fade, self.fade - FADE_JERK * self.dt / max(gap, MIN_GAP))

    if not self.enabled:
      self.inhibit = Inhibit.disabled
    elif md.meta.laneChangeState != LaneChangeState.off:
      self.inhibit = Inhibit.laneChange
    else:
      self.inhibit = Inhibit.none
    target = self.gain * self.fade * gap if self.inhibit == Inhibit.none else 0.
    # The candidate, not the lift, is what rises on the jerk: the lift is free to take up the
    # model's wander under a steady candidate, and gives way as the model's own acceleration rises.
    rise_jerk = float(np.interp(self.launch, [0., 1.], [RISE_JERK, LAUNCH_RISE_JERK]))
    rise = max(self.e2e + rise_jerk * self.dt - a_model, 0.)
    # Normally the lift eases off at LIFT_FALL. When the model starts to brake the gain drops, and
    # the lift may drop with it in one frame, so at gain 0 the model's braking is not delayed.
    fall = max(LIFT_FALL * self.dt, (1. - self.gain) * self.lift)
    self.lift = max(min(target, rise), self.lift - fall)
    self.e2e = a_model + self.lift
    return self.e2e
