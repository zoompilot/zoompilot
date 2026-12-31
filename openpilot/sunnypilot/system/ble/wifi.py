"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

from openpilot.system.ui.lib.wifi_manager import WifiManager

ANSWER_TIMEOUT = 1.0  # seconds


class BleWifi(WifiManager):
  """The UI's WifiManager for a process without a render loop: nothing follows networkd between two calls"""
  def __init__(self):
    super().__init__()
    self._active = False  # only the hotspot is used here: no network scans

  def is_tethering_active(self) -> bool:
    """Up, so a phone can join and there is a password. The request alone already sets networkd's "hotspot"."""
    self.process_callbacks()
    # networkd reports each step as the hotspot comes up, so rpc.py's poll never waits here: the phone's link runs on
    # this thread too. Otherwise what we hold may be old. networkd answers every request, so repeat the harmless one
    if self.connecting_to_ssid != self.tethering_ssid:
      self._request("active", False, seen=0)
      deadline = time.monotonic() + ANSWER_TIMEOUT
      while self._sock is not None and self._state["seen"] != self._sent and time.monotonic() < deadline:
        time.sleep(0.01)
        self.process_callbacks()
    return self._state["seen"] == self._sent and self.connected_ssid == self.tethering_ssid
