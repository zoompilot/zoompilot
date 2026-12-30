"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

A phone's params.set follows sunnylink's rules (params_guard.py), and the hotspot is up only once networkd says so.
"""
import json
import socket

import pytest

from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase
from openpilot.sunnypilot.system.ble.rpc import Rpc, RpcError
from openpilot.sunnypilot.system.ble.wifi import BleWifi

KEYS = ("IsEngaged", "IsOffroad", "OffroadMode", "OffroadModeRequested", "OnroadCycleRequested", "AlphaLongitudinalEnabled",
        "MazdaEpsAngleMode", "EpsFlashSession")


class TestWriteRules(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    for k in KEYS:
      self.params.remove(k)
    self.rpc = Rpc(self.params)

  teardown_method = setup_method

  def state(self, offroad: bool, engaged: bool):
    self.params.put_bool("IsOffroad", offroad, block=True)
    self.params.put_bool("IsEngaged", engaged, block=True)

  def set(self, key: str, value: bool = True) -> dict:
    return self.rpc._set({"values": {key: value}})

  def test_blocked(self):
    self.state(offroad=True, engaged=False)
    for key in ("EpsFlashSession", "OnroadCycleRequested"):
      with pytest.raises(RpcError):
        self.set(key)
      assert not self.params.get_bool(key)

  def test_offroad_only(self):
    self.state(offroad=False, engaged=False)
    with pytest.raises(RpcError):
      self.set("MazdaEpsAngleMode")
    self.state(offroad=True, engaged=False)
    self.set("MazdaEpsAngleMode")
    assert self.params.get_bool("MazdaEpsAngleMode")

  def test_onroad_cycle(self):
    self.state(offroad=False, engaged=True)
    with pytest.raises(RpcError):
      self.set("AlphaLongitudinalEnabled")
    assert not self.params.get_bool("AlphaLongitudinalEnabled")

    self.state(offroad=True, engaged=False)
    self.set("AlphaLongitudinalEnabled")
    assert not self.params.get_bool("OnroadCycleRequested")
    self.state(offroad=False, engaged=False)
    self.set("AlphaLongitudinalEnabled")  # no change
    assert not self.params.get_bool("OnroadCycleRequested")
    self.set("AlphaLongitudinalEnabled", False)
    assert self.params.get_bool("OnroadCycleRequested")

  def test_force_offroad_goes_through_its_request(self):
    self.state(offroad=False, engaged=True)
    with pytest.raises(RpcError):
      self.set("OffroadMode")
    self.state(offroad=False, engaged=False)
    assert self.set("OffroadMode") == {"ok": ["OffroadMode"]}
    assert self.params.get_bool("OffroadModeRequested") and not self.params.get_bool("OffroadMode")
    self.state(offroad=False, engaged=True)
    self.set("OffroadMode", False)  # off is always allowed
    assert not self.params.get_bool("OffroadModeRequested")


class Networkd:
  """Answers each request with its state, as networkd.publish does. The hotspot takes a few requests to come up"""
  def __init__(self):
    self.sock, self.client = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    self.sock.setblocking(False)
    self.client.setblocking(False)
    self.seen, self.hotspot, self.up_in = 0, False, 3

  def step(self, _=None):
    while True:
      try:
        name, *args = json.loads(self.sock.recv(65536))
      except BlockingIOError:
        return
      self.seen += 1
      if name == "hotspot":
        self.hotspot = args[0]
      self.up_in -= self.hotspot
      self.sock.send(json.dumps({"hotspot": self.hotspot, "connected": self.hotspot and self.up_in <= 0,
                                 "hotspot_password": "secret-pw", "seen": self.seen}).encode())


class TestBleWifi(OpenpilotTestCase):
  def test_hotspot_waits_for_networkd(self, mocker):
    networkd = Networkd()
    mocker.patch("openpilot.sunnypilot.system.ble.wifi.time.sleep", side_effect=networkd.step)
    wifi = BleWifi()
    wifi._sock = networkd.client
    assert not wifi.is_tethering_active()

    wifi.set_tethering_active(True)
    assert not wifi.is_tethering_active()  # asked for, not up yet
    assert wifi.is_tethering_active()
    assert wifi.tethering_password == "secret-pw"

    wifi.set_tethering_active(False)
    assert not wifi.is_tethering_active()

  def test_no_networkd(self, mocker):
    mocker.patch("openpilot.sunnypilot.system.ble.wifi.SYNC_TIMEOUT", 0.05)
    assert not BleWifi().is_tethering_active()
