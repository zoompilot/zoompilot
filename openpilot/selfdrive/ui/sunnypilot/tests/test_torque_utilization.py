"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# The torque bar and lane lines reach full scale at the EPS rail, where a torque tune saturates.

from types import SimpleNamespace

import numpy as np
import pytest

from opendbc.car import structs
from opendbc.car.mazda.values import CAR, MazdaFlags
from opendbc.sunnypilot.car.lateral_tune import get_steer_rail_schedule
from openpilot.selfdrive.ui.mici.onroad.torque_bar import TorqueBar
from openpilot.selfdrive.ui.ui_state import ui_state

MAZDA = structs.CarParams(brand='mazda', carFingerprint=CAR.MAZDA_CX5_2022, flags=int(MazdaFlags.GEN1 | MazdaFlags.STEER_TO_ZERO_EPS))


def _rail(v_ego):
  return float(np.interp(v_ego, *get_steer_rail_schedule(MAZDA)))


def _utilization(monkeypatch, CP, torque, v_ego):
  monkeypatch.setattr(ui_state, '_steer_rail_schedule', get_steer_rail_schedule(CP))
  monkeypatch.setattr(ui_state, 'sm', {
    'controlsState': SimpleNamespace(lateralControlState=SimpleNamespace(which=lambda: 'torqueState')),
    'carOutput': SimpleNamespace(actuatorsOutput=SimpleNamespace(torque=torque)),
    'carState': SimpleNamespace(vEgo=v_ego),
  })
  ui_state._update_torque_utilization()
  return ui_state.torque_utilization


class TestTorqueUtilization:
  # highway, inside the 40-50 km/h blend, and below it
  @pytest.mark.parametrize("v_ego", [19.69, 13.0, 10.0])
  def test_rail_is_full_scale(self, monkeypatch, v_ego):
    assert _utilization(monkeypatch, MAZDA, _rail(v_ego), v_ego) == pytest.approx(1.0, abs=1e-3)

  def test_below_rail_is_proportional(self, monkeypatch):
    assert _utilization(monkeypatch, MAZDA, -_rail(20.0) / 2, 20.0) == pytest.approx(-0.5, abs=1e-3)

  def test_no_ceiling_is_applied_torque(self, monkeypatch):
    assert _utilization(monkeypatch, structs.CarParams(brand='toyota'), 0.6, 20.0) == 0.6

  def test_torque_bar_reads_it(self, monkeypatch):
    _utilization(monkeypatch, MAZDA, _rail(19.69), 19.69)
    bar = TorqueBar()
    for _ in range(200):
      bar._update_state()
    assert bar._torque_filter.x == pytest.approx(-1.0, abs=1e-3)
