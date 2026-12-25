"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Test doubles shared by the sunnypilot overlay tests.
"""
from types import SimpleNamespace

from opendbc.car import structs


class FakeControls(dict):
  """Current, disengaged publishers unless a trace overrides them. No card by default."""

  def __init__(self, clock, params=None):
    super().__init__(selfdriveState=SimpleNamespace(enabled=False),
                     selfdriveStateSP=SimpleNamespace(mads=structs.ModularAssistiveDrivingSystem(),
                                                      zoompilot=SimpleNamespace(handBackId=0, controlsLive=False)),
                     carControl=structs.CarControl(), carControlSP=structs.CarControlSP(),
                     carStateSP=SimpleNamespace(zoompilot=SimpleNamespace(stockEcu="notNeeded", stockCruiseClear=True)))
    self.clock = clock
    self.params = params
    self.valid = dict.fromkeys(self, True)
    self.seen = self.valid.copy()
    self.alive = dict(self.valid, carOutput=False)
    self.delayed = set()

  def __getitem__(self, service):
    msg = super().__getitem__(service)
    if service == "selfdriveStateSP" and self.params is not None:
      # Isolated consumer/server tests assume selfdrived granted the current request.
      record = self.params.get("StockEcuHandBackRequest")
      msg.zoompilot.handBackId = record["id"] if record else 0
    return msg

  @property
  def logMonoTime(self):
    return {k: int((self.clock() - (1. if k in self.delayed else 0.)) * 1e9) for k in self}


class FakeParams:
  """Dict-backed Params: bools and typed values, records clear_all flags."""

  def __init__(self, **values):
    self.values = dict(values)
    self.cleared: list = []

  def get_bool(self, key):
    return bool(self.values.get(key, False))

  def put_bool(self, key, value, **kwargs):
    self.values[key] = value

  def get(self, key, **kwargs):
    return self.values.get(key)

  def put(self, key, value, **kwargs):
    self.values[key] = value

  def remove(self, key):
    self.values.pop(key, None)

  def clear_all(self, flag):
    self.cleared.append(flag)


def answer(params, outcome, request_id=1):
  """card's hand-back result for a request id, as the consumer gates read it."""
  params.put("StockEcuHandBackResult", {"id": request_id, "outcome": str(outcome)})


class FakeClock:
  """Injectable monotonic clock: set .t directly."""

  def __init__(self):
    self.t = 0.0

  def __call__(self):
    return self.t


def mazda_cp(platform="MAZDA_CX5_2022", pcm=b'PX2G-188K2-H', long_capable=True, brand="mazda"):
  """A Mazda as CarParamsPersistent has it (capnp), for what the settings and sunnylink read of it: the platform,
  the engine part, and whether openpilot longitudinal can run on the car at all."""
  from opendbc.car.structs import car
  return car.CarParams.new_message(brand=brand, carFingerprint=platform, alphaLongitudinalAvailable=long_capable,
                                   carFw=[{'ecu': 'engine', 'fwVersion': pcm}] if pcm else [])
