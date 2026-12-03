"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from types import SimpleNamespace

from openpilot.sunnypilot.selfdrive.controls.controls_lateral_zp import ControlsLateralZP


class Host(ControlsLateralZP):
  """get_lat_active on its own: the host's _get_lat_active counts its calls."""
  def __init__(self):
    self._lat_active_last = False
    self._lat_active_frame = None
    self.calls = 0

  def _get_lat_active(self, sm):
    self.calls += 1
    return sm.active


def test_decides_once_per_frame():
  # controlsd asks in state_control and again in publish; the blinker pause steps its timer per call
  host = Host()
  sm = SimpleNamespace(frame=0, active=True)
  assert host.get_lat_active(sm) and host.get_lat_active(sm)
  assert host.calls == 1
  sm.frame, sm.active = 1, False
  assert not host.get_lat_active(sm) and not host.get_lat_active(sm)
  assert host.calls == 2 and host._lat_active_last is False


def test_a_submaster_without_a_frame_decides_every_call():
  host = Host()
  sm = SimpleNamespace(active=True)
  host.get_lat_active(sm)
  host.get_lat_active(sm)
  assert host.calls == 2
