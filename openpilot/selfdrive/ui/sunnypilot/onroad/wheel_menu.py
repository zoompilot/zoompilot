"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The wheel menu over the camera view (sunnypilot/selfdrive/car/wheel_menu.py runs it from the buttons). A
semi-transparent panel of the four favorites with their current values, so the road stays in sight through it; while
a favorite's value is being stepped, its pill shows the unsaved value; after a pick, a short note of what changed.
Drawn on both the comma 3X and the comma four, sized from the view it's given.

It only reads: card has already decided what each press did. The one thing it does is send a picked bookmark,
since the UI owns that message. Anything it can't read draws nothing, and a fault turns it off for this run:
the onroad view must keep drawing.
"""
import time
from collections.abc import Callable

import raylib_nb as rl

from openpilot.common.swaglog import cloudlog
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.sunnypilot.selfdrive.car.wheel_menu import PICKED_SHOW_FRAMES, read_value, sla_prompting
from openpilot.sunnypilot.selfdrive.car.wheel_menu_catalog import BOOKMARK_ID, Entry, load_catalog, value_text
from openpilot.system.ui.lib.application import gui_app, FontWeight
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.widgets import Widget

PANEL = rl.Color(0, 0, 0, 110)        # the road shows through
HIGHLIGHT = rl.Color(255, 255, 255, 70)
TEXT = rl.Color(255, 255, 255, 230)
DIM = rl.Color(255, 255, 255, 150)
STATE_ON = rl.Color(0x2E, 0xB8, 0x5C, 255)   # solid pills: the state reads at a glance (drive feedback)
STATE_OFF = rl.Color(0x5A, 0x5A, 0x5A, 255)
STATE_VALUE = rl.Color(0x2F, 0x5F, 0x9E, 255)  # a value (an option, a number)
STATE_EDIT = rl.Color(255, 255, 255, 255)     # the unsaved value being stepped
DARK_TEXT = rl.Color(0, 0, 0, 255)
LIGHT_TEXT = rl.Color(255, 255, 255, 255)
TEXT_SCALE = 0.13                     # menu text, of the view's height (was 0.05: too small at a glance)
NOTE_SCALE = 0.11                     # the note after a pick (was 0.045)
HINT_SCALE = 0.6                      # the adjust hint under the panel, of the menu's text size
ROW = 1.45                            # row height, in text sizes
PAD = 0.4                             # panel padding, in text sizes
PILL_TEXT = 0.8                       # pill text, of the menu's text size
STATES_EVERY = 15                     # frames between reads of the favorites' values
VISIBLE_ROWS = 4                      # rows on screen at once; more favorites scroll
ALERT_GRACE = 0.8                     # s hidden after an alert ends: the comma four's alerts fade out over about that
NOTE_READ_EVERY = 5                   # and while a pick's note shows: card's write lands a few frames after the pick
ADJUST_HINT = "up/down change, distance saves"


def alert_showing() -> bool:
  """An openpilot alert is on screen, or Speed Limit Assist is prompting for + or - (on the comma 3X its prompt is
  drawn by the speed limit sign, not sent as an alert). The menu is lowest priority: it steps aside for either,
  and card closes it for the prompt so the presses reach Speed Limit Assist."""
  try:
    if int(ui_state.sm["selfdriveState"].alertSize) != 0:
      return True
  except Exception:
    pass
  try:
    return sla_prompting(ui_state.sm["longitudinalPlanSP"])
  except Exception:
    return False


def read_wheel_menu():
  """carStateSP.zoompilot.wheelMenu, or None when there's none to read."""
  try:
    return ui_state.sm["carStateSP"].zoompilot.wheelMenu
  except Exception:
    return None


def _pill_texts(entry: Entry) -> list[str]:
  """Every text this favorite's pill can show, to size rows for the widest."""
  if entry.kind == "toggle":
    return ["on", "off"]
  if entry.kind == "choice":
    return [label for _, label in entry.options]
  if entry.kind == "range":
    return [value_text(entry, v, m) for v in (entry.min, entry.max) for m in (False, True)]
  return []


class WheelMenuOverlay(Widget):
  def __init__(self, bookmark_callback: Callable[[], None] | None = None, catalog: dict[int, Entry] | None = None):
    super().__init__()
    self._bookmark_callback = bookmark_callback
    self._font = gui_app.font(FontWeight.SEMI_BOLD)
    self._catalog = catalog if catalog is not None else load_catalog()
    self._values: dict[str, object] = {}
    self._metric = False
    self._frame = 0
    self._last_picked_frames = 0xFFFF
    self._alert_seen = float("-inf")
    self._scroll = 0                     # first row on screen
    self._failed = False

  def set_bookmark_callback(self, callback: Callable[[], None]) -> None:
    self._bookmark_callback = callback

  def _rows(self, wm) -> list[Entry]:
    return [e for e in (self._catalog.get(int(i)) for i in wm.favorites) if e is not None]

  def _read_values(self, rows: list[Entry]) -> None:
    self._metric = ui_state.params.get_bool("IsMetric")
    for e in rows:
      if e.kind != "action":
        self._values[e.key] = read_value(ui_state.params, e)

  def _update_state(self) -> None:
    if self._failed:
      return
    try:
      wm = read_wheel_menu()
      if wm is None:
        return
      rows = self._rows(wm)
      self._frame += 1
      noting = not wm.open and wm.picked >= 0 and wm.pickedFrames < PICKED_SHOW_FRAMES
      if (wm.open and self._frame % STATES_EVERY == 0) or (noting and self._frame % NOTE_READ_EVERY == 0) \
         or (rows and not self._values):
        self._read_values(rows)
      picked_frames = int(wm.pickedFrames)
      new_pick = wm.picked >= 0 and picked_frames < self._last_picked_frames
      self._last_picked_frames = picked_frames
      if new_pick:
        self._read_values(rows)
        if 0 <= wm.picked < len(rows) and rows[wm.picked].id == BOOKMARK_ID and self._bookmark_callback is not None:
          self._bookmark_callback()
    except Exception:
      self._fail()

  def _fail(self) -> None:
    cloudlog.exception("wheel menu overlay failed, off for this run")
    self._failed = True

  def _render(self, rect: rl.Rectangle) -> None:
    if self._failed:
      return
    try:
      wm = read_wheel_menu()
      if wm is None:
        return
      now = time.monotonic()
      if alert_showing():
        self._alert_seen = now
        return
      if now - self._alert_seen < ALERT_GRACE:
        return
      rows = self._rows(wm)
      if not rows:
        return
      if not wm.open:
        self._scroll = 0
      if wm.open:
        pending = float(wm.pending) if wm.adjusting else None
        self._draw_menu(rect, rows, min(int(wm.index), len(rows) - 1), pending)
      elif 0 <= wm.picked < len(rows) and wm.pickedFrames < PICKED_SHOW_FRAMES:
        self._draw_note(rect, rows[int(wm.picked)])
    except Exception:
      self._fail()

  def _state_text(self, entry: Entry, value=None) -> str:
    if entry.kind == "action":
      return ""
    v = self._values.get(entry.key) if value is None else value
    if entry.kind == "choice" and value is not None:
      v = next((ov for ov, _ in entry.options if float(ov) == value), value)
    return value_text(entry, v, self._metric)

  def _row_units(self, rows: list[Entry]) -> float:
    """The widest row, label + gap + widest state pill, in text sizes."""
    widest = 0.0
    for e in rows:
      label = measure_text_cached(self._font, e.label, 100).x / 100
      texts = _pill_texts(e)
      pill = (max(measure_text_cached(self._font, t, 80).x for t in texts) / 100 + PILL_TEXT) if texts else 0.0
      widest = max(widest, label + (0.8 + pill if texts else 0.0))
    return widest + PAD

  def _menu_size(self, rect: rl.Rectangle, rows: list[Entry]) -> float:
    """Text size: TEXT_SCALE of the view's height (2.6x the first version, read at a glance), shrunk only so the rows on
    screen and the hint fit the view's height and the longest row (of all of them, so scrolling never resizes it) its
    width."""
    shown = min(len(rows), VISIBLE_ROWS)
    size = rect.height * TEXT_SCALE
    size = min(size, rect.height * 0.9 / (ROW * shown + 2 * PAD + HINT_SCALE * 1.4))
    size = min(size, rect.width * 0.92 / (self._row_units(rows) + 2 * PAD))
    return max(size, 14)

  def _window(self, n: int, index: int) -> int:
    """The first row on screen: moved only as far as keeps the selection in view (a wrap jumps to the other end)."""
    shown = min(n, VISIBLE_ROWS)
    if index < self._scroll:
      self._scroll = index
    elif index >= self._scroll + shown:
      self._scroll = index - shown + 1
    self._scroll = min(max(self._scroll, 0), n - shown)
    return self._scroll

  def _draw_menu(self, rect: rl.Rectangle, rows: list[Entry], index: int, pending: float | None) -> None:
    size = self._menu_size(rect, rows)
    row_h = size * ROW
    pad = size * PAD
    first = self._window(len(rows), index)
    shown = rows[first:first + VISIBLE_ROWS]
    width = min(rect.width * 0.92, size * (self._row_units(rows) + 2 * PAD))
    height = pad * 2 + row_h * len(shown)
    hint_h = size * HINT_SCALE * 1.4
    panel = rl.Rectangle(rect.x + (rect.width - width) / 2, rect.y + (rect.height - height - hint_h) / 2, width, height)
    rl.draw_rectangle_rounded(panel, 0.08, 10, PANEL)
    bar_w, bar_h = size * 1.2, max(pad * 0.2, 2.0)
    if first > 0:                        # more above: a short bar in the top padding
      rl.draw_rectangle_rounded(rl.Rectangle(panel.x + (width - bar_w) / 2, panel.y + (pad - bar_h) / 2, bar_w, bar_h), 1.0, 6, DIM)
    if first + len(shown) < len(rows):   # more below: and in the bottom padding
      rl.draw_rectangle_rounded(rl.Rectangle(panel.x + (width - bar_w) / 2, panel.y + height - (pad + bar_h) / 2, bar_w, bar_h),
                                1.0, 6, DIM)
    for i, entry in enumerate(shown, first):
      row = rl.Rectangle(panel.x + pad * 0.5, panel.y + pad + (i - first) * row_h, panel.width - pad, row_h)
      if i == index:
        rl.draw_rectangle_rounded(row, 0.25, 8, HIGHLIGHT)
      text_y = row.y + (row_h - size) / 2
      rl.draw_text_ex(self._font, entry.label, rl.Vector2(row.x + pad * 0.5, text_y), size, 0, TEXT if i == index else DIM)
      editing = i == index and pending is not None
      state = self._state_text(entry, pending if editing else None)
      if state:
        self._draw_pill(entry, state, size, row.x + row.width - pad * 0.5, row.y + row_h / 2, editing)
    if pending is not None:
      hint_size = size * HINT_SCALE
      sz = measure_text_cached(self._font, ADJUST_HINT, int(hint_size))
      if sz.x <= rect.width:
        rl.draw_text_ex(self._font, ADJUST_HINT, rl.Vector2(rect.x + (rect.width - sz.x) / 2, panel.y + height + hint_size * 0.3),
                        hint_size, 0, TEXT)

  def _draw_pill(self, entry: Entry, state: str, size: float, right: float, mid_y: float, editing: bool) -> None:
    """The state on a solid pill, right-aligned at right and centred on mid_y: green "on", gray "off", blue a value,
    white the unsaved value being stepped."""
    text_size = size * PILL_TEXT
    sz = measure_text_cached(self._font, state, int(text_size))
    w_pad, h = text_size * 0.5, size * 1.05
    pill = rl.Rectangle(right - sz.x - 2 * w_pad, mid_y - h / 2, sz.x + 2 * w_pad, h)
    if editing:
      fill, ink = STATE_EDIT, DARK_TEXT
    elif entry.kind == "toggle":
      fill, ink = (STATE_ON, DARK_TEXT) if state == "on" else (STATE_OFF, LIGHT_TEXT)
    else:
      fill, ink = STATE_VALUE, LIGHT_TEXT
    rl.draw_rectangle_rounded(pill, 1.0, 12, fill)
    rl.draw_text_ex(self._font, state, rl.Vector2(pill.x + w_pad, mid_y - text_size / 2), text_size, 0, ink)

  def _draw_note(self, rect: rl.Rectangle, entry: Entry) -> None:
    text = "Bookmark saved" if entry.id == BOOKMARK_ID else f"{entry.label}: {self._state_text(entry)}"
    size = rect.height * NOTE_SCALE
    size = int(max(min(size, rect.width * 0.92 / max(measure_text_cached(self._font, text, 100).x / 100 + 1.4, 1)), 16))
    sz = measure_text_cached(self._font, text, size)
    pad = size * 0.7
    note = rl.Rectangle(rect.x + (rect.width - sz.x) / 2 - pad, rect.y + rect.height * 0.12, sz.x + 2 * pad, sz.y + pad)
    rl.draw_rectangle_rounded(note, 0.4, 10, PANEL)
    rl.draw_text_ex(self._font, text, rl.Vector2(note.x + pad, note.y + pad / 2), size, 0, TEXT)
