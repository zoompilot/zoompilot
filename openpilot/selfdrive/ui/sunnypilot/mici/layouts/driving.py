"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.selfdrive.ui.mici.layouts.settings.driving import DrivingLayoutMici


class DrivingLayoutMiciSP(DrivingLayoutMici):
  def __init__(self):
    super().__init__()
    # driving personality lives in Cruise
    self._scroller.items.remove(self._personality_toggle)
