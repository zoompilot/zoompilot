"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import threading
from types import SimpleNamespace

from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.sunnypilot.selfdrive.car.tests.fakes import FakeParams
from openpilot.sunnypilot.selfdrive.selfdrived.personality_param import KEY, PersonalityParam


class GatedParams(FakeParams):
  """A param store whose next get or put can be held mid-call, as a slow disk would."""

  def __init__(self, **values):
    super().__init__(**values)
    self.writes: list = []
    self.hold_get = self.hold_put = False
    self.entered = threading.Event()
    self.release = threading.Event()

  def _hold(self, armed: bool) -> None:
    if armed:
      self.entered.set()
      assert self.release.wait(timeout=3)

  def get(self, key, **kwargs):
    value = super().get(key)
    self._hold(self.hold_get)
    return value

  def put(self, key, value, **kwargs):
    assert kwargs.get('block'), "written blocking, so the read after it sees it"
    self._hold(self.hold_put)
    super().put(key, value)
    self.writes.append(value)


def run_sync(param: PersonalityParam) -> threading.Thread:
  t = threading.Thread(target=param.sync)
  t.start()
  return t


class TestPersonalityParam:
  def test_reads_follow_the_param(self):
    params = GatedParams(**{KEY: 1})
    param = PersonalityParam(params)
    assert param.get(2) == 2  # nothing read yet: selfdrived's own value
    param.sync()
    assert param.get(2) == 1
    params.values[KEY] = 0  # the UI changes it
    param.sync()
    assert param.get(1) == 0
    assert params.writes == []

  def test_a_step_holds_until_written_then_reads_back(self):
    params = GatedParams(**{KEY: 1})
    param = PersonalityParam(params)
    param.sync()
    param.put(0)
    assert param.get(0) == 0
    param.sync()
    assert params.writes == [0]
    assert param.get(0) == 0

  def test_a_read_begun_before_the_step_cannot_revert_it(self):
    """Upstream's race: the params thread reads the old value while the loop steps."""
    params = GatedParams(**{KEY: 1})
    param = PersonalityParam(params)
    param.sync()
    params.hold_get = True
    t = run_sync(param)
    assert params.entered.wait(timeout=1)  # the old value is in hand
    param.put(0)
    params.release.set()
    t.join(timeout=2)
    assert param.get(0) == 0
    params.hold_get = False
    param.sync()
    assert params.values[KEY] == 0 and param.get(0) == 0

  def test_a_step_during_a_slow_write_is_written_next(self):
    params = GatedParams(**{KEY: 1})
    param = PersonalityParam(params)
    param.put(0)
    params.hold_put = True
    t = run_sync(param)
    assert params.entered.wait(timeout=1)
    param.put(2)  # the loop steps again while 0 is still being written
    params.release.set()
    t.join(timeout=2)
    assert param.get(2) == 2  # the read after writing 0 is dropped
    params.hold_put = False
    param.sync()
    assert params.writes == [0, 2]
    assert param.get(2) == 2


class TestSelfdrivedParamsThread:
  """selfdrived's own params thread against a step made while it reads."""

  def test_step_survives_a_read_in_flight(self):
    params = GatedParams(**{KEY: 1})
    sd = SelfdriveD.__new__(SelfdriveD)
    sd.params = params
    sd.CP = SimpleNamespace(openpilotLongitudinalControl=True)
    sd.selfdrived_zp = SimpleNamespace(personality_param=PersonalityParam(params))
    stop = threading.Event()
    sd.mads = SimpleNamespace(read_params=stop.set)  # one pass of the loop
    sd.personality = 1

    params.hold_get = True
    t = threading.Thread(target=sd.params_thread, args=(stop,))
    t.start()
    try:
      assert params.entered.wait(timeout=1)
      # the loop's gapAdjustCruise step, as selfdrived does it
      sd.personality = (sd.personality - 1) % 3
      sd.selfdrived_zp.personality_param.put(sd.personality)
      params.release.set()
      t.join(timeout=2)
      assert not t.is_alive()
      sd.personality = sd.selfdrived_zp.personality_param.get(sd.personality)
      assert sd.personality == 0
    finally:
      params.release.set()
      stop.set()
      t.join(timeout=2)
