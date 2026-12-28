"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

What drive_summary's features share: the drive state it measures as it reads the qlogs (Drive), and the feature
contract (Feature). A feature claims a drive from carParams, reads the services it names, hears each alert as it comes
on, adds its fields to the drive's summary, and queues its own report once the drive has finished.
"""
from openpilot.sunnypilot.zoomlink import outbox


class Drive:
  """The drive as drive_summary last read it: features read this instead of parsing the same messages again."""
  __slots__ = ("alert", "dist", "lat_active", "long_active", "pressed", "qlog", "torque", "v")

  def __init__(self):
    self.v = self.torque = self.dist = 0.   # dist: m driven so far
    self.pressed = self.long_active = self.lat_active = False
    self.qlog = ""     # the segment's qlog being read
    self.alert = ""    # selfdriveState.alertType: "<event>/<event type>", "" when none


class Feature:
  NAME = ""
  VERSION = 1                 # a rise reads again every drive it claims, while its qlogs are there
  BACKFILL = True             # False: drives summarized before the feature existed have nothing for it, and are not read again
  SERVICES: tuple = ()        # read on top of drive_summary's, once the feature has claimed the drive
  REPORT_KEYS: tuple = ()     # summary fields its report carries

  def __init__(self, drive: Drive):
    self.drive = drive
    self._last: dict[str, float] = {}

  def dt(self, at: float, limit: float, stream: str = "") -> float:
    """Seconds since the stream's sample before this one: 0. at the first, and across a gap longer than limit (a
    missing segment), which adds no time."""
    dt = at - self._last.get(stream, at)
    self._last[stream] = at
    return dt if 0 < dt <= limit else 0.

  @staticmethod
  def detect(cp) -> bool:
    return False

  def claim(self, cp) -> bool:
    """detect, for a drive being read: a feature that sets itself up from carParams does it here."""
    return self.detect(cp)

  def on_msg(self, e, at: float) -> None:
    pass

  def on_alert(self, name: str, fault: bool, at: float, mono: int, qlog: str) -> None:
    pass

  def summary(self) -> dict:
    return {}

  def report(self, s: dict, onroad) -> dict:
    """The report's own fields, on top of the route and REPORT_KEYS."""
    return {}

  def on_drive(self, route: str, s: dict, onroad=lambda: False) -> None:
    outbox.report(self.NAME, {"route": route, **{k: s[k] for k in self.REPORT_KEYS if k in s}, **self.report(s, onroad)})
