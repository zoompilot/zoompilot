"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import os

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

from openpilot.sunnypilot.zoomlink import drives, identity, outbox, view, zoomlinkd


@pytest.fixture
def roots(tmp_path, monkeypatch):
  monkeypatch.setenv("ZOOMLINK_ROOT", str(tmp_path / "zoomlink"))
  log_root = tmp_path / "realdata"
  log_root.mkdir()
  monkeypatch.setattr(drives.Paths, "log_root", staticmethod(lambda: str(log_root)))
  from openpilot.sunnypilot.zoomlink import drive_summary
  monkeypatch.setattr(drive_summary, "_idle_mtime", None)
  monkeypatch.setattr(drive_summary, "_loaded", {})
  return log_root


def segment(log_root, route, n, size=10, recording=False):
  d = log_root / f"{route}--{n}"
  d.mkdir()
  (d / drives.LOG_FILE).write_bytes(b"x" * size)
  if recording:
    (d / "rlog.lock").touch()


class FakeResponse:
  def __init__(self, status_code=200):
    self.status_code = status_code
    self.ok = status_code < 400

  def raise_for_status(self):
    if not self.ok:
      raise OSError(self.status_code)


class FakeApi:
  def __init__(self, status_code=200):
    self.status_code = status_code
    self.uploads: list[tuple[str, int]] = []
    self.reports: list[str] = []

  def upload(self, path, route, n):
    self.uploads.append((route, n))
    return FakeResponse(self.status_code)

  def report(self, kind, t, body):
    self.reports.append(kind)
    return FakeResponse(self.status_code)


def der():
  key = ec.generate_private_key(ec.SECP256R1()).public_key()
  return key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)


def test_support_name_is_stable_and_readable():
  k = der()
  name = identity.support_name(k)
  assert name == identity.support_name(k)
  a, b, noun = name.split()
  assert a != b
  assert a in identity._words("adjectives.txt") and b in identity._words("adjectives.txt")
  assert noun in identity._words("nouns.txt")


def test_word_lists_do_not_overlap():
  adjectives, nouns = identity._words("adjectives.txt"), identity._words("nouns.txt")
  assert len(set(adjectives)) == len(adjectives) and len(set(nouns)) == len(nouns)
  assert not set(adjectives) & set(nouns)


def test_report_never_raises(roots, monkeypatch):
  monkeypatch.setattr(outbox, "write", lambda *a: 1 / 0)
  outbox.report("race_probe", {"end": "done"})


def test_report_sent_then_deleted(roots):
  outbox.report("race_probe", {"end": "done"})
  (path,) = outbox.items()
  api = FakeApi()
  zoomlinkd.send_report(api, path)
  assert api.reports == ["race_probe"] and outbox.items() == []


def test_report_kept_on_server_error(roots):
  outbox.report("race_probe", {})
  (path,) = outbox.items()
  with pytest.raises(OSError):
    zoomlinkd.send_report(FakeApi(503), path)
  assert outbox.items() == [path]


def test_drive_list_newest_first_by_route_counter(roots):
  segment(roots, "0000000a--aaaaaaaaaa", 0)
  segment(roots, "0000000a--aaaaaaaaaa", 1, size=20)
  segment(roots, "0000000b--bbbbbbbbbb", 0, recording=True)
  segment(roots, "0000000c--cccccccccc", 0)
  os.utime(roots / "0000000c--cccccccccc--0", (1, 1))   # made before the clock was set: still the newest
  (roots / "not-a-segment").mkdir()
  got = drives.list_drives(2)
  assert [d.route for d in got] == ["0000000c--cccccccccc", "0000000b--bbbbbbbbbb"]
  assert drives.list_drives(10)[-1].segments == [0, 1]
  assert drives.size("0000000a--aaaaaaaaaa") == 30


def test_drive_uploads_segment_by_segment_then_moves_to_sent(roots):
  route = "0000000a--aaaaaaaaaa"
  for n in range(3):
    segment(roots, route, n)
  outbox.send_drive(route)
  assert outbox.drive_state(route)["state"] == "sending"
  api = FakeApi()
  path = outbox.drive_path(route)
  while zoomlinkd.send_drive_segment(api, path):
    pass
  assert api.uploads == [(route, 0), (route, 1), (route, 2)]
  # left in the outbox: the drive's report only
  assert [outbox.is_report(p) for p in outbox.items()] == [True] and outbox.drive_state(route)["state"] == "sent"
  assert view.rows()[0].state == "sent"


def test_drive_still_recording_waits(roots):
  route = "0000000a--aaaaaaaaaa"
  segment(roots, route, 0)
  segment(roots, route, 1, recording=True)
  outbox.send_drive(route)
  api = FakeApi()
  path = outbox.drive_path(route)
  while zoomlinkd.send_drive_segment(api, path):
    pass
  assert api.uploads == [(route, 0)]
  assert outbox.drive_state(route)["state"] == "sending"   # waits for segment 1 to finish
  (roots / f"{route}--1" / "rlog.lock").unlink()
  while zoomlinkd.send_drive_segment(api, path):
    pass
  assert api.uploads[-1] == (route, 1) and outbox.drive_state(route)["state"] == "sent"


def test_failed_upload_keeps_progress(roots):
  route = "0000000a--aaaaaaaaaa"
  segment(roots, route, 0)
  outbox.send_drive(route)
  with pytest.raises(OSError):
    zoomlinkd.send_drive_segment(FakeApi(500), outbox.drive_path(route))
  assert outbox.drive_state(route)["state"] == "sending"
  assert outbox.read(outbox.drive_path(route))["done"] == []


def test_drive_deleted_before_upload_is_dropped(roots):
  route = "0000000a--aaaaaaaaaa"
  segment(roots, route, 0)
  outbox.send_drive(route)
  (roots / f"{route}--0" / drives.LOG_FILE).unlink()
  assert not zoomlinkd.send_drive_segment(FakeApi(), outbox.drive_path(route))
  assert outbox.items() == [] and outbox.drive_state(route) is None


def test_send_twice_is_one_item(roots):
  segment(roots, "0000000a--aaaaaaaaaa", 0)
  outbox.send_drive("0000000a--aaaaaaaaaa")
  outbox.send_drive("0000000a--aaaaaaaaaa")
  assert len(outbox.items()) == 1 and view.sending() == 1
  assert outbox.picked() == ({"0000000a--aaaaaaaaaa"}, set())


def qlog(seg_dir, alerts):
  """A qlog of selfdriveState messages with these alertTypes, in order."""
  import zstandard
  from openpilot.cereal import messaging
  from openpilot.sunnypilot.zoomlink import drive_summary
  dat = b""
  for a in alerts:
    m = messaging.new_message("selfdriveState")
    m.selfdriveState.alertType = a
    dat += m.to_bytes()
  (seg_dir / drive_summary.QLOG).write_bytes(zstandard.ZstdCompressor().compress(dat))


def test_drive_summary_counts_each_alert_as_it_comes_on(roots):
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "0000002a--abcdef0123"
  segment(roots, route, 0)
  segment(roots, route, 1)
  qlog(roots / f"{route}--0", ["", "steerFault/immediateDisable", "steerFault/immediateDisable", "",
                                "steerSaturated/warning", "steerSaturated/warning", "dashcamMode/permanent"])
  # an alert still on across the segment boundary is one alert
  qlog(roots / f"{route}--1", ["dashcamMode/permanent", "steerSaturated/warning", "commIssue/softDisable", ""])
  (roots / f"{route}--1" / "bad").mkdir()
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  assert s["faults"] == {"steerFault": 1, "commIssue": 1} and s["alerts"] == {"steerSaturated": 2}
  assert drive_summary.text(s) == "2 faults, 2 alerts"
  assert not drive_summary.step(10)     # read once
  [row] = view.rows()
  assert row.issues == "2 faults, 2 alerts" and "2 faults" in view.tizi_title(row, row.start.date())


def test_drive_summary_waits_for_a_finished_drive_and_a_clean_one_says_nothing(roots):
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "0000002b--abcdef0123"
  segment(roots, route, 0, recording=True)
  qlog(roots / f"{route}--0", ["steerSaturated/warning"])
  assert not drive_summary.step(10)
  os.unlink(roots / f"{route}--0" / "rlog.lock")
  qlog(roots / f"{route}--0", ["", ""])
  assert drive_summary.step(10) and drive_summary.text(drive_summary.load(route)) == ""


def test_a_sent_drive_reports_its_faults(roots):
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "0000002c--abcdef0123"
  segment(roots, route, 0)
  qlog(roots / f"{route}--0", ["", "steerFault/immediateDisable"])
  drive_summary.step(10)
  outbox.send_drive(route)
  api = FakeApi()
  while zoomlinkd.send_drive_segment(api, outbox.drive_path(route)):
    pass
  [rep] = [p for p in outbox.items() if outbox.is_report(p)]
  body = outbox.read(rep)["body"]
  assert body["route"] == route and body["faults"] == {"steerFault": 1}
