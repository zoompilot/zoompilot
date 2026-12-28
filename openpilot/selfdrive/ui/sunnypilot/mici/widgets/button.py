"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

# sunnypilot extensions for MICI buttons.

import math
from collections.abc import Callable
from enum import Enum

import raylib_nb as rl

from openpilot.selfdrive.ui.mici.widgets.button import BigButton, BigMultiParamToggle, BigMultiToggle, BigParamControl, BigToggle
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import FontWeight, TextAlignmentVertical, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.sunnypilot.lib.switch import SWITCH_VALUE, Switch
from openpilot.system.ui.widgets.scroller import NavScroller

BADGE_GREEN = (rl.Color(100, 180, 120, 88), rl.Color(130, 200, 145, 230))   # (border, text)
BADGE_GREY = (rl.Color(255, 255, 255, 40), rl.Color(170, 170, 170, 180))   # (border, text)
CARD_ACTIVE_TINT = rl.Color(140, 230, 150, 255)


def speed_unit():
  return "km/h" if ui_state.is_metric else "mph"


BADGE_FONT_SIZE, BADGE_H_PAD, BADGE_GAP, BADGE_MIN_ROW_GAP = 28, 10, 8, 4


def badge_rows(labels: list[str], max_width: float) -> list[list[tuple[str, float, float]]]:
  """Wrap labels into rows of (label, pill width, text width) no wider than max_width."""
  font = gui_app.font(FontWeight.BOLD)
  rows: list[list] = []
  current_row: list = []
  row_width = 0.0
  for label in labels:
    text_w = measure_text_cached(font, label, BADGE_FONT_SIZE).x
    spec = (label, text_w + BADGE_H_PAD * 2, text_w)
    needed = spec[1] + (BADGE_GAP if current_row else 0)
    if current_row and row_width + needed > max_width:
      rows.append(current_row)
      current_row, row_width = [spec], spec[1]
    else:
      current_row.append(spec)
      row_width += needed
  if current_row:
    rows.append(current_row)
  return rows


def fit_badge_rows(labels: list[str], max_width: float, max_rows: int) -> list[list[tuple[str, float, float]]]:
  """badge_rows, cut to max_rows: the labels that do not fit become a trailing "+N" pill.
  Labels are in priority order, so the last ones are dropped first."""
  rows = badge_rows(labels, max_width)
  if len(rows) <= max_rows:
    return rows
  for keep in range(len(labels) - 1, 0, -1):
    rows = badge_rows(labels[:keep] + [f"+{len(labels) - keep}"], max_width)
    if len(rows) <= max_rows:
      return rows
  return badge_rows([f"+{len(labels)}"], max_width)


def draw_badge_pills(rect: rl.Rectangle, labels: list[str], grey: bool, dim: bool):
  """Render labels as outlined pill chips in a bottom-anchored flow layout, never above rect."""
  font = gui_app.font(FontWeight.BOLD)
  font_size, gap = BADGE_FONT_SIZE, BADGE_GAP
  alpha_mult = 0.3 if dim else 1.0
  border_base, text_base = BADGE_GREY if grey else BADGE_GREEN
  border = rl.Color(border_base.r, border_base.g, border_base.b, int(border_base.a * alpha_mult))
  text_color = rl.Color(text_base.r, text_base.g, text_base.b, int(text_base.a * alpha_mult))

  # rows may close up to BADGE_MIN_ROW_GAP to fit; past that the excess labels become "+N"
  text_h = measure_text_cached(font, "Xg", font_size).y
  max_rows = max(1, int((rect.height + BADGE_MIN_ROW_GAP) // (text_h + BADGE_MIN_ROW_GAP)))
  rows = fit_badge_rows(labels, rect.width, max_rows)

  max_h = (rect.height - gap * (len(rows) - 1)) / len(rows) if len(rows) > 1 else rect.height
  badge_h = max(text_h, min(text_h + 10, max_h))
  v_gap = max(BADGE_MIN_ROW_GAP, min(gap, (rect.height - badge_h * len(rows)) / (len(rows) - 1))) if len(rows) > 1 else gap

  cy = rect.y + rect.height - badge_h
  for row in reversed(rows):
    total_badge_w = sum(bw for _, bw, _ in row)
    row_gap = gap if len(row) <= 1 else (rect.width - total_badge_w) / (len(row) - 1)
    cx = rect.x
    for label, badge_w, text_w in row:
      pill_rect = rl.Rectangle(cx, cy, badge_w, badge_h)
      rl.draw_rectangle_rounded_lines_ex(pill_rect, 0.5, 6, 2, border)
      ty = cy + (badge_h - text_h) / 2 - 2
      rl.draw_text_ex(font, label, rl.Vector2(cx + (badge_w - text_w) / 2, ty), font_size, 0, text_color)
      cx += badge_w + row_gap
    cy -= badge_h + v_gap


def badge_area(button: BigButton, btn_y: float) -> rl.Rectangle:
  """The subtitle area under a top-aligned title, where badges replace the upstream subtitle."""
  label_x = button._rect.x + button.LABEL_HORIZONTAL_PADDING
  label_y = btn_y + button.LABEL_VERTICAL_PADDING + button._label.get_content_height(button._title_width_hint())
  sub_label_height = btn_y + button._rect.height - button.LABEL_VERTICAL_PADDING - label_y
  badge_margin = 8
  return rl.Rectangle(label_x, label_y + badge_margin, button._subtitle_width_hint(), sub_label_height - badge_margin)


class BigButtonSP(BigButton):
  """BigButton with badges, disabled state, active tinting, and sub-panel linking."""

  def __init__(self, text: str, value: str = "", icon=None, scroll: bool = False, **kwargs):
    # BigButton.__init__ calls _update_label_layout before it returns.
    self._badge_labels: list[str] | None = None
    self._disabled: bool = False
    self._badge_source: Callable[[], list[tuple[str, str]] | None] | None = None
    BigButton.__init__(self, text, value, icon, scroll, **kwargs)

  def set_badge_source(self, source: Callable[[], list[tuple[str, str]] | None]):
    """Rebuild the pills from `source` each frame; None shows the disabled pill. For a button on a
    sub-panel, whose parent layout stops updating while the sub-panel is open."""
    self._badge_source = source

  def _update_state(self):
    super()._update_state()
    if self._badge_source is not None:
      entries = self._badge_source()
      if entries is None:
        self.set_disabled()
      else:
        self.set_badges(entries)

  def set_subtitle_font_size(self, size: int):
    self._sub_label.set_font_size(size)

  def set_badges(self, entries: list[tuple[str, str]]):
    """Set badge pills from (key, value) pairs. 'off' hides, 'on' shows key, else shows value."""
    new_labels = [key if val == 'on' else val for key, val in entries if val != 'off'] or None
    if new_labels == self._badge_labels and not self._disabled:  # avoid rebuilding layout each frame
      return
    self._set_badges(new_labels, disabled=False)

  def set_disabled(self):
    """Show a grey 'disabled' pill instead of a text subtitle."""
    if self._disabled:
      return
    self._set_badges([tr("disabled")], disabled=True)

  def set_value(self, value: str):
    """Set plain text subtitle, clearing any badges."""
    if value == self.value and self._badge_labels is None:
      return
    self.value = value
    self._badge_labels = None
    self._disabled = False
    self._sub_label.set_text(value)
    self._update_label_layout()

  def _set_badges(self, labels: list[str] | None, disabled: bool):
    self._badge_labels = labels
    self._disabled = disabled
    self.value = ""  # badges replace the upstream subtitle
    self._update_label_layout()

  def _update_label_layout(self):
    self._label.set_font_size(self._get_label_font_size())
    align = TextAlignmentVertical.TOP if (self.value or self._badge_labels) else TextAlignmentVertical.BOTTOM
    self._label.set_alignment_vertical(align)

  def _draw_badges(self, rect: rl.Rectangle):
    assert self._badge_labels is not None
    draw_badge_pills(rect, self._badge_labels, grey=self._disabled, dim=not self.enabled)

  def _draw_content(self, btn_y: float):
    # Draw badges in the subtitle area cleared by set_badges.
    super()._draw_content(btn_y)
    if self._badge_labels:
      self._draw_badges(badge_area(self, btn_y))

  def link_sub_panel(self, items) -> "SubPanelSP":
    """Create a self-refreshing sub-panel with the given items, linked to this button's click."""
    view = SubPanelSP(items)
    self.set_click_callback(lambda: gui_app.push_widget(view))
    return view

  def _render(self, _):
    txt_bg, btn_x, btn_y, scale = self._handle_background()
    bg_tint = CARD_ACTIVE_TINT if self._badge_labels and self.enabled and not self._disabled else rl.WHITE
    if self._scroll:
      scaled_rect = rl.Rectangle(btn_x, btn_y, self._rect.width * scale, self._rect.height * scale)
      rl.draw_rectangle_rounded(scaled_rect, 0.4, 7, rl.Color(0, 0, 0, int(255 * 0.5)))
      self._draw_content(btn_y)
      rl.draw_texture_ex(txt_bg, rl.Vector2(btn_x, btn_y), 0, scale, bg_tint)
    else:
      rl.draw_texture_ex(txt_bg, rl.Vector2(btn_x, btn_y), 0, scale, bg_tint)
      self._draw_content(btn_y)


class SubPanelSP(NavScroller):
  """NavScroller that refreshes its own param widgets while visible.

  MICI only updates the top two navigation widgets. A third-level panel must therefore
  refresh its controls instead of relying on its parent layout.
  """

  def __init__(self, items):
    super().__init__()
    self._scroller.add_widgets(items)  # NavScroller does not expose the _Scroller API
    self._refreshable = [i for i in items if hasattr(i, "refresh")]

  def _update_state(self):
    super()._update_state()
    for item in self._refreshable:
      item.refresh()


class SupersededPill:
  """BigToggle mixin: another setting overrides this one. Locked, and an on pill draws grey.
  A lock from set_enabled, like onroad, keeps it green. A multi toggle's off option also draws grey (off_index)."""
  _superseded: bool | Callable[[], bool] = False

  def _load_images(self):
    super()._load_images()
    # on but overridden by another setting: it applies again once that one is off
    self._txt_inactive_toggle = gui_app.grayscale_texture("icons_mici/buttons/toggle_pill_enabled.png", 84, 66)

  def set_superseded(self, superseded: bool | Callable[[], bool]):
    self._superseded = superseded

  @property
  def superseded(self) -> bool:
    return self._superseded() if callable(self._superseded) else self._superseded

  @property
  def enabled(self) -> bool:
    return super().enabled and not self.superseded

  def _draw_pill(self, x: float, y: float, checked: bool):
    if checked and self.superseded:
      self._draw_grey_pill(x, y)
    else:
      super()._draw_pill(x, y, checked)

  def _draw_grey_pill(self, x: float, y: float):
    rl.draw_texture_ex(self._txt_inactive_toggle, rl.Vector2(x, y), 0, 1.0, rl.Color(255, 255, 255, int(255 * 0.6)))


class BigParamControlSP(SupersededPill, BigParamControl):
  """Lock the control while a control dependency is unmet.

  The stored value stays on screen, an on pill drawn grey, and applies again once the dependency is met.
  The callable dependency lets parent-toggle changes take effect in the same frame. Other locks, like
  onroad, go through set_enabled and keep the pill green.
  """

  def __init__(self, text: str, param: str, depends_on: Callable[[], bool] | None = None, **kwargs):
    super().__init__(text, param, **kwargs)
    if depends_on is not None:
      self.set_superseded(lambda: not depends_on())


class BigMultiParamToggleSP(SupersededPill, BigMultiParamToggle):
  """BigMultiParamToggle with bounded reads, refresh, and dynamic pill spacing.

  When supplied, `values` maps each option to its stored value instead of its list index.
  `off_index` names the option that leaves the feature off; its pill draws grey when selected.
  """

  def __init__(self, text: str, param: str, options: list[str], values: list | None = None, off_index: int | None = None, **kwargs):
    assert values is None or len(values) == len(options)
    self._values = values  # BigMultiParamToggle.__init__ calls _load_value
    self._off_index = off_index
    super().__init__(text, param, options, **kwargs)
    self._blocked_options: Callable[[], set[int]] | None = None

  def set_options(self, options: list[str]):
    """Relabel the options, keeping the stored choice."""
    assert len(options) == len(self._options)
    if options != self._options:
      self._options = list(options)
      self._load_value()

  def set_blocked_options(self, blocked: Callable[[], set[int]] | None):
    """Option indices a tap skips over; the stored value is left alone if it is one of them."""
    self._blocked_options = blocked

  def _draw_content(self, btn_y: float):
    # BigToggle draws one pill; this control draws one per option.
    BigButton._draw_content(self, btn_y)
    checked_idx = self._options.index(self.value)
    n = len(self._options)
    step = min(35, (self._rect.height - self._txt_enabled_toggle.height) / max(n - 1, 1))
    x = self._rect.x + self._rect.width - self._txt_enabled_toggle.width
    y = btn_y
    for i in range(n):
      if checked_idx == i == self._off_index:
        self._draw_grey_pill(x, y)
      else:
        self._draw_pill(x, y, checked_idx == i)
      y += step

  def _get_param_index(self) -> int:
    """Read a bounded index or map a stored value through self._values."""
    if self._values is not None:
      return self._index_from_value()
    idx = self._params.get(self._param, return_default=True) or 0
    return max(0, min(int(idx), len(self._options) - 1))

  def _index_from_value(self) -> int:
    """Match the stored value against self._values; unset resolves to the param's declared default."""
    assert self._values is not None
    raw = self._params.get(self._param, return_default=True)
    for i, val in enumerate(self._values):
      try:
        if math.isclose(float(val), float(raw), rel_tol=1e-5):
          return i
      except (TypeError, ValueError):
        if str(val) == str(raw):
          return i
    return 0

  def _load_value(self):
    self.set_value(self._options[self._get_param_index()])

  def _handle_mouse_release(self, mouse_pos):
    blocked = self._blocked_options() if self._blocked_options is not None else set()
    if blocked:
      self._select_skipping(mouse_pos, blocked)
      return
    # Cycle the label; the base class's own write is not synchronous.
    BigMultiToggle._handle_mouse_release(self, mouse_pos)
    # refresh reads this value every frame, so commit it synchronously.
    self._store(self._options.index(self.value))

  def _store(self, idx: int):
    value = self._values[idx] if self._values is not None else idx
    # Params takes the exact type of the key, and an IntEnum member is not one
    self._params.put(self._param, value.value if isinstance(value, Enum) else value, block=True)

  def _select_skipping(self, mouse_pos, blocked: set[int]):
    BigToggle._handle_mouse_release(self, mouse_pos)
    cur = self._options.index(self.value)
    n = len(self._options)
    new = next(((cur + step) % n for step in range(1, n + 1) if (cur + step) % n not in blocked), cur)
    self.set_value(self._options[new])
    if self._select_callback:
      self._select_callback(self.value)
    self._store(new)

  def refresh(self):
    new_value = self._options[self._get_param_index()]
    if new_value != self.value:
      self.set_value(new_value)


class BigParamOption(BigButton):
  """A BigButton that shows a numeric param value; opens a picker screen on tap."""

  def __init__(self, text: str, param: str, min_value: int, max_value: int,
               value_change_step: int | Callable[[], int] = 1, label_callback: Callable | None = None,
               value_map: dict[int, int] | None = None, float_param: bool = False,
               picker_label_callback: Callable | None = None,
               picker_unit: str | Callable[[], str] = "", picker_item_width: int = 0, switch: Switch | None = None, **kwargs):
    super().__init__(text, "", **kwargs)
    self._param = param
    self._min_value = min_value
    self._max_value = max_value
    self._step = value_change_step
    self._label_callback = label_callback
    self._value_map = value_map
    self._float_param = float_param
    self._picker_label_callback = picker_label_callback
    self._picker_unit = picker_unit
    self._picker_item_width = picker_item_width
    self._switch = switch  # a bool param as the picker's first item
    self._current = self._read_value()
    self._update_display()
    self.set_click_callback(self._open_picker)

  def _read_value(self) -> int:
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.number_picker import read_scaled_param
    return read_scaled_param(ui_state.params, self._param, self._float_param, self._min_value, self._switch)

  @property
  def switched(self) -> bool:
    """On the switch item: the feature is off (or live)."""
    return self._switch is not None and self._current == SWITCH_VALUE

  def _update_display(self):
    if self.switched:
      self.set_value(self._switch.label)
      return
    display_val = self._value_map[self._current] if self._value_map and self._current in self._value_map else self._current
    if self._label_callback:
      self.set_value(self._label_callback(display_val))
    else:
      self.set_value(str(display_val))

  def refresh(self):
    new = self._read_value()
    if new != self._current:
      self._current = new
      self._update_display()
    elif self._label_callback:
      # Labels may depend on external state such as the offset type.
      self._update_display()

  def create_picker_screen(self):
    """Create a NumberPickerScreen from this option's config (also used by screenshot tests)."""
    from openpilot.selfdrive.ui.sunnypilot.mici.widgets.number_picker import NumberPickerScreen
    kwargs = {'item_width': self._picker_item_width} if self._picker_item_width else {}
    # The picker has enough width to render narrow-button labels on one line.
    return NumberPickerScreen(
      title=self.text.replace("\n", " "), param=self._param, min_value=self._min_value, max_value=self._max_value,
      step=self._step() if callable(self._step) else self._step, label_callback=self._picker_label_callback, value_map=self._value_map,
      float_param=self._float_param, unit=self._picker_unit, switch=self._switch, **kwargs,
    )

  def _open_picker(self):
    # NavScroller does not forward _Scroller options.
    view = NavScroller()
    view._scroller._show_scroll_indicator = False
    view._scroller._pad = 0
    view.set_back_callback(lambda: self.refresh())
    view._scroller.add_widgets([self.create_picker_screen()])
    view._scroller.set_scrolling_enabled(False)
    gui_app.push_widget(view)
