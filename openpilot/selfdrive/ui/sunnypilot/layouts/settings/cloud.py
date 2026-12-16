"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Settings > Cloud on the tizi (comma 3X): everything that leaves the device in one panel. Send a Drive (zoomlink),
sunnylink and Firehose open as pages inside it with a Back button, and the support name a user gives on Discord.
"""
import datetime

import raylib_nb as rl

from openpilot.selfdrive.ui.layouts.settings.firehose import FirehoseLayout
from openpilot.selfdrive.ui.sunnypilot.layouts.settings.sunnylink import SunnylinkLayout
from openpilot.sunnypilot.zoomlink import identity, outbox, view
from openpilot.system.ui.lib.application import FontWeight, gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.widgets.list_view import button_item, text_item
from openpilot.system.ui.widgets.network import NavButton
from openpilot.system.ui.widgets.scroller_tici import Scroller

HEADER_H = 130
TITLE_H = 100


class DrivesPage(Widget):
  """The drives on this device, newest first; SEND asks once, then zoomlinkd uploads it whenever it is online."""

  def __init__(self):
    super().__init__()
    self._scroller = Scroller([], line_separator=True, spacing=0)
    self._drives = view.DriveList()
    self._labels: dict[str, tuple[str, str]] = {}   # built once a second, read every frame

  def show_event(self):
    super().show_event()
    self._refresh(force=True)

  def _refresh(self, force: bool = False):
    if not self._drives.poll(force):
      return
    today = datetime.date.today()
    self._labels = {route: (view.tizi_title(r, today), tr(view.tizi_button(r))) for route, r in self._drives.rows.items()}
    if self._drives.changed:
      self._scroller._items.clear()
      for route in self._drives.rows:
        self._scroller.add_widget(button_item(lambda route=route: self._labels[route][0], lambda route=route: self._labels[route][1],
                                              callback=lambda route=route: self._confirm(route),
                                              enabled=lambda route=route: self._drives.is_new(route)))

  def _confirm(self, route: str):
    if not self._drives.is_new(route):
      return
    r = self._drives.rows[route]

    def done(result):
      if result == DialogResult.CONFIRM:
        outbox.send_drive(route)
        self._refresh(force=True)

    text = "<h1>" + tr("Send this drive to zoompilot?") + "</h1><p>" + view.confirm_text(r, datetime.date.today()) + "</p><p>" + \
           tr("Drive logs include your car's VIN and where you drove.") + "</p>"
    gui_app.push_widget(ConfirmDialog(text, tr("Send"), rich=True, callback=done))

  def _update_state(self):
    super()._update_state()
    self._refresh()

  def _render(self, rect: rl.Rectangle):
    if not self._drives.rows:
      rl.draw_text_ex(gui_app.font(FontWeight.NORMAL), tr("No drives on this device."), rl.Vector2(rect.x, rect.y + 20), 50, 0,
                      rl.Color(170, 170, 170, 255))
      return
    self._scroller.render(rect)


class CloudLayout(Widget):
  def __init__(self):
    super().__init__()
    self._pages: dict[str, tuple[str, Widget]] = {
      "drives": (tr("Send a Drive"), DrivesPage()),
      "sunnylink": ("", SunnylinkLayout()),
      "firehose": ("", FirehoseLayout()),
    }
    self._page: str | None = None
    self._back = NavButton(tr("Back"))
    self._back.set_click_callback(self.close_page)
    self._scroller = Scroller([
      button_item(tr("Send a Drive"), tr("SELECT"), callback=lambda: self.open_page("drives")),
      button_item(tr("sunnylink"), tr("OPEN"), callback=lambda: self.open_page("sunnylink")),
      button_item(tr("Firehose"), tr("OPEN"), callback=lambda: self.open_page("firehose")),
      text_item(tr("Support Name"), identity.name(), tr("Give this name on Discord when you ask for help.")),
    ], line_separator=True, spacing=0)

  def open_page(self, name: str):
    self.close_page()
    self._page = name
    self._pages[name][1].show_event()

  def close_page(self):
    if self._page is not None:
      self._pages[self._page][1].hide_event()
      self._page = None

  def hide_event(self):
    # settings closed or another panel picked: the next visit starts at the list. Not on show_event, which comes
    # after the home screen's Firehose prompt has opened its page (SettingsLayoutSP.set_current_panel)
    self.close_page()
    super().hide_event()

  def _render(self, rect: rl.Rectangle):
    if self._page is None:
      self._scroller.render(rect)
      return
    title, page = self._pages[self._page]
    self._back.render(rl.Rectangle(rect.x, rect.y, 400, 100))
    y = rect.y + HEADER_H
    if title:
      rl.draw_text_ex(gui_app.font(FontWeight.BOLD), title, rl.Vector2(rect.x, y), 70, 0, rl.WHITE)
      y += TITLE_H
    page.render(rl.Rectangle(rect.x, y, rect.width, rect.y + rect.height - y))
