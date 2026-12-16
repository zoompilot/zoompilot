"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.selfdrive.ui.mici.layouts.settings.developer import DeveloperLayoutMici
from openpilot.selfdrive.ui.mici.widgets.button import BigButton
from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import is_mazda, page_allowed
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app


class DeveloperLayoutMiciSP(DeveloperLayoutMici):
  def __init__(self):
    super().__init__()
    # Jetlink holds the USB port that ADB needs
    self._adb_toggle.set_enabled(lambda: ui_state.is_offroad() and not ui_state.adb_blocked)
    # the alpha switch lives in the alpha longitudinal panel
    self._scroller.items.remove(self._alpha_long_toggle)

    # Mazda EPS back up / flash / restore (sunnypilot/system/eps_flash); epsflashd runs offroad only, and the page holds
    # the device offroad while it is open
    self._eps_flash_btn = BigButton("EPS firmware", "back up, flash, restore")
    self._eps_flash_btn.set_click_callback(self._open_eps_flash)
    self._eps_flash_btn.set_visible(is_mazda)
    self._eps_flash_btn.set_enabled(page_allowed)
    self._scroller.add_widget(self._eps_flash_btn)

  @staticmethod
  def _open_eps_flash():
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
    gui_app.push_widget(EpsFlashLayoutMici())
