from types import SimpleNamespace as NS

import numpy as np
import pytest

import openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller as controller

from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import (DISTANCE_PARAM, PARAM, QUEUE_PARAM, StopSignAssist, State, find_stop_dip,
                                                                                   margin_from_feet)

DT = 0.05
T_IDXS = np.array([10.0 * (i / 32) ** 2 for i in range(33)])  # same spacing as ModelConstants.T_IDXS
ROLL_V = 1.8  # m/s (~4 mph): what the model plans at stop signs


SIGN_FORWARD_TESTS = {"test_full_stop_before_line_with_sign_out_of_view", "test_catch_up_gas_keeps_the_stop",
                      "test_a_line_marked_by_the_car_ahead_gets_the_same_allowance"}


@pytest.fixture(autouse=True)
def _no_sign_forward(request, monkeypatch):
  """Most tests place stops by the synthetic plan's own stop point. SIGN_FORWARD (a sign's stop ending past it, where
  the real line is) is checked on its own, by SIGN_FORWARD_TESTS."""
  if request.node.name not in SIGN_FORWARD_TESTS:
    monkeypatch.setattr(controller, "SIGN_FORWARD", 0.0)


def plan(v0, d_line, roll_v=ROLL_V, yaw_at_dip=0.0, decel=1.5):
  """Human-like rolling-stop plan: brake to roll_v at d_line, then pull away."""
  xs, vs, yaws = [], [], []
  x, v = 0.0, v0
  t_prev = 0.0
  for t in T_IDXS:
    dt = t - t_prev
    t_prev = t
    if d_line is not None and x < d_line:
      need = (v ** 2 - roll_v ** 2) / (2 * max(d_line - x, 0.1))
      a = -need if need > 0.3 else 0.0
      a = max(a, -decel * 2)
    else:
      a = 1.0
    v = max(v + a * dt, roll_v if d_line is not None and x < d_line + 1 else 0.0)
    x += v * dt
    xs.append(x)
    vs.append(v)
    yaws.append(yaw_at_dip if d_line is not None and abs(x - d_line) < 4 else 0.0)
  return NS(position=NS(t=list(T_IDXS), x=xs), velocity=NS(x=vs), orientationRate=NS(z=yaws))


def no_lead():
  return NS(present=False, dRel=0.0, vLead=0.0)


def simulate(v0=13.0, line=90.0, visible_until=25.0, enabled=True, steps=600, model_brakes=True):
  """Drive toward a stop line. The model sees the stop until `visible_until` m out."""
  ssa = StopSignAssist(DT)
  x, v = 0.0, v0
  log = []
  for _ in range(steps):
    d = line - x
    visible = d > visible_until
    model = plan(v, d if visible else None)
    out = ssa.update(enabled, True, v, v < 0.05, False, model, no_lead())
    # stand-in for the stock planner: follows the model's rolling stop while it can see it
    a_stock = 0.0
    if model_brakes and visible and v > ROLL_V:
      a_stock = -(v ** 2 - ROLL_V ** 2) / (2 * max(d, 0.5))
    a = min(a_stock, out[0]) if out else a_stock
    if out and out[1] and v < 0.3:
      a = min(a, -1.0)
    v = max(v + a * DT, 0.0)
    x += v * DT
    log.append((x, v, ssa.state, a))
  return np.array([(p, s, int(st), a) for p, s, st, a in log])


def test_full_stop_before_line_with_sign_out_of_view():
  line = 90.0
  log = simulate(line=line)
  stopped = log[log[:, 1] < 0.05]
  assert len(stopped), "never stopped"
  stop_x = stopped[0, 0]
  # the plan's slowest point (`line` here) sits about SIGN_FORWARD before the real line: stops up to it, never past
  assert line - 3.0 < stop_x <= line + controller.SIGN_FORWARD, stop_x
  assert State.HOLDING in log[:, 2]
  assert log[:, 3].min() >= -2.5 - 1e-6  # never brakes harder than the limit


def test_model_forgets_entirely_still_stops():
  # sign vanishes 60 m out and the stock plan stops slowing: memory alone must stop us
  # sign vanishes 35 m out (after its rolling stop showed) and the stock plan stops slowing
  log = simulate(line=110.0, visible_until=35.0, model_brakes=False)
  stopped = log[log[:, 1] < 0.05]
  assert len(stopped) and 107.0 < stopped[0, 0] <= 111.0


def test_disabled_rolls_through():
  log = simulate(enabled=False)
  assert log[:, 1].min() > 1.0  # rolling stop only


def test_releases_after_hold_and_cooldown():
  log = simulate(steps=900)
  states = log[:, 2]
  assert State.COOLDOWN in states  # hold finished, released


def test_no_trigger_for_turn():
  model = plan(10.0, 30.0, yaw_at_dip=0.4)
  assert find_stop_dip(model, 10.0) is None


def test_no_trigger_for_stopped_lead():
  model = plan(10.0, 30.0)
  assert find_stop_dip(model, 10.0) is not None
  lead = NS(present=True, dRel=28.0, vLead=0.0)
  assert find_stop_dip(model, 10.0, lead) is None


def test_sees_a_real_radar_lead():
  # the planner passes radarState.leadOne itself: a field renamed in cereal must not hide every lead again
  # (drive 00000011: `status` became `present`, and no lead ever reached this feature)
  from openpilot.cereal import messaging
  msg = messaging.new_message('radarState')
  lead = msg.radarState.leadOne
  lead.present, lead.dRel, lead.vLead = True, 28.0, 0.0
  model = plan(10.0, 30.0)
  assert find_stop_dip(model, 10.0, msg.radarState.leadOne) is None
  lead.present = False
  assert find_stop_dip(model, 10.0, msg.radarState.leadOne) is not None


def test_no_trigger_at_highway_speed_or_gentle_slowdown():
  assert find_stop_dip(plan(30.0, 80.0), 30.0) is None
  assert find_stop_dip(plan(12.0, 40.0, roll_v=8.0), 12.0) is None


def _tracked_sign(v=10.0, d=35.0):
  ssa = StopSignAssist(DT, lag=0.35)
  for _ in range(10):
    ssa.update(True, True, v, False, False, plan(v, d), no_lead())
  assert ssa.state == State.TRACKING and ssa.proven
  ssa.braking, ssa.a_prev = False, None
  return ssa


def test_catch_up_gas_keeps_the_stop():
  # gas well before the stop, nothing braking yet: closing a gap the model left. The stop stays remembered.
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 33.0
  for _ in range(20):  # 1 s on the gas at 7 m/s: openpilot long paused (override), still engaged
    assert ssa.update(True, False, 7.0, False, True, plan(7.0, None), no_lead()) is None
  assert ssa.state == State.TRACKING and abs(ssa.remaining - (26.0 + controller.SIGN_FORWARD)) < 0.1
  # foot off: it carries on and stops at the point
  v = 7.0
  for _ in range(800):
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, None), no_lead())
    v = max(v + (out[0] if out else 0.0) * DT, 0.0)
    if ssa.state == State.HOLDING:
      break
  assert ssa.state == State.HOLDING and abs(ssa.remaining) < 0.3


def test_gas_while_braking_skips_this_stop_only():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 12.0
  out = ssa.update(True, True, 6.0, False, False, plan(6.0, None), no_lead())
  assert out is not None and ssa.braking
  assert ssa.update(True, False, 6.0, False, True, plan(6.0, 12.0), no_lead()) is None  # the driver goes
  assert ssa.state == State.COOLDOWN
  for _ in range(30):  # foot off, the same sign still in the plan: not braked for again
    assert ssa.update(True, True, 6.0, False, False, plan(6.0, 10.0), no_lead()) is None
  assert ssa.state == State.COOLDOWN
  ssa.odom = ssa.cooldown_until + 0.1  # past it: the next stop is looked for as usual
  for _ in range(10):
    ssa.update(True, True, 10.0, False, False, plan(10.0, 35.0), no_lead())
  assert ssa.state == State.TRACKING


def test_gas_at_the_line_skips_the_hold_once_over_5_mph():
  ssa = _tracked_sign()
  ssa.state, ssa.hold_t = State.HOLDING, 0.5
  assert ssa.update(True, False, 0.0, True, True, plan(0.0, None), no_lead()) is None
  assert ssa.state == State.HOLDING  # a touch of gas at the line is a creep, not going
  ssa.update(True, False, 2.5, False, True, plan(2.5, None), no_lead())
  assert ssa.state == State.COOLDOWN  # pulling away over 5 mph is going


def test_catch_up_that_overruns_the_stop_leaves_it_to_the_model():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 40.0
  for _ in range(60):  # 3 s on the gas, 8 m/s: now 16 m out, ~2.4 m/s^2 to make it
    ssa.update(True, False, 8.0, False, True, plan(8.0, None), no_lead())
  assert ssa.state == State.TRACKING
  assert ssa.update(True, True, 8.0, False, False, plan(8.0, None), no_lead()) is None
  assert ssa.state == State.COOLDOWN  # no hard brake sprung on release


def test_disengaging_forgets_the_stop():
  ssa = _tracked_sign()
  assert ssa.update(True, False, 8.0, False, False, plan(8.0, None), no_lead(), engaged=False) is None
  assert ssa.state == State.IDLE


class FakeParams:
  def __init__(self, on, ft=0, queue_gap=True):
    self.on = on
    self.ft = ft
    self.queue_gap = queue_gap

  def get_bool(self, key):
    if key == QUEUE_PARAM:
      return self.queue_gap
    assert key == PARAM
    return self.on

  def get(self, key, return_default=False):
    assert key == DISTANCE_PARAM
    return self.ft


def test_toggle_is_reread_once_a_second():
  p = FakeParams(False)
  ssa = StopSignAssist(DT, params=p)
  assert not ssa.toggle
  p.on = True
  for _ in range(19):
    ssa.refresh()
  assert not ssa.toggle
  ssa.refresh()
  assert ssa.toggle


def test_fill_reports_tracking():
  ssa = StopSignAssist(DT)
  for _ in range(10):
    ssa.update(True, True, 12.0, False, False, plan(12.0, 60.0), no_lead())
  msg = NS()
  ssa.fill(msg)
  assert msg.enabled and msg.active and msg.state == State.TRACKING
  assert 50.0 < msg.distance < 62.0


def approach(v0=13.4, line=150.0, visible_until=25.0):
  """Closed loop where the model rolls on once it loses the sign, as it does on the road."""
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import FINAL_ACCEL
  ssa = StopSignAssist(DT)
  x, v, rows = 0.0, v0, []
  for _ in range(1600):
    d = line - x
    visible = d > visible_until
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, d if visible else None), no_lead())
    if visible and v > ROLL_V:
      a_stock = -(v ** 2 - ROLL_V ** 2) / (2 * max(d, 0.5))
    else:
      a_stock = 0.8 if v < 2.0 and ssa.state != State.HOLDING else 0.0
    a = min(a_stock, out[0]) if out else a_stock
    rows.append((x, v, a, int(ssa.state), ssa.remaining, out is not None, out[0] if out else np.nan))
    if ssa.state == State.HOLDING and v < 0.1:
      a = min(a, FINAL_ACCEL)
    v = max(v + a * DT, 0.0)
    x += v * DT
    if v == 0.0 and ssa.state == State.HOLDING:
      break
  return np.array(rows), ssa


def test_settles_on_the_remembered_point():
  for v0 in (8.9, 13.4, 17.9):
    _, ssa = approach(v0)
    assert ssa.state == State.HOLDING
    assert abs(ssa.remaining) < 0.3, (v0, ssa.remaining)  # creeps all the way in, doesn't stop short


def test_rolls_onto_the_brakes_gently_at_the_end():
  for v0 in (8.9, 13.4, 17.9):
    rows, _ = approach(v0)
    tracking = rows[(rows[:, 3] == State.TRACKING) & rows[:, 5].astype(bool)]
    last_meter = tracking[tracking[:, 4] < 1.0]
    assert len(last_meter)
    assert last_meter[:, 2].min() > -0.8, v0  # rolling onto the brake: firm enough to stop, never a lurch
    last_foot = tracking[tracking[:, 4] < 0.3]
    assert last_foot[:, 2].min() > last_meter[:, 2].min(), v0  # and it eases off into the stop
    ours = rows[:, 6]
    steps = np.diff(ours)[~np.isnan(ours[:-1]) & ~np.isnan(ours[1:])]  # consecutive frames it braked
    assert (-steps).max() / DT <= 3.0 + 1e-6, v0  # its braking never firms up faster than J_BUILD (J_BUILD_LATE late)
    assert steps.max() / DT <= 3.0 + 1e-6, v0  # nor eases off faster than J_RELEASE


def test_stopped_short_by_something_else_still_counts():
  ssa = StopSignAssist(DT)
  for _ in range(10):
    ssa.update(True, True, 12.0, False, False, plan(12.0, 50.0), no_lead())
  assert ssa.state == State.TRACKING
  ssa.odom = ssa.target_s - 2.0  # stopped 2 m short, held there by the model
  for _ in range(int(3.0 / DT) + 2):
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), no_lead())
  assert ssa.state == State.HOLDING


def test_stop_position_setting():
  assert margin_from_feet(0) == 0.0
  assert abs(margin_from_feet(5) - 1.524) < 1e-6
  assert abs(margin_from_feet(-1) + 0.3048) < 1e-6
  assert abs(margin_from_feet(-3) + 3 * 0.3048) < 1e-6
  assert margin_from_feet(9) == margin_from_feet(5) and margin_from_feet(-7) == margin_from_feet(-3)
  assert margin_from_feet(None) == 0.0

  targets = {}
  for ft in (-3, -1, 0, 5):
    ssa = StopSignAssist(DT, params=FakeParams(True, ft))
    for _ in range(10):
      ssa.update(True, True, 12.0, False, False, plan(12.0, 60.0), no_lead())
    targets[ft] = ssa.remaining
  assert abs((targets[0] - targets[5]) - 1.524) < 0.05   # 5 ft further back
  assert abs((targets[-1] - targets[0]) - 0.3048) < 0.05  # a foot past the line
  assert abs((targets[-3] - targets[0]) - 3 * 0.3048) < 0.05  # 3 ft past the line


def test_stop_position_is_reread_while_driving():
  p = FakeParams(True, 0)
  ssa = StopSignAssist(DT, params=p)
  p.ft = 3
  for _ in range(20):
    ssa.refresh()
  assert abs(ssa.stop_margin - 3 * 0.3048) < 1e-6


def test_follows_the_model_until_the_stop_needs_it():
  ssa = StopSignAssist(DT)
  for _ in range(10):
    ssa.update(True, True, 10.0, False, False, plan(10.0, 35.0), no_lead())
  assert ssa.state == State.TRACKING and ssa.proven
  ssa.braking, ssa.a_prev = False, None
  # under the stop curve, at any distance: the model's own slowdown is doing it
  for d, v in ((33.0, 7.0), (15.0, 4.0), (8.0, 2.8)):
    ssa.odom = ssa.target_s - d
    assert ssa.update(True, True, v, False, False, plan(v, None), no_lead()) is None, (d, v)
  # the model rolling on at ~4 mph into the last feet: over the curve, so it takes over to stop at the line
  ssa.odom = ssa.target_s - 2.0
  out = ssa.update(True, True, 2.2, False, False, plan(2.2, None), no_lead())
  assert out is not None and out[0] < 0.0


def test_takes_over_sooner_when_the_model_isnt_slowing():
  ssa = StopSignAssist(DT)
  for _ in range(10):
    ssa.update(True, True, 13.0, False, False, plan(13.0, 45.0), no_lead())
  assert ssa.proven
  ssa.braking, ssa.a_prev = False, None  # (latching was over the curve too; start over)
  ssa.odom = ssa.target_s - 45.0  # 29 mph, 45 m out, model not braking: over the curve, 50 ft would be too late
  out = ssa.update(True, True, 13.0, False, False, plan(13.0, None), no_lead())
  assert out is not None and out[0] >= -3.0 * DT - 1e-9  # takes over from what the car is doing (coasting), no jump
  for _ in range(20):  # then builds at J_BUILD while the car stays over the curve
    out = ssa.update(True, True, 13.0, False, False, plan(13.0, None), no_lead())
  assert -2.5 <= out[0] <= -1.2


def light_plan(v0, d):
  return plan(v0, d, roll_v=0.0)  # brakes to a stop at d and stays there


def test_red_light_lets_go_when_it_turns_green():
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import Kind
  ssa = StopSignAssist(DT)
  for _ in range(10):
    ssa.update(True, True, 12.0, False, False, light_plan(12.0, 60.0), no_lead())
  assert ssa.state == State.TRACKING and ssa.kind == Kind.LIGHT
  for _ in range(5):  # still red: keeps it
    ssa.update(True, True, 11.0, False, False, light_plan(11.0, 50.0), no_lead())
  assert ssa.state == State.TRACKING
  for _ in range(6):  # green: the plan goes, and within 0.3 s so does the stop
    out = ssa.update(True, True, 11.0, False, False, plan(11.0, None), no_lead())
  assert ssa.state == State.IDLE and out is None


def test_red_light_kept_at_low_speed_and_standstill():
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import Kind
  ssa = StopSignAssist(DT)
  for _ in range(10):
    ssa.update(True, True, 12.0, False, False, light_plan(12.0, 60.0), no_lead())
  ssa.odom = ssa.target_s - 3.0
  stopped = NS(position=NS(t=list(T_IDXS), x=[0.0] * 33), velocity=NS(x=[0.0] * 33), orientationRate=NS(z=[0.0] * 33))
  for _ in range(20):  # 2 mph, 3 m out, plan stopped: no dip (too slow to detect), still honored
    ssa.update(True, True, 1.0, False, False, stopped, no_lead())
  assert ssa.state in (State.TRACKING, State.HOLDING) and ssa.kind == Kind.LIGHT


def test_stop_sign_is_remembered_when_the_dip_vanishes():
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import Kind
  ssa = StopSignAssist(DT)
  for _ in range(10):
    ssa.update(True, True, 12.0, False, False, plan(12.0, 40.0), no_lead())
  assert ssa.kind == Kind.SIGN
  for _ in range(40):  # sign out of view, the model rolls on
    ssa.update(True, True, 11.0, False, False, plan(11.0, None), no_lead())
  assert ssa.state == State.TRACKING


def test_far_unproven_stop_is_treated_as_a_light():
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import Kind
  ssa = StopSignAssist(DT)
  for _ in range(10):  # slowest point at the end of the plan: can't tell sign from light yet
    ssa.update(True, True, 12.0, False, False, plan(12.0, 65.0), no_lead())
  assert ssa.state == State.TRACKING and ssa.kind == Kind.LIGHT
  for _ in range(6):  # and if it vanishes before proving itself a sign, it's let go
    ssa.update(True, True, 12.0, False, False, plan(12.0, None), no_lead())
  assert ssa.state == State.IDLE


def test_unproven_slowdown_is_never_braked_for():
  # 2026-12-10 drive, 147.5 s: the plan slowed to ~5.5 mph at 11 mph, neither a sign's roll-through
  # nor a full stop. It latched and braked at 1.1-1.5 m/s^2 inside 50 ft until the driver hit the gas.
  t = list(T_IDXS)
  v = [4.9 - (4.9 - 2.44) * min(ti / 6.0, 1.0) for ti in t]  # slows to 2.44 m/s at the end of the plan
  x = list(np.cumsum([0.0] + [vi * (t[i + 1] - t[i]) for i, vi in enumerate(v[:-1])]))
  slowdown = NS(position=NS(t=t, x=x), velocity=NS(x=v), orientationRate=NS(z=[0.0] * 33))
  ssa = StopSignAssist(DT)
  outs = [ssa.update(True, True, 4.9, False, False, slowdown, no_lead()) for _ in range(40)]
  assert ssa.state == State.TRACKING and not ssa.proven
  assert all(o is None for o in outs)


def test_late_light_car_logged_stop():
  # 2026-12-10 drive: an ID.4 answers ~0.35 s late with ~86% of the ask. Taking over 48 ft out at 11.6 mph,
  # the old decel-for-distance-left ran to the 2.5 m/s^2 limit below 6 mph and stopped 6.7 ft short.
  ssa = StopSignAssist(DT, lag=0.35)
  for _ in range(10):
    ssa.update(True, True, 6.5, False, False, plan(6.5, 30.0), no_lead())
  ssa.odom = ssa.target_s - 48 * 0.3048
  v, a_car, hist, rows = 11.6 * 0.447, -0.54, [-0.54 / 0.86] * 7, []
  for _ in range(400):
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, None), no_lead(), a_ego=a_car)
    cmd = out[0] if out else 0.0
    if ssa.state == State.HOLDING:
      cmd = min(cmd, -0.55)
    hist.append(cmd)
    a_car = 0.86 * hist.pop(0)
    rows.append((v, a_car))
    v = max(v + a_car * DT, 0.0)
    if v == 0.0 and ssa.state == State.HOLDING:
      break
  rows = np.array(rows)
  low = rows[rows[:, 0] < 6.0 * 0.447]
  assert abs(ssa.remaining) < 0.3                  # on the point, not feet short
  assert -low[:, 1].min() < 1.2                    # no hard braking below 6 mph
  assert len(low) * DT > 3.0                       # 6 mph to stopped takes a few seconds, not one


def test_stop_first_seen_too_close_is_left_alone():
  # 2026-12-10 drive 00000008, 102 s: a "sign" latched 11.5 ft ahead at 12.5 mph (over 4 m/s^2 to make)
  # and braked 1.2-1.5 m/s^2 until the driver hit the gas
  ssa = StopSignAssist(DT, lag=0.35)
  outs = [ssa.update(True, True, 5.6, False, False, plan(5.6, 5.0), no_lead()) for _ in range(20)]
  assert ssa.state == State.IDLE and all(o is None for o in outs)
  # the same stop seen from far enough to make gently still latches
  ssa = StopSignAssist(DT, lag=0.35)
  for _ in range(10):
    ssa.update(True, True, 5.6, False, False, plan(5.6, 25.0), no_lead())
  assert ssa.state == State.TRACKING


def test_takes_over_when_it_reaches_the_curve():
  # 2026-12-10 drive 00000008, 65 s: spotted 88 ft out at 15 mph with the model barely slowing. Taking over
  # only at 50 ft, still at 14 mph, it asked up to 2.0 m/s^2. It should take over as the car meets the curve.
  ssa = StopSignAssist(DT, lag=0.35)
  for _ in range(10):
    ssa.update(True, True, 6.8, False, False, plan(6.8, 26.0), no_lead())
  assert ssa.state == State.TRACKING and ssa.proven
  ssa.braking, ssa.a_prev = False, None
  ssa.odom = ssa.target_s - 88 * 0.3048
  v, a_car, hist, peak, took_over_ft = 6.8, -0.1, [-0.1 / 0.86] * 7, 0.0, None
  for _ in range(600):
    rem = ssa.remaining
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, None), no_lead(), a_ego=a_car)
    if out is not None and took_over_ft is None:
      took_over_ft = rem / 0.3048
    cmd = out[0] if out else -0.15  # the model's own weak slowdown
    if ssa.state == State.HOLDING:
      cmd = min(cmd, -0.55)
    hist.append(cmd)
    a_car = 0.86 * hist.pop(0)
    peak = max(peak, -a_car)
    v = max(v + a_car * DT, 0.0)
    if v == 0.0 and ssa.state == State.HOLDING:
      break
  assert took_over_ft is not None and took_over_ft > 60   # meets the curve well before 50 ft
  assert peak < 1.6                                        # no 2 m/s^2 catch-up
  assert abs(ssa.remaining) < 0.3


def _drive(ssa, v, steps=800, gas=False):
  for _ in range(steps):
    out = ssa.update(True, not gas, v, v < 0.05, gas, plan(v, None), no_lead())
    if not gas:
      v = max(v + (out[0] if out else 0.0) * DT, 0.0)
      if ssa.state == State.HOLDING and v < 0.05:
        break
  return v


def test_creeping_up_behind_a_lead_keeps_the_stop():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 8.0
  for _ in range(5):  # stopped behind a lead short of the line
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), no_lead())
  for _ in range(20):  # a little gas to close up, never over 5 mph
    ssa.update(True, False, 1.5, False, True, plan(1.5, None), no_lead())
  assert ssa.state == State.TRACKING
  _drive(ssa, 1.5)  # foot off: it rolls on to the line and stops there
  assert ssa.state == State.HOLDING and abs(ssa.remaining) < 0.3


def test_nosing_out_from_the_hold_stops_again():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s
  ssa.update(True, True, 0.0, True, False, plan(0.0, None), no_lead())
  ssa.state, ssa.hold_t, ssa.slowed = State.HOLDING, 0.5, True
  for _ in range(20):  # creep past the line to see around something, under 5 mph
    ssa.update(True, False, 1.0, False, True, plan(1.0, None), no_lead())
  assert ssa.state != State.COOLDOWN
  _drive(ssa, 1.0)  # foot off: stops where it is, holds again
  assert ssa.state == State.HOLDING and ssa.remaining < 0.0


def test_going_over_5_mph_on_the_gas_skips_it():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 3.0
  ssa.update(True, True, 1.0, False, False, plan(1.0, None), no_lead())
  assert ssa.slowed
  ssa.update(True, False, 1.8, False, True, plan(1.8, None), no_lead())
  assert ssa.state == State.TRACKING
  ssa.update(True, False, 2.6, False, True, plan(2.6, None), no_lead())  # 5.8 mph: going
  assert ssa.state == State.COOLDOWN


def test_waiting_in_a_queue_does_not_expire_the_stop():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 20.0
  for _ in range(int(60 / DT)):  # a minute stopped in line for the sign
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), no_lead())
  assert ssa.state == State.TRACKING


def test_stopped_behind_a_lead_near_the_line_still_stops_at_the_line():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 2.5  # stopped 8 ft short, behind the car at the sign
  lead = NS(present=True, dRel=4.0, vLead=0.0)
  for _ in range(int(5.0 / DT)):
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), lead)
  assert ssa.state == State.TRACKING  # not counted as the stop
  v = 0.0
  for _ in range(400):  # the lead goes; the model pulls up and this feature stops it at the line
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, None), no_lead())
    v = max(v + min(out[0] if out else 0.5, 0.5) * DT, 0.0)
    if ssa.state == State.HOLDING:
      break
  assert ssa.state == State.HOLDING and abs(ssa.remaining) < 0.3


def _braking_sign():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 3.0
  out = ssa.update(True, True, 2.0, False, False, plan(2.0, None), no_lead())
  assert out is not None and ssa.braking
  return ssa


def test_eases_the_models_braking_at_the_stop():
  ssa = _braking_sign()
  assert ssa.soften_ok
  a, stop = ssa.soften_model(-1.2, True)
  assert ssa.a_target > -1.2 and abs(a - max(-1.2, min(ssa.a_target, -1.2 + 1.0))) < 1e-9  # eased toward ours
  assert a >= -1.2 and a <= -1.2 + 1.0                                     # by at most SOFTEN_MAX
  assert stop == ssa.should_stop                                           # the model's own stop call too


def test_never_eases_hard_model_braking_or_with_a_lead_before_the_stop():
  ssa = _braking_sign()
  assert ssa.soften_model(-2.5, True) == (-2.5, True)  # the model braking hard: not a stop's ending
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 3.0
  lead = NS(present=True, dRel=6.0, vLead=0.0)  # a car at the stop
  ssa.update(True, True, 2.0, False, False, plan(2.0, None), lead)
  assert not ssa.soften_ok and ssa.soften_model(-1.2, True) == (-1.2, True)


def test_never_eases_when_not_braking_for_a_stop_or_past_a_lights_point():
  ssa = StopSignAssist(DT)
  ssa.update(True, True, 10.0, False, False, plan(10.0, None), no_lead())
  assert ssa.soften_model(-1.2, False) == (-1.2, False)  # nothing being stopped for
  ssa = _braking_sign()
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import Kind
  ssa.kind, ssa.stop_margin = Kind.LIGHT, -0.9  # a light, stopping 3 ft past its own point
  ssa.update(True, True, 2.0, False, False, plan(2.0, None), no_lead())
  assert not ssa.soften_ok


def test_lights_are_stopped_for():
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import Kind
  ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
  for _ in range(10):
    ssa.update(True, True, 12.0, False, False, light_plan(12.0, 40.0), no_lead())
  assert ssa.kind == Kind.LIGHT and ssa.proven
  ssa.odom = ssa.target_s - 10.0  # 33 ft out: the model's own braking does the approach to a light
  assert ssa.update(True, True, 5.0, False, False, light_plan(5.0, 10.0), no_lead()) is None
  ssa.odom = ssa.target_s - 3.0   # the last feet: where it ends up and how it settles
  assert ssa.update(True, True, 3.0, False, False, light_plan(3.0, 3.0), no_lead()) is not None


def _queue_plan(v0, line_x):
  """After the car ahead has gone: the model pulls away, crawls through the line at ~4 mph, pulls away again."""
  t = list(T_IDXS)
  xs, vs, x, v = [], [], 0.0, v0
  for i, ti in enumerate(t):
    dt = ti - (t[i - 1] if i else 0.0)
    target = 1.8 if x < line_x + 1.0 else 4.0
    a = 1.0 if v < target and x < line_x - 3.0 else (-0.8 if v > target else 0.6)
    v = max(v + a * dt, 0.0)
    x += v * dt
    xs.append(x)
    vs.append(v)
  return NS(position=NS(t=t, x=xs), velocity=NS(x=vs), orientationRate=NS(z=[0.0] * 33))


def _queue_stop(ssa, lead):
  for _ in range(10):  # latched with a car near the stop: the point may be its bumper
    ssa.update(True, True, 10.0, False, False, plan(10.0, 30.0), lead)
  assert ssa.state == State.TRACKING and ssa.lead_tainted


def _queue_drive(ssa, point_before, v, x0):
  for _ in range(400):  # it's gone; the model shows the line 6 m ahead
    line_x = 6.0 - (ssa.odom - x0)
    out = ssa.update(True, True, v, v < 0.05, False, _queue_plan(v, max(line_x, 0.5)), no_lead())
    v = max(v + min(out[0] if out else 0.6, 0.6) * DT, 0.0)
    if ssa.state == State.HOLDING and v < 0.05:
      break
  assert ssa.state == State.HOLDING
  assert ssa.target_s > point_before + 3.0                 # the point moved forward to the line
  assert abs((ssa.odom - x0) - 6.0) < 1.5                  # and it stopped there, not a car length back


def _queue_setup(ssa, lead):
  _queue_stop(ssa, lead)
  point = ssa.target_s
  ssa.odom = ssa.target_s - 1.0
  for _ in range(40):  # waiting behind it (its front bumper on the line, 6 m ahead): nothing asked of the car
    assert ssa.update(True, True, 0.0, True, False, plan(0.0, None), NS(present=True, dRel=1.5, vLead=0.0)) is None
  return point, 0.0, ssa.odom


def test_a_queue_at_the_sign_stops_at_the_line_not_behind_the_car():
  # drive 0000000c, 371 s: a car at the sign, still moving; the stop point was its rear bumper, and once it had
  # gone the car stopped a car length back. Now, once it's gone, the line the model shows moves the point forward.
  # (Latched with the car pulling away from the sign: a car slower than this one would explain the slowdown itself,
  # and that's left to the lead planner.)
  ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
  _queue_drive(ssa, *_queue_setup(ssa, NS(present=True, dRel=9.0, vLead=12.0)))


def test_the_line_is_never_pulled_past_two_car_lengths():
  ssa = StopSignAssist(DT, lag=0.35)
  lead = NS(present=True, dRel=9.0, vLead=1.0)
  for _ in range(10):
    ssa.update(True, True, 10.0, False, False, plan(10.0, 30.0), lead)
  ssa.odom = ssa.target_s - 1.0
  first = ssa.target_s
  for _ in range(5):  # a crawl the model plans 30 m on (a turn across the intersection)
    ssa.update(True, True, 0.5, False, False, _queue_plan(0.5, 30.0), no_lead())
  assert ssa.target_s <= first + 12.0 + 1e-6


def test_a_longer_queue_moves_the_line_on_car_by_car():
  ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
  _queue_stop(ssa, NS(present=True, dRel=9.0, vLead=12.0))
  ssa.odom = ssa.target_s - 1.0
  first = ssa.target_s
  for gap in (3.0, 3.0, 3.0):  # three cars ahead, each pulling up to the sign and leaving in turn
    for _ in range(20):
      ssa.update(True, True, 0.0, True, False, plan(0.0, None), NS(present=True, dRel=gap, vLead=0.0))
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), no_lead())  # it's gone
    ssa.odom = ssa.target_s - 1.0  # this car pulls up behind where it was
    assert ssa.state == State.TRACKING
  assert ssa.target_s > first + 12.0  # past two car lengths: real cars stopped there


def test_traffic_slowdowns_are_not_stops():
  # drive 0000000f: ~20 slowdowns in freeway stop-and-go (cars ahead at 5-15 mph) were taken for signs
  ssa = StopSignAssist(DT, lag=0.35)
  for _ in range(20):
    ssa.update(True, True, 8.0, False, False, plan(8.0, 25.0), NS(present=True, dRel=20.0, vLead=6.0))
  assert ssa.state == State.IDLE
  for _ in range(20):  # a car ahead pulling away doesn't explain a slowdown
    ssa.update(True, True, 8.0, False, False, plan(8.0, 25.0), NS(present=True, dRel=20.0, vLead=10.0))
  assert ssa.state == State.TRACKING



def test_gas_pressed_before_the_stop_is_seen_still_remembers_it():
  # drive 00000013, 402 s: the model slowed early, the driver pressed the gas before this feature had latched, the
  # sign left the plan while the foot was down, and it rolled through. Now it's watched during the press.
  ssa = StopSignAssist(DT, lag=0.35)
  x, v, line = 0.0, 8.0, 45.0
  for _ in range(2000):
    d = line - x
    gas = x < 20.0                      # catch-up press (holding 18 mph), released 25 m out
    model = plan(v, d if d > 28.0 else None)  # out of the plan before the foot comes off
    out = ssa.update(True, True, v, v < 0.05, gas, model, no_lead())
    a = 0.0 if gas else (out[0] if out else 0.0)
    if out and out[1] and v < 0.3:
      a = min(a, -1.0)
    v = max(v + a * DT, 0.0)
    x += v * DT
    if ssa.state == State.HOLDING and v < 0.05:
      break
  assert ssa.state == State.HOLDING
  assert -1.5 < x - line < 0.5


def test_a_car_turning_up_at_the_line_doesnt_move_the_stop():
  # drive 00000014, 926 s: braking for a seen sign 14 ft out, a crossing car showed up 34 ft ahead, nearly still. It
  # was taken for a car queued at the line: the point moved 36 ft into the intersection and the stop waited behind it.
  ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
  x, v, line = 0.0, 8.0, 45.0
  first_target = None
  for _ in range(1200):
    d = line - x
    cross = 2.0 < d < 8.0  # a car across the road ahead, seen once the stop is close (7 m out, as in the drive)
    lead = NS(present=cross, dRel=d + 7.0, vLead=-1.5 if cross else 0.0)
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, d if d > 25.0 else None), lead)
    if ssa.state == State.TRACKING and first_target is None:
      first_target = ssa.target_s
    a = out[0] if out else (-(v ** 2 - ROLL_V ** 2) / (2 * max(d, 0.5)) if d > 25.0 and v > ROLL_V else 0.0)
    if out and out[1] and v < 0.3:
      a = min(a, -1.0)
    v = max(v + a * DT, 0.0)
    x += v * DT
    if ssa.state == State.HOLDING and v < 0.05:
      break
  assert ssa.state == State.HOLDING
  assert first_target is not None and ssa.target_s < first_target + 2.0
  assert -1.5 < x - line < 0.5


# --- PR #37 review ------------------------------------------------------------------------------------------------

def test_never_eases_while_creeping_forward():
  # stopped short of the point, this feature creeps forward (a_target > 0): a model asking to stop, for a pedestrian
  # say, must come through untouched, its shouldStop included (review #1: it was eased to +0.5 and shouldStop cleared)
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 2.0
  ssa.braking = True  # it braked for this stop, and something stopped the car 2 m short
  out = ssa.update(True, True, 0.0, True, False, plan(0.0, None), no_lead())
  assert out is not None and out[0] > 0.0
  assert not ssa.soften_ok
  assert ssa.soften_model(-0.4, True) == (-0.4, True)


def test_never_clears_the_models_stop_when_not_easing():
  ssa = _braking_sign()
  ssa.a_target = -0.6  # braking harder than the model: nothing to ease
  assert ssa.soften_model(-0.4, True) == (-0.4, True)
  assert ssa.soften_model(0.3, True) == (0.3, True)  # nor a model that isn't braking


def test_eases_only_the_stops_ending_and_never_under_force_decel_or_behind_lead_two():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 20.0
  ssa.braking = True
  ssa.update(True, True, 6.0, False, False, plan(6.0, None), no_lead())
  assert not ssa.soften_ok  # 65 ft out: a model braking there is braking for something else (review #1.3)
  ssa = _braking_sign()
  ssa.update(True, True, 2.0, False, False, plan(2.0, None), no_lead(), force_decel=True)
  assert not ssa.soften_ok
  ssa = _braking_sign()
  ssa.update(True, True, 2.0, False, False, plan(2.0, None), no_lead(), lead_two=NS(present=True, dRel=4.0, vLead=0.0))
  assert not ssa.soften_ok


def _long_delay_stop(v0, line, first_order, delay=0.5, lag=0.55):
  """Closed loop on a car with a 0.5 s actuator delay (Mazda / Hyundai / Honda / GM; lag = delay + DT_MDL), as a pure
  transport delay or a first-order lag. a_ego is what the car is actually doing."""
  from collections import deque
  ssa = StopSignAssist(DT, lag=lag)
  x, v, a_car = 0.0, v0, 0.0
  pipe = deque([0.0] * int(round(delay / DT)))
  rows = []
  for _ in range(3000):
    d = line - x
    visible = d > 25.0
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, d if visible else None), no_lead(), a_ego=a_car)
    a_stock = -(v ** 2 - ROLL_V ** 2) / (2 * max(d, 0.5)) if visible and v > ROLL_V else 0.0
    cmd = min(a_stock, out[0]) if out else a_stock
    if ssa.state == State.HOLDING:
      cmd = min(cmd, -0.65)
    if first_order:
      a_car += (cmd - a_car) * DT / delay
    else:
      pipe.append(cmd)
      a_car = pipe.popleft()
    rows.append((ssa.remaining, v, int(ssa.state), out[0] if out else np.nan))
    v = max(v + a_car * DT, 0.0)
    x += v * DT
    if v == 0.0 and ssa.state == State.HOLDING:
      break
  return np.array(rows), x - line


@pytest.mark.parametrize("first_order", [False, True])
@pytest.mark.parametrize("v0, line", [(12.0, 60.0), (12.0, 90.0), (9.0, 50.0)])
def test_never_throttles_into_the_stop_on_a_long_actuator_delay(first_order, v0, line):
  # review #2: with lag 0.55 s the predicted speed hits 0 a few inches out while the curve's is still above it, and
  # feedback asked up to +0.32 m/s^2 on the tail; the jerk limit carried up to +0.35 into the hold
  rows, err = _long_delay_stop(v0, line, first_order)
  moving_tail = (rows[:, 2] == State.TRACKING) & (rows[:, 0] <= 4.2) & (rows[:, 1] >= 0.3)
  assert np.nanmax(rows[moving_tail, 3]) <= 0.0
  holding = rows[:, 2] == State.HOLDING
  assert holding.any() and np.nanmax(rows[holding, 3]) <= 0.0
  assert -1.2 < err < 0.5  # tuned on the ID.4's 0.35 s: a 0.5 s car stops a couple of feet short, never past


def test_a_light_that_turns_green_during_the_hold_is_let_go():
  # review #3: once holding, the green-light check didn't run, so it held the full 2 s
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import Kind
  ssa = StopSignAssist(DT, lag=0.35)
  for _ in range(10):
    ssa.update(True, True, 12.0, False, False, light_plan(12.0, 40.0), no_lead())
  ssa.odom = ssa.target_s - 0.1
  ssa.update(True, True, 0.0, True, False, light_plan(0.0, 0.1), no_lead())
  assert ssa.state == State.HOLDING and ssa.kind == Kind.LIGHT
  frames = 0
  while ssa.state == State.HOLDING and frames < 40:  # it turns green: the model plans to go
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), no_lead())
    frames += 1
  assert ssa.state == State.IDLE and frames * DT < 0.5


def test_an_abandoned_stop_doesnt_carry_its_braking_into_the_next():
  # review #4: overshoot and expiry left the last braking as the next stop's jerk-limit start
  ssa = _braking_sign()
  assert ssa.a_prev is not None
  ssa.odom = ssa.target_s + 5.0  # past it, still moving
  assert ssa.update(True, True, 3.0, False, False, plan(3.0, None), no_lead()) is None
  assert ssa.a_prev is None
  ssa = _braking_sign()
  ssa.target_age = 1e9
  ssa.update(True, True, 2.0, False, False, plan(2.0, None), no_lead())
  assert ssa.a_prev is None


def test_non_finite_inputs_dont_poison_it():
  # review #5: one NaN speed made the odometer NaN for the rest of the drive
  ssa = _tracked_sign()
  odom = ssa.odom
  assert ssa.update(True, True, float('nan'), False, False, plan(10.0, 30.0), no_lead()) is None
  assert ssa.update(True, True, 10.0, False, False, plan(10.0, 30.0), no_lead(), a_ego=float('inf')) is None
  assert ssa.odom == odom
  bad = plan(10.0, 30.0)
  bad.velocity.x[5] = float('nan')
  assert find_stop_dip(bad, 10.0) is None
  assert find_stop_dip(plan(10.0, 30.0), 10.0, NS(present=True, dRel=float('nan'), vLead=0.0)) is not None


def test_a_phantom_lead_behind_the_camera_is_no_lead():
  # review #6: a vision phantom at dRel <= 0 dropped the braking mid-stop
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import lead_present
  assert not lead_present(NS(present=True, dRel=0.0, vLead=0.0))
  assert not lead_present(NS(present=True, dRel=-1.0, vLead=0.0))
  ssa = _braking_sign()
  assert ssa.update(True, True, 2.0, False, False, plan(2.0, None), NS(present=True, dRel=-0.5, vLead=0.0)) is not None


def test_a_late_join_isnt_picked_at_the_tails_edge():
  # review #8: just over the tail's start, 2*max(d - FADE_D, 0.5) floors at 1 m and ~1 mph over V_FADE read as A_JOIN_MAX
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import A_MAIN, FADE_D, V_FADE
  ssa = _tracked_sign()
  ssa.braking, ssa.a_main = True, A_MAIN
  v = V_FADE + 0.4
  ssa.odom = ssa.target_s - (FADE_D + 0.3 + v * ssa.lag + v * DT)  # 0.3 m before the tail, once this frame lands
  ssa.update(True, True, v, False, False, plan(v, None), no_lead())
  assert ssa.a_main == A_MAIN


def test_a_car_driving_on_through_the_intersection_isnt_waited_for():
  # drive 0000001a, 210 s: a red light (the plan's crawl made it a sign) with a car turning through the intersection
  # ahead. It was taken for a car to wait behind: this handed over to the lead planner, which only followed the
  # turning car, and the car rolled toward the red until the driver braked hard
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 30.0
  v = 8.5  # over the curve 30 m out
  turning = NS(present=True, dRel=26.0, vLead=3.5)  # ahead of the stop point's car-length, driving on
  out = ssa.update(True, True, v, False, False, plan(v, None), turning)
  for _ in range(10):
    out = ssa.update(True, True, v, False, False, plan(v, None), turning)
  assert out is not None and out[0] < -0.5
  # a stopped car there is still waited for: the lead planner stops for it
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s - 30.0
  assert ssa.update(True, True, v, False, False, plan(v, None), NS(present=True, dRel=26.0, vLead=0.5)) is None


# --- queues: the line from the car ahead, and a closer gap ----------------------------------------------------------

def test_a_line_marked_by_the_car_ahead_gets_the_same_allowance():
  # drive 0000001b, 1391 s: a minivan stopped short of the line, and longer than LEAD_LENGTH: ~5 ft short at 0 ft
  ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
  _queue_stop(ssa, NS(present=True, dRel=9.0, vLead=12.0))
  ssa.odom = ssa.target_s - 1.0
  for _ in range(5):
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), NS(present=True, dRel=1.5, vLead=0.0))
  bumper = ssa.lead_line_s
  ssa.update(True, True, 1.0, False, False, plan(1.0, None), no_lead())  # it's gone; the plan shows no line
  assert abs((ssa.remaining + ssa.odom) - (bumper + controller.SIGN_FORWARD)) < 0.01  # 6 ft past its bumper at 0 ft


def test_the_line_the_plan_shows_moves_the_stop_up_from_the_car_aheads():
  ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
  _queue_stop(ssa, NS(present=True, dRel=9.0, vLead=12.0))
  ssa.odom = ssa.target_s - 1.0
  for _ in range(5):
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), NS(present=True, dRel=1.5, vLead=0.0))
  bumper = ssa.lead_line_s
  line = bumper - ssa.odom + 2.0  # the plan shows the line 6 ft past its bumper
  for _ in range(5):
    ssa.update(True, True, 3.0, False, False, plan(3.0, line), no_lead())
    line -= 3.0 * DT
  assert ssa.target_s > bumper + 1.0


def test_closes_the_gap_behind_a_queued_car_only_while_moving():
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import QUEUE_GAP_SHORTEN
  ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
  queued = NS(present=True, dRel=8.0, vLead=0.0)
  for _ in range(5):  # stopped behind it: never creeps forward to close the gap
    ssa.update(True, True, 0.0, True, False, plan(0.0, None), queued)
  assert ssa.gap_shorten == 0.0
  for _ in range(200):  # rolling up behind it, under 9 mph: closes, easing in
    ssa.update(True, True, 2.0, False, False, plan(2.0, None), queued)
  assert ssa.gap_shorten == QUEUE_GAP_SHORTEN
  ssa.update(True, True, 0.0, True, False, plan(0.0, None), queued)
  assert ssa.gap_shorten == QUEUE_GAP_SHORTEN  # held at the stop


def test_the_queue_gap_is_only_for_slow_queues():
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import QUEUE_GAP_RATE
  for v, lead in ((6.0, NS(present=True, dRel=8.0, vLead=0.0)),    # over 9 mph
                  (2.0, NS(present=True, dRel=8.0, vLead=5.0)),    # the car ahead is driving on
                  (2.0, NS(present=True, dRel=30.0, vLead=0.0)),   # too far ahead to be queued behind
                  (2.0, no_lead())):
    ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
    ssa.update(True, True, v, False, False, plan(v, None), lead)
    assert ssa.gap_shorten == 0.0
  ssa = StopSignAssist(DT, params=FakeParams(True), lag=0.35)
  ssa.gap_shorten = 2.0
  ssa.update(True, True, 2.0, False, False, plan(2.0, None), NS(present=True, dRel=8.0, vLead=5.0))
  assert abs(ssa.gap_shorten - (2.0 - QUEUE_GAP_RATE * DT)) < 1e-9  # eases back out
  for off in (FakeParams(False), None):  # the feature off, or disengaged: nothing
    ssa = StopSignAssist(DT, params=off or FakeParams(True), lag=0.35)
    ssa.update(off is None, True, 2.0, False, False, plan(2.0, None), NS(present=True, dRel=8.0, vLead=0.0),
               engaged=off is not None)
    assert ssa.gap_shorten == 0.0


def test_the_lead_planner_stops_closer_in_a_queue_and_no_harder():
  # the real MPC, rolling up to a stopped car: ~2.5 m behind it instead of ~4.5, braking no firmer, no crash warning
  from openpilot.cereal import messaging
  from openpilot.selfdrive.controls.lib.longitudinal_mpc_lib.long_mpc import LongitudinalMpc, T_IDXS
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import QUEUE_GAP_SHORTEN

  def roll_up(shorten, v0, gap0):
    mpc = LongitudinalMpc(dt=DT)
    mpc.gap_shorten = shorten
    msg = messaging.new_message('radarState')
    x, v, a, a_min = 0.0, v0, 0.0, 0.0
    for _ in range(400):
      lead = msg.radarState.leadOne
      lead.present, lead.dRel, lead.vLead, lead.aLeadTau = True, float(gap0 - x), 0.0, 1.5
      mpc.set_cur_state(v, a)
      mpc.update(None, msg.radarState)
      assert mpc.crash_cnt == 0
      a = float(np.interp(DT, T_IDXS, mpc.a_solution))
      v = max(v + a * DT, 0.0)
      x += v * DT
      a_min = min(a_min, a)
    return gap0 - x, a_min

  for v0, gap0 in ((4.0, 20.0), (2.0, 10.0), (4.0, 12.0)):
    stock, a_stock = roll_up(0.0, v0, gap0)
    closer, a_closer = roll_up(QUEUE_GAP_SHORTEN, v0, gap0)
    assert 1.3 < stock - closer < QUEUE_GAP_SHORTEN + 0.01
    assert closer > 2.0
    assert a_closer >= a_stock - 0.05


def _late_pullback_stop(pull=3.0, line=60.0):
  """A sign stop the model sees all the way in, whose stop point pulls back `pull` m once it's 20 m out (drives
  0000001c/1d: 1-3 m in the last 20 m). Car answers 0.35 s late with 86% of the ask, as the ID.4 does."""
  ssa = StopSignAssist(DT, lag=0.35)
  x, v, a_car, hist, rows = 0.0, 11.0, 0.0, [0.0] * 7, []
  for _ in range(900):
    d_model = line - x - (pull if line - x < 20.0 else 0.0)
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, d_model if d_model > 4.0 else None), no_lead(), a_ego=a_car)
    a_stock = -(v ** 2 - ROLL_V ** 2) / (2 * max(d_model, 0.5)) if d_model > 4.0 and v > ROLL_V else 0.0
    cmd = min(a_stock, out[0]) if out else a_stock
    if ssa.state == State.HOLDING:
      cmd = min(cmd, -0.55)
    hist.append(cmd)
    a_car = 0.86 * hist.pop(0)
    v = max(v + a_car * DT, 0.0)
    x += v * DT
    rows.append((x, v, cmd, out[0] if out else np.nan))
    if v == 0.0 and ssa.state == State.HOLDING:
      break
  return np.array(rows), ssa, x


def test_a_late_pull_back_of_the_point_is_no_grab_and_release():
  rows, ssa, x = _late_pullback_stop()
  assert ssa.state == State.HOLDING
  ours = rows[:, 3][~np.isnan(rows[:, 3])]
  assert ours.min() > -2.0                     # no A_JOIN_MAX curve picked to make the pulled-back point
  assert 60.0 - 3.0 - 0.3 <= x <= 60.0 - 3.0 + 1.0  # lands at (or just past) the pulled-back point


def _under_the_curve_ending(v=4.5, rem=9.1, a_car=-1.2, ask=-1.7):
  """drive 00000044, 225 s: braking firmly (-1.7 asked, -1.2 landing) 9 m out at 4.5 m/s, the sign out of view; the car
  answers 0.35 s late with 86% of the ask, so it keeps slowing after the ask eases and falls under the curve."""
  ssa = _tracked_sign(6.0, 30.0)
  ssa.odom = ssa.target_s - rem
  ssa.braking, ssa.a_prev = True, ask
  hist, asks = [ask] * 7, []
  for _ in range(400):
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, None), no_lead(), a_ego=a_car)
    cmd = out[0] if out else 0.0
    if ssa.state == State.HOLDING:
      cmd = min(cmd, -0.55)
    hist.append(cmd)
    a_car = 0.86 * hist.pop(0)
    v = max(v + a_car * DT, 0.0)
    if out and ssa.state == State.TRACKING and ssa.remaining > 0.5:
      asks.append(out[0])
    if v == 0.0 and ssa.state == State.HOLDING:
      break
  return np.array(asks), ssa


def test_slower_than_the_curve_is_a_steady_ask_not_a_pulse():
  for v, rem in ((4.5, 9.1), (3.5, 7.0), (5.5, 12.0), (2.5, 5.0)):
    a, ssa = _under_the_curve_ending(v, rem)
    assert ssa.state == State.HOLDING and abs(ssa.remaining) < 0.6, (v, ssa.remaining)
    first_ease = int(np.argmax(np.diff(a) > 1e-4)) + 1  # once it has started easing off from the takeover...
    assert a[first_ease:].max() < -0.2, (v, np.round(a[::4], 2))  # ...it never lets go to nothing and grabs again


def _noisy_stop(seed, v0, line):
  """A sign stop whose estimated point wanders ~1 m frame to frame, as the model's does, with aEgo noise; the car
  answers 0.35 s late with 86% of the ask. Returns the asks while tracking and where the car stopped vs the line."""
  rng = np.random.default_rng(seed)
  ssa = StopSignAssist(DT, lag=0.35)
  x, v, a_car, hist, asks, n = 0.0, v0, 0.0, [-0.8] * 7, [], 0.0
  for _ in range(900):
    n = 0.9 * n + rng.normal(0.0, 0.44)
    d_model = line - x + n
    out = ssa.update(True, True, v, v < 0.05, False, plan(v, d_model if line - x > 6.0 else None), no_lead(),
                     a_ego=a_car + rng.normal(0.0, 0.1))
    a_stock = -0.8 if line - x > 6.0 and v > ROLL_V else 0.0
    cmd = min(a_stock, out[0]) if out else a_stock
    if ssa.state == State.HOLDING:
      cmd = min(cmd, -0.55)
    hist.append(cmd)
    a_car = 0.86 * hist.pop(0)
    v = max(v + a_car * DT, 0.0)
    x += v * DT
    if out and ssa.state == State.TRACKING:
      asks.append(out[0])
    if v == 0.0 and ssa.state == State.HOLDING:
      break
  return np.array(asks), x - line, ssa


def _pulses(asks):
  """Firm-ease-firm swings over 0.25 s steps bigger than 0.15 m/s^2 each way."""
  d = np.diff(asks[::5])
  return int(np.sum((d[1:] * d[:-1] < 0) & (np.minimum(abs(d[1:]), abs(d[:-1])) > 0.15)))


def test_a_stop_spotted_late_is_one_firm_squeeze():
  # drive 00000045, 167 s: spotted 75 ft out at 19 mph; the ask swung -1.9, -1.3, -1.9, -0.8, -0.5, -0.8 and the driver
  # took over. Replayed with the point's jitter: ~1.1 swings a stop, up to 4 (before the steady late ask and smoothing).
  runs = [_noisy_stop(seed, 8.5, 26.0) for seed in range(12)]
  assert all(ssa.state == State.HOLDING for _, _, ssa in runs)
  assert np.mean([_pulses(a) for a, _, _ in runs]) < 0.5
  assert all(abs(err) < 2.0 for _, err, _ in runs)


def test_the_points_jitter_doesnt_pulse_a_normal_stop():
  # replayed: ~2.8 swings a stop at 25 mph, up to 7, while near estimates were trusted at 0.5 a frame
  runs = [_noisy_stop(seed, 11.0, 70.0) for seed in range(12)]
  assert all(ssa.state == State.HOLDING for _, _, ssa in runs)
  assert np.mean([_pulses(a) for a, _, _ in runs]) < 1.0
  assert all(abs(err) < 1.5 for _, err, _ in runs)


def test_a_slow_arrival_at_the_line_isnt_let_go_and_grabbed():
  # drive 00000046, 404 s: ~2 mph a metre out, under the tail; the ask eased -0.4, -0.1, 0.0 to creep it in, the car
  # rolled a foot and the hold grabbed it at -0.56. Replayed, the creep blend let go to 0 (once +0.25) and re-grabbed
  # up to 0.66 m/s^2.
  for v, rem in ((0.8, 1.0), (1.0, 1.5), (0.6, 0.8), (0.9, 1.2)):
    ssa = _tracked_sign(6.0, 30.0)
    ssa.odom = ssa.target_s - rem
    ssa.braking, ssa.a_prev = True, -0.8
    a_car, hist, asks = -0.8, [-0.8] * 7, []
    for _ in range(200):
      out = ssa.update(True, True, v, v < 0.05, False, plan(v, None), no_lead(), a_ego=a_car)
      cmd = out[0] if out else 0.0
      if ssa.state == State.HOLDING:
        cmd = min(cmd, -0.55)
      hist.append(cmd)
      a_car = 0.86 * hist.pop(0)
      v = max(v + a_car * DT, 0.0)
      if ssa.state == State.TRACKING:
        asks.append(cmd)
      if ssa.state == State.HOLDING:
        held_at = ssa.remaining
        break
    else:
      held_at = None
    a = np.array(asks)
    assert held_at is not None and held_at < 0.5, (rem, held_at)
    assert a.max() <= 0.0, rem                                    # never throttles into the line
    eased = int(np.argmax(a))                                     # the softest it got...
    assert a[eased] - a[eased:].min() <= 0.35, (rem, np.round(a[::3], 2))  # ...then no grab back from it


def _plan_of(xs, vs):
  n = len(xs)
  return NS(position=NS(t=list(T_IDXS[:n]), x=list(xs)), velocity=NS(x=list(vs)), orientationRate=NS(z=[0.0] * n))


def _stays_stopped(v0, d):
  """The model braking to a stop d m ahead and staying there: for someone in the way, say."""
  xs, vs, x, v, t_prev = [], [], 0.0, v0, 0.0
  for t in T_IDXS:
    dt, t_prev = t - t_prev, t
    a = -v ** 2 / (2 * max(d - x, 0.05)) if x < d else 0.0
    v = max(v + a * dt, 0.0)
    x = min(x + v * dt, d)
    xs.append(x)
    vs.append(v)
  return _plan_of(xs, vs)


def test_easing_ends_for_the_stop_once_the_model_plans_to_stay_stopped():
  # The model braking for a person (or anything no lead track shows) plans to stay stopped, not pull away: easing
  # its braking is off for the rest of this stop, even once its plan pulls away again.
  ssa = _braking_sign()
  assert ssa.soften_ok
  ssa.update(True, True, 2.0, False, False, _stays_stopped(2.0, 2.0), no_lead())
  assert ssa.soften_locked and not ssa.soften_ok
  assert ssa.soften_model(-1.2, True) == (-1.2, True)
  for _ in range(10):
    ssa.update(True, True, 2.0, False, False, plan(2.0, None), no_lead())
  assert ssa.soften_locked and not ssa.soften_ok
  assert ssa.soften_model(-1.2, True) == (-1.2, True)


def test_easing_ends_for_the_stop_once_the_model_stops_earlier_than_it():
  # 3 m from this stop's point; the model now slows to a crawl 1.2 m ahead (and pulls away after): something before
  # the line. Its braking is left alone.
  ssa = _braking_sign()
  xs = [0.0, 0.5, 1.0, 1.2, 1.4, 2.0, 3.0, 5.0, 8.0]
  vs = [2.0, 1.6, 1.1, 0.9, 1.0, 1.5, 2.5, 3.5, 4.5]
  ssa.update(True, True, 2.0, False, False, _plan_of(xs, vs), no_lead())
  assert ssa.soften_locked and not ssa.soften_ok


def test_a_plan_that_forgot_the_sign_still_eases_the_end():
  # the sign out of view, the plan just pulls away from where the car is: not a slowdown ahead, nothing locks
  ssa = _braking_sign()
  for _ in range(5):
    ssa.update(True, True, 2.0, False, False, plan(2.0, None), no_lead())
  assert ssa.soften_ok and not ssa.soften_locked


def test_the_lock_is_per_stop():
  ssa = _braking_sign()
  ssa.update(True, True, 2.0, False, False, _stays_stopped(2.0, 2.0), no_lead())
  assert ssa.soften_locked
  ssa._clear(cooldown=False)
  assert not ssa.soften_locked


def _held_sign():
  ssa = _tracked_sign()
  ssa.odom = ssa.target_s
  ssa.braking = True
  ssa.update(True, True, 0.0, True, False, plan(0.0, None), no_lead())
  assert ssa.state == State.HOLDING
  return ssa


def _held_for(ssa, model, limit=3.0):
  t = 0.0
  while ssa.state == State.HOLDING and t < limit:
    ssa.update(True, True, 0.0, True, False, model, no_lead())
    t += DT
  return t


def test_a_signs_full_stop_drives_on_once_the_plan_pulls_away():
  # a light about to change can plan a rolling stop and be taken for a sign: it was held 2 s after it turned green
  # (drive 0000001d, 388 s and 511 s). A full stop is made, then it goes when the model does.
  ssa = _held_sign()
  t = _held_for(ssa, plan(0.0, None))
  assert controller.HOLD_MIN - DT <= t <= controller.HOLD_MIN + 0.5
  assert ssa.state == State.COOLDOWN


def test_a_signs_full_stop_holds_while_the_plan_stays_stopped():
  ssa = _held_sign()
  t = _held_for(ssa, _plan_of([0.0] * 9, [0.0] * 9))
  assert t >= controller.HOLD_TIME - DT


def test_the_queue_gap_setting_changes_only_at_a_standstill():
  params = FakeParams(True, queue_gap=True)
  ssa = StopSignAssist(DT, params=params)
  queued = NS(present=True, dRel=8.0, vLead=0.5)
  params.queue_gap = False
  ssa._read_params()
  for _ in range(20):  # turned off while creeping up a queue: keeps closing the gap until stopped
    ssa.update(True, True, 2.0, False, False, plan(2.0, None), queued)
  assert ssa.queue_gap_on and ssa.gap_shorten > 0.0
  ssa.update(True, True, 0.0, True, False, plan(0.0, None), queued)
  assert not ssa.queue_gap_on
  for _ in range(100):
    ssa.update(True, True, 2.0, False, False, plan(2.0, None), queued)
  assert ssa.gap_shorten == 0.0
