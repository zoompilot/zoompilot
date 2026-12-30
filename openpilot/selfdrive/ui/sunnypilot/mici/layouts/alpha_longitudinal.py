"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The alpha switch, on a Mazda how alpha long takes the car (radar teardown or radar race), and
Set Speed Assist, at the top of the mici Cruise panel. Developer drops its
copy of the alpha switch (DeveloperLayoutMiciSP) so it appears once.

A Mazda on a radar race platform has longitudinal without the alpha switch (opendbc long_mode.long_tier): in
its place, the switch back to the car's own cruise.
"""
from openpilot.selfdrive.ui.mici.layouts.settings.developer import AlphaLongConfirmPage
from opendbc.sunnypilot.car.mazda.long_mode import RADAR_MODE_PARAM, STOCK_CRUISE_PARAM
from openpilot.selfdrive.ui.mici.widgets.button import BigToggle
from openpilot.selfdrive.ui.sunnypilot.longitudinal_mode import longitudinal_reachable
from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP, BigParamControlSP
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr


# The radar choices, in RADAR_MODE_* order (the toggle stores the index), by what is known of the race on the car.
RADAR_OPTIONS = {
  "tested": ("disabled (default)", "active"),
  "untested": ("disabled (default)", "active\n(untested)"),
  "failed": ("disabled\n(active failed)", "active\n(failed here)"),
}


class AlphaLongitudinalTogglesMici:
  """Not a panel: CruiseLayoutMici lists `items` in its own scroller and drives the two hooks."""
  def __init__(self):
    self._alpha_long_toggle = BigToggle(tr("alpha longitudinal"), toggle_callback=self._on_alpha_long,
                                        description=tr("Lets zoompilot control the gas and brakes instead of stock cruise.\n" +
                                                       "This may turn off Automatic Emergency Braking (AEB)."))
    # Mazda, where longitudinal is the default: back to the car's own radar cruise, read at the car start
    self._stock_cruise_toggle = BigToggle(tr("use mazda cruise"), toggle_callback=ui_state.set_mazda_stock_cruise,
                                          description=tr("off: zoompilot controls the gas and brakes.\n" +
                                                         "The radar and the car's emergency braking stay on.\n" +
                                                         "on: Mazda's own cruise (MRCC) controls them."))
    self._set_speed_toggle = BigParamControlSP(tr("set speed assist"), "ExperimentalModeSetSpeed",
                                               description=tr("The driving model often cruises below your set speed and follows farther back.\n" +
                                                              "This drives toward them whenever the model holds back.\n" +
                                                              "The model still makes every slowdown.\n" +
                                                              "Long press home or hold the distance button to switch it."))

    # Mazda: silence the radar over UDS and stand in for it (teardown, the default) or race its frames (race, still
    # being proven), wherever the race is offered (long_mode.long_offer). card reads it at the car start, so onroad a change
    # cycles onroad, after any radar hand-back. Live only with alpha long on, as it only applies then.
    self._radar_mode_toggle = BigMultiParamToggleSP(tr("radar"), RADAR_MODE_PARAM, [tr(option) for option in RADAR_OPTIONS["tested"]],
                                                    select_callback=lambda _: ui_state.request_car_setup_cycle(),
                                                    description=tr("radar disabled: the default, tested method. Vision only.\n" +
                                                                   "radar active: keeps the radar on for leads. Not tested on every car.\n" +
                                                                   "Changes only while disengaged."))

    self._refresh_toggles = (
      ("AlphaLongitudinalEnabled", self._alpha_long_toggle),
      (STOCK_CRUISE_PARAM, self._stock_cruise_toggle),
      ("ExperimentalModeSetSpeed", self._set_speed_toggle),
    )
    self.items = [self._stock_cruise_toggle, self._alpha_long_toggle, self._radar_mode_toggle, self._set_speed_toggle]

    # onroad too, for devices powered only with the car on; never mid-engagement
    self._alpha_long_toggle.set_enabled(lambda: not ui_state.engaged)
    self._stock_cruise_toggle.set_enabled(lambda: not ui_state.engaged)
    self._radar_mode_toggle.set_enabled(lambda: not ui_state.engaged)
    # alpha off: locked with a grey pill, keeping its value
    self._radar_mode_toggle.set_superseded(lambda: not ui_state.has_longitudinal_control)
    ui_state.add_offroad_transition_callback(self.refresh)
    ui_state.add_engaged_transition_callback(self.refresh)

  def update_state(self):
    offer = ui_state.long_offer
    has_long = ui_state.CP is not None and ui_state.has_longitudinal_control
    self._stock_cruise_toggle.set_visible(offer.stock_switch)
    self._alpha_long_toggle.set_visible(offer.alpha_switch and not ui_state.is_release)
    self._set_speed_toggle.set_visible(longitudinal_reachable(ui_state))
    # alpha off: locked, keeping its value
    self._set_speed_toggle.set_superseded(not has_long)
    self._radar_mode_toggle.set_visible(offer.radar_method and not ui_state.is_release)
    # what is known of the race on this car rides the choice's label, where the driver sees it: a car taken off
    # the race says so on the choice it was left on
    self._radar_mode_toggle.set_options([tr(option) for option in RADAR_OPTIONS["failed" if offer.failed else "untested" if offer.untested else "tested"]])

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

  def _set_alpha_long(self, state: bool):
    ui_state.set_alpha_longitudinal(state)
    self._alpha_long_toggle.set_checked(state)
