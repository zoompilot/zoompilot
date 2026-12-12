"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Stop Sign Assist inside the real LongitudinalPlanner: its candidate in the minimum, easing the model's braking (and
when it mustn't), shouldStop, forceDecel, leadTwo, and the longitudinalPlanSP.zoompilot.stopSign report.
"""
import numpy as np

from openpilot.cereal import messaging
from openpilot.common.realtime import DT_MDL
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams
from openpilot.sunnypilot.selfdrive.controls.lib.e2e_set_speed.tests.test_planner_hook import FixedBoost, no_lead_mpc
from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import Kind, State, StopSignAssist
from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.tests.test_controller import plan
from openpilot.sunnypilot.selfdrive.controls.lib.tests.test_experimental_gate import build_planner, build_sm


def stop_sm(v, d_line, model_accel=0.0, model_stop=False, force_decel=False, lead_two_d=None, standstill=False):
  """The gate fixture (engaged, openpilot long) driving at v toward a stop the model plans d_line ahead."""
  sm = build_sm()
  cs = sm['carState'].as_builder()
  cs.vEgo, cs.aEgo, cs.standstill = v, 0.0, standstill
  sm['carState'] = cs.as_reader()
  p = plan(v, d_line)
  model = sm['modelV2'].as_builder()
  model.position.t = [float(t) for t in p.position.t]
  model.position.x = [float(x) for x in p.position.x]
  model.velocity.x = [float(v) for v in p.velocity.x]
  model.orientationRate.z = [0.01] * len(p.position.t)  # nonzero: SCC vision divides by it
  model.action.desiredAcceleration, model.action.shouldStop = model_accel, model_stop
  sm['modelV2'] = model.as_reader()
  ctl = sm['controlsState'].as_builder()
  ctl.forceDecel = force_decel
  sm['controlsState'] = ctl.as_reader()
  if lead_two_d is not None:
    radar = messaging.new_message('radarState')
    radar.radarState.leadTwo.present, radar.radarState.leadTwo.dRel = True, lead_two_d
    sm['radarState'] = radar.radarState
  return sm


def planner_at_the_stop():
  """A planner tracking a sign it has started braking for, 3 m out."""
  planner = build_planner()
  no_lead_mpc(planner.mpc)
  planner.accel_boost = FixedBoost(0.0)  # upstream's boost lifts the model's accel in this fixture: not this feature
  planner.stop_sign = StopSignAssist(DT_MDL, params=FakeParams(StopSignAssist=True, StopSignDistance=0), lag=0.25)
  for _ in range(10):  # the plan's rolling stop, 30 m out: latched
    planner.update(stop_sm(8.0, 30.0))
  ssa = planner.stop_sign
  assert ssa.state == State.TRACKING and ssa.kind == Kind.SIGN
  ssa.odom, ssa.braking = ssa.target_s - 3.0, True
  return planner


def test_its_candidate_is_in_the_minimum():
  planner = planner_at_the_stop()
  planner.update(stop_sm(2.0, None))
  assert planner.stop_sign.a_target < 0.0
  assert planner.output_a_target <= planner.stop_sign.a_target + 1e-6


def test_eases_the_models_braking_at_the_stops_end():
  planner = planner_at_the_stop()
  planner.update(stop_sm(2.0, None, model_accel=-1.6))
  ssa = planner.stop_sign
  assert ssa.soften_ok and -1.6 < ssa.a_target
  # the model's -1.6 eased toward this stop's, by at most 1 m/s^2: it no longer sets the stop's end
  assert -1.6 < planner.output_a_target <= -0.6


def test_never_eases_under_force_decel_or_behind_lead_two():
  for sm in (stop_sm(2.0, None, model_accel=-1.6, force_decel=True), stop_sm(2.0, None, model_accel=-1.6, lead_two_d=4.0)):
    planner = planner_at_the_stop()
    planner.update(sm)
    assert not planner.stop_sign.soften_ok
    assert planner.output_a_target <= -1.6 + 1e-6


def test_a_model_stopping_the_car_is_never_overridden_while_it_creeps():
  # stopped 2 m short, this feature creeps forward; the model asks to stay stopped (a pedestrian, say)
  planner = planner_at_the_stop()
  planner.stop_sign.odom = planner.stop_sign.target_s - 2.0
  sm = stop_sm(0.0, None, model_accel=-0.4, model_stop=True, standstill=True)
  for _ in range(20):  # (its braking eases off at the jerk limit, then it asks to creep)
    planner.update(sm)
    assert planner.output_should_stop
    assert not planner.stop_sign.soften_ok
    assert planner.output_a_target <= -0.4 + 1e-6
  assert planner.stop_sign.a_target > 0.0


def test_reports_into_the_plan():
  planner = planner_at_the_stop()
  sm = stop_sm(2.0, None, model_accel=-1.6)
  planner.update(sm)
  pm = messaging.PubMaster(['longitudinalPlanSP'])
  sent = {}
  pm.send = lambda service, msg: sent.update({service: msg})
  planner.publish_longitudinal_plan_sp(sm, pm)
  report = sent['longitudinalPlanSP'].longitudinalPlanSP.zoompilot.stopSign
  ssa = planner.stop_sign
  assert report.enabled and report.active and report.state == State.TRACKING and report.kind == Kind.SIGN
  assert np.isclose(report.distance, ssa.remaining, atol=1e-3) and np.isclose(report.aTarget, ssa.a_target, atol=1e-6)
  assert report.softening
