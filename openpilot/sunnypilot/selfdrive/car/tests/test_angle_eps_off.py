"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The angle EPS V6 stays off when only openpilot's car process restarts (angle_eps_off.py), on real Params and opendbc's real
feedback: a new AngleFeedback and AngleEpsOff stand for a new card.
"""
import os
import threading
from types import SimpleNamespace

import pytest

from opendbc.car.mazda import angle
from opendbc.car.mazda.angle import AngleFeedback, Reason
from opendbc.car.mazda.tests.test_mazda_angle import _feed, _ready_fb, fast
from openpilot.common.params import ParamKeyFlag, Params
from openpilot.sunnypilot.selfdrive.car.angle_eps_off import KEY, AngleEpsOff

OLD_BUILDS = [b for b in angle.BUILDS if b != angle.V6_BUILD]


@pytest.fixture
def params(tmp_path):
  return Params(str(tmp_path))


def card(params, monkeypatch, build=angle.V6_BUILD, angle_eps=True):
  """A card that starts: what the param says is in the feedback before the EPS's first frame. Then the EPS talks."""
  fb = AngleFeedback()
  off = AngleEpsOff(params, SimpleNamespace(angle_eps=angle_eps, angle_fb=fb))
  assert not fb.law_fault, "locked before the EPS has said what it is"
  monkeypatch.setattr("opendbc.car.mazda.tests.test_mazda_angle.AngleFeedback", lambda: fb)
  assert _ready_fb(build=build) is fb
  return fb, off


def says(fb, reason):
  addr = angle.FB_FAST_ADDRS[fb.build]
  _feed(fb, [(addr, fast(angle.next_counter(fb.counter), reason, armed=False, fault=reason == Reason.SLEW, addr=addr))])


@pytest.mark.parametrize("why", [Reason.SLEW, Reason.TRACK_FAULT, "unasked"])
class TestKept:
  def end(self, fb, why):
    if why == "unasked":
      fb.unasked_torque = True      # as carstate writes it
    else:
      says(fb, why)

  def test_a_new_process_stays_off_and_the_ignition_clears_it(self, params, monkeypatch, why):
    fb, off = card(params, monkeypatch)
    off.flush()
    assert params.get(KEY) is None and not fb.steering_over
    self.end(fb, why)
    off.flush()
    assert params.get_bool(KEY)
    for _ in range(3):                                                   # and the one after that
      fb, off = card(params, monkeypatch)
      assert fb.law_fault and fb.steering_over
      off.flush()
    params.clear_all(ParamKeyFlag.CLEAR_ON_OFFROAD_TRANSITION)           # an onroad cycle with the ignition on
    params.clear_all(ParamKeyFlag.CLEAR_ON_ONROAD_TRANSITION)
    assert card(params, monkeypatch)[0].law_fault
    params.clear_all(ParamKeyFlag.CLEAR_ON_IGNITION_ON)                  # manager.py, ignition off and on
    fb, off = card(params, monkeypatch)
    off.flush()
    assert not fb.law_fault and not fb.kept_off and params.get(KEY) is None

  def test_a_process_on_its_way_out_doesnt_lock_the_next_drive(self, params, monkeypatch, why):
    fb, off = card(params, monkeypatch)
    self.end(fb, why)
    off.flush()
    params.clear_all(ParamKeyFlag.CLEAR_ON_IGNITION_ON)
    off.flush()
    assert params.get(KEY) is None and fb.steering_over

  @pytest.mark.parametrize("build", OLD_BUILDS)
  def test_an_older_build_never_sets_it(self, params, monkeypatch, why, build):
    fb, off = card(params, monkeypatch, build)
    self.end(fb, why)
    off.flush()
    assert params.get(KEY) is None and not fb.steering_over


@pytest.mark.parametrize("build", OLD_BUILDS)
def test_an_older_build_isnt_locked_by_it(params, monkeypatch, build):
  # V5.2 put back with the ignition on
  params.put_bool(KEY, True, block=True)
  assert not card(params, monkeypatch, build)[0].law_fault


def test_another_car_reads_and_writes_nothing(params):
  params.put_bool(KEY, True, block=True)
  for state in (SimpleNamespace(), SimpleNamespace(angle_eps=False, angle_fb=AngleFeedback())):
    off = AngleEpsOff(params, state)
    off.flush()
    assert off.fb is None and not getattr(getattr(state, "angle_fb", None), "kept_off", False)


@pytest.mark.parametrize("content", [None, b"", b"\x00", b"0", b"true", b"\xff\xfe\x01", b"11", b"garbage" * 1000])
def test_a_missing_or_damaged_param_doesnt_lock_a_healthy_car(params, monkeypatch, content):
  if content is not None:
    path = params.get_param_path(KEY)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
      f.write(content)
  assert not card(params, monkeypatch)[0].law_fault


def test_only_the_params_thread_writes(params, monkeypatch):
  """card's 100 Hz loop calls update_v_cruise_post and controls_update, its params thread update_params (card.py)."""
  import inspect

  from openpilot.sunnypilot.selfdrive.car.card_ext import CardExt
  uses = [n for n, f in inspect.getmembers(CardExt, inspect.isfunction) if "angle_eps_off" in inspect.getsource(f)]
  assert uses == ["__init__", "update_params"]
  fb, off = card(params, monkeypatch)
  gate, wrote = threading.Event(), []
  off.params = SimpleNamespace(put_bool=lambda *a, **k: (gate.wait(5), wrote.append(a)))
  says(fb, Reason.SLEW)
  t = threading.Thread(target=off.flush)
  t.start()
  for _ in range(100):                      # a disk that hangs: the feedback goes on
    says(fb, Reason.NO_REQUEST)
  assert fb.law_fault and not wrote
  gate.set()
  t.join()
  assert wrote == [(KEY, True)]
