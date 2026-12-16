"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The EPS firmware page's heartbeat (EpsFlashPage, the page's time.monotonic): hardwared holds the device offroad
and epsflashd keeps the CAN transceivers listening while it is fresh. The Mazda radar race test's page
(sunnypilot/system/race_probe, RaceProbePage) holds the same way. No imports, so every process can take it.
"""
PAGE = "EpsFlashPage"
# every page whose heartbeat holds the device offroad
HOLD_PAGES = (PAGE, "RaceProbePage")
# the UI writes the heartbeat through params' writer thread: under heavy disk writes (an updater finalize) a write
# lands seconds late, so a page is gone only after this long
FRESH_S = 10.0


def page_holds(heartbeat, now: float, fresh_s: float = FRESH_S) -> bool:
  """A page is on screen: its heartbeat (time.monotonic) is at most fresh_s old. A UI that died or left the page
  stops it, so the hold cannot outlive the page."""
  return isinstance(heartbeat, (int, float)) and 0.0 <= now - heartbeat < fresh_s


eps_page_holds = page_holds


def offroad_page_holds(params, now: float) -> bool:
  """Any of HOLD_PAGES is on screen."""
  return any(page_holds(params.get(key), now) for key in HOLD_PAGES)
