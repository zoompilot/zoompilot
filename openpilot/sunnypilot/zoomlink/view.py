"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What the "send a drive" pages show, without any UI: one row per drive on the device, newest first, and whether it
was picked. The tizi and mici pages only draw these, through one DriveList each.
"""
import datetime
import time
from dataclasses import dataclass

from openpilot.sunnypilot.zoomlink import drive_summary, drives, outbox

MAX_ROWS = 60
REFRESH_S = 1.0


@dataclass
class Row:
  route: str
  start: datetime.datetime
  minutes: int
  state: str        # "new", "sending" or "sent"
  pct: int          # of segments sent, while sending
  issues: str = ""  # "2 faults, 5 alerts", empty when clean or not read yet

  def day(self, today: datetime.date) -> str:
    d = self.start.date()
    if d == today:
      return "today"
    if d == today - datetime.timedelta(days=1):
      return "yesterday"
    return self.start.strftime("%b %-d").lower()

  def clock(self) -> str:
    return self.start.strftime("%-I:%M %p").lower()


def rows(log_root: str | None = None) -> list[Row]:
  sending, sent = outbox.picked()
  out = []
  for d in drives.list_drives(MAX_ROWS, log_root):
    state, pct = "new", 0
    if d.route in sending:
      state = "sending"
      item = outbox.read(outbox.drive_path(d.route)) or {}
      pct = int(100 * len(item.get("done", [])) / max(1, item.get("total") or len(d.segments)))
    elif d.route in sent:
      state = "sent"
    out.append(Row(d.route, datetime.datetime.fromtimestamp(d.start), len(d.segments), state, pct,
                   drive_summary.text(drive_summary.load(d.route))))
  return out


def sending() -> int:
  return len(outbox.picked()[0])


class DriveList:
  """The rows, read at most once a second while a page is open. After a read, `changed` says whether the set of
  drives changed, so a page rebuilds its widgets only then and just relabels them otherwise."""

  def __init__(self):
    self.rows: dict[str, Row] = {}
    self.changed = False
    self._t = -REFRESH_S

  def poll(self, force: bool = False) -> bool:
    """True when it read the drives again."""
    if not force and time.monotonic() - self._t < REFRESH_S:
      return False
    self._t = time.monotonic()
    old = list(self.rows)
    self.rows = {r.route: r for r in rows()}
    self.changed = list(self.rows) != old
    return True

  def is_new(self, route: str) -> bool:
    r = self.rows.get(route)
    return r is not None and r.state == "new"


# mici: the card's subtitle
def mici_subtitle(r: Row, today: datetime.date) -> str:
  if r.state == "sending":
    return f"sending {r.pct}%"
  if r.state == "sent":
    return f"{r.day(today)}, sent"
  return f"{r.day(today)}, {r.minutes} min" + (f"\n{r.issues}" if r.issues else "")


# tizi: the row's title and button
def tizi_title(r: Row, today: datetime.date) -> str:
  return f"{r.day(today).capitalize()} {r.start.strftime('%-I:%M %p')}, {r.minutes} min" + (f", {r.issues}" if r.issues else "")


def tizi_button(r: Row) -> str:
  return {"sending": f"{r.pct}%", "sent": "SENT"}.get(r.state, "SEND")


def megabytes(r: Row) -> int:
  """Read when a drive is opened to send, not for the list: it stats every segment."""
  return round(drives.size(r.route) / 1e6)


def confirm_text(r: Row, today: datetime.date) -> str:
  return f"{r.day(today)} {r.clock()}, {r.minutes} min, {megabytes(r)} MB"
