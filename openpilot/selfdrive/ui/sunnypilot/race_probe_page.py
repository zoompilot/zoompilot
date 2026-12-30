"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the mici and the tizi Radar race test pages share: the entry's gate and the EPS firmware page's base
(eps_flash_page.py PageController: the status poll, the offroad hold) on this page's params. The pages only draw;
what they say is race_probe/view.py, and the run is raceprobed's, which ends it when the page's heartbeat stops.
"""
import time

from opendbc.sunnypilot.car.mazda.long_mode import panda_can_race
from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import PageController, _ids, is_mazda
from openpilot.cereal import log
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.system.race_probe import view
from openpilot.sunnypilot.zoomlink import outbox

SCREEN_TIMEOUT_S = 45 * 60     # a run takes up to 40 min; restarted while one runs


def offered() -> bool:
  """A Mazda with openpilot longitudinal: the race is one of its two ways to it. Not on a comma three, whose panda can't race."""
  return is_mazda() and bool(ui_state.CP.openpilotLongitudinalControl) and panda_can_race()


class RaceProbeController(PageController):
  COMMAND, STATUS, PAGE = "RaceProbeCommand", "RaceProbeStatus", "RaceProbePage"
  SCREEN_TIMEOUT_S = SCREEN_TIMEOUT_S
  view = view

  def command(self, cmd: str):
    # raceprobed ignores a command left over from before it started
    self._send({"cmd": cmd, "id": next(_ids), "t": time.monotonic()})

  def buttons(self) -> list[tuple[str, bool]]:
    return view.buttons(self.status, self.stale())

  def card(self):
    # read every poll: zoomlinkd sends the report whenever the device gets online, the status does not change then
    online = ui_state.sm["deviceState"].networkType != log.DeviceState.NetworkType.none
    sent = view.submission((self.status or {}).get("result"), outbox.queued, online)
    return view.card(self.status, self.stale(), sent)
