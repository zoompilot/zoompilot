"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.selfdrive.ui.mici.layouts.settings.developer import DeveloperLayoutMici
from openpilot.selfdrive.ui.mici.widgets.button import BigButton
from openpilot.selfdrive.ui.mici.widgets.dialog import BigDialog
from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import PARK_FIRST, is_mazda, page_allowed
from openpilot.selfdrive.ui.sunnypilot import race_probe_page
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app


def open_eps_flash():
  """The entry here and the home screen's alerts. Out of park it says so: a grey button would not say why."""
  if not page_allowed():
    gui_app.push_widget(BigDialog(*PARK_FIRST, gui_app.texture("icons_mici/setup/warning.png", 64, 58)))
    return
  from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import EpsFlashLayoutMici
  gui_app.push_widget(EpsFlashLayoutMici())


class DeveloperLayoutMiciSP(DeveloperLayoutMici):
  def __init__(self):
    super().__init__()
    # Jetlink holds the USB port that ADB needs
    self._adb_toggle.set_enabled(lambda: ui_state.is_offroad() and not ui_state.adb_blocked)
    # the alpha switch lives in the alpha longitudinal panel
    self._scroller.items.remove(self._alpha_long_toggle)

    # Mazda EPS back up / flash / restore (sunnypilot/system/eps_flash); epsflashd runs offroad only, and the page holds
    # the device offroad while it is open
    self._eps_flash_btn = BigButton("EPS firmware", "back up, update, restore")
    self._eps_flash_btn.set_click_callback(open_eps_flash)
    self._eps_flash_btn.set_visible(is_mazda)
    self._scroller.add_widget(self._eps_flash_btn)

    # Mazda's parked radar race test (sunnypilot/system/race_probe); raceprobed runs offroad only, and the page
    # holds the device offroad while it is open, as the EPS page does
    self._race_probe_btn = BigButton("radar race test", "parked, engine on")
    self._race_probe_btn.set_click_callback(self._open_race_probe)
    self._race_probe_btn.set_visible(race_probe_page.offered)
    self._race_probe_btn.set_enabled(page_allowed)
    self._scroller.add_widget(self._race_probe_btn)

  @staticmethod
  def _open_race_probe():
    from openpilot.selfdrive.ui.sunnypilot.mici.layouts.race_probe import RaceProbeLayoutMici
    gui_app.push_widget(RaceProbeLayoutMici())
