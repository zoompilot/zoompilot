"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.selfdrive.ui.mici.layouts.settings import settings as OP
from openpilot.selfdrive.ui.mici.layouts.settings.settings import SettingsBigButton
from openpilot.selfdrive.ui.mici.layouts.settings.device.device_layout import DeviceLayoutMici
from openpilot.selfdrive.ui.mici.widgets.button import BigCircleButton
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog, BigDialog
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.bluetooth import BluetoothLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cloud import CloudLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.cruise import CruiseLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.developer import DeveloperLayoutMiciSP
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.display import DisplayLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.driving import DrivingLayoutMiciSP
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models import ModelsLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.software import SoftwareLayoutSP
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.steering import SteeringLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.sunnylink import SunnylinkLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.trips import TripsLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.vehicle import VehicleLayoutMici
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.visuals import VisualsLayoutMici
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.selfdrive.ui.sunnypilot.ui_state import set_always_offroad
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.multilang import tr

# the alpha switch and driving personality move to Cruise. Swapped before the base layout builds it, so
# the upstream panels are never constructed and their ui_state callbacks (a full params pass each) never
# register a second time.
OP.DeveloperLayoutMici = DeveloperLayoutMiciSP
OP.DrivingLayoutMici = DrivingLayoutMiciSP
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
      (tr("cruise"),    CruiseLayoutMici,    gui_app.texture("icons/speed_limit.png", 64, 64)),
      (tr("steering"),  SteeringLayoutMici,  gui_app.texture(f"{SP_ICON}/icon_lateral.png", 64, 64)),
      (tr("display"),   DisplayLayoutMici,   gui_app.texture(f"{SP_ICON}/icon_display.png", 64, 64)),
      (tr("visuals"),   VisualsLayoutMici,   gui_app.texture(f"{SP_ICON}/icon_visuals.png", 64, 64)),
      (tr("trips"),     TripsLayoutMici,     gui_app.texture(f"{SP_ICON}/icon_trips.png", 64, 64)),
      (tr("vehicle"),   VehicleLayoutMici,   gui_app.texture(f"{SP_ICON}/icon_vehicle.png", 64, 64)),
    ]

    sp_buttons = []
    for label, panel_cls, icon in panels:
      panel = panel_cls()
      btn = SettingsBigButton(label, "", icon)
      btn.set_click_callback(lambda p=panel: gui_app.push_widget(p))
      if panel_cls is VehicleLayoutMici:   # for a car that sends something to show
        btn.set_visible(lambda: bool(ui_state.vehicle_info))
      sp_buttons.append(btn)

    sunnylink_panel = SunnylinkLayoutMici()
    sunnylink_btn = SunnylinkBigButton(tr("sunnylink"), "", gui_app.texture("../../sunnypilot/selfdrive/assets/icons_mici/sunnylink.png", 76, 44))
    sunnylink_btn.set_click_callback(lambda: gui_app.push_widget(sunnylink_panel))

    always_offroad_desc = tr("Keeps the device offroad while the car is on, so zoompilot won't engage.\n" +
                             "Settings that need the car off can be changed.")

    network_btn = self._scroller._items[1]
    bluetooth_panel = BluetoothLayoutMici()
    bluetooth_btn = SettingsBigButton(tr("bluetooth"), "", gui_app.texture(f"{SP_ICON}/icon_bluetooth.png", 64, 64))
    bluetooth_btn.set_click_callback(lambda: gui_app.push_widget(bluetooth_panel))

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
    # zoompilot: firehose and sunnylink move into cloud (send a drive, sunnylink, firehose), which takes
    # firehose's slot between software and developer. Upstream keeps no handle on that button, so it is found by
    # its label; if a sync renames it, it just stays where it is and cloud goes at the end
    fh = next((i for i, w in enumerate(items) if getattr(w, "text", "") == "firehose"), None)
    firehose_btn = items.pop(fh) if fh is not None else None
    cloud_panel = CloudLayoutMici(sunnylink_btn, firehose_btn)
    cloud_btn = SettingsBigButton(tr("cloud"), "", gui_app.texture("../../sunnypilot/selfdrive/assets/icons_mici/cloud.png", 76, 56))
    cloud_btn.set_click_callback(lambda: gui_app.push_widget(cloud_panel))
    items.insert(len(items) if fh is None else fh, cloud_btn)
    for i, btn in enumerate(sp_buttons):
      items.insert(1 + i, btn)
    items.insert(items.index(network_btn) + 1, bluetooth_btn)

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
