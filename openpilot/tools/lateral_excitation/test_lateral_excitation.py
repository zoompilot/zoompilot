"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import math
from types import SimpleNamespace

import pytest

from openpilot.common.constants import CV
from openpilot.common.realtime import DT_CTRL
from openpilot.tools.lateral_excitation import profiles as P
from openpilot.tools.lateral_excitation.lateral_excitationd import Excitation, READY_S, PAUSE_S


class Car:
  """Torque fraction -> lateral acceleration: the EPS's slew (933 counts/s of its ceiling), a first-order lag and a
  gain in m/s^2 at full torque. Crude on purpose: the guards must hold whatever the gain is."""

  def __init__(self, gain: float, ceiling_counts: float = 622., lag: float = 0.25):
    self.gain, self.lag, self.slew = gain, lag, 933. / ceiling_counts
    self.u = self.a = 0.

  def step(self, u_cmd: float, dt: float) -> float:
    self.u += max(min(u_cmd - self.u, self.slew * dt), -self.slew * dt)
    self.a += (self.gain * self.u - self.a) * dt / self.lag
    return self.a


def play(run: P.Run, gain: float, ceiling: float = 622.):
  car, st, a = Car(gain, ceiling), P.RunState(run, DT_CTRL, slew=933. / ceiling), 0.
  us, accels = [], []
  while True:
    u = st.step(a)
    if u is None:
      break
    us.append(u)
    a = car.step(u, DT_CTRL)
    accels.append(a)
  return st, us, accels


def window_jerk(accels):
  n = round(P.JERK_WINDOW_S / DT_CTRL)
  return max((abs(accels[i] - accels[i - n]) / P.JERK_WINDOW_S for i in range(n, len(accels))), default=0.)


def ceiling(speed_kph):
  return 1117. if speed_kph <= 30 else 995. if speed_kph <= 40 else 622.


ALL = [r for s in P.SPEEDS_KPH for r in dict.fromkeys(P.runs_for(s, 933. / ceiling(s)))]


class TestProfiles:
  def test_run_list(self):
    runs = P.all_runs()
    assert set(runs) == set(P.SPEEDS_KPH)
    for group in runs.values():
      levels = [abs(r.level) for r in group]
      assert levels == sorted(levels) and max(levels) == 1.0       # weakest first, up to the whole ceiling
      assert all(r.amp <= r.level + 1e-9 for r in group if r.shape != "doublet")
      # every sine is one the EPS's slew can follow
      assert all(2 * math.pi * r.freq * r.amp <= P.DEFAULT_SLEW for r in group if r.shape == "burst")
      assert {r.shape for r in group} == {"doublet", "burst", "chirp"}
      assert sum(r.level > 0 for r in group if r.shape == "doublet") == sum(r.level < 0 for r in group if r.shape == "doublet")
    # at the highway ceiling one sine reaches all of it
    assert max(r.amp for r in runs[90] if r.shape == "burst") > 0.95

  @pytest.mark.parametrize("gain", [0.8, 1.4, 2.4, 3.5, 6.0])
  @pytest.mark.parametrize("run", ALL, ids=lambda r: f"{r.speed_kph}-{r.name}")
  def test_inside_iso_11270_and_the_lane(self, run, gain):
    # gain: m/s^2 at the whole ceiling. 1.3-2.4 is what the car's learned response gives; 6.0 is far beyond it
    st, us, accels = play(run, gain, ceiling(run.speed_kph))
    assert st.result
    assert max(abs(u) for u in us) <= abs(run.level) + 1e-9
    assert max(map(abs, accels)) < P.ISO_LAT_ACCEL
    assert window_jerk(accels) < P.ISO_LAT_JERK
    assert st.peak_offset < P.ABORT_OFFSET + 0.3
    assert len(us) * DT_CTRL <= P.MAX_RUN_S + 1.
    assert us[-1] == 0. or st.result != "done"                      # a finished run hands back at zero torque

  @pytest.mark.parametrize("run", ALL, ids=lambda r: f"{r.speed_kph}-{r.name}")
  def test_finishes_on_the_expected_car(self, run):
    # at the car's own response every run completes: nothing in the list is cut short by a guard
    st, us, _ = play(run, 2.4 if run.speed_kph <= 30 else 1.4, ceiling(run.speed_kph))
    assert st.result == "done", st.result
    if run.shape == "doublet":
      assert max(us) > 0 > min(us)
      assert abs(st.vy) < 0.7                                       # pointing along the line again, roughly

  def test_full_level_reaches_the_ceiling(self):
    _, us, _ = play(P.Run(90, "doublet", 1.0), 1.4)
    assert max(us) == 1.0 and min(us) == -1.0

  def test_strong_car_turns_back_early(self):
    st, _, accels = play(P.Run(90, "doublet", 1.0), 6.0)
    assert st.result in ("done", "lat accel limit", "lat jerk limit")
    assert max(map(abs, accels)) < P.ISO_LAT_ACCEL


def cs(v_kph, **kw):
  d = {"vEgo": v_kph * CV.KPH_TO_MS, "steeringPressed": False, "brakePressed": False, "leftBlinker": False, "rightBlinker": False,
       "steeringRateDeg": 0.}
  return SimpleNamespace(**(d | kw))


def cp(torque=True):
  from opendbc.car.structs import car
  T = car.CarParams.SteerControlType
  return SimpleNamespace(brand="mazda", steerControlType=T.torque if torque else T.angle)


class TestExcitation:
  def _start(self, ex, v=50):
    for _ in range(round((READY_S + PAUSE_S) / DT_CTRL) + 5):
      out = ex.update(cs(v), True, 0., 0., 0.)
      if out[0]:
        return out
    raise AssertionError("never started")

  def test_needs_torque_steering(self):
    ex = Excitation(cp(torque=False))
    for _ in range(1000):
      assert not ex.update(cs(50), True, 0., 0., 0.)[0]
    assert "torque" in ex.text[0]

  def test_waits_for_a_listed_speed_and_a_straight_road(self):
    ex = Excitation(cp())
    for kw, args in (({}, (True, 0.01, 0., 0.)), ({}, (False, 0., 0., 0.)), ({"steeringPressed": True}, (True, 0., 0., 0.)),
                     ({"steeringRateDeg": 10.}, (True, 0., 0., 0.)), ({}, (True, 0., 0., 0.2))):
      for _ in range(600):
        assert not ex.update(cs(50, **kw), *args)[0], (kw, args)
    for _ in range(600):
      assert not ex.update(cs(60), True, 0., 0., 0.)[0]
    assert ex.text[0].startswith("Hold")

  def test_scales_to_the_eps_ceiling(self):
    from opendbc.car.mazda import eps_model
    ex = Excitation(cp())
    self._start(ex, 90)
    out = ex.update(cs(90), True, 0., 0., 0.)
    assert out[0] and out[1] == pytest.approx(0.25 * eps_model.ceiling(90.) / 1200)

  @pytest.mark.parametrize("kw,lat", [({"steeringPressed": True}, True), ({"brakePressed": True}, True), ({"leftBlinker": True}, True),
                                      ({}, False), ({"vEgo": 45 * CV.KPH_TO_MS}, True)])
  def test_driver_ends_the_run_at_once(self, kw, lat):
    ex = Excitation(cp())
    self._start(ex)
    n = len(ex.pending[50])
    assert ex.update(cs(50, **kw), lat, 0., 0., 0.) == (False, 0., 0.)
    assert ex.state is None and len(ex.pending[50]) == n and ex.aborted == 1   # the run is tried again

  def test_gives_up_on_a_run_after_three_stops(self):
    ex = Excitation(cp())
    n = len(ex.pending[50])
    for _ in range(P.MAX_ATTEMPTS):
      self._start(ex)
      ex.update(cs(50, steeringPressed=True), True, 0., 0., 0.)
    assert len(ex.pending[50]) == n - 1

  def test_runs_the_whole_list_at_one_speed(self):
    from opendbc.car.mazda import eps_model
    top = eps_model.ceiling(50.)
    ex, car, a, v = Excitation(cp()), Car(1.4, top), 0., 50 * CV.KPH_TO_MS
    peak = 0.
    for _ in range(round(900 / DT_CTRL)):
      ov, torque, _ = ex.update(cs(50), True, 0., a / v ** 2, 0.)
      a = car.step(torque * 1200 / top if ov else 0., DT_CTRL)
      peak = max(peak, abs(a))
      if 50 not in ex.pending:
        break
    assert 50 not in ex.pending and ex.done > 20 and ex.aborted == 0
    assert peak < P.ISO_LAT_ACCEL
    assert math.isfinite(peak)


class TestAbsoluteGuards:
  """ISO 11270's 3 m/s^2 is on the car's whole lateral acceleration, not on the change since the run started."""

  def _wait(self, ex, v_kph, curv, yaw=0., desired=None):
    """Frames enough to start from a fresh Excitation; True if a run started."""
    for _ in range(round((READY_S + PAUSE_S) / DT_CTRL) + 5):
      if ex.update(cs(v_kph), True, curv if desired is None else desired, curv, 0., yaw)[0]:
        return True
    return False

  def test_a_curve_at_110_is_refused(self):
    """0.0012 1/m at 110 km/h is 1.1 m/s^2 of cornering (a 830 m radius): straight enough before, not now."""
    assert not self._wait(Excitation(cp()), 110, 0.0012)

  def test_the_start_gate_is_speed_independent(self):
    v = 110 * CV.KPH_TO_MS
    assert self._wait(Excitation(cp()), 110, 0.25 / v ** 2)
    assert not self._wait(Excitation(cp()), 110, 0.35 / v ** 2)
    v = 30 * CV.KPH_TO_MS
    assert self._wait(Excitation(cp()), 30, 0.25 / v ** 2)
    assert not self._wait(Excitation(cp()), 30, 0.35 / v ** 2)

  def test_a_turn_the_steering_angle_misses_is_refused(self):
    """paramsd's offset has soaked up the curve: the wheel reads straight, the gyro does not."""
    v = 110 * CV.KPH_TO_MS
    assert not self._wait(Excitation(cp()), 110, 0., yaw=0.5 / v)

  def test_the_model_asking_for_a_curve_is_refused(self):
    v = 110 * CV.KPH_TO_MS
    assert not self._wait(Excitation(cp()), 110, 0., desired=0.5 / v ** 2)

  def test_aborts_on_absolute_lateral_accel(self):
    """Started at 0.25 m/s^2: the change since the start is still under the limit when the whole is over it."""
    v = 110 * CV.KPH_TO_MS
    ex = Excitation(cp())
    base = 0.25 / v ** 2
    assert self._wait(ex, 110, base)
    a = P.ABORT_LAT_ACCEL - 0.2 + 0.25 + 0.1      # relative 2.7, absolute 2.9
    assert (a - 0.25) < P.ABORT_LAT_ACCEL < a
    assert ex.update(cs(110), True, 0., a / v ** 2, 0.) == (False, 0., a / v ** 2)
    assert ex.state is None and ex.aborted == 1 and "lat accel limit" in ex.text[1]

  def test_aborts_on_yaw_rate_when_the_angle_under_reads(self):
    v = 90 * CV.KPH_TO_MS
    ex = Excitation(cp())
    assert self._wait(ex, 90, 0.)
    assert ex.update(cs(90), True, 0., 1. / v ** 2, 0., 1. / v)[0]          # 1 m/s^2 on both: running
    assert not ex.update(cs(90), True, 0., 1. / v ** 2, 0., 3. / v)[0]      # 3 m/s^2 on the gyro: stopped
    assert ex.aborted == 1

  def test_runstate_absolute_guard(self):
    st = P.RunState(P.runs_for(50)[0], DT_CTRL)
    assert st.step(0.1, 2.0) is not None
    assert st.step(0.1, P.ABORT_LAT_ACCEL + 0.01) is None and st.result == "lat accel limit"
    assert st.peak_accel == pytest.approx(P.ABORT_LAT_ACCEL + 0.01)


def test_alert_text_is_ascii():
  """The mici UI loads only the glyphs it lists (EXTRA_FONT_CHARS and the .po files): no superscripts."""
  from openpilot.tools.lateral_excitation import lateral_excitationd
  src = open(lateral_excitationd.__file__, encoding="utf-8").read()
  assert src.isascii()
  ex, car, v = Excitation(cp()), Car(1.4, 622.), 50 * CV.KPH_TO_MS
  a = 0.
  for _ in range(round(120 / DT_CTRL)):
    ov, torque, _ = ex.update(cs(50), True, 0., a / v ** 2, 0.)
    a = car.step(torque * 1200 / 622. if ov else 0., DT_CTRL)
    if ex.done:
      break
  assert ex.done and ex.text[0] == "Done" and ex.text[1].isascii() and "m/s^2" in ex.text[1]
