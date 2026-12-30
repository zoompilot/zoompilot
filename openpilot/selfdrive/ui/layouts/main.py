import time
import raylib_nb as rl
from enum import IntEnum
import openpilot.cereal.messaging as messaging
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.widgets import Widget
from openpilot.selfdrive.ui.layouts.sidebar import Sidebar, SIDEBAR_WIDTH
from openpilot.selfdrive.ui.layouts.home import HomeLayout
from openpilot.selfdrive.ui.layouts.settings.settings import SettingsLayout, PanelType
from openpilot.selfdrive.ui.onroad.augmented_road_view import AugmentedRoadView
from openpilot.selfdrive.ui.ui_state import device, ui_state
from openpilot.selfdrive.ui.layouts.onboarding import OnboardingWindow
from openpilot.selfdrive.ui.body.layouts.onroad import BodyLayout
from openpilot.selfdrive.ui.onroad.cameraview import CameraView
from openpilot.system.ui.sunnypilot.lib.application import MENU_FPS, MENU_IDLE

if gui_app.sunnypilot_ui():
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.settings import SettingsLayoutSP as SettingsLayout
  from openpilot.selfdrive.ui.sunnypilot.layouts.home import HomeLayoutSP as HomeLayout

from openpilot.sunnypilot.system.eps_flash.page import offroad_page_holds


class MainState(IntEnum):
  HOME = 0
  SETTINGS = 1
  ONROAD = 2


class MainLayout(Widget):
  paints_background = True  # zoompilot: _render clears the screen for the layouts that don't paint all of it

  def __init__(self):
    super().__init__()

    self._pm = messaging.PubMaster(['bookmarkButton', 'userBookmark'])

    # zoompilot: the stock rate for the camera views, MENU_FPS for the rest while in use. Each widget is built at the rate it
    # draws at, as its animations keep the time step they are made with
    self._camera_fps = gui_app.target_fps
    self._last_touch = time.monotonic()
    onroad_layout = AugmentedRoadView()
    if (wheel_menu := getattr(onroad_layout, "wheel_menu", None)) is not None:
      wheel_menu.set_bookmark_callback(self._on_bookmark_clicked)
    gui_app.set_target_fps(MENU_FPS)

    self._sidebar = Sidebar()
    self._current_mode = MainState.HOME
    self._prev_onroad = False

    # Initialize layouts
    self._home_layout = HomeLayout()
    self._home_body_layout = BodyLayout()
    self._settings_layout = SettingsLayout()
    self._layouts: dict[MainState, Widget] = {
      MainState.HOME: self._home_layout,
      MainState.SETTINGS: self._settings_layout,
      MainState.ONROAD: onroad_layout,
    }

    self._sidebar_rect = rl.Rectangle(0, 0, 0, 0)
    self._content_rect = rl.Rectangle(0, 0, 0, 0)

    # Set callbacks
    self._setup_callbacks()

    gui_app.push_widget(self)
    gui_app.add_nav_stack_tick(self._update_fps)

    # Start onboarding if terms or training not completed, make sure to push after self
    self._onboarding_window = OnboardingWindow()
    if not self._onboarding_window.completed:
      gui_app.push_widget(self._onboarding_window)

  def _update_fps(self):
    # the cameras run at 20 Hz: a camera view gains nothing from more frames, and takes the most time to draw
    top = gui_app.get_active_widget()
    camera = isinstance(top, CameraView) or (top is self and self._current_mode == MainState.ONROAD)
    # and a menu nobody touches stands still: more frames only draw the same picture again
    if gui_app.mouse_events:
      self._last_touch = time.monotonic()
    idle = time.monotonic() - self._last_touch > MENU_IDLE
    gui_app.set_target_fps(self._camera_fps if camera or idle else MENU_FPS)

  def _render(self, _):
    self._handle_onroad_transition()
    # zoompilot: settings paint the whole screen themselves; clearing it first is a third of their drawing.
    # decided here, as the transition above can change the layout
    if not self._layouts[self._current_mode].paints_background:
      rl.clear_background(rl.BLACK)
    self._render_main_content()

  def _setup_callbacks(self):
    self._sidebar.set_callbacks(on_settings=self._on_settings_clicked,
                                on_flag=self._on_bookmark_clicked,
                                open_settings=lambda: self.open_settings(PanelType.TOGGLES))
    self._home_layout._setup_widget.set_open_settings_callback(lambda: self.open_settings(PanelType.FIREHOSE))
    self._settings_layout.set_callbacks(on_close=self._set_mode_for_state)

    for layout in (self._layouts[MainState.ONROAD], self._home_body_layout):
      layout.set_click_callback(self._on_onroad_clicked)

    device.add_interactive_timeout_callback(self._set_mode_for_state)
    ui_state.add_on_body_changed_callbacks(self._on_body_changed)

  def _update_layout_rects(self):
    self._sidebar_rect = rl.Rectangle(self._rect.x, self._rect.y, SIDEBAR_WIDTH, self._rect.height)

    x_offset = SIDEBAR_WIDTH if self._sidebar.is_visible else 0
    self._content_rect = rl.Rectangle(self._rect.x + x_offset, self._rect.y, self._rect.width - x_offset, self._rect.height)

  def _handle_onroad_transition(self):
    if ui_state.started != self._prev_onroad:
      self._prev_onroad = ui_state.started

      # zoompilot: the EPS page takes a parked car offroad itself; going home would close it
      if ui_state.started or not offroad_page_holds(ui_state.params, time.monotonic()):
        self._set_mode_for_state()

  def _set_mode_for_state(self):
    # Don't go onroad if body, home is onroad
    if ui_state.is_body:
      self._set_current_layout(MainState.HOME)
      self._sidebar.set_visible(not ui_state.ignition)
      return

    if ui_state.started:
      # Don't hide sidebar from interactive timeout
      if self._current_mode != MainState.ONROAD:
        self._sidebar.set_visible(False)
      self._set_current_layout(MainState.ONROAD)
    else:
      self._set_current_layout(MainState.HOME)
      self._sidebar.set_visible(True)

  def _set_current_layout(self, layout: MainState):
    if layout != self._current_mode:
      self._layouts[self._current_mode].hide_event()
      self._current_mode = layout
      self._update_fps()  # before show_event, which counts its timers in frames
      self._layouts[self._current_mode].show_event()

  def open_settings(self, panel_type: PanelType):
    self._settings_layout.set_current_panel(panel_type)
    self._set_current_layout(MainState.SETTINGS)
    self._sidebar.set_visible(False)

  def _on_settings_clicked(self):
    self.open_settings(PanelType.DEVICE)

  def _on_bookmark_clicked(self):
    for service in ('bookmarkButton', 'userBookmark'):
      msg = messaging.new_message(service, valid=True)
      self._pm.send(service, msg)

  def _on_onroad_clicked(self):
    self._sidebar.set_visible(not self._sidebar.is_visible)

  def _on_body_changed(self):
    self._layouts[MainState.HOME] = self._home_body_layout if ui_state.is_body else self._home_layout
    self._set_mode_for_state()

  def _render_main_content(self):
    # Render sidebar
    if self._sidebar.is_visible:
      self._sidebar.render(self._sidebar_rect)

    content_rect = self._content_rect if self._sidebar.is_visible else self._rect
    self._layouts[self._current_mode].render(content_rect)
