"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.selfdrive.ui.layouts.settings.toggles import TogglesLayout


class TogglesLayoutSP(TogglesLayout):
  def __init__(self):
    super().__init__()
    # driving personality lives in Cruise
    self._scroller._items.remove(self._long_personality_setting)
