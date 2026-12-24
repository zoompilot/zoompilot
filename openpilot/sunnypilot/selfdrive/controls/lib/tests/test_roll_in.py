"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace

import pytest

from openpilot.cereal import log
from openpilot.sunnypilot.selfdrive.controls.lib import roll_in
from openpilot.sunnypilot.selfdrive.controls.lib.radar_stop import EARN_MIN_SPEED, ROLL_IN_SPEED
from openpilot.sunnypilot.selfdrive.controls.lib.roll_in import Release, RollIn, plan_stop_distance

A_MODEL = -0.6  # the model braking to its own stop
A_MPC = 0.2  # the lead MPC still closing up


def lead(d_rel=8., v_lead=0.):
  return log.RadarState.LeadData(dRel=d_rel, present=True, radar=True, radarTrackId=7, modelProb=0.9, vLead=v_lead)


def plan(v, x):
  return SimpleNamespace(velocity=SimpleNamespace(x=v), position=SimpleNamespace(x=x))


def model(a_model, plan_stop):
  m = plan([1., 0.], [0., plan_stop]) if plan_stop is not None else plan([1.], [0.])
  m.action = SimpleNamespace(desiredAcceleration=a_model)
  return m


def step(r, seconds=1., v_ego=0.8, one=None, agreed=True, room=2., a_model=A_MODEL, plan_stop=1., should_stop=True, a_mpc=A_MPC):
  one = one if one is not None else lead()
  out = None
  for _ in range(max(1, round(seconds / r.dt))):
    out = r.update(v_ego, one, agreed, room, model(a_model, plan_stop), a_model, should_stop, a_mpc)
  return out


@pytest.fixture(autouse=True)
def engaged(monkeypatch):
  monkeypatch.setattr(roll_in, 'ENGAGED', True)


def test_not_engaged_it_only_logs(monkeypatch):
  monkeypatch.setattr(roll_in, 'ENGAGED', False)
  r = RollIn()
  assert step(r) == (A_MODEL, True)
  assert r.authority == 1.0 and r.release == Release.none


def test_ships_not_engaged():
  import importlib
  assert importlib.reload(roll_in).ENGAGED is False


class TestRollIn:
  def test_the_mpc_takes_the_last_metres(self):
    r = RollIn()
    a, should_stop = step(r)
    assert r.authority == 1.0 and r.release == Release.none
    assert a == pytest.approx(A_MPC) and not should_stop

  def test_it_ramps_in(self):
    r = RollIn()
    a, _ = step(r, roll_in.RAMP_T / 2)
    assert a == pytest.approx((A_MODEL + A_MPC) / 2, abs=0.05)

  def test_the_model_is_never_raised_past_the_mpc(self):
    r = RollIn()
    a, _ = step(r, a_mpc=-0.3)
    assert a == pytest.approx(-0.3)
    # an MPC braking harder than the model leaves the model's request alone: the planner takes the lower
    a, _ = step(r, a_mpc=-1.0)
    assert a == pytest.approx(A_MODEL)

  def test_a_model_asking_for_more_keeps_its_request(self):
    r = RollIn()
    a, _ = step(r, a_model=0.5, a_mpc=0.1)
    assert a == pytest.approx(0.5)

  def test_rolls_in_no_faster_than_the_cap(self):
    r = RollIn()
    a, _ = step(r, v_ego=roll_in.ROLL_IN_V, a_mpc=1.0)
    assert a == pytest.approx(0.0)
    a, _ = step(r, v_ego=roll_in.ROLL_IN_V + 0.3, a_mpc=1.0)
    assert a == pytest.approx(-0.3)

  @pytest.mark.parametrize('kwargs', [
    {'room': 0.},
    {'v_ego': ROLL_IN_SPEED},
    {'one': lead(v_lead=EARN_MIN_SPEED + 0.1)},
    {'agreed': False},
  ], ids=['no room', 'too fast', 'lead moving', 'sensors disagree'])
  def test_the_model_keeps_every_other_stop(self, kwargs):
    r = RollIn()
    assert step(r, **kwargs) == (A_MODEL, True)
    assert r.authority == 0.0

  def test_never_off_a_standstill(self):
    r = RollIn()
    assert step(r, v_ego=0.) == (A_MODEL, True)
    assert r.release == Release.standstill
    # and not when the car creeps again before it has been back above the roll-in speed
    assert step(r, v_ego=0.8) == (A_MODEL, True)
    step(r, 0.05, v_ego=ROLL_IN_SPEED)
    assert step(r, v_ego=0.8)[0] == pytest.approx(A_MPC)

  def test_ends_at_the_standstill_it_rolled_to(self):
    r = RollIn()
    step(r)
    assert step(r, 0.05, v_ego=EARN_MIN_SPEED) == (A_MODEL, True)
    assert r.release == Release.standstill


class TestRelease:
  def test_a_step_in_the_models_braking_gives_it_the_stop(self):
    r = RollIn()
    step(r)
    a_brake = A_MODEL - roll_in.BRAKE_STEP - 0.01
    assert step(r, 0.05, a_model=a_brake) == (pytest.approx(a_brake), True)
    assert r.release == Release.modelBrake and r.authority == 0.0
    # latched: easing off again does not hand the stop back
    assert step(r, 2.) == (A_MODEL, True)

  def test_a_slow_fall_does_not(self):
    r = RollIn()
    a_model = A_MODEL
    for _ in range(40):  # 0.25 m/s2 per 0.5 s
      a_model -= 0.025
      step(r, 0.05, a_model=a_model, a_mpc=1.0)
    assert r.release == Release.none

  def test_the_models_stop_pulling_back_gives_it_the_stop(self):
    r = RollIn()
    step(r, plan_stop=3.)
    assert step(r, 0.05, plan_stop=3. - roll_in.STOP_POINT_STEP - 0.1) == (A_MODEL, True)
    assert r.release == Release.stopPoint

  @pytest.mark.parametrize('first, then', [(3., None), (None, 3.)], ids=['stop then none', 'none then stop'])
  def test_a_plan_with_no_stop_is_no_release(self, first, then):
    r = RollIn()
    step(r, plan_stop=first)
    step(r, plan_stop=then)
    assert r.release == Release.none

  @pytest.mark.parametrize('kwargs', [{'v_ego': ROLL_IN_SPEED}, {'room': 0.}], ids=['back up to speed', 'room gone'])
  def test_a_release_lasts_until_the_roll_in_is_over(self, kwargs):
    r = RollIn()
    step(r)
    step(r, 0.05, a_model=-2.)
    step(r, 0.6, **kwargs)
    assert r.release == Release.none
    assert step(r)[0] == pytest.approx(A_MPC)


class TestPlanStop:
  def test_where_the_plan_stops(self):
    assert plan_stop_distance(plan([1.0, 0.5, 0.2, 0.0], [0., 0.7, 1.0, 1.1])) == pytest.approx(1.0)

  def test_no_stop_planned(self):
    assert plan_stop_distance(plan([1.0, 1.0], [0., 1.0])) is None
    assert plan_stop_distance(plan([], [])) is None
