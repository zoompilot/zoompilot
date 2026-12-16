"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The onroad lead car, lit the way the Mazda dash lights its lead icon (opendbc's mazda LeadIcon): from the
planner's lead, shown once it has held 0.5 s and hidden once it has been gone 1.0 s. A lead whose
probability sits on the threshold, or a plan source handing between model and radar, then no longer
flickers the icon, and the screen and the dash agree.
"""
LEAD_SHOW_S = 0.5
LEAD_HIDE_S = 1.0


class LeadShown:
  def __init__(self):
    self._shown = False
    self._since: float | None = None  # when the planner first disagreed with what is shown

  def update(self, lead: bool, started: bool, now: float) -> bool:
    if not started:
      self._shown, self._since = False, None
    elif lead == self._shown:
      self._since = None
    elif self._since is None:
      self._since = now
    elif now - self._since >= (LEAD_SHOW_S if lead else LEAD_HIDE_S):
      self._shown, self._since = lead, None
    return self._shown
