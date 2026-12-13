"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The alpha switch, on a Mazda how alpha long takes the car (radar teardown or radar race), and the
modes that run on openpilot longitudinal control, at the top of the tizi Cruise panel.
Developer drops its copy of the alpha switch (DeveloperLayoutSP) so it appears once.
"""
from opendbc.sunnypilot.car.mazda.long_mode import RACE_LOST_PARAM, RADAR_MODE_PARAM, RADAR_MODE_TEARDOWN, race_offered, race_verified
from openpilot.selfdrive.ui.sunnypilot.longitudinal_mode import longitudinal_reachable
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr, tr_noop
from openpilot.system.ui.sunnypilot.widgets.list_view import multiple_button_item_sp, toggle_item_sp
from openpilot.system.ui.widgets import DialogResult
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog

# upstream's warning (developer.py), with our name; its advice to turn on experimental mode is moot
# now the driving model drives the gas and brakes by default
ALPHA_LONGITUDINAL_DESCRIPTION = tr_noop(
  "<b>WARNING: zoompilot longitudinal control is in alpha for this car and may disable Automatic Emergency Braking (AEB).</b><br><br>" +
  "On this car, zoompilot defaults to the car's built-in ACC instead of zoompilot's longitudinal control. " +
  "Enable this to switch to zoompilot longitudinal control. " +
  "Changing this setting will restart zoompilot if the car is powered on."
)


class AlphaLongitudinalToggles:
  """Not a panel: CruiseLayout lists `items` in its own scroller and drives the two hooks."""
  def __init__(self):
    self._alpha_long_toggle = toggle_item_sp(
      title=lambda: tr("Alpha Longitudinal"),
      description=lambda: tr(ALPHA_LONGITUDINAL_DESCRIPTION),
      callback=self._on_alpha_long,
      enabled=lambda: not ui_state.engaged)

    # Mazda, wherever the race is offered (long_mode.race_offered): radar teardown (the default) or the race, read at
    # the car start; onroad a change cycles onroad after any radar hand-back. Live only with alpha long on.
    self._race_lost_pcm = ui_state.params.get(RACE_LOST_PARAM)
    self._radar_mode = multiple_button_item_sp(
      title=lambda: tr("Radar Method"),
      description=lambda: tr("Radar Disabled: the default, tested method. Vision only.<br>" +
                             "Radar Active: keeps the radar on for leads. Beta, less tested.<br>" +
                             "Changes only while disengaged.") + self._unverified_note(),
      buttons=[lambda: tr("Radar Disabled (default)"), lambda: tr("Radar Active (BETA)")], button_width=500,
      selected_index=RADAR_MODE_TEARDOWN, param=RADAR_MODE_PARAM, inline=False,
      # buttons in RADAR_MODE_* order: the index is the stored value
      callback=lambda i: ui_state.set_car_setup_param(RADAR_MODE_PARAM, i))
    self._radar_mode.action_item.set_enabled(lambda: not ui_state.engaged and ui_state.has_longitudinal_control)

    self._set_speed_toggle = toggle_item_sp(
      title=lambda: tr("Set Speed Assist"),
      description=lambda: tr("Drive toward your set speed and following distance whenever the driving model " +
                             "holds back. The model still makes every slowdown. The onroad button and a long press " +
                             "of the distance button switch it too."),
      param="ExperimentalModeSetSpeed")

    self._refresh_toggles = (
      ("AlphaLongitudinalEnabled", self._alpha_long_toggle),
      ("ExperimentalModeSetSpeed", self._set_speed_toggle),
    )
    self.items = [self._alpha_long_toggle, self._radar_mode, self._set_speed_toggle]

    ui_state.add_offroad_transition_callback(self.refresh)
    ui_state.add_engaged_transition_callback(self.refresh)

  def update_state(self):
    CP = ui_state.CP
    has_long = CP is not None and ui_state.has_longitudinal_control
    self._alpha_long_toggle.set_visible(CP is not None and CP.alphaLongitudinalAvailable)
    self._radar_mode.set_visible(CP is not None and race_offered(CP, self._race_lost_pcm))
    self._set_speed_toggle.set_visible(longitudinal_reachable(ui_state))
    # alpha off: locked, keeping its value
    self._set_speed_toggle.action_item.set_enabled(has_long)

  def refresh(self):
    for key, item in self._refresh_toggles:
      item.action_item.set_state(ui_state.params.get_bool(key))
    self._race_lost_pcm = ui_state.params.get(RACE_LOST_PARAM)

  @staticmethod
  def _unverified_note() -> str:
    CP = ui_state.CP
    if CP is None or race_verified(CP):
      return ""
    return "<br>" + tr("Radar Active is untested on this engine computer and turns itself off if the car does not take it.")

  @staticmethod
  def _confirm(item, callback) -> None:
    content = f"<h1>{item.title}</h1><br><p>{item.description}</p>"
    gui_app.push_widget(ConfirmDialog(content, tr("Enable"), rich=True, callback=callback))

  def _on_alpha_long(self, state: bool):
    if not state:
      ui_state.set_alpha_longitudinal(False)
      return

    def on_result(result: DialogResult):
      if result == DialogResult.CONFIRM:
        ui_state.set_alpha_longitudinal(True)
      else:
        self._alpha_long_toggle.action_item.set_state(False)

    self._confirm(self._alpha_long_toggle, on_result)
