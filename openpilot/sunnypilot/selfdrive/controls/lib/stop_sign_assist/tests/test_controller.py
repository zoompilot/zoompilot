from types import SimpleNamespace as NS

import numpy as np

from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import (DISTANCE_PARAM, PARAM, StopSignAssist, State, find_stop_dip,
                                                                                   margin_from_feet)

DT = 0.05
T_IDXS = np.array([10.0 * (i / 32) ** 2 for i in range(33)])  # same spacing as ModelConstants.T_IDXS
ROLL_V = 1.8  # m/s (~4 mph): what the model plans at stop signs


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
  return NS(status=False, dRel=0.0, vLead=0.0)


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
  # stops at (line - 1 m margin) give or take, never past the line
  assert line - 3.0 < stop_x <= line, stop_x
  assert State.HOLDING in log[:, 2]
  assert log[:, 3].min() >= -2.5 - 1e-6  # never brakes harder than the limit


def test_model_forgets_entirely_still_stops():
  # sign vanishes 60 m out and the stock plan stops slowing: memory alone must stop us
  log = simulate(line=110.0, visible_until=60.0, model_brakes=False)
  stopped = log[log[:, 1] < 0.05]
  assert len(stopped) and 107.0 < stopped[0, 0] <= 110.0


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
  lead = NS(status=True, dRel=28.0, vLead=0.0)
  assert find_stop_dip(model, 10.0, lead) is None


def test_no_trigger_at_highway_speed_or_gentle_slowdown():
  assert find_stop_dip(plan(30.0, 80.0), 30.0) is None
  assert find_stop_dip(plan(12.0, 40.0, roll_v=8.0), 12.0) is None


def test_gas_press_cancels():
  ssa = StopSignAssist(DT)
  for _ in range(10):
    ssa.update(True, True, 12.0, False, False, plan(12.0, 60.0), no_lead())
  assert ssa.state == State.TRACKING
  assert ssa.update(True, True, 12.0, False, True, plan(12.0, 60.0), no_lead()) is None
  assert ssa.state == State.IDLE


class FakeParams:
  def __init__(self, on, ft=0):
    self.on = on
    self.ft = ft

  def get_bool(self, key):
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
    assert last_meter[:, 2].min() > -0.45, v0  # braking fades out toward the stop instead of lurching
    ours = rows[:, 6]
    steps = np.diff(ours)[~np.isnan(ours[:-1]) & ~np.isnan(ours[1:])]  # consecutive frames it braked
    assert np.abs(steps).max() / DT <= 1.5 + 1e-6, v0  # its braking never changes faster than J_MAX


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
  assert margin_from_feet(9) == margin_from_feet(5) and margin_from_feet(-4) == margin_from_feet(-1)
  assert margin_from_feet(None) == 0.0

  targets = {}
  for ft in (-1, 0, 5):
    ssa = StopSignAssist(DT, params=FakeParams(True, ft))
    for _ in range(10):
      ssa.update(True, True, 12.0, False, False, plan(12.0, 60.0), no_lead())
    targets[ft] = ssa.remaining
  assert abs((targets[0] - targets[5]) - 1.524) < 0.05   # 5 ft further back
  assert abs((targets[-1] - targets[0]) - 0.3048) < 0.05  # a foot past the line


def test_stop_position_is_reread_while_driving():
  p = FakeParams(True, 0)
  ssa = StopSignAssist(DT, params=p)
  p.ft = 3
  for _ in range(20):
    ssa.refresh()
  assert abs(ssa.stop_margin - 3 * 0.3048) < 1e-6


def test_leaves_the_early_slowdown_to_the_model():
  from openpilot.sunnypilot.selfdrive.controls.lib.stop_sign_assist.controller import A_START
  ssa = StopSignAssist(DT)
  out = None
  for _ in range(10):
    out = ssa.update(True, True, 12.0, False, False, plan(12.0, 90.0), no_lead())
  assert ssa.state == State.TRACKING
  assert out is None  # 12 m/s with ~90 m left needs ~0.8 m/s^2: the model's own curve handles that
  ssa.odom = ssa.target_s - 40.0  # same speed, much closer: now it takes over, firmly
  out = ssa.update(True, True, 12.0, False, False, plan(12.0, None), no_lead())
  assert out is not None and out[0] <= -A_START + 1e-6
