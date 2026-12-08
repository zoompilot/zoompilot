"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# A lateralManeuverPlan steers only while its sender is sending. SubMaster's valid keeps the last
# message's flag after the publisher dies, so an excitation torque override (or a maneuver's frozen
# curvature) gated on valid alone outlived a lateral_excitationd that manager stopped mid-run.

import ast
from pathlib import Path

import pytest

import openpilot.cereal.messaging as messaging
from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.selfdrive.controls.controls_lateral_zp import ControlsLateralZP
from openpilot.sunnypilot.selfdrive.controls.lib.maneuver_plan import MANEUVER_PLAN, MANEUVER_PLAN_MAX_AGE_FRAMES, maneuver_plan_live

ROOT = Path(__file__).resolve().parents[5]


def plan(valid=True, torque=0.9):
  msg = messaging.new_message(MANEUVER_PLAN)
  msg.valid = valid
  msg.lateralManeuverPlan.torqueOverride = valid
  msg.lateralManeuverPlan.torque = torque
  msg.lateralManeuverPlan.desiredCurvature = 0.002
  return msg.as_reader()


class Clock:
  """controlsd's SubMaster at 100 Hz, fed by hand."""
  def __init__(self):
    self.sm = messaging.SubMaster([MANEUVER_PLAN])
    self.t = 100.

  def step(self, *msgs):
    self.t += DT_CTRL
    self.sm.update_msgs(self.t, list(msgs))


def test_a_sending_daemon_steers():
  c = Clock()
  for _ in range(50):
    c.step(plan())
    assert maneuver_plan_live(c.sm)


def test_never_sent_is_inert():
  c = Clock()
  for _ in range(50):
    c.step()
    assert not maneuver_plan_live(c.sm)


def test_a_valid_false_plan_releases_at_once():
  c = Clock()
  c.step(plan())
  c.step(plan(valid=False))
  assert not maneuver_plan_live(c.sm)


def test_a_dead_daemon_releases_within_a_few_frames():
  """The publisher stops after a valid override: valid stays True (the bug), the gate drops."""
  c = Clock()
  c.step(plan())
  for i in range(1, 300):
    c.step()
    assert c.sm.valid[MANEUVER_PLAN]   # sticky, as SubMaster keeps it
    assert maneuver_plan_live(c.sm) == (i <= MANEUVER_PLAN_MAX_AGE_FRAMES), i
  assert MANEUVER_PLAN_MAX_AGE_FRAMES * DT_CTRL <= 0.2


def test_a_20hz_sender_with_one_dropped_frame_holds():
  """lateral_maneuversd sends on every modelV2 (5 controlsd frames apart): one missing model frame
  must not drop a scripted maneuver back to the model for a frame."""
  c = Clock()
  for frame in range(200):
    dropped = 100 <= frame < 105
    c.step(*([plan()] if frame % 5 == 0 and not dropped else []))
    assert maneuver_plan_live(c.sm), frame


class Host(ControlsLateralZP):
  def __init__(self):
    ControlsLateralZP.__init__(self, _cp())
    self.resets = 0
    orig = self.lane_change_smoothing.reset

    def reset():
      self.resets += 1
      orig()
    self.lane_change_smoothing.reset = reset


def _cp():
  from opendbc.car import structs
  CP = structs.CarParams()
  CP.steerControlType = structs.CarParams.SteerControlType.angle
  return CP


def test_lane_change_smoothing_resumes_after_a_dead_daemon(monkeypatch):
  """controls_lateral_zp's gate: a stale plan no longer bypasses lane-change smoothing."""
  from openpilot.sunnypilot.selfdrive.controls import controls_lateral_zp as zp
  calls = []
  monkeypatch.setattr(zp, "clip_curvature_rate", lambda v, prev, new, jf: calls.append(new) or new)
  host = Host()
  host.lane_change_smoothing.update = lambda *a: 1.
  c = Clock()

  class SM:
    """controlsd's SubMaster: the plan as fed, carState and modelV2 unused by the stubbed smoothing"""
    def __getattr__(self, name):
      return getattr(c.sm, name)

    def __getitem__(self, s):
      return c.sm[s] if s == MANEUVER_PLAN else None

  c.step(plan())
  host.lane_change_curvature(SM(), True, 20., 0.001, 0.)
  assert host.resets == 1 and not calls
  for _ in range(MANEUVER_PLAN_MAX_AGE_FRAMES + 1):
    c.step()
  host.lane_change_curvature(SM(), True, 20., 0.001, 0.)
  assert host.resets == 1 and calls == [0.001]


@pytest.mark.parametrize("path", ["openpilot/selfdrive/controls/controlsd.py",
                                  "openpilot/sunnypilot/selfdrive/controls/controls_lateral_zp.py"])
def test_no_gate_on_valid_alone(path):
  """Every gate goes through maneuver_plan_live: nothing reads sm.valid['lateralManeuverPlan'] directly."""
  tree = ast.parse((ROOT / path).read_text())
  for node in ast.walk(tree):
    if (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Attribute) and node.value.attr == 'valid'
        and isinstance(node.slice, ast.Constant) and node.slice.value == MANEUVER_PLAN):
      raise AssertionError(f"{path}:{node.lineno} gates on sm.valid['{MANEUVER_PLAN}'] alone")
  assert "maneuver_plan_live" in (ROOT / path).read_text()
