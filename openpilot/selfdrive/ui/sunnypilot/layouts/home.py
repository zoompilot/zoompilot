"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import raylib_nb as rl
from openpilot.selfdrive.ui.layouts.home import HomeLayout, HomeLayoutState, HEAD_BUTTON_FONT_SIZE, SPACING
from openpilot.selfdrive.ui.ui_state import ui_state
from openpilot.system.ui.lib.application import gui_app, FontWeight, TextAlignment
from openpilot.system.ui.lib.text_measure import measure_text_cached
from openpilot.system.ui.lib.multilang import tr, trn
from openpilot.system.ui.widgets.label import gui_label

BRAND_ASSET = "../../sunnypilot/selfdrive/assets/images/logo_zoompilot.png"
BRAND_SIZE = (329, 56)
BRAND_Z_WIDTH = 58  # of that, the Z
BRAND_DESC_SPACING = 20
DESC_FONT_SIZE = 48
MODEL_FONT_SIZE = 32
MODEL_GAP = 24
MODEL_COLOR = rl.Color(255, 255, 255, int(255 * 0.65))


class HomeLayoutSP(HomeLayout):
  def __init__(self):
    super().__init__()
    self._brand = gui_app.texture(BRAND_ASSET, *BRAND_SIZE)

  def _render_header(self):
    font = gui_app.font(FontWeight.MEDIUM)

    version_text_width = self.header_rect.width

    if self.update_available:
      version_text_width -= self.update_notif_rect.width

      highlight_color = rl.Color(75, 95, 255, 255) if self.current_state == HomeLayoutState.UPDATE else rl.Color(54, 77, 239, 255)
      rl.draw_rectangle_rounded(self.update_notif_rect, 0.3, 10, highlight_color)

      text = tr("UPDATE")
      text_size = measure_text_cached(font, text, HEAD_BUTTON_FONT_SIZE)
      text_x = self.update_notif_rect.x + (self.update_notif_rect.width - text_size.x) // 2
      text_y = self.update_notif_rect.y + (self.update_notif_rect.height - text_size.y) // 2
      rl.draw_text_ex(font, text, rl.Vector2(int(text_x), int(text_y)), HEAD_BUTTON_FONT_SIZE, 0, rl.WHITE)

    if self.alert_count > 0:
      version_text_width -= self.alert_notif_rect.width

      highlight_color = rl.Color(255, 70, 70, 255) if self.current_state == HomeLayoutState.ALERTS else rl.Color(226, 44, 44, 255)
      rl.draw_rectangle_rounded(self.alert_notif_rect, 0.3, 10, highlight_color)

      alert_text = trn("{} ALERT", "{} ALERTS", self.alert_count).format(self.alert_count)
      text_size = measure_text_cached(font, alert_text, HEAD_BUTTON_FONT_SIZE)
      text_x = self.alert_notif_rect.x + (self.alert_notif_rect.width - text_size.x) // 2
      text_y = self.alert_notif_rect.y + (self.alert_notif_rect.height - text_size.y) // 2
      rl.draw_text_ex(font, alert_text, rl.Vector2(int(text_x), int(text_y)), HEAD_BUTTON_FONT_SIZE, 0, rl.WHITE)

    if self.update_available or self.alert_count > 0:
      version_text_width -= SPACING * 1.5

    version_right = self.header_rect.x + self.header_rect.width
    version_left = version_right - version_text_width

    description = self.params.get("UpdaterCurrentDescription") or ""

    desc_width = 0
    if description:
      desc_size = measure_text_cached(gui_app.font(FontWeight.NORMAL), description, DESC_FONT_SIZE)
      desc_width = desc_size.x
      desc_rect = rl.Rectangle(version_right - desc_width, self.header_rect.y, desc_width, self.header_rect.height)
      gui_label(desc_rect, description, DESC_FONT_SIZE, rl.WHITE, alignment=TextAlignment.RIGHT)

    spacing = BRAND_DESC_SPACING if description else 0
    room = version_right - desc_width - spacing - version_left
    # beside a long description that shares the row with the notifications, only the Z, or nothing
    brand_width = next((w for w in (self._brand.width, BRAND_Z_WIDTH) if w <= room), 0)
    brand_x = round(version_left + room - brand_width)
    # the bottom of the name's letters is on the description's baseline
    brand_y = round(self.header_rect.y + self.header_rect.height / 2 - 29)
    src, dst = (rl.Rectangle(x, y, brand_width, self._brand.height) for x, y in ((0, 0), (brand_x, brand_y)))
    rl.draw_texture_pro(self._brand, src, dst, rl.Vector2(0, 0), 0.0, rl.WHITE)

    # the model's short name shares the fixed-height header row, left of the brand; it elides
    # rather than overlap it
    if ui_state.home_model_name:
      model_right = brand_x - MODEL_GAP
      model_rect = rl.Rectangle(version_left, self.header_rect.y,
                                model_right - version_left, self.header_rect.height)
      if model_rect.width > 0:
        gui_label(model_rect, ui_state.home_model_name, MODEL_FONT_SIZE, MODEL_COLOR, alignment=TextAlignment.RIGHT)
