"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > Radar race test (Mazda): the parked test that finds where the engine computer reads the radar
(sunnypilot/system/race_probe). The page only writes RaceProbeCommand and shows RaceProbeStatus; the run is
raceprobed's. The card is the EPS firmware page's, and so is the offroad hold while the page is on the navigation
stack (race_probe_page.py, shared with the tizi page).
"""
from collections.abc import Callable

from openpilot.selfdrive.ui.mici.widgets.button import BigButton
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.eps_flash import GuideCard
from openpilot.selfdrive.ui.sunnypilot.race_probe_page import RaceProbeController
from openpilot.sunnypilot.system.race_probe import view
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.widgets.scroller import NavScroller


class RaceProbeLayoutMici(NavScroller):
  def __init__(self, status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None):
    super().__init__()
    self._ctl = RaceProbeController(lambda: gui_app.widget_in_stack(self), status_source, send, close=lambda: self.dismiss())
    self._card = GuideCard()
    self._buttons: dict[str, BigButton] = {}
    self._shown: dict[str, bool] = {}
    for a in view.ACTIONS:
      b = BigButton(view.TITLES[a])
      b.set_click_callback(lambda a=a: self._ctl.command(a))
      b.set_visible(lambda a=a: a in self._shown)
      b.set_enabled(lambda a=a: self._shown.get(a, False))
      self._buttons[a] = b
    self._scroller.add_widgets([self._card, *self._buttons.values()])
    self._apply()

  def show_event(self):
    super().show_event()
    self._ctl.open()

  def _apply(self):
    self._card.set_card(self._ctl.card())
    self._shown = dict(self._ctl.buttons())

  def _update_state(self):
    super()._update_state()
    if self._ctl.poll():
      self._apply()
