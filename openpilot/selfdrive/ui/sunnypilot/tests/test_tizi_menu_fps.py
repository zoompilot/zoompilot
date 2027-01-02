"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The big UI's frame rate: MENU_FPS on every screen but the camera views, which keep the stock rate, as does a menu
nobody has touched for a while. And the settings
paint the whole screen without a clear, which is what lets them hold it.
Its own module, as the big UI is chosen at import.
"""
import os

import pytest
import raylib_nb as rl

from openpilot.system.ui.sunnypilot.lib.application import MENU_FPS, MENU_IDLE

os.environ["BIG"] = "1"
os.environ.setdefault("SCALE", "0.5")  # a full-size 2160x1080 hidden window aborts on macOS

CAMERA_FPS = 20


@pytest.fixture(autouse=True)
def own_raylib(gui):
  """raylib's functions back in place after a test, once monkeypatch has put back those it replaced."""
  before = dict(vars(rl)), dict(vars(rl.cpu))
  yield
  gui.skip_same_picture(False)
  gui._skipped = False
  gui._same_picture.set_enabled(False)
  vars(rl).update(before[0])
  vars(rl.cpu).update(before[1])


@pytest.fixture
def layout(gui, params):
  from openpilot.common.version import terms_version, terms_version_sp, sunnylink_consent_version, training_version, training_version_sp
  from openpilot.selfdrive.ui.layouts.main import MainLayout
  for key, value in (("HasAcceptedTerms", terms_version), ("HasAcceptedTermsSP", terms_version_sp),
                     ("CompletedTrainingVersion", training_version), ("CompletedTrainingVersionSP", training_version_sp),
                     ("CompletedSunnylinkConsentVersion", sunnylink_consent_version)):
    params.put(key, value, block=True)
  gui.set_target_fps(CAMERA_FPS)  # as init_window leaves it on tizi
  main = MainLayout()
  yield main
  gui.remove_nav_stack_tick(main._update_fps)
  gui._nav_stack.clear()


def test_rate_follows_the_screen(gui, layout):
  from openpilot.selfdrive.ui.layouts.main import MainState
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType

  assert MENU_FPS == 60
  assert gui.target_fps == MENU_FPS
  layout._set_current_layout(MainState.ONROAD)
  assert gui.target_fps == CAMERA_FPS
  layout.open_settings(PanelType.DEVICE)  # also during a drive
  assert gui.target_fps == MENU_FPS
  layout._set_current_layout(MainState.ONROAD)
  assert gui.target_fps == CAMERA_FPS


def test_onroad_timers_count_at_the_camera_rate(gui, layout, monkeypatch):
  """show_event sets the dimming timer in frames, so the rate has to change before it."""
  from openpilot.selfdrive.ui.layouts.main import MainState
  rates = []
  monkeypatch.setattr(layout._layouts[MainState.ONROAD], "show_event", lambda: rates.append(gui.target_fps))
  layout._set_current_layout(MainState.ONROAD)
  assert rates == [CAMERA_FPS]


def test_cabin_camera_preview_keeps_the_camera_rate(gui, layout, monkeypatch):
  from openpilot.selfdrive.ui.onroad.cabin_camera_dialog import CabinCameraDialog
  preview = CabinCameraDialog()
  monkeypatch.setattr(gui, "get_active_widget", lambda: preview)
  layout._update_fps()
  assert gui.target_fps == CAMERA_FPS
  monkeypatch.undo()
  layout._update_fps()
  assert gui.target_fps == MENU_FPS


def test_an_untouched_menu_drops_to_the_stock_rate(gui, layout, monkeypatch):
  from openpilot.selfdrive.ui.layouts import main
  from openpilot.selfdrive.ui.layouts.main import MainState
  from openpilot.system.ui.lib.application import MouseEvent, MousePos
  now = [layout._last_touch]
  monkeypatch.setattr(main.time, "monotonic", lambda: now[0])

  def rate_after(seconds, touched=False):
    now[0] += seconds
    events = [MouseEvent(MousePos(0, 0), 0, True, False, True, now[0])] if touched else []
    monkeypatch.setattr(gui, "_mouse_events", events)
    layout._update_fps()
    return gui.target_fps
  assert rate_after(MENU_IDLE - 0.1) == MENU_FPS
  assert rate_after(0.2) == CAMERA_FPS
  assert rate_after(60, touched=True) == MENU_FPS  # from the frame that sees the touch
  assert rate_after(MENU_IDLE - 0.1) == MENU_FPS
  layout._set_current_layout(MainState.ONROAD)
  assert rate_after(0, touched=True) == CAMERA_FPS  # a touch does not speed up the driving view


def test_a_flicked_list_stops_before_the_rate_drops(gui, layout):
  from openpilot.system.ui.lib.scroll_panel import GuiScrollPanel
  panel = GuiScrollPanel()
  panel._velocity_filter_y.x = -10000.  # px/s, a hard flick
  bounds, content = rl.Rectangle(0, 0, 1000, 1000), rl.Rectangle(0, 0, 1000, 100000)
  for _ in range(int(MENU_IDLE * MENU_FPS)):
    panel._update_state(bounds, content)
  assert panel._velocity_filter_y.x == 0


@pytest.mark.parametrize("fps", [20, 60])
def test_long_values_scroll_at_the_same_speed_at_any_rate(gui, fps):
  from openpilot.system.ui.sunnypilot.lib.utils import UnifiedLabelSP
  from openpilot.system.ui.widgets.label import ScrollState
  gui.set_target_fps(fps)
  label = UnifiedLabelSP("a value much too long for its row " * 5, font_size=50, scroll=True, wrap_text=False)
  label._scroll_state = ScrollState.SCROLLING
  rl.begin_drawing()
  label.render(rl.Rectangle(0, 0, 400, 100))  # the first frame measures the text
  start = label._scroll_offset
  for _ in range(fps):
    label.render(rl.Rectangle(0, 0, 400, 100))
  rl.end_drawing()
  assert label._scroll_offset - start == pytest.approx(-72)


def test_animations_run_at_the_rate_they_draw_at(layout):
  from openpilot.selfdrive.ui.layouts.main import MainState
  onroad = layout._layouts[MainState.ONROAD]
  signal = onroad._hud_renderer.turn_signal_controller._left_signal
  assert signal._turn_signal_alpha_filter.dt == pytest.approx(1 / CAMERA_FPS)
  settings = layout._settings_layout
  assert settings._sidebar_scroller.scroll_panel._velocity_filter_y.dt == pytest.approx(1 / MENU_FPS)


def test_backlight_fades_at_the_same_speed_at_any_rate(gui, params):
  from openpilot.selfdrive.ui.ui_state import device

  def after_one_second(fps):
    gui.set_target_fps(fps)
    device._brightness_filter.x = 0.
    for _ in range(fps):
      device._update_brightness()
    return device._brightness_filter.x
  assert after_one_second(60) == pytest.approx(after_one_second(20), rel=0.01)


def test_no_faster_than_stock_with_the_screen_off(gui, monkeypatch):
  from openpilot.system.ui.lib import application
  gui.set_target_fps(60)
  monkeypatch.setattr(application, "_DEFAULT_FPS", 20)
  monkeypatch.setattr(gui, "_should_render", False)
  naps = []
  monkeypatch.setattr(application.time, "sleep", naps.append)
  next(gui.render())
  assert naps == [pytest.approx(1 / 20)]


@pytest.fixture
def end_frame(gui, monkeypatch, tmp_path):
  """end_frame(rest, refresh, returns) -> waits. Times in s: since the last frame's rl.end_drawing() returned, and from the call of
  this one's to the refresh that ends it and to its return"""
  from types import SimpleNamespace
  from openpilot.system.ui.sunnypilot.lib import application
  clock, naps, now, end_drawing = [100.0], [], {}, rl.end_drawing
  vsync = tmp_path / "vsync_event"
  vsync.write_text("VSYNC=0\n")

  def hand_over():
    end_drawing()
    vsync.write_text(f"VSYNC={round(1e9 * (clock[0] + now['refresh']))}\n")
    clock[0] += now["returns"]
  monkeypatch.setattr(application, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=naps.append))
  monkeypatch.setattr(rl, "end_drawing", hand_over)
  monkeypatch.setattr(gui, "_shown", 0.0)

  def frame(rest, refresh, returns=None):
    clock[0] += rest
    now.update(refresh=refresh, returns=refresh if returns is None else returns)
    naps.clear()
    gui._show_frame()
    assert naps in ([], [pytest.approx(1 / 60)])
    return len(naps)
  with open(vsync) as f:
    monkeypatch.setattr(gui, "_refresh_file", f.fileno())
    yield frame


@pytest.mark.parametrize("rest, refresh, returns, waits", [
  (0.0168, 0.0047, 0.0047, 1),  # ready 0.3 ms before the refresh: missed it
  (0.0168, 0.0047, 0.0080, 1),  # and end_drawing() returned late, as on a busy core
  (0.0168, 0.0070, 0.0070, 0),
  (0.0168, 0.0160, 0.0160, 0),
  (0.0500, 0.0160, 0.0160, 0),  # a frame at 20 fps
  (0.0650, 0.0160, 0.0160, 1),  # the display was turning off
  (0.5000, 0.0070, 0.0070, 1),  # it was off, and takes longer to start
  (0.5000, 0.0090, 0.0090, 0),
])
def test_a_frame_too_late_for_the_refresh_is_not_drawn_over(end_frame, rest, refresh, returns, waits):
  end_frame(0.5, 0.0120)  # one in time
  assert end_frame(rest, refresh, returns) == waits


def test_the_rest_counts_from_when_a_frame_was_shown(end_frame):
  # the first rl.end_drawing() after a start, as on a 3X: shown 14 ms after its call, but it only returned after 71 ms. 10 ms later
  # the display is turning off
  assert end_frame(0.5, 0.0638, 0.0710) == 0
  assert end_frame(0.0105, 0.0152) == 1


def test_the_render_loop_shows_frames_without_tearing(gui, monkeypatch):
  shown = []
  monkeypatch.setattr(gui, "_should_render", True)
  monkeypatch.setattr(gui, "_show_frame", lambda: (shown.append(1), rl.end_drawing()))
  frames = gui.render()
  next(frames), next(frames)
  assert shown == [1]


def _frame_over(gui, layout, color):
  """A frame drawn over a screen filled with color, as over the last frame in a buffer."""
  rl.begin_drawing()
  rl.clear_background(color)
  rl.rl_push_matrix()
  rl.rl_scalef(gui._scale, gui._scale, 1.0)
  layout.render(rl.Rectangle(0, 0, gui.width, gui.height))
  screen = rl.cpu.screen().copy()
  rl.rl_pop_matrix()
  rl.end_drawing()
  return screen


def test_nothing_of_the_last_frame_shows(gui, layout):
  from openpilot.selfdrive.ui.layouts.main import MainState
  for mode in (MainState.HOME, MainState.SETTINGS):
    layout._set_current_layout(mode)
    layout._sidebar.set_visible(mode == MainState.HOME)
    _frame_over(gui, layout, rl.BLACK)  # settle
    assert (_frame_over(gui, layout, rl.MAGENTA) == _frame_over(gui, layout, rl.BLACK)).all(), mode


def test_settings_are_drawn_without_a_clear(gui, layout, monkeypatch):
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  clears = []
  real = gui.clear_screen
  monkeypatch.setattr(gui, "clear_screen", lambda: (clears.append(1), real()))
  next(gui.render())
  assert clears, "home is cleared"
  layout.open_settings(PanelType.DEVICE)
  clears.clear()
  next(gui.render())
  assert not clears


def test_a_touch_turns_a_dark_screen_on_at_once(gui, monkeypatch):
  from openpilot.system.ui.lib.application import MouseEvent, MousePos
  touch = MouseEvent(MousePos(5, 5), 0, True, False, True, 0.)
  gui.skip_same_picture(True)
  gui.set_target_fps(5)
  monkeypatch.setattr(gui, "_should_render", False)
  monkeypatch.setattr(gui._mouse, "_handle_mouse_event", lambda: None)
  gui._mouse.get_events()
  monkeypatch.setattr(gui, "_mouse_events", [])  # no touch left over for the next test
  waits = []

  def wait(seconds):
    waits.append(seconds)
    gui._mouse._events.append(touch)  # comes in the middle of it, and ends it
  monkeypatch.setattr(gui._mouse.touched, "wait", wait)
  frames = gui.render()
  next(frames)
  assert waits == [pytest.approx(1 / 5)]
  next(frames)
  assert gui.mouse_events == [touch]
  assert len(waits) == 1, "nothing more to wait for before it is seen to"


def test_the_first_picture_after_a_dark_screen_does_not_wait(gui, monkeypatch):
  from openpilot.system.ui.sunnypilot.lib import menu_frames
  monkeypatch.setattr(menu_frames, "COMMA_HARDWARE", True)
  monkeypatch.setattr(rl, "set_target_fps", lambda fps: None)
  waits = []
  monkeypatch.setattr(gui._mouse.touched, "wait", waits.append)
  gui.set_target_fps(CAMERA_FPS, wake_on_touch=True)
  monkeypatch.setattr(gui, "_should_render", False)
  gui._wait_for_touch()
  assert not waits
  monkeypatch.setattr(gui, "_should_render", True)
  gui._wait_for_touch()
  assert waits == [0.0]
  gui._wait_for_touch()  # as ever from the next one on
  assert waits[1] > 0.03


def test_the_panel_behind_a_page_is_copied(gui, layout, monkeypatch):
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType, SettingsLayout
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings import settings
  layout.open_settings(PanelType.TRIPS)
  rects = []
  real = rl.draw_rectangle_rounded
  monkeypatch.setattr(rl, "draw_rectangle_rounded", lambda rect, *args: (rects.append(rect.width), real(rect, *args))[1])
  panel_width = gui.width - settings.OP.SIDEBAR_WIDTH - 20
  copied = _frame_over(gui, layout, rl.MAGENTA)
  assert panel_width not in rects

  def as_upstream(self, rect):
    rl.draw_rectangle_lines_ex(rect, settings.PANEL_FRAME, rl.BLACK)
    SettingsLayout._draw_current_panel(self, rect)
  monkeypatch.setattr(settings.SettingsLayoutSP, "_draw_current_panel", as_upstream)
  assert (_frame_over(gui, layout, rl.MAGENTA) == copied).all()
  assert panel_width in rects


def test_keeping_a_background_leaves_the_screen_as_it_was(gui):
  before = rl.cpu.screen().copy()
  gui.keep_background("test", 500, lambda: rl.draw_rectangle(500, 0, 9999, 9999, rl.MAGENTA))
  assert (rl.cpu.screen() == before).all()
  gui.paste_background("test")
  x = round(500 / gui.width * before.shape[1])
  after = rl.cpu.screen()
  assert (after[:, :x] == before[:, :x]).all() and (after[:, x:, :3] == (255, 0, 255)).all()
  gui._same_picture._pixels.pop("test")


def test_clear_screen_is_raylibs_clear(gui, monkeypatch):
  raylibs = []
  clear = rl.clear_background
  monkeypatch.setattr(rl, "clear_background", lambda color: (raylibs.append(1), clear(color)))
  screens = []
  rl.begin_drawing()
  for menu in (False, True):
    clear(rl.MAGENTA)
    gui.skip_same_picture(menu)
    gui.clear_screen()
    screens.append(rl.cpu.screen().copy())
  rl.end_drawing()
  assert (screens[0] == screens[1]).all() and (screens[0][..., :3] == 0).all()
  assert len(raylibs) == 1  # where there are no menus: the camera views and the comma four


def test_the_bold_font_is_used_before_a_page_needs_it(gui, params, monkeypatch):
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.settings import SettingsLayoutSP
  from openpilot.system.ui.lib.application import FontWeight
  bold = gui.font(FontWeight.BOLD).texture.id
  sizes = []
  monkeypatch.setattr(rl, "draw_text_ex", lambda font, text, pos, size, *args: sizes.append(size) if font.texture.id == bold else None)
  SettingsLayoutSP()
  assert min(sizes) <= 50 < 92 <= max(sizes)  # either side of half the size it is loaded at


def test_a_touch_ends_the_wait_of_an_idle_menu(gui, layout, monkeypatch):
  from openpilot.selfdrive.ui.layouts import main
  from openpilot.selfdrive.ui.layouts.main import MainState
  from openpilot.system.ui.sunnypilot.lib import menu_frames
  monkeypatch.setattr(menu_frames, "COMMA_HARDWARE", True)
  raylib_waits_for, waits, now = [], [], [100.]
  monkeypatch.setattr(rl, "set_target_fps", raylib_waits_for.append)
  monkeypatch.setattr(menu_frames.time, "monotonic", lambda: now[0])
  monkeypatch.setattr(gui._mouse.touched, "wait", waits.append)

  def wait():
    """for the frame after one that took 8 ms"""
    gui._wait_for_touch()
    now[0] += 0.008
    waits.clear()
    gui._wait_for_touch()
    return sum(waits)

  layout._last_touch = now[0]
  layout._update_fps()
  assert wait() == 0  # not idle: the vblank is the wait
  layout._last_touch = now[0] - main.MENU_IDLE - 1
  layout._update_fps()
  assert gui.target_fps == CAMERA_FPS and raylib_waits_for[-1] == 0
  assert wait() == pytest.approx(1 / CAMERA_FPS - 0.008), "not sooner: the screensaver runs at stock's rate too"
  layout._set_current_layout(MainState.ONROAD)
  assert raylib_waits_for[-1] == CAMERA_FPS  # the driving view keeps raylib's wait
  assert wait() == 0


def test_the_touch_thread_wakes_the_menu(gui, monkeypatch):
  gui._mouse.touched.clear()
  gui._mouse._prev_mouse_event = [None] * len(gui._mouse._prev_mouse_event)
  gui._mouse._handle_mouse_event()
  assert gui._mouse.touched.is_set()
  gui._mouse.get_events()


@pytest.fixture
def frame(gui):
  """frame(draw) is one frame of draw(): whether it was left out, and the screen after it."""
  screen = rl.cpu.screen  # raylib's own
  gui._same_picture.forget()
  gui.skip_same_picture(True)

  def run(draw):
    gui._begin_frame()
    draw()
    gui._show_frame()
    return gui._skipped, screen().copy()
  return run


def _shapes(x=100., color=rl.RED, text="one", last=True):
  rl.clear_background(rl.BLACK)
  rl.begin_scissor_mode(0, 0, 900, 400)
  rl.draw_rectangle_rec(rl.Rectangle(x, 100, 200, 100), color)
  rl.end_scissor_mode()
  from openpilot.system.ui.lib.application import gui_app
  rl.draw_text_ex(gui_app.font(), text, rl.Vector2(100, 250), 60, 0, rl.WHITE)
  if last:
    rl.draw_circle(500, 150, 40, rl.GREEN)


@pytest.mark.parametrize("change", [{"x": 101.}, {"color": rl.BLUE}, {"text": "two"}, {"last": False}])
def test_only_a_frame_with_the_same_picture_is_left_out(gui, frame, change):
  skipped, first = frame(_shapes)
  assert not skipped
  skipped, same = frame(_shapes)
  assert skipped and (same == first).all()
  skipped, changed = frame(lambda: _shapes(**change))
  assert not skipped and (changed != first).any()
  # as it looks when drawn with nothing left out
  gui._same_picture.forget()
  skipped, whole = frame(lambda: _shapes(**change))
  assert not skipped and (changed == whole).all()
  skipped, back = frame(_shapes)
  assert not skipped and (back == first).all()


def test_a_rect_changed_after_it_is_drawn_with(frame):
  def moving(to):
    rl.clear_background(rl.BLACK)
    rect = rl.Rectangle(100, 100, 200, 100)
    rl.draw_rectangle_rec(rect, rl.RED)
    rect.x = 400
    rl.draw_rectangle_rec(rect, rl.BLUE)
    rl.draw_circle(to, 300, 20, rl.GREEN)
  _, want = frame(lambda: moving(60))
  frame(lambda: moving(50))
  skipped, got = frame(lambda: moving(60))  # the two rects are noted first, and drawn when the circle differs
  assert not skipped and (got == want).all()


def test_what_the_calls_do_not_tell_is_always_drawn(gui, frame, monkeypatch):
  frame(_shapes)
  assert frame(_shapes)[0]
  for other in (lambda: rl.draw_fps(10, 10), lambda: rl.cpu.screen()):
    def draw(other=other):
      _shapes()
      other()
    assert [frame(draw)[0] for _ in range(3)] == [False] * 3
    assert [frame(_shapes)[0] for _ in range(2)] == [False, True]


def test_the_same_picture_is_sent_again_now_and_then(gui, frame, monkeypatch):
  from openpilot.system.ui.sunnypilot.lib import same_picture
  now = [100.]
  monkeypatch.setattr(same_picture.time, "monotonic", lambda: now[0])
  frame(_shapes)
  assert frame(_shapes)[0]
  now[0] += same_picture.MAX_AGE
  assert not frame(_shapes)[0]
  assert frame(_shapes)[0]


def test_animations_go_on_at_their_speed_after_frames_left_out(gui, frame, monkeypatch):
  from openpilot.system.ui.sunnypilot.lib import same_picture
  now = [100.]
  monkeypatch.setattr(same_picture.time, "monotonic", lambda: now[0])
  seen = []

  def after(seconds):
    now[0] += seconds
    skipped, _ = frame(lambda: (_shapes(), seen.append(rl.get_frame_time())))
    return skipped
  after(0.05)
  assert after(0.05) and after(0.016) and after(0.3)
  assert seen[1:] == pytest.approx([0.05, 0.016, same_picture.MAX_FRAME_TIME])


def test_a_part_that_stays_the_same_is_left_as_it_is(gui, frame, monkeypatch):
  drawn = []
  circle = rl.draw_circle
  monkeypatch.setattr(rl, "draw_circle", lambda x, *args: (drawn.append(x), circle(x, *args)))

  def parts(left=rl.RED, right=rl.BLUE, alone=True):
    def draw():
      rl.rl_push_matrix()
      rl.rl_scalef(0.5, 0.5, 1.0)  # still counts for the part that follows
      rl.draw_rectangle(0, 0, 400, 800, rl.BLACK)
      rl.draw_circle(200, 400, 90, left)
      gui._same_picture.part_done(alone)
      rl.draw_rectangle(400, 0, 400, 800, rl.BLACK)
      rl.draw_circle(600, 400, 90, right)
      rl.rl_pop_matrix()
    return draw

  def draws(draw):
    """the circles drawn, once it is known that the screen is as if all of it had been"""
    drawn.clear()
    _, got = frame(draw)
    made = list(drawn)
    gui._same_picture.forget()
    _, want = frame(draw)
    assert (got == want).all()
    return made
  frame(parts())
  assert draws(parts(right=rl.GREEN)) == [600]
  assert draws(parts(left=rl.GREEN, right=rl.GREEN)) == [200, 600]
  assert draws(parts(right=rl.RED, alone=False)) == [200, 600]  # something is drawn over both
  assert draws(parts()) == [200, 600]  # and was in the last frame


def test_a_scrolling_page_leaves_the_sidebar(gui, layout, monkeypatch):
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType, SIDEBAR_WIDTH
  from openpilot.system.ui.widgets import Widget
  layout.open_settings(PanelType.TOGGLES)
  widths = []
  real = rl.draw_rectangle_rec
  monkeypatch.setattr(rl, "draw_rectangle_rec", lambda rect, color: (widths.append(rect.width), real(rect, color)))
  frames = gui.render()
  for _ in range(4):
    next(frames)
  panel = layout._settings_layout._panels[PanelType.TOGGLES].instance._scroller.scroll_panel

  class Dialog(Widget):
    def _render(self, rect):
      rl.draw_circle(300, 300, 50, rl.RED)

  def scrolled(offset):
    widths.clear()
    panel.set_offset(offset)
    next(frames)
    next(frames)  # returns once the one before has ended
    return SIDEBAR_WIDTH in widths
  assert not scrolled(-50)
  gui.push_widget(Dialog())
  monkeypatch.setattr(gui, "_nav_stack_widgets_to_render", 2)  # drawn over the settings
  assert scrolled(-100)
  gui.pop_widget()
  assert scrolled(-150)
  assert not scrolled(-200)


def test_raylib_is_its_own_for_the_camera_views(gui, layout):
  from openpilot.selfdrive.ui.layouts.main import MainState
  real = gui._same_picture._real.get("draw_circle", rl.draw_circle)
  frames = gui.render()
  next(frames)
  next(frames)
  assert rl.draw_circle is not real
  layout._set_current_layout(MainState.ONROAD)
  gui._begin_frame()
  assert rl.draw_circle is real
  layout._set_current_layout(MainState.HOME)


def test_a_still_page_is_left_out_and_paced(gui, layout, monkeypatch):
  from openpilot.system.ui.sunnypilot.lib import application
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  layout.open_settings(PanelType.TRIPS)
  waits = []
  monkeypatch.setattr(gui._mouse.touched, "wait", waits.append)
  monkeypatch.setattr(gui, "_vblank", 0.0)
  frames = gui.render()
  for _ in range(5):
    next(frames)
  assert gui._skipped and gui._vblank
  assert waits and 0 < waits[-1] <= 1 / MENU_FPS
  now = [gui._vblank + 0.31]
  monkeypatch.setattr(application.time, "monotonic", lambda: now[0])
  gui._wait_for_touch()
  assert (now[0] + waits[-1] - gui._vblank) * MENU_FPS == pytest.approx(19)  # in step with the panel


@pytest.fixture
def branches(gui, params):
  """The branch picker's dialog, its folder of 100 branches open."""
  from openpilot.system.ui.sunnypilot.widgets.tree_dialog import TreeFolder, TreeNode, TreeOptionDialog
  nodes = [TreeNode(f"branch-{i}", {"display_name": f"branch-{i}"}) for i in range(100)]
  dialog = TreeOptionDialog("Select a branch", [TreeFolder("", [TreeNode("master", {"display_name": "master"})]), TreeFolder("All", nodes)], "master")
  dialog._toggle_folder(dialog.folders[1])
  dialog.scroller.scroll_panel.set_offset(0)
  gui.push_widget(dialog)
  yield dialog
  gui._nav_stack.clear()


def test_a_long_list_draws_only_the_rows_in_view(gui, branches, monkeypatch):
  from openpilot.system.ui.sunnypilot.widgets.tree_dialog import TreeItemWidget
  drawn = []
  real = TreeItemWidget._render
  monkeypatch.setattr(TreeItemWidget, "_render", lambda self, rect: (drawn.append(self.text), real(self, rect))[1])
  next(gui.render())
  assert len(branches.visible_items) == 102 and 3 <= len(drawn) <= 6
  assert drawn[:3] == ["master", "- All", "branch-0"]
  drawn.clear()
  branches.scroller.scroll_panel.set_offset(-160 * 52)  # a row is 135 and 25 between
  next(gui.render())
  assert "branch-50" in drawn and "branch-0" not in drawn and len(drawn) <= 6


def test_a_tap_after_scrolling_picks_the_row_under_it(gui, branches, monkeypatch):
  import time
  from openpilot.system.ui.lib.application import MouseEvent, MousePos
  events = []
  monkeypatch.setattr(gui._mouse, "_handle_mouse_event", lambda: None)
  monkeypatch.setattr(gui._mouse, "get_events", lambda: [events.pop(0)] if events else [])
  branches.scroller.scroll_panel.set_offset(-160 * 52)
  frames = gui.render()
  for _ in range(3):
    next(frames)
  row = next(item for item in branches.visible_items if item.text == "branch-51")
  pos = MousePos(row.rect.x + 300, row.rect.y + row.rect.height / 2)
  events += [MouseEvent(pos, 0, True, False, True, time.monotonic()), MouseEvent(pos, 0, False, True, False, time.monotonic())]
  for _ in range(3):
    next(frames)
  assert branches.selection_ref == "branch-51"


def test_sidebar_icons_load_with_the_ui(gui, params, monkeypatch):
  # a dozen icons decoded in one frame is several frames lost the first time settings open
  from openpilot.selfdrive.ui.sunnypilot.layouts.settings.settings import SettingsLayoutSP
  monkeypatch.setattr(gui, "_textures", {})  # none left over from another test
  settings = SettingsLayoutSP()
  icons = {info.icon.split("/")[-1] for info in settings._panels.values()}
  loads = []
  real = gui._load_image_from_path
  monkeypatch.setattr(gui, "_load_image_from_path", lambda path, *args, **kwargs: (loads.append(path.split("/")[-1]), real(path, *args, **kwargs))[1])
  rl.begin_drawing()
  settings.render(rl.Rectangle(0, 0, gui.width, gui.height))
  rl.end_drawing()
  assert not icons.intersection(loads)


@pytest.mark.parametrize("panel", ["TOGGLES", "DEVELOPER"])
def test_opening_a_page_leaves_the_params_pass_to_its_thread(gui, layout, monkeypatch, panel):
  from openpilot.selfdrive.ui.layouts.settings.settings import PanelType
  from openpilot.selfdrive.ui.ui_state import ui_state
  layout.open_settings(PanelType.DEVICE)
  passes = []
  monkeypatch.setattr(ui_state, "update_params", lambda: passes.append(1))
  layout.open_settings(PanelType[panel])
  assert not passes
