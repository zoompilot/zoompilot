"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The alpha switch, on a Mazda how alpha long takes the car (radar teardown or radar race), and
Set Speed Assist, at the top of the mici Cruise panel. Developer drops its
copy of the alpha switch (DeveloperLayoutMiciSP) so it appears once.
"""
from openpilot.selfdrive.ui.mici.layouts.settings.developer import AlphaLongConfirmPage
from opendbc.sunnypilot.car.mazda.long_mode import RADAR_MODE_PARAM, RADAR_MODE_RACE, RADAR_MODE_TEARDOWN, race_offered
from openpilot.selfdrive.ui.mici.widgets.button import BigToggle
from openpilot.selfdrive.ui.sunnypilot.longitudinal_mode import longitudinal_reachable
from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP, BigParamControlSP
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr


class AlphaLongitudinalTogglesMici:
  """Not a panel: CruiseLayoutMici lists `items` in its own scroller and drives the two hooks."""
  def __init__(self):
    self._alpha_long_toggle = BigToggle(tr("alpha longitudinal"), toggle_callback=self._on_alpha_long,
                                        description=tr("Lets zoompilot control the gas and brakes instead of stock cruise.\n" +
                                                       "This may turn off Automatic Emergency Braking (AEB)."))
    self._set_speed_toggle = BigParamControlSP(tr("set speed assist"), "ExperimentalModeSetSpeed",
                                               description=tr("The driving model often cruises below your set speed and follows farther back.\n" +
                                                              "This drives toward them whenever the model holds back.\n" +
                                                              "The model still makes every slowdown.\n" +
                                                              "Long press home or hold the distance button to switch it."))

    # Mazda: silence the radar over UDS and stand in for it (teardown, the default) or race its frames (race, still
    # being proven), on the PCM classes the race is offered on. card reads it at the car start, so onroad a change
    # cycles onroad, after any radar hand-back. Live only with alpha long on, as it only applies then.
    self._radar_mode_options = [tr("radar disable"), tr("radar beta")]
    self._radar_mode_toggle = BigMultiParamToggleSP(tr("method"), RADAR_MODE_PARAM, self._radar_mode_options,
                                                    values=[RADAR_MODE_TEARDOWN, RADAR_MODE_RACE],
                                                    select_callback=self._on_radar_mode,
                                                    description=tr("radar disable: turns the radar off and stands in for it.\n" +
                                                                   "radar beta: keeps the radar on and overrides its commands. Experimental.\n" +
                                                                   "Changes only while disengaged."))

    self._refresh_toggles = (
      ("AlphaLongitudinalEnabled", self._alpha_long_toggle),
      ("ExperimentalModeSetSpeed", self._set_speed_toggle),
    )
    self.items = [self._alpha_long_toggle, self._radar_mode_toggle, self._set_speed_toggle]

    # onroad too, for devices powered only with the car on; never mid-engagement
    self._alpha_long_toggle.set_enabled(lambda: not ui_state.engaged)
    self._radar_mode_toggle.set_enabled(lambda: not ui_state.engaged)
    # alpha off: locked with a grey pill, keeping its value
    self._radar_mode_toggle.set_superseded(lambda: not ui_state.has_longitudinal_control)
    ui_state.add_offroad_transition_callback(self.refresh)
    ui_state.add_engaged_transition_callback(self.refresh)

  def update_state(self):
    CP = ui_state.CP
    has_long = CP is not None and ui_state.has_longitudinal_control
    self._alpha_long_toggle.set_visible(CP is not None and CP.alphaLongitudinalAvailable and not ui_state.is_release)
    self._set_speed_toggle.set_visible(longitudinal_reachable(ui_state))
    # alpha off: locked, keeping its value
    self._set_speed_toggle.set_superseded(not has_long)
    self._radar_mode_toggle.set_visible(CP is not None and race_offered(CP) and not ui_state.is_release)

  def refresh(self):
    for key, item in self._refresh_toggles:
      item.set_checked(ui_state.params.get_bool(key))
    self._radar_mode_toggle.refresh()

  def _on_alpha_long(self, state: bool):
    if state:
      # stays off until confirmed
      self._alpha_long_toggle.set_checked(False)
      gui_app.push_widget(AlphaLongConfirmPage(lambda: self._set_alpha_long(True)))
    else:
      self._set_alpha_long(False)

  def _on_radar_mode(self, label: str):
    mode = RADAR_MODE_RACE if self._radar_mode_options.index(label) == 1 else RADAR_MODE_TEARDOWN
    ui_state.set_car_setup_param(RADAR_MODE_PARAM, mode)

  def _set_alpha_long(self, state: bool):
    ui_state.set_alpha_longitudinal(state)
    self._alpha_long_toggle.set_checked(state)
