"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.selfdrive.ui.mici.layouts.settings import settings as OP
from openpilot.selfdrive.ui.mici.layouts.settings.settings import SettingsBigButton
from openpilot.selfdrive.ui.mici.layouts.settings.device.device_layout import DeviceLayoutMici
from openpilot.selfdrive.ui.mici.layouts.settings.tss3_oracle import Tss3OracleBringupPage
from openpilot.selfdrive.ui.mici.widgets.button import BigCircleButton
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog, BigDialog
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.developer import DeveloperLayoutMiciSP
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.display import DisplayLayoutMici
from openpilot.selfdrive.ui.tss3_oracle_runner import tool_available
from openpilot.selfdrive.car.toyota_tss3_oracle_kit import oracle_ui_state
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.software import SoftwareLayoutSP
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.sunnylink import SunnylinkLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.trips import TripsLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.visuals import VisualsLayoutMici
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.sunnypilot.ui_state import set_always_offroad
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.multilang import tr

# the alpha switch moves to Cruise > alpha longitudinal. Swapped before the base layout builds it, so
# the upstream panel is never constructed and its ui_state callbacks (a full params pass each) never
# register.
OP.DeveloperLayoutMici = DeveloperLayoutMiciSP
OP.SoftwareLayoutMici = SoftwareLayoutSP

SP_ICON = "../../sunnypilot/selfdrive/assets/offroad"
BIG_ICON_SIZE = 110


class SunnylinkBigButton(SettingsBigButton):
  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self._label.set_font_weight(FontWeight.AUDIOWIDE)

  def _get_label_font_size(self):
    # Audiowide runs wider than Inter: "sunnylink" wraps to two lines at 64
    return 56


class SettingsLayoutSP(OP.SettingsLayout):
  def __init__(self):
    OP.SettingsLayout.__init__(self)

    device_panel = DeviceLayoutMici()
    self._scroller._items[2].set_click_callback(lambda: gui_app.push_widget(device_panel))

    self.icon_offroad_enable = gui_app.texture("../../sunnypilot/selfdrive/assets/icons_mici/always_offroad.png", BIG_ICON_SIZE,
                                               BIG_ICON_SIZE)
    self.icon_offroad_disable = gui_app.texture("../../sunnypilot/selfdrive/assets/icons_mici/disable_offroad.png", BIG_ICON_SIZE,
                                                BIG_ICON_SIZE)
    self.icon_offroad_slider = gui_app.texture("icons_mici/settings/device/lkas.png", BIG_ICON_SIZE, BIG_ICON_SIZE)

    panels = [
      (tr("models"),    ModelsLayoutMici,    gui_app.texture(f"{SP_ICON}/icon_models.png", 64, 64)),
      (tr("cruise"),    CruiseLayoutMici,    gui_app.texture(f"{SP_ICON}/icon_vehicle.png", 64, 64)),
      (tr("steering"),  SteeringLayoutMici,  gui_app.texture(f"{SP_ICON}/icon_lateral.png", 64, 64)),
      (tr("display"),   DisplayLayoutMici,   gui_app.texture(f"{SP_ICON}/icon_display.png", 64, 64)),
      (tr("visuals"),   VisualsLayoutMici,   gui_app.texture(f"{SP_ICON}/icon_visuals.png", 64, 64)),
      (tr("trips"),     TripsLayoutMici,     gui_app.texture(f"{SP_ICON}/icon_trips.png", 64, 64)),
    ]

    sp_buttons = []
    for label, panel_cls, icon in panels:
      panel = panel_cls()
      btn = SettingsBigButton(label, "", icon)
      btn.set_click_callback(lambda p=panel: gui_app.push_widget(p))
      sp_buttons.append(btn)

    sunnylink_panel = SunnylinkLayoutMici()
    sunnylink_btn = SunnylinkBigButton(tr("sunnylink"), "", gui_app.texture("../../sunnypilot/selfdrive/assets/icons_mici/sunnylink.png", 76, 44))
    sunnylink_btn.set_click_callback(lambda: gui_app.push_widget(sunnylink_panel))

    always_offroad_desc = tr("Keeps the device offroad while the car is on, so zoompilot won't engage.\n" +
                             "Settings that need the car off can be changed.")

    self._tss3_oracle_button = SettingsBigButton(
      tr("signer"), "ARM", gui_app.texture("icons_mici/settings/network/new/lock.png", 56, 64),
      description=tr("Manually invoke the RAM-only TSS3 signer while the vehicle is fully off and in Park."),
    )
    self._tss3_oracle_button.set_click_callback(self._on_tss3_oracle_bringup)

    # onroad: enable button sits at the front (left of toggles)
    self._enable_offroad_btn_onroad = BigCircleButton(self.icon_offroad_enable, red=True, title=tr("enable always offroad"),
                                                      description=always_offroad_desc)
    self._enable_offroad_btn_onroad.set_click_callback(lambda: self._handle_always_offroad(True))
    self._enable_offroad_btn_onroad.set_visible(lambda: ui_state.started and not ui_state.always_offroad)

    # offroad: enable button sits at the end (right of developer)
    self._enable_offroad_btn_offroad = BigCircleButton(self.icon_offroad_enable, red=True, title=tr("enable always offroad"),
                                                       description=always_offroad_desc)
    self._enable_offroad_btn_offroad.set_click_callback(lambda: self._handle_always_offroad(True))
    self._enable_offroad_btn_offroad.set_visible(lambda: not ui_state.started and not ui_state.always_offroad)

    self._disable_offroad_btn = BigCircleButton(self.icon_offroad_disable, red=False, title=tr("exit always offroad"),
                                                description=tr("Ends always offroad, so zoompilot can engage again."))
    self._disable_offroad_btn.set_click_callback(lambda: self._handle_always_offroad(False))
    self._disable_offroad_btn.set_visible(lambda: ui_state.always_offroad)

    items = self._scroller._items.copy()
    # Keep the manual signer action at the front of Settings. Hybrid sleep and
    # wake state is too ambiguous for automatic bringup to be the primary path.
    items.insert(1, self._tss3_oracle_button)
    for i, btn in enumerate(sp_buttons):
      items.insert(2 + i, btn)
    # sunnylink sits right after software (base order: toggles, network, device,
    # software, firehose, developer, shifted by the signer and the sp panels above)
    items.insert(len(sp_buttons) + 5, sunnylink_btn)

    # front slots (only one ever visible at a time): exit-always-offroad, then enable-onroad
    items.insert(0, self._enable_offroad_btn_onroad)
    items.insert(0, self._disable_offroad_btn)
    # end slot: enable-offroad (right of developer)
    items.append(self._enable_offroad_btn_offroad)

    self._scroller._items.clear()
    for item in items:
      self._scroller.add_widget(item)

  def _update_state(self):
    super()._update_state()

    fingerprint = ui_state.CP.carFingerprint if ui_state.CP is not None else None
    oracle_visible, tss3, oracle_label = oracle_ui_state(
      fingerprint, is_release=ui_state.is_release, tool_available=tool_available(),
    )
    self._tss3_oracle_button.set_visible(oracle_visible)
    self._tss3_oracle_button.set_enabled(tss3 and ui_state.is_offroad() and not ui_state.engaged)
    self._tss3_oracle_button.set_value(tr(oracle_label))

  @staticmethod
  def _on_tss3_oracle_bringup():
    if ui_state.is_offroad():
      gui_app.push_widget(Tss3OracleBringupPage())

  def _handle_always_offroad(self, enable: bool):

    def _set_offroad_status(status: bool):
      if not ui_state.engaged:
        set_always_offroad(ui_state.params, status)
        ui_state.always_offroad = status

    if not enable:
      dlg = BigConfirmationDialog(tr("slide to exit always offroad"), self.icon_offroad_slider, red=False,
                                  confirm_callback=lambda: _set_offroad_status(False))
    else:
      if ui_state.engaged:
        gui_app.push_widget(BigDialog(tr("disengage to enable always offroad"), "", ))
        return

      dlg = BigConfirmationDialog(tr("slide to force offroad"), self.icon_offroad_slider, red=True,
                                  confirm_callback=lambda: _set_offroad_status(True))
    gui_app.push_widget(dlg)
