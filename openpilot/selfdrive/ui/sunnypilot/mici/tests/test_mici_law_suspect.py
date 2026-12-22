"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The alerts for a suspect steering law (events_zp angleEpsLawSuspect*) on the small drive screen: every text whole.
"""
import os

os.environ["BIG"] = "0"
os.environ.setdefault("SCALE", "1")

from openpilot.cereal import custom, log
from openpilot.selfdrive.ui.sunnypilot.tests import helpers

NAMES = ("angleEpsLawSuspect", "angleEpsUnaskedTorque", "angleEpsAngleModeOff", "angleEpsEnded")


def test_the_law_suspect_alerts_fit(gui, params):
  from openpilot.selfdrive.ui.mici.onroad import SIDE_PANEL_WIDTH
  from openpilot.selfdrive.ui.mici.onroad.alert_renderer import Alert, AlertRenderer
  from openpilot.sunnypilot.selfdrive.selfdrived.events_zp import EVENTS_ZP
  from openpilot.system.ui.lib.application import FontWeight, gui_app
  from openpilot.system.ui.lib.text_measure import measure_text_cached
  events = {n: v for n, v in custom.OnroadEventZP.EventName.schema.enumerants.items() if n.startswith(NAMES)}
  assert len(events) == 9
  for n, v in events.items():
    for kind, a in EVENTS_ZP[v].items():
      # NoEntryAlert puts its own text first on this screen; built here, on another one, it is second
      title, line = (a.alert_text_2, a.alert_text_1) if kind == "noEntry" else (a.alert_text_1, a.alert_text_2)
      r = AlertRenderer(lambda t=title, x=line, a=a, k=f"{n}/{kind}": Alert(t, x, a.alert_size, a.alert_status, log.SelfdriveState.AudibleAlert.none, k))
      for _ in range(40):                   # its slide-in
        helpers.render(r, 536 - SIDE_PANEL_WIDTH, 240)
      one, two = r._alert_text1_label, r._alert_text2_label
      size = one._font_size
      if title == "TAKE CONTROL":           # one line; the calmer ones may wrap
        assert measure_text_cached(gui_app.font(FontWeight.DISPLAY), title.lower(), size, size * -0.02).x <= one.rect.width, (n, kind, title)
      assert two.rect.y + two.get_content_height(int(two.rect.width)) <= 240, (n, kind, line)
