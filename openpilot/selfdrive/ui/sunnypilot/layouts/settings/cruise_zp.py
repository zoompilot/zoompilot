"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Rows of the tizi Cruise panel: Driving Personality, and Curve Speed (how fast Slow for Curves takes turns, under its two toggles).
"""
from openpilot.selfdrive.ui.layouts.settings.toggles import DESCRIPTIONS
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.sunnypilot.widgets.list_view import multiple_button_item_sp


def driving_personality_item():
  """Upstream's Toggles row. It follows the param, which the wheel's distance button changes too."""
  return multiple_button_item_sp(
    title=lambda: tr("Driving Personality"),
    description=lambda: tr(DESCRIPTIONS["LongitudinalPersonality"]),
    buttons=[lambda: tr("Aggressive"), lambda: tr("Standard"), lambda: tr("Relaxed")],
    param="LongitudinalPersonality",
    button_width=300,
    inline=False)


class CurveSpeed:
  """Not a panel: CruiseLayout lists `item` after the Slow for Curves toggles and drives update_state."""
  def __init__(self, scc_v_toggle, scc_m_toggle):
    self._scc_toggles = (scc_v_toggle, scc_m_toggle)
    # stored value is the index into curve_speed_profile.SCALES
    self.item = multiple_button_item_sp(
      title=lambda: tr("Curve Speed"),
      description=lambda: tr("How fast Slow for Curves takes turns. Gentle slows more, Sporty slows less."),
      buttons=[lambda: tr("Gentle"), lambda: tr("Normal"), lambda: tr("Sporty")],
      param="CurveSpeedProfile",
      button_width=280,
      inline=False)

  def update_state(self, cruise_available: bool):
    # nothing reads it with both curve features off
    scc_on = any(toggle.action_item.get_state() for toggle in self._scc_toggles)
    self.item.action_item.set_enabled(cruise_available and scc_on)
