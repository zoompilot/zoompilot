"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

import raylib_nb as rl

from openpilot.cereal import custom
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationDialog, BigDialog
from openpilot.sunnypilot.models.helpers import ACTIVE_BUNDLE_KEYS, get_selected_bundle
from openpilot.selfdrive.ui.mici.widgets.button import BigButton
from openpilot.selfdrive.ui.ui_state import ui_state, device
from openpilot.selfdrive.ui.sunnypilot.accelerator_link import (big_model_note, big_model_progress, big_model_task, cancel_target, fetch_state,
                                                                 link_toggle_meaningful, standin_model, undated)
from openpilot.selfdrive.ui.sunnypilot.model_info import (active_source, big_model_state, bundles_for_source, carrying_model,
                                                           default_model_name, model_cache_size_mb, model_info, queued_name,
                                                           refresh_in_progress, refresh_model_list)
from openpilot.selfdrive.ui.sunnypilot.mici.layouts.models_zp import ModelOptions
from openpilot.selfdrive.ui.sunnypilot.mici.widgets.button import BigMultiParamToggleSP
from openpilot.sunnypilot.jetlink_adapter import KEYS, PANEL_MODES
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.label import UnifiedLabel
from openpilot.system.ui.widgets.scroller import NavScroller


# the value line: the mode
LINK_MODE_LABELS = {"off": "off", "usb": "usb", "ios": "iOS"}


def _model_info() -> tuple[str, str, str]:
  """(active model, info header, info text) for the panel. Runner-matched: the
  active line names what actually drives, and a notable big-model state takes
  the info pair."""
  source, active_name, other_name = model_info()
  state = big_model_state()
  _, _, carry_display = carrying_model()
  if carry_display is None:
    big = get_selected_bundle(ui_state.params, "chestnut")
    carry_display = big.displayName if big else default_model_name("chestnut")
  active_text = (carry_display or active_name).lower()
  provisioning = big_model_progress()
  if provisioning is not None:
    stage, frac, msg = provisioning
    if stage == 'failed':
      return active_text, tr("big model"), msg or tr("unavailable")
    # "waiting for jetlink" says more than "connect 0%"; no percentage for a stage
    # with nothing to measure
    detail = msg or tr(stage)
    return active_text, tr("big model"), f"{detail} {frac * 100:.0f}%" if frac > 0 else detail
  if standin := standin_model():
    # the last model the Jetson built drives until the pick is downloaded and built
    return active_text, tr("big model"), tr("{} for now").format(standin.lower())
  if state == 'failed':
    return active_text, tr("big model"), tr("unavailable")
  if state == 'loading':
    return active_text, tr("big model"), tr("getting ready")
  header = tr("small model") if source == "chestnut" else tr("big model")
  return active_text, header, other_name.lower()


HEADER_COLOR = rl.Color(255, 255, 255, int(255 * 0.9))
TONE_COLORS = {'warn': rl.Color(255, 160, 40, 255), 'error': rl.Color(255, 85, 70, 255)}
BAR_TRACK = rl.Color(255, 255, 255, 40)
BAR_FILL = rl.Color(255, 255, 255, 220)


class CurrentModelInfo(Widget):
  def __init__(self):
    super().__init__()

    self.set_rect(rl.Rectangle(0, 0, 360, 180))
    # a download or a jetlink step: one header, the model, then a bar (None for
    # none) and one line in place of the second pair
    self.task = False
    self.bar: float | None = None
    self.bar_color = BAR_FILL

    header_color = HEADER_COLOR
    subheader_color = rl.Color(255, 255, 255, int(255 * 0.9 * 0.65))
    max_width = int(self._rect.width - 20)
    active_text, info_header, info_text = _model_info()
    self.current_model_header = UnifiedLabel(tr("active model"), 48, max_width=max_width, text_color=header_color, font_weight=FontWeight.DISPLAY)
    self.current_model_text = UnifiedLabel(active_text, 32, max_width=max_width, text_color=subheader_color, font_weight=FontWeight.ROMAN, scroll=True)

    self.info_header = UnifiedLabel(info_header, 48, max_width=max_width, text_color=header_color, font_weight=FontWeight.DISPLAY)
    self.info_text = UnifiedLabel(info_text, 32, max_width=max_width, text_color=subheader_color, font_weight=FontWeight.ROMAN, scroll=True)

  def _render(self, _):
    self.current_model_header.set_position(self._rect.x + 20, self._rect.y - 10)
    self.current_model_header.render()

    self.current_model_text.set_position(self._rect.x + 20, self._rect.y + 68 - 25)
    self.current_model_text.render()

    if self.task:
      # a step: the bar, if it has one, then its one line, under the pick
      text_y = self._rect.y + 100
      if self.bar is not None:
        track = rl.Rectangle(self._rect.x + 20, self._rect.y + 100, self._rect.width - 40, 12)
        rl.draw_rectangle_rounded(track, 1.0, 8, BAR_TRACK)
        if self.bar > 0:
          fill = rl.Rectangle(track.x, track.y, max(track.height, track.width * min(self.bar, 1.0)), track.height)
          rl.draw_rectangle_rounded(fill, 1.0, 8, self.bar_color)
        text_y += 24
      self.info_text.set_position(self._rect.x + 20, text_y)
      self.info_text.render()
      return

    self.info_header.set_position(self._rect.x + 20, self._rect.y + 114 - 30)
    self.info_header.render()

    self.info_text.set_position(self._rect.x + 20, self._rect.y + 161 - 25)
    self.info_text.render()

class ModelsLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()
    self.focused_widget = None

    self.current_model_info = CurrentModelInfo()
    self._download_progress = "."
    self._download_frame = 0
    self._was_downloading = False
    self._selection_source: str | None = None

    self.select_model_btn = BigButton(tr("select model"), description=tr("Choose the driving model. Small models run on the comma.\n" +
                                                                         "Big models run on a Chestnut or over Jetlink."))
    self.select_model_btn.set_click_callback(self._show_folders)

    self.refresh_btn = BigButton(tr("refresh models"), description=tr("Fetches the latest list of driving models."))
    self.refresh_btn.set_click_callback(self._refresh_models)
    self._refresh_start: float | None = None

    self.cancel_download_btn = BigButton(tr("cancel download"), description=tr("Stops the model download in progress."))
    self.cancel_download_btn.set_click_callback(lambda: ui_state.params.remove("ModelManager_DownloadRef"))

    # a big model on its way to the Jetson: download it over cellular now, or go back to the one the Jetson has
    self.use_cellular_btn = BigButton(tr("use cellular"), description=tr("Downloads this model over cellular data now.\n" +
                                                                           "Otherwise it waits for Wi-Fi."))
    self.use_cellular_btn.set_click_callback(self._confirm_cellular)
    self.cancel_install_btn = BigButton(tr("cancel"), description=tr("Stops installing this model and goes back\n" +
                                                                       "to the one the Jetson has ready."))
    self.cancel_install_btn.set_click_callback(self._cancel_install)

    # the pills follow the param; locked onroad like the model buttons beside it: jetlink switches the link only parked
    self.link_toggle = BigMultiParamToggleSP(tr("jetlink"), KEYS.link, [tr(LINK_MODE_LABELS[m]) for m in PANEL_MODES],
                                             values=list(range(len(PANEL_MODES))), off_index=0,
                                             description=tr("Runs big models on a computer or phone plugged into the comma.\n" +
                                                            "USB for a Mac, Jetson, Linux PC or Android. iOS for an iPhone or iPad.\n" +
                                                            "Turns off ADB. The small model drives until the big model is ready."))
    self.link_toggle.set_enabled(lambda: ui_state.is_offroad())
    self.link_toggle.set_visible(link_toggle_meaningful())

    self.clear_cache_btn = BigButton(tr("clear cache"), value=f"{model_cache_size_mb():.1f} MB",
                                     description=tr("Deletes downloaded models to free up space.\n" +
                                                    "Your selected small and big models are kept."))
    self.clear_cache_btn.set_click_callback(self._confirm_clear_cache)
    self._cache_size_time = 0.0

    self._options = ModelOptions()
    self.blendful_toggle = self._options.lane_center

    self.main_items = [self.current_model_info, self.use_cellular_btn, self.select_model_btn, self.cancel_download_btn,
                       self.cancel_install_btn, self.blendful_toggle,
                       *self._options.items, self.link_toggle, self._options.big_smoothing, self.refresh_btn, self.clear_cache_btn]
    self._scroller.add_widgets(self.main_items)

  @property
  def model_manager(self):
    return ui_state.sm["modelManagerSP"]

  def _get_grouped_bundles(self, bundles, favorites = None):
    folders = {}
    for bundle in bundles:
      folder = next((override.value for override in bundle.overrides if override.key == "folder"), "")
      folders.setdefault(folder, []).append(bundle)

    if favorites:
      for fav_bundle in [bundle for bundle in bundles if bundle.ref in favorites]:
        folders.setdefault("favorites", []).append(fav_bundle)

    return folders

  def _push_selection_view(self, items):
    scroller = NavScroller()
    scroller._scroller.add_widgets(items)
    gui_app.push_widget(scroller)

  def _show_folders(self):
    self.focused_widget = self.select_model_btn

    hardware_btns = []
    active = active_source()
    for source, label in (("qcom", tr("small models")), ("chestnut", tr("big models"))):
      bundle = get_selected_bundle(ui_state.params, source)
      value = (bundle.internalName if bundle else default_model_name(source)).lower()
      if source == active:
        value += f" ({tr('active')})"
      btn = BigButton(label.lower(), value=value)
      btn.set_click_callback(lambda s=source: self._select_hardware(s))
      hardware_btns.append(btn)
    self._push_selection_view(hardware_btns)

  def _select_hardware(self, source):
    self._selection_source = source

    favs = ui_state.params.get("ModelManager_Favs")
    favorites = set(favs.split(';')) if favs else set()

    bundles = bundles_for_source(source)
    if not bundles:
      gui_app.push_widget(BigDialog(title=tr("No models available"),
                                    description=tr("No models are available for this hardware yet. Connect to the internet and refresh the model list.")))
      return
    folders = self._get_grouped_bundles(bundles, favorites)

    folder_buttons = []
    default_btn = BigButton(default_model_name(source).lower())
    default_btn.set_click_callback(lambda s=source: self._select_default(s))
    folder_buttons.append(default_btn)

    for folder in sorted(folders.keys(), key=lambda f: max((bundle.index for bundle in folders[f]), default=-1), reverse=True):
      btn = BigButton(folder.lower())
      btn.set_click_callback(lambda f=folder: self._select_folder(f))
      if folder.lower() == "favorites":
        folder_buttons.insert(0, btn)
      else:
        folder_buttons.append(btn)
    self._push_selection_view(folder_buttons)

  def _pop_to_main(self):
    gui_app.pop_widgets_to(self)
    self._scroller.scroll_panel.set_offset(0.0)

  def _select_model(self, bundle):
    ui_state.params.put("ModelManager_DownloadRef", bundle.ref)
    self._pop_to_main()

  def _select_default(self, source):
    ui_state.params.remove(ACTIVE_BUNDLE_KEYS[source])
    self._pop_to_main()

  def _confirm_clear_cache(self):
    icon = gui_app.texture("icons_mici/settings/network/new/trash.png", 54, 64)
    gui_app.push_widget(BigConfirmationDialog(f"{tr('slide to')}\n{tr('clear cache')}", icon,
                                              lambda: ui_state.params.put_bool("ModelManager_ClearCache", True), red=True))

  def _confirm_cellular(self):
    icon = gui_app.texture("icons_mici/settings/network/cell_strength_full.png", 64, 64)
    gui_app.push_widget(BigConfirmationDialog(f"{tr('slide to')}\n{tr('use cellular')}", icon,
                                              lambda: ui_state.params.put_bool(KEYS.cellular, True)))

  def _cancel_install(self):
    if (ref := cancel_target()) is not None:
      ui_state.params.put("ModelManager_DownloadRef", ref)

  def _refresh_models(self):
    refresh_model_list()
    self._refresh_start = time.monotonic()

  def _select_folder(self, folder_name):
    source = self._selection_source
    if source is None:  # folders are only reachable after picking a hardware
      return
    favs = ui_state.params.get("ModelManager_Favs")
    favorites = set(favs.split(';')) if favs else set()

    folders = self._get_grouped_bundles(bundles_for_source(source), favorites)
    bundles = sorted(folders.get(folder_name, []), key=lambda b: b.index, reverse=True)

    btns = []
    for bundle in bundles:
      note = big_model_note(bundle.ref, bundle.displayName) if source == "chestnut" else None
      btn = BigButton(undated(bundle.displayName).lower(), value=note.lower() if note else "")
      btn.set_click_callback(lambda b=bundle: self._select_model(b))
      btns.append(btn)
    self._push_selection_view(btns)

  def hide_event(self):
    super().hide_event()
    if self._was_downloading:
      device.set_override_interactive_timeout(None)
      self._was_downloading = False

  def show_event(self):
    super().show_event()
    self.blendful_toggle.refresh()
    self._options.refresh()

  def _update_state(self):
    super()._update_state()

    self.select_model_btn.set_enabled(ui_state.is_offroad())
    self.cancel_download_btn.set_visible(False)
    self.use_cellular_btn.set_visible(fetch_state() == 'waiting_wifi')
    # the model manager takes a pick only parked
    cancel_to = cancel_target()
    self.cancel_install_btn.set_visible(cancel_to is not None and ui_state.is_offroad())
    if cancel_to is not None:
      self.cancel_install_btn.set_value(f"{tr('back to')} {(standin_model() or '').lower()}")
    self.current_model_info.current_model_header._shimmer = False
    self.current_model_info.info_header._shimmer = False

    manager = self.model_manager
    self._download_frame += 1
    should_update = self._download_frame % (gui_app.target_fps / 2) == 0
    if should_update:
      self._download_progress = self._download_progress + "." if len(self._download_progress) < 3 else ""
      # present() and unavailable_reason() read sysfs, so they ride this half-second tick
      self.link_toggle.refresh()
      self.link_toggle.set_visible(link_toggle_meaningful())

    is_downloading = (manager.selectedBundle
                      and manager.selectedBundle.status == custom.ModelManagerSP.DownloadStatus.downloading)
    if self._was_downloading and not is_downloading:
      device.set_override_interactive_timeout(None)
    self._was_downloading = is_downloading

    # manager is offroad-only, so an onroad clear would never be serviced
    clearing = ui_state.params.get_bool("ModelManager_ClearCache")
    self.clear_cache_btn.set_enabled(ui_state.is_offroad() and not is_downloading and not clearing)
    if clearing:
      self.clear_cache_btn.set_value(tr("clearing..."))
      self._cache_size_time = 0.0  # refresh the size as soon as clearing finishes
    elif (now := time.monotonic()) - self._cache_size_time > 0.5:
      self._cache_size_time = now
      self.clear_cache_btn.set_value(f"{model_cache_size_mb():.1f} MB")

    # manager is offroad-only, so a refresh queued onroad would never be serviced
    refreshing = refresh_in_progress(self._refresh_start)
    self.refresh_btn.set_enabled(ui_state.is_offroad() and not is_downloading and not refreshing)
    self.refresh_btn.set_value(tr("fetching...") if refreshing else "")

    info = self.current_model_info
    info.task, info.bar, info.bar_color = False, None, BAR_FILL
    info.current_model_header.set_text_color(HEADER_COLOR)
    info.current_model_header.set_text(tr("active model"))
    active_text, info_header, info_text = _model_info()
    self.current_model_info.current_model_text.set_text(active_text)
    self.current_model_info.info_header.set_text(info_header)
    self.current_model_info.info_text.set_text(info_text)

    if manager.selectedBundle and manager.selectedBundle.status == custom.ModelManagerSP.DownloadStatus.failed:
      self.current_model_info.info_header.set_text(tr("error"))
      self.current_model_info.info_text.set_text(f"{manager.selectedBundle.internalName.lower()}  |  {tr('download failed')}")

    elif manager.selectedBundle and manager.selectedBundle.status == custom.ModelManagerSP.DownloadStatus.downloading:
      self.cancel_download_btn.set_visible(ui_state.params.get("ModelManager_DownloadRef") is not None)
      device.set_override_interactive_timeout(5)
      progress = 0.0
      count = 0
      verifying = False
      canceling = False
      resuming = False
      speed = 0.0
      for model in manager.selectedBundle.models:
        count += 1
        p = model.artifact.downloadProgress
        if p.status in (custom.ModelManagerSP.DownloadStatus.downloading,
                        custom.ModelManagerSP.DownloadStatus.verifying):
          progress += p.progress
          verifying = verifying or p.status == custom.ModelManagerSP.DownloadStatus.verifying
          canceling = canceling or p.canceling
          resuming = resuming or p.resuming
          speed = max(speed, p.speed)  # only one file downloads at a time, so the non-zero speed is the live one
        elif p.status in (custom.ModelManagerSP.DownloadStatus.downloaded,
                          custom.ModelManagerSP.DownloadStatus.cached):
          progress += 100.0

      header = tr("canceling...") if canceling else tr("verifying") if verifying else tr("resuming...") if resuming else tr("downloading")
      self.current_model_info.current_model_header.set_text(header)
      self.cancel_download_btn.set_text(tr("cancel verification") if verifying else tr("cancel download"))
      self.current_model_info.current_model_header._shimmer = True
      name_text = manager.selectedBundle.internalName.lower()
      if queued := queued_name(manager.selectedBundle.ref):
        name_text += f"  |  {queued.lower()} {tr('queued')}"
      self.current_model_info.current_model_text.set_text(name_text)
      info.task, info.bar = True, progress / count / 100
      progress_text = f"{progress/count:.0f}%"
      if not verifying and not canceling:
        progress_text += f"  |  {speed / 1024 ** 2:.1f} MB/s" if speed > 0 else "  |  --.- MB/s"
      self.current_model_info.info_text.set_text(progress_text)

    elif manager.selectedBundle and manager.selectedBundle.status == custom.ModelManagerSP.DownloadStatus.downloaded:
      self.current_model_info.info_header.set_text(tr("downloaded"))
      self.current_model_info.info_text.set_text(tr("downloaded"))

    else:
      self._show_big_model_task(info)

  def _show_big_model_task(self, info: CurrentModelInfo) -> None:
    """jetlink's work on the big pick in the small model's download card: the step
    as the header, the pick, a bar and one short line, so it reads at a glance."""
    if (task := big_model_task()) is None:
      return
    color = TONE_COLORS.get(task.tone, HEADER_COLOR)
    info.current_model_header.set_text(task.title)
    info.current_model_header.set_text_color(color)
    info.current_model_header._shimmer = task.tone == 'busy'
    info.current_model_text.set_text(task.name)
    info.info_text.set_text(task.detail)
    info.task, info.bar = True, task.frac
    info.bar_color = BAR_FILL if task.tone == 'busy' else color
