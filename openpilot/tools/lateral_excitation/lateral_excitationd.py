#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Steering excitation mode: open-loop torque runs for identifying the steering plant (profiles.py).

Between runs openpilot steers normally. A run starts by itself once the car has held one of the listed
speeds on a straight, flat road, hands off, for READY_S; it then sends lateralManeuverPlan with
torqueOverride, which controlsd puts on actuators.torque in place of the controller's output (torque
steering only). Touching the wheel, the brake, a blinker, a speed change or a guard ends the run and
steering goes back to the model. The set for a speed is run while the car is at that speed, in any order.
"""
from opendbc.car import structs
from opendbc.car.structs import car
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.common.swaglog import cloudlog
from openpilot.tools.lateral_excitation.profiles import DEFAULT_SLEW, MAX_ATTEMPTS, Run, RunState, all_runs

SPEED_TOL = 1.2          # m/s around the target, to start and to stay in a run
READY_S = 2.0            # s of steady conditions before a run
READY_LAT_ACCEL = 0.3    # m/s^2, |desired| and |measured| curvature * v^2 and |yaw rate| * v: straight at any speed
READY_ROLL = 0.06        # rad
READY_RATE = 3.0         # deg/s of wheel
PAUSE_S = 2.5            # s after a run or an abort before the next may start
TEXT_HOLD_S = 1.5


def eps_slew(CP: structs.CarParams, speed_kph: float) -> float:
  """The EPS's torque slew at this speed, in fractions of its ceiling per second."""
  if CP.brand == "mazda":
    from opendbc.car.mazda import eps_model
    return eps_model.SLEW_COUNTS_PER_S / eps_model.ceiling(speed_kph)
  return DEFAULT_SLEW


def torque_scale(CP: structs.CarParams, v_ego: float) -> float:
  """actuators.torque that asks for the whole of what the EPS will deliver at this speed."""
  if CP.brand == "mazda":
    from opendbc.car.mazda import eps_model
    from opendbc.car.mazda.values import CarControllerParams
    return eps_model.ceiling(v_ego * CV.MS_TO_KPH) / CarControllerParams.STEER_MAX
  return 1.


class Excitation:
  def __init__(self, CP: structs.CarParams):
    self.CP = CP
    self.torque_car = CP.steerControlType == car.CarParams.SteerControlType.torque
    self.pending: dict[int, list[Run]] = all_runs(lambda speed_kph: eps_slew(CP, speed_kph))
    self.attempts = 0
    self.state: RunState | None = None
    self.group: int | None = None
    self.ready_frames = 0
    self.pause_frames = 0
    self.base_curv = 0.
    self.text = ("", "")
    self.text_frames = 0
    self.done = self.aborted = 0

  def _say(self, a: str, b: str = "", hold: bool = False):
    if self.text_frames > 0 and not hold:
      return
    self.text = (a, b)
    self.text_frames = round(TEXT_HOLD_S / DT_CTRL) if hold else 0

  def _end(self, how: str):
    st = self.state
    assert st is not None and self.group is not None
    run = st.run
    cloudlog.event("lateralExcitationRun", name=run.name, speed_kph=run.speed_kph, result=how, t=round(st.t, 2),
                   peak_accel=round(st.peak_accel, 2), peak_jerk=round(st.peak_jerk, 2), peak_offset=round(st.peak_offset, 2))
    if how == "done":
      self.pending[self.group].pop(0)
      self.attempts = 0
      self.done += 1
      self._say("Done", f"{run.name}  {st.peak_accel:.1f} m/s^2  {st.peak_offset:.1f} m", hold=True)
    else:
      self.aborted += 1
      self.attempts += 1
      if self.attempts >= MAX_ATTEMPTS:
        self.pending[self.group].pop(0)
        self.attempts = 0
        self._say("Skipped", f"{run.name}: {how}", hold=True)
      else:
        self._say("Stopped", f"{run.name}: {how}", hold=True)
    if not self.pending[self.group]:
      del self.pending[self.group]
    self.state = None
    self.ready_frames = 0
    self.pause_frames = round(PAUSE_S / DT_CTRL)

  def update(self, CS, lat_active: bool, desired_curv: float, curv: float, roll: float,
             yaw_rate: float = 0.) -> tuple[bool, float, float]:
    """(override, actuators.torque, desired curvature to hold) for this frame. curv is the steering angle's curvature,
    yaw_rate (rad/s) the calibrated gyro's: the guards take the larger lateral acceleration of the two, since paramsd's
    angle offset absorbs a sustained turn and can make the steering angle under-read."""
    self.text_frames = max(self.text_frames - 1, 0)
    self.pause_frames = max(self.pause_frames - 1, 0)
    v = max(CS.vEgo, 0.)
    hands = CS.steeringPressed
    disturbed = hands or CS.brakePressed or CS.leftBlinker or CS.rightBlinker
    abs_accel = max(abs(curv) * v * v, abs(yaw_rate) * v)

    if self.state is not None:
      run = self.state.run
      why = ("wheel touched" if hands else "brake" if CS.brakePressed else "blinker" if disturbed else
             "steering off" if not lat_active else "speed" if abs(v - run.speed_kph * CV.KPH_TO_MS) > SPEED_TOL else "")
      u = None if why else self.state.step((curv - self.base_curv) * v * v, abs_accel)
      if u is None:
        self._end(why or self.state.result)
        return False, 0., curv
      self._say(f"Active {run.name}", f"{self.state.t:.1f} s  {u * 100:+.0f}%")
      return True, u * torque_scale(self.CP, v), curv

    if not self.torque_car:
      self._say("Excitation needs torque steering", "Turn Steer by Angle off")
      return False, 0., curv
    if not self.pending:
      self._say("Excitation finished", f"{self.done} runs, {self.aborted} stopped")
      return False, 0., curv

    left = " ".join(f"{s}" for s in sorted(self.pending))
    near = [s for s in self.pending if abs(v - s * CV.KPH_TO_MS) < SPEED_TOL]
    if not near:
      self.ready_frames = 0
      self._say(f"Hold {left} km/h", " / ".join(f"{s * CV.KPH_TO_MPH:.0f}" for s in sorted(self.pending)) + " mph")
      return False, 0., curv
    self.group = near[0]
    run = self.pending[self.group][0]
    n_left = len(self.pending[self.group])
    reason = ("engage steering" if not lat_active else "hands off the wheel" if hands else "release brake / blinker" if disturbed else
              "road not straight" if max(abs(desired_curv) * v * v, abs_accel) > READY_LAT_ACCEL else "road not flat" if abs(roll) > READY_ROLL else
              "wheel moving" if abs(CS.steeringRateDeg) > READY_RATE else "")
    if reason or self.pause_frames > 0:
      self.ready_frames = 0
      self._say(f"Waiting: {reason}" if reason else "Next", f"{run.name} at {self.group} km/h ({n_left} left)")
      return False, 0., curv
    self.ready_frames += 1
    if self.ready_frames < READY_S / DT_CTRL:
      self._say(f"Starting {run.name}", f"{self.group} km/h, {n_left} left")
      return False, 0., curv
    self.state = RunState(run, DT_CTRL, slew=eps_slew(self.CP, self.group))
    self.base_curv = curv
    self.text_frames = 0
    return True, 0., curv


def main():
  params = Params()
  cloudlog.info("lateral_excitationd is waiting for CarParams")
  CP = messaging.log_from_bytes(params.get("CarParams", block=True), car.CarParams)

  sm = messaging.SubMaster(['carState', 'carControl', 'controlsState'], poll='carState')
  pm = messaging.PubMaster(['lateralManeuverPlan', 'alertDebug'])
  ex = Excitation(CP)

  while True:
    sm.update()
    CC = sm['carControl']
    roll = CC.orientationNED[0] if len(CC.orientationNED) == 3 else 0.
    yaw_rate = CC.angularVelocity[2] if len(CC.angularVelocity) == 3 else 0.
    override, torque, curv = ex.update(sm['carState'], CC.latActive, sm['controlsState'].desiredCurvature, sm['controlsState'].curvature,
                                       roll, yaw_rate)

    plan = messaging.new_message('lateralManeuverPlan')
    plan.valid = override
    plan.lateralManeuverPlan.desiredCurvature = float(curv)
    plan.lateralManeuverPlan.torque = float(torque)
    plan.lateralManeuverPlan.torqueOverride = override
    pm.send('lateralManeuverPlan', plan)

    if sm.frame % 5 == 0:
      alert = messaging.new_message('alertDebug')
      alert.valid = True
      alert.alertDebug.alertText1, alert.alertDebug.alertText2 = ex.text
      pm.send('alertDebug', alert)


if __name__ == "__main__":
  main()
