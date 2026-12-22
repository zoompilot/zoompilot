"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The alerts for a suspect steering law (events_zp angleEpsLawSuspect*) on the big drive screen: every text whole.
"""
import os

os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")  # a full-size 2160x1080 hidden window aborts on macOS

from openpilot.cereal import custom

NAMES = ("angleEpsLawSuspect", "angleEpsUnaskedTorque", "angleEpsAngleModeOff", "angleEpsEnded")


def test_the_law_suspect_alerts_fit(gui, params):
  from openpilot.selfdrive.ui import UI_BORDER_SIZE
  from openpilot.selfdrive.ui.layouts.sidebar import SIDEBAR_WIDTH
  from openpilot.selfdrive.ui.onroad import alert_renderer as r
  from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EVENTS_ZP
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  room = 2160 - SIDEBAR_WIDTH - 2 * (UI_BORDER_SIZE + r.ALERT_MARGIN)
  names = [n for n in custom.OnroadEventZP.EventName.schema.enumerants if n.startswith(NAMES)]
  assert len(names) == 9
  for n in names:
    for a in EVENTS_ZP[custom.OnroadEventZP.EventName.schema.enumerants[n]].values():
      assert measure_text_cached(gui_app.font(FontWeight.BOLD), a.alert_text_1, r.ALERT_FONT_BIG).x <= room, (n, a.alert_text_1)
      assert measure_text_cached(gui_app.font(FontWeight.NORMAL), a.alert_text_2, r.ALERT_FONT_BIG).x <= room, (n, a.alert_text_2)
