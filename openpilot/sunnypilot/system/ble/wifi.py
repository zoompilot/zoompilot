"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

from openpilot.system.ui.lib.wifi_manager import WifiManager

SYNC_TIMEOUT = 1.0  # seconds


class BleWifi(WifiManager):
  """The UI's WifiManager for a process without a render loop: nothing follows networkd between two calls"""
  def __init__(self):
    super().__init__()
    self._active = False  # only the hotspot is used here: no network scans
    self._answered = False

  def _update(self, state):
    self._answered = True
    super()._update(state)

  def sync(self):
    """Wait for networkd's current state. It answers every request, so repeat the harmless one"""
    self.set_active(False)
    self._answered = False
    deadline = time.monotonic() + SYNC_TIMEOUT
    while True:
      self.process_callbacks()
      if self._answered or time.monotonic() >= deadline:
        return
      time.sleep(0.01)

  def is_tethering_active(self) -> bool:
    # the request alone already sets "hotspot"; "connected" comes once a phone can join, and with it the password
    self.sync()
    return self._answered and self._state["hotspot"] and self._state["connected"]
