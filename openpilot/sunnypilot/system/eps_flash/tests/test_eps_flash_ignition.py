"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The flasher's ignition, from the car's frames through opendbc's own ignition hook: ON with the engine never started is on,
a key-off shows at once on a harness whose ignition line stays high, and a car gone quiet does not switch the ignition off.
"""
from types import SimpleNamespace

import pytest

from opendbc.safety.tests.libsafety import libsafety_py
from openpilot.sunnypilot.system.eps_flash import epsflashd, session as S
from openpilot.sunnypilot.system.eps_flash.tests.test_eps_flash import Car, FakeSM, OK_PANDA, daemon, rest

ON, OFF = 0xD0, 0x50      # byte 0 of 0x9E, as recorded
ENGINE_OFF, IDLE = 0.75, 720.0


class PandaSM(FakeSM):
  """The panda's ignition as its health packet reports it (panda board/main_comms.h, board/main.c)."""
  def __init__(self, line: bool, rpm=ENGINE_OFF):
    super().__init__(rpm=rpm)
    self.line, self.safety = line, libsafety_py.libsafety
    self.safety.init_tests()

  def frames(self, byte_0: int, n: int) -> None:
    for _ in range(n):
      self.safety.ignition_can_hook(libsafety_py.make_CANPacket(0x9E, 0, bytes([byte_0]) + bytes(7)))
    self.can = bool(self.safety.get_ignition_can())

  def quiet(self) -> None:
    self.can = False        # board/main.c: 2 s without a frame

  def __getitem__(self, k):
    if k != "pandaStates":
      return super().__getitem__(k)
    return [SimpleNamespace(ignitionLine=self.line and not self.safety.get_ignition_can_off(), ignitionCan=self.can,
                            safetyModel=OK_PANDA["safety"], safetyParam=OK_PANDA["param"], voltage=OK_PANDA["voltage"])]


@pytest.fixture(params=[True, False], ids=["line", "no line"])
def car(request, tmp_path, monkeypatch):
  d, _ = daemon(tmp_path, monkeypatch)
  d.sm = PandaSM(line=request.param)
  return d


def feed(d, t: float) -> None:
  d.watch.feed(t, d.panda()["ignition"], d.sm.rpm > epsflashd.ENGINE_RUNNING_RPM, 0, True)


def test_on_with_the_engine_never_started_may_erase(car):
  car.sm.frames(ON, 20)
  car.update()
  rest(car)
  assert car.panda()["ignition"] and car.engine() is False
  assert car.gates(S.VOLTAGE_ERASE_MV, keyed=True) == []


def test_a_key_off_is_seen_while_the_line_stays_high(car):
  car.sm.rpm = IDLE
  car.sm.frames(ON, 1)
  feed(car, 0)
  car.sm.frames(OFF, 5)
  car.sm.rpm = ENGINE_OFF
  feed(car, 1)
  assert "ignition off" in car.gates(S.VOLTAGE_ERASE_MV)
  car.sm.quiet()            # the bus asleep, the line still high
  feed(car, 20)
  assert car.watch.off_s(20) == 19
  car.sm.frames(ON, 1)
  feed(car, 1 + epsflashd.REST_S)
  assert car.watch.rested(1 + epsflashd.REST_S)


def test_the_off_and_on_the_page_asks_for_is_a_new_ignition(car):
  # one try per ignition: "Ignition off for 10 s, then on" is shorter than the ~30 s the line stays high
  car.sm.frames(ON, 1)
  feed(car, 0)
  car.store().set_journal({"direction": "flash", "phase": "aborted before erase", "refused_on": car.watch._wall(0)})
  assert "erase refused: ignition off and on first" in car.gates(S.VOLTAGE_ERASE_MV)
  car.sm.frames(OFF, 5)
  feed(car, 1)
  car.sm.frames(ON, 1)
  feed(car, 11)
  assert "erase refused: ignition off and on first" not in car.gates(S.VOLTAGE_ERASE_MV)


def test_a_quiet_car_keeps_the_ignition_on_by_its_line(tmp_path, monkeypatch):
  d, _ = daemon(tmp_path, monkeypatch)
  d.sm = PandaSM(line=True)
  d.sm.frames(ON, 1)
  d.sm.quiet()
  feed(d, 0)
  assert d.panda()["ignition"] and "ignition off" not in d.gates(S.VOLTAGE_ERASE_MV)
  d.sm.frames(ON, 1)        # back, late
  feed(d, 60)
  assert d.watch.on_s(60) == 60


def test_the_ignition_reading_off_after_the_first_erase_does_not_stop_the_install(tmp_path, monkeypatch):
  # without a line, 0x9E gone for 2 s reads as off: the rest of the install must not ask
  c = Car(tmp_path, monkeypatch, "stock")
  assert c.page()[1] == ["install"]
  c.d.sm = PandaSM(line=False)
  c.d.sm.frames(ON, 1)
  c.d.gates = lambda mv, **kw: [] if c.d.panda()["ignition"] else ["ignition off"]
  erased = c.eps.erase
  c.eps.erase = lambda a: (c.d.sm.quiet(), erased(a))[1]
  c.d._run("install")
  assert c.d.result["ok"] and not c.d.panda()["ignition"] and c.held() == "new"
