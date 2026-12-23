"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Developer > EPS Firmware on the comma 3X: the comma 4's page (mici/layouts/eps_flash.py) on the big screen. Both show what
eps_flash/view.py decides and share the poll, the commands and the offroad hold (eps_flash_page.py); only the drawing
differs. Here it is comma's settings list, with what to do next always open under the row, and comma's updater screens
(system/ui/tici_updater.py) while something runs and after it ended.

The page is a sub-panel of Developer, drawn inside the settings panel and not pushed on the navigation stack, so it
is open between its show_event and hide_event. Settings passes hide_event down when it closes or changes panel. The
big UI draws only the top of the stack, so a dialog over settings stops the page drawing; the hold does not depend
on it. If a hide_event is ever missed, the hold still ends once the page has not been drawn for LOST_S with nothing
over settings.

Opened parked with the engine running it takes the device offroad, as on the comma 4: MainLayout does not go home then
(system/eps_flash/page.py offroad_page_holds).
"""
import html
import time
from collections.abc import Callable

import raylib_nb as rl

from openpilot.selfdrive.ui.sunnypilot.eps_flash_page import EpsFlashController, PageController
from openpilot.sunnypilot.system.eps_flash import view
from openpilot.system.ui.lib.application import FONT_SCALE, FontWeight, gui_app, MousePos
from openpilot.system.ui.lib.multilang import tr
from openpilot.system.ui.tici_updater import (BODY_FONT_SIZE, BUTTON_HEIGHT as UPDATER_BUTTON_H, MARGIN, PROGRESS_BAR_HEIGHT, PROGRESS_BG_COLOR,
                                               PROGRESS_COLOR, TITLE_FONT_SIZE)
from openpilot.system.ui.widgets import DialogResult, Widget
from openpilot.system.ui.widgets.button import Button, ButtonStyle
from openpilot.system.ui.widgets.confirm_dialog import ConfirmDialog
from openpilot.system.ui.widgets.html_render import HtmlModal
from openpilot.system.ui.widgets.label import gui_label, UnifiedLabel
from openpilot.system.ui.widgets.list_view import ButtonAction, ITEM_PADDING, ListItem, text_item
from openpilot.system.ui.widgets.network import NavButton
from openpilot.system.ui.widgets.scroller_tici import Scroller

LOST_S = 2.0            # not drawn this long with nothing over settings: a missed hide_event

SUB_COLOR = rl.Color(255, 255, 255, int(255 * 0.9 * 0.65))


def cap(text: str) -> str:
  """view.py writes card titles and button names in lower case (the mici's style); the big UI capitalises them."""
  return text[:1].upper() + text[1:]


def log_html(st: dict | None) -> str:
  """The last operation as the mici log page has it: how it ended, every step, what happened, where the file is."""
  e = html.escape
  c = view.log_card(st)
  out = [f"<h2>{e(cap(c.title))}</h2>"]
  out += [f"<p>{e(t)}</p>" for t in (c.sub, c.detail) if t]
  rows = view.steps_all(st)
  if rows:
    out.append(f"<h3>{e(tr('Steps'))}</h3>")
    out += [f"<p>{e(label)}{': ' + e(mark) if mark else ''}</p>" for label, mark, _ in rows]
  lines = view.log_lines(st)
  if lines:
    out.append(f"<h3>{e(tr('What happened'))}</h3>")
    out += [f"<p>{e(t)}</p>" for t in lines]
  if (st or {}).get("log"):
    out.append(f"<p>{e(tr('Full log saved on the comma, in eps_flash/logs.'))}</p>")
  return "".join(out)


class SubPanelPage(Widget):
  """A Developer sub-panel that holds the device offroad while it is open (see the module docstring): the open
  tracking the hold asks, and the back button. A page sets _ctl (given _in_view) and starts its _render with _begin."""

  _ctl: PageController

  def __init__(self, back_callback: Callable[[], None]):
    super().__init__()
    self._open = False
    self._drawn = 0.0
    self._base: object = None
    self._back = NavButton(tr("Back"))
    self._back.set_click_callback(back_callback)

  # ---- open between show_event and hide_event; the controller's tick asks
  def show_event(self):
    super().show_event()
    self._open = True
    self._drawn = time.monotonic()
    self._base = gui_app.get_active_widget()
    self._ctl.open()

  def hide_event(self):
    super().hide_event()
    self._open = False
    self._ctl.hold(False)

  def _in_view(self) -> bool:
    if not self._open:
      return False
    now = time.monotonic()
    if gui_app.get_active_widget() is not self._base:
      # a dialog over settings: the page is not drawn but still open. Counted from when the dialog goes, or the
      # tick (which runs before the frame's render) would find the page lost on the frame the dialog pops
      self._drawn = now
    return now - self._drawn <= LOST_S

  # ---- drawing
  def _begin(self, rect: rl.Rectangle) -> float:
    """The start of a frame: the hold, the back button; returns where the page starts."""
    self._drawn = time.monotonic()
    if self._open and not self._ctl.holding:
      self._ctl.hold(True)        # drawn again after the fallback ended the hold
    self._back.set_position(rect.x, rect.y + 20)
    self._back.render()
    return rect.y + self._back.rect.height + 60

class OpenItem(ListItem):
  """A row of comma's settings list whose description is always open: it is what to do next, and it changes by itself."""

  def _handle_mouse_release(self, mouse_pos: MousePos):
    pass

  def _set_description_visible(self, visible: bool):
    pass

  def _update_state(self):
    self.description_visible = bool(self.description)
    super()._update_state()
    self._rect.height = self.get_item_height(self._font, int(self._rect.width - ITEM_PADDING * 2))


class JobScreen(Widget):
  """Over everything while the EPS is being worked on, and after it until the driver has read how it ended: comma's updater
  screens, with the one line that matters under the title."""

  def __init__(self, page: "EpsFlashLayout"):
    super().__init__()
    self._page = page
    self.set_rect(rl.Rectangle(0, 0, gui_app.width, gui_app.height))
    self._line = UnifiedLabel("", BODY_FONT_SIZE, text_color=SUB_COLOR)
    self._body = UnifiedLabel("", BODY_FONT_SIZE, line_height=1 / 0.9)
    self._stop = self._child(Button(tr("Stop"), lambda: page.act("stop")))
    self._back = self._child(Button(tr("Back"), page.leave_end))
    self._go = self._child(Button("", self._on_go, button_style=ButtonStyle.PRIMARY))

  def _on_go(self):
    p = self._page.prompt
    if p is not None and p.action is not None:
      self._page.act(p.action)

  def _update_state(self):
    super()._update_state()
    self._page.refresh()

  def _render(self, rect: rl.Rectangle):
    if self._page.going is not None:
      self._draw_progress(rect, self._page.going)
    elif self._page.prompt is not None:
      self._draw_prompt(rect, self._page.prompt)

  def _draw_progress(self, rect: rl.Rectangle, p: view.Progress):
    x, w = rect.x + MARGIN + 100, rect.width - MARGIN * 2 - 200
    gui_label(rl.Rectangle(x, rect.y + 330, w, 100), tr(cap(p.title)), 90, font_weight=FontWeight.SEMI_BOLD)
    bar = rl.Rectangle(x, rect.y + 530, w, PROGRESS_BAR_HEIGHT)
    rl.draw_rectangle_rounded(bar, 0.5, 10, PROGRESS_BG_COLOR)
    if p.bar:
      rl.draw_rectangle_rounded(rl.Rectangle(bar.x, bar.y, bar.width * min(p.bar, 1.0), bar.height), 0.5, 10, PROGRESS_COLOR)
    self._line.set_text(p.text)
    self._line.render(rl.Rectangle(x, rect.y + 650, w, 200))
    if self._page.stoppable:
      self._stop.render(rl.Rectangle(x, rect.y + rect.height - MARGIN - UPDATER_BUTTON_H, 400, UPDATER_BUTTON_H))

  def _draw_prompt(self, rect: rl.Rectangle, p: view.Prompt):
    x, w, y = rect.x + MARGIN + 50, rect.width - MARGIN * 2 - 100, rect.y + 250
    gui_label(rl.Rectangle(x, y, w, TITLE_FONT_SIZE * FONT_SCALE), tr(p.title), TITLE_FONT_SIZE, font_weight=FontWeight.BOLD)
    self._body.set_text(p.text)
    self._body.render(rl.Rectangle(x, y + TITLE_FONT_SIZE * FONT_SCALE + 75, w, BODY_FONT_SIZE * FONT_SCALE * 4))
    if not p.leave:
      return
    width, by = (rect.width - MARGIN * 3) // 2, rect.y + rect.height - MARGIN - UPDATER_BUTTON_H
    self._back.render(rl.Rectangle(rect.x + MARGIN, by, width, UPDATER_BUTTON_H))
    if p.action is not None:
      self._go.set_text(p.label)
      self._go.render(rl.Rectangle(rect.x + MARGIN * 2 + width, by, width, UPDATER_BUTTON_H))


class EpsFlashLayout(SubPanelPage):
  def __init__(self, back_callback: Callable[[], None], status_source: Callable[[], dict | None] | None = None,
               send: Callable[[dict], None] | None = None):
    super().__init__(back_callback)
    self._ctl = EpsFlashController(self._in_view, status_source, send, close=back_callback)
    self.rows = view.rows(None)
    self.going: view.Progress | None = None
    self.prompt: view.Prompt | None = None
    self.stoppable = False
    self._job = JobScreen(self)

    def row(title: str, label: Callable[[], str], value: Callable[[], str], on: Callable[[], bool], act: Callable[[], None],
            text: Callable[[], str] | None = None):
      button = ButtonAction(label, enabled=on)
      button.set_value(value)
      return OpenItem(title, description=text, callback=act, action_item=button)

    self.firmware = row(tr("EPS Firmware"), lambda: tr(self.rows.label.upper()), lambda: tr(self.rows.available), lambda: self.rows.enabled,
                        lambda: self.act(self.rows.action), lambda: tr(self.rows.text))
    self.restore = row(tr("Restore Stock"), lambda: tr("RESTORE"), lambda: tr("backup saved"), lambda: bool(self.rows.restore),
                       lambda: self.act("restore_stock"))
    self.restore.set_visible(lambda: self.rows.restore is not None)
    self.backup = text_item(tr("Backup"), lambda: ", ".join((tr("saved"), tr(view.NOTE_BACKUP[1]))))
    self.backup.set_visible(lambda: view.note(self._ctl.status))
    self.log = row(tr("Last Operation"), lambda: tr("LOG"), lambda: view.op_line(self._ctl.status), lambda: True, lambda: self.act("log"))
    self.log.set_visible(lambda: bool((self._ctl.status or {}).get("log")))
    self._list = Scroller([text_item(tr("Installed"), lambda: tr(self.rows.installed)), self.firmware, self.restore, self.backup, self.log],
                          line_separator=True, spacing=0)
    self._apply()

  # ---- actions
  def act(self, a: str | None):
    if a == "log":
      gui_app.push_widget(HtmlModal(text=log_html(self._ctl.status)))
    elif a is not None:
      self._ctl.act(a, self._ask)

  def _ask(self, a: str, then: Callable[[], None]):
    def done(result):
      # a dialog left up past the screen timeout outlives the page: nothing is sent from a closed page
      if result == DialogResult.CONFIRM and self._open:
        then()
    st = self._ctl.status
    dialog = ConfirmDialog(view.confirm(a, st), cap(view.TITLES[a]), callback=done)
    if view.risky(a, st):
      dialog._confirm_button.set_button_style(ButtonStyle.DANGER)
    gui_app.push_widget(dialog)

  def leave_end(self):
    self._ctl.leave()
    self._apply()

  # ---- the status
  def refresh(self):
    if self._ctl.poll():
      self._apply()

  def _apply(self):
    st = self._ctl.status
    self.rows = view.rows(st, self._ctl.stale())
    self.going = self._ctl.progress()
    self.prompt = None if self.going is not None or self._ctl.stale() else view.prompt(st)
    self.stoppable = ("stop", True) in view.buttons(st)
    want, there = self._open and (self.going is not None or self.prompt is not None), gui_app.widget_in_stack(self._job)
    if want and not there:
      gui_app.push_widget(self._job)
    elif there and not want:
      self._drop_job()

  def _drop_job(self):
    """The job screen goes, and with it a dialog over it, whose question is over too."""
    if gui_app.widget_in_stack(self._job) and self._base is not None:
      gui_app.pop_widgets_to(self._base, instant=True)

  def hide_event(self):
    super().hide_event()
    self._drop_job()

  def _update_state(self):
    super()._update_state()
    self.refresh()

  def _render(self, rect: rl.Rectangle):
    y = self._begin(rect) - 20
    self._list.render(rl.Rectangle(rect.x, y, rect.width, rect.y + rect.height - y))
