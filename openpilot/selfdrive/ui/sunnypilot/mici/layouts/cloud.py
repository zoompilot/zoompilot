"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Settings > cloud on the mici (comma 4): send a drive (zoomlink), sunnylink and firehose in one place, and the support
name a user gives on Discord. The drive list and send page draw sunnypilot/zoomlink/view.py, as the tizi does.
"""
import datetime
import time

from openpilot.selfdrive.ui.mici.widgets.button import BigButton, GreyBigButton
from openpilot.selfdrive.ui.mici.widgets.dialog import BigConfirmationCircleButton
from openpilot.sunnypilot.zoomlink import identity, outbox, view
from openpilot.system.ui.lib.application import gui_app
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.widgets import Widget
from openpilot.system.ui.widgets.scroller import NavScroller

class SendDrivePageMici(NavScroller):
  def __init__(self, row: view.Row, back_to: Widget):
    super().__init__()
    today = datetime.date.today()

    def send():
      outbox.send_drive(row.route)
      gui_app.pop_widgets_to(back_to)

    self._scroller.add_widgets([
      GreyBigButton(row.clock(), f"{row.day(today)}\n{row.minutes} min, {view.megabytes(row)} MB"),
      GreyBigButton("", tr("includes your VIN\nand where you drove")),
      BigConfirmationCircleButton(tr("send\ndrive"), gui_app.texture("icons_mici/setup/driver_monitoring/dm_check.png", 64, 64), send),
    ])


class DrivesLayoutMici(NavScroller):
  def __init__(self):
    super().__init__()
    self._drives = view.DriveList()
    self._cards: dict[str, BigButton] = {}
    self._empty = GreyBigButton(tr("no drives"), tr("nothing recorded yet"))

  def show_event(self):
    super().show_event()
    self._refresh(force=True)

  def _refresh(self, force: bool = False):
    if not self._drives.poll(force):
      return
    if self._drives.changed or force:
      self._cards = {}
      for route in self._drives.rows:
        card = BigButton("", "")
        card.set_click_callback(lambda route=route: self._open(route))
        card.set_enabled(lambda route=route: self._drives.is_new(route))
        self._cards[route] = card
      self._scroller._items.clear()
      self._scroller.add_widgets(list(self._cards.values()) or [self._empty])
    today = datetime.date.today()
    for route, card in self._cards.items():
      r = self._drives.rows[route]
      card.set_text(r.clock())
      card.set_value(view.mici_subtitle(r, today))

  def _open(self, route: str):
    if self._drives.is_new(route):
      gui_app.push_widget(SendDrivePageMici(self._drives.rows[route], self))

  def _update_state(self):
    super()._update_state()
    self._refresh()


class CloudLayoutMici(NavScroller):
  def __init__(self, sunnylink_btn: Widget, firehose_btn: Widget | None):
    super().__init__()
    drives = DrivesLayoutMici()
    self._send_btn = BigButton(tr("send a drive"), "")
    self._send_btn.set_click_callback(lambda: gui_app.push_widget(drives))
    self._refreshed = -view.REFRESH_S
    buttons = [self._send_btn, sunnylink_btn, firehose_btn, GreyBigButton(tr("support name"), identity.name())]
    self._scroller.add_widgets([b for b in buttons if b is not None])

  def _update_state(self):
    super()._update_state()
    if time.monotonic() - self._refreshed > view.REFRESH_S:
      self._refreshed = time.monotonic()
      n = view.sending()
      self._send_btn.set_value(tr("{} sending").format(n) if n else "")
