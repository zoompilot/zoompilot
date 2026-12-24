"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The planner hook: off is upstream behaviour, on raises the e2e candidate, and the plan reports it.
"""
import numpy as np
import pytest

from openpilot.cereal import messaging
from openpilot.selfdrive.controls.lib.accel_boost import AccelBoost
from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import T_IDXS as T_IDXS_MPC
from openpilot.selfdrive.controls.lib.longitudinal_planner import LongitudinalPlanner, LongitudinalPlanSource
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_experimental_gate import build_planner, build_sm
from openpilot.sunnypilot.selfdrive.controls.lib.e2e_set_speed.approach import approach_accel
from openpilot.sunnypilot.selfdrive.controls.lib.e2e_set_speed.controller import E2ESetSpeedController, Inhibit

MODEL_ACCEL = 0.


def lead_mpc(mpc, accel: float) -> None:
  """The MPC holding a lead's gap at a steady accel, below the cruise candidate."""
  def update(model, radarstate, personality=None, t_follow=None, stop_bonus=(0.0, 0.0)):
    mpc.v_solution = mpc.x0[1] + accel * T_IDXS_MPC
    mpc.a_solution = np.full(len(T_IDXS_MPC), accel)
    mpc.j_solution = np.zeros(len(T_IDXS_MPC) - 1)
    mpc.source = LongitudinalPlanSource.lead0
  mpc.update = update


def no_lead_mpc(mpc) -> None:
  """The MPC with no lead chases its synthetic fast lead: the logged candidate sits near +2 m/s^2
  (p50 1.98), far above anything the floor asks for. Stub that rather than depend on the solver."""
  def update(model, radarstate, personality=None, t_follow=None, stop_bonus=(0.0, 0.0)):
    mpc.v_solution = mpc.x0[1] + 2. * T_IDXS_MPC
    mpc.a_solution = np.full(len(T_IDXS_MPC), 2.)
    mpc.j_solution = np.zeros(len(T_IDXS_MPC) - 1)
    mpc.source = LongitudinalPlanSource.lead0
  mpc.update = update


def planner_sm():
  # the experimental gate's fixture: openpilot long, 20 m/s under a 100 km/h set speed; a model holding its pace
  sm = build_sm()
  model = sm['modelV2'].as_builder()
  model.action.desiredAcceleration = MODEL_ACCEL
  sm['modelV2'] = model.as_reader()
  return sm


class FixedBoost(AccelBoost):
  """upstream's boost as a constant on the model's accel"""
  def __init__(self, boost: float):
    super().__init__()
    self.boost = boost

  def reset(self):
    pass

  def update(self, sm, output_a_target_e2e, curve_offset):
    return output_a_target_e2e + self.boost


def run_planner(enabled: bool, frames: int = 200, boost: float = 0.1) -> LongitudinalPlanner:
  planner = build_planner()
  planner.accel_boost = FixedBoost(boost)
  no_lead_mpc(planner.mpc)
  planner.e2e_set_speed = E2ESetSpeedController(params=FakeParams(ExperimentalModeSetSpeed=enabled))
  sm = planner_sm()
  for _ in range(frames):
    planner.update(sm)
  return planner


def test_off_is_upstream():
  planner = run_planner(False)
  assert planner.mpc.source == LongitudinalPlanSource.e2e
  # upstream's boost is on the model's accel
  assert planner.output_a_target == pytest.approx(MODEL_ACCEL + 0.1)
  assert planner.e2e_set_speed.inhibit == Inhibit.disabled


def test_on_raises_the_e2e_candidate():
  planner = run_planner(True)
  assert planner.e2e_set_speed.inhibit == Inhibit.none
  # the model holding at 0 under the set speed: lifted at the approach pace, below the cruise law's
  approach = approach_accel(planner.v_ego, planner.output_v_target, planner_sm()['selfdriveState'].personality.raw)
  assert planner.e2e_set_speed.lift == pytest.approx(approach)
  assert planner.output_a_target == pytest.approx(approach)
  assert planner.a_cruise > 1. > approach


def test_behind_a_lead_follows_as_chill():
  # the model hanging back behind a lead the MPC would close on: lifted to the MPC, not past it
  planner = run_planner(True, frames=0)
  lead_mpc(planner.mpc, 0.3)
  sm = planner_sm()
  for _ in range(200):
    planner.update(sm)
  assert planner.e2e_set_speed.lift == pytest.approx(0.3)
  assert planner.output_a_target == pytest.approx(0.3)


def test_plan_reports_the_floor():
  planner = run_planner(True)
  pm = messaging.PubMaster(['longitudinalPlanSP'])
  sent = {}
  pm.send = lambda service, msg: sent.update({service: msg})
  planner.publish_longitudinal_plan_sp(planner_sm(), pm)
  report = sent['longitudinalPlanSP'].longitudinalPlanSP.zoompilot.e2eSetSpeed
  assert report.inhibit == Inhibit.none
  assert report.boost == pytest.approx(planner.e2e_set_speed.lift)
  assert (report.gain, report.fade) == (1., 1.)


def test_boost_only_with_assist_off():
  # upstream's boost: on the model's accel with Set Speed Assist off, none of it with it on
  off = run_planner(False, boost=0.1)
  assert off.output_a_target == pytest.approx(MODEL_ACCEL + 0.1)
  on = run_planner(True, boost=0.1)
  unboosted = run_planner(True, boost=0.)
  assert on.e2e_set_speed.inhibit == Inhibit.none
  assert on.output_a_target == pytest.approx(unboosted.output_a_target)
  assert on.e2e_set_speed.lift == pytest.approx(unboosted.e2e_set_speed.lift)


def test_no_boost_on_the_frame_the_assist_switches_on():
  # the toggle is read on the planner's first frame: the boost gate must already see it on
  on = run_planner(True, frames=1, boost=0.5)
  unboosted = run_planner(True, frames=1, boost=0.)
  assert on.e2e_set_speed.enabled
  assert on.output_a_target == pytest.approx(unboosted.output_a_target)


def test_one_planner_frame_is_one_controller_frame():
  planner = run_planner(True, frames=3)
  assert planner.e2e_set_speed.frame == 2
