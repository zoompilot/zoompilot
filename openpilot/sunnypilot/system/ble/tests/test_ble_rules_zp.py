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


class TestWriteRules(OpenpilotTestCase):
  def setup_method(self):
    self.params = Params()
    self.rpc = Rpc(self.params)

  def state(self, offroad: bool, engaged: bool):
    self.params.put_bool("IsOffroad", offroad, block=True)
    self.params.put_bool("IsEngaged", engaged, block=True)

  def set(self, key: str, value: bool = True) -> dict:
    return self.rpc._set({"values": {key: value}})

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
  """Sends its state after each request and on each change, as networkd.publish does"""
  def __init__(self):
    self.sock, self.client = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    self.sock.setblocking(False)
    self.client.setblocking(False)
    self.seen, self.hotspot, self.up = 0, False, False

  def answer(self, _=None):
    while True:
      try:
        name, *args = json.loads(self.sock.recv(65536))
      except BlockingIOError:
        return
      self.seen += 1
      if name == "hotspot":
        self.hotspot, self.up = args[0], False
      self.publish()

  def publish(self):
    self.sock.send(json.dumps({"hotspot": self.hotspot, "connected": self.up, "hotspot_password": "secret-pw", "seen": self.seen}).encode())


class TestBleWifi(OpenpilotTestCase):
  def test_hotspot_waits_for_networkd(self, mocker):
    networkd = Networkd()
    sleep = mocker.patch("openpilot.sunnypilot.system.ble.wifi.time.sleep", side_effect=networkd.answer)
    wifi = BleWifi()
    wifi._sock = networkd.client
    assert not wifi.is_tethering_active()

    wifi.set_tethering_active(True)
    sleep.reset_mock()
    assert not wifi.is_tethering_active()  # asked for, not answered
    networkd.answer()
    assert not wifi.is_tethering_active()  # answered, not up
    sleep.assert_not_called()  # the phone's link would have waited
    networkd.up = True
    networkd.publish()
    assert wifi.is_tethering_active()
    assert wifi.tethering_password == "secret-pw"

    networkd.hotspot = networkd.up = False  # turned off on the screen
    networkd.publish()
    assert not wifi.is_tethering_active()

  def test_silent_networkd(self, mocker):
    mocker.patch("openpilot.sunnypilot.system.ble.wifi.ANSWER_TIMEOUT", 0.05)
    networkd = Networkd()
    networkd.hotspot = networkd.up = True
    wifi = BleWifi()
    wifi._sock = networkd.client
    networkd.publish()
    assert not wifi.is_tethering_active()  # an old state is no answer

  def test_no_networkd(self, mocker):
    sleep = mocker.patch("openpilot.sunnypilot.system.ble.wifi.time.sleep")
    assert not BleWifi().is_tethering_active()
    sleep.assert_not_called()
