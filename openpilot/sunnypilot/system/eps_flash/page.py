"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The EPS firmware page's heartbeat (EpsFlashPage, the page's time.monotonic): hardwared holds the device offroad
and epsflashd keeps the CAN transceivers listening while it is fresh. No imports, so both can take it.
"""
PAGE = "EpsFlashPage"
FRESH_S = 3.0


def eps_page_holds(heartbeat, now: float, fresh_s: float = FRESH_S) -> bool:
  """The EPS firmware page is on screen: its heartbeat (time.monotonic) is at most fresh_s old. A UI that died or
  left the page stops it, so the hold cannot outlive the page."""
  return isinstance(heartbeat, (int, float)) and 0.0 <= now - heartbeat < fresh_s
