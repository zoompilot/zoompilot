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
  assert row.issues == "2 faults, 2 alerts" and "2 faults" in view.tizi_title(row)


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


def reports(kind=None) -> list:
  return [r for r in (outbox.read(p) for p in outbox.items() if outbox.is_report(p)) if kind in (None, r["kind"])]


def write_qlog(seg_dir, msgs, name=None):
  """[(logMonoTime, message)] as a zstd log in seg_dir (the qlog unless name says otherwise)."""
  import zstandard
  from openpilot.sunnypilot.zoomlink import drive_summary
  dat = b""
  for t, m in msgs:
    m.logMonoTime = t
    dat += m.to_bytes()
  (seg_dir / (name or drive_summary.QLOG)).write_bytes(zstandard.ZstdCompressor().compress(dat))


def race_qlog(seg_dir, t0, race=True, seconds=10, v=20., brand="mazda", cruise=lambda i: (False, False, False)):
  """carParams, then seconds of carState at 10 Hz at v m/s with longitudinal active for the second half, and an
  accFaulted at 8 s. cruise(i): (cruise enabled, cruise available, a pedal pressed) at sample i."""
  from opendbc.car.mazda.values import MazdaSafetyFlags
  from openpilot.cereal import messaging
  msgs = []
  m = messaging.new_message("carParams")
  m.carParams.brand = brand
  m.carParams.init("safetyConfigs", 1)
  m.carParams.safetyConfigs[0].safetyModel = "mazda"
  m.carParams.safetyConfigs[0].safetyParam = int(MazdaSafetyFlags.RADAR_RACE) if race else 0
  msgs.append((t0, m))
  for i in range(seconds * 10):
    t = t0 + i * 100_000_000
    cs = messaging.new_message("carState")
    cs.carState.vEgo = v
    cs.carState.cruiseState.enabled, cs.carState.cruiseState.available, cs.carState.brakePressed = cruise(i)
    cc = messaging.new_message("carControl")
    cc.carControl.longActive = i >= seconds * 5
    sd = messaging.new_message("selfdriveState")
    sd.selfdriveState.alertType = "accFaulted/immediateDisable" if i == 80 else ""
    msgs += [(t, cc), (t, cs), (t, sd)]
  write_qlog(seg_dir, msgs)


def test_a_race_drive_reports_its_distance_and_faults_on_its_own(roots):
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "0000002d--abcdef0123"
  segment(roots, route, 0)
  segment(roots, route, 1)
  race_qlog(roots / f"{route}--0", 10**12)
  race_qlog(roots / f"{route}--1", 10**12 + 60 * 10**9)   # a gap between segments adds nothing
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  assert s["race"] and s["faults"] == {"accFaulted": 2}
  assert s["m"] == 2 * 198 and s["long_m"] == 2 * 100   # 9.9 s and 5 s at 20 m/s per segment
  assert s["fault_times"] == [["accFaulted", 8.0], ["accFaulted", 68.0]]
  [rep] = reports("race")
  assert rep["body"]["route"] == route and rep["body"]["long_m"] == 2 * 100
  assert rep["body"]["race_faults"] == 2
  assert not drive_summary.step(10)


def drop_rlog(seg_dir, t0, drop_at, fcw=0, button=False, holds_per_s=50, until=None):
  """2 s of the bus and the panda's telemetry either side of cruise's availability falling at drop_at s: the radar's
  CRZ_CTRL with this FCW_ALARM from there on, MRCC's main button held for the 0.1 s before it. until: cut off there."""
  from openpilot.cereal import messaging
  from openpilot.sunnypilot.system.race_probe import telemetry
  from openpilot.sunnypilot.zoomlink import race_snapshot
  msgs = []
  for i in range(-100, 100):
    s = drop_at + i * 0.02
    if until is not None and s > until:
      break
    m = messaging.new_message("can", 2)
    pressed = button and -5 <= i < 0
    frames = [(race_snapshot.CRZ_CTRL, bytes([0, 0, 2 if i < 0 else 0, 0, 0, 0, fcw if i >= 0 else 0, 0])),
              (race_snapshot.CRZ_BTNS, bytes([0, 0x61 if pressed else 0x01, 0xFF, 0, 0, 0, 0, 0]))]
    for c, (addr, dat) in zip(m.can, frames, strict=True):
      c.src, c.address, c.dat = 0, addr, dat
    raw = messaging.new_message(None)
    holds = round((i + 100) * 0.02 * holds_per_s)
    raw.customReservedRawData0 = telemetry.MAGIC + telemetry.BASE.pack(0, 0, holds, *([0] * 16), 0, 0, 0, 0)
    t = t0 + round(s * 1e9)
    msgs += [(t, m), (t, raw)]
  write_qlog(seg_dir, msgs, name=drives.LOG_FILE)


def radar_drop(i):
  """The radar's at 2.0 s: available goes first, back at 3.5 s, no pedal. The driver's at 6.0 s: a brake, available falling after it."""
  if i < 20:
    return True, True, False
  if i < 40:
    return i < 23, i >= 35, False
  if i < 60:
    return True, True, False
  return False, i < 62, 60 <= i < 65


def test_the_radar_ending_cruise_counts_as_a_race_fault(roots):
  # Route ff7df7d6f9c3403b/00000043: cruise still on, the radar drops CRZ_AVAILABLE with FCW_ALARM 6, no pedal, the panda
  # holding the bus every cycle.
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000030--abcdef0123"
  segment(roots, route, 0)
  race_qlog(roots / f"{route}--0", 10**12, cruise=radar_drop)
  drop_rlog(roots / f"{route}--0", 10**12, 1.95, fcw=6)   # the qlog's carState shows it up to 0.1 s late
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  assert s["radar_ended"] == 1 and s["faults"] == {"accFaulted": 1} and "cruise_drops_unread" not in s
  assert drive_summary.text(s) == "2 faults"
  [rep] = reports("race")
  body = rep["body"]
  assert body["race_faults"] == 2 and body["radar_ended"] == 1
  assert body["faults"] == {"accFaulted": 1, "radarEndedCruise": 1}
  assert body["fault_times"] == [["radarEndedCruise", 2.0], ["accFaulted", 8.0]]
  [snap] = [n for n in body["snapshots"] if n["cause"] == "radarEndedCruise"]
  assert snap["t"] == 2.0 and snap["holds_1s"] == 50 and snap["fcw_6"] and not snap["main_button"]


@pytest.mark.parametrize("rlog", [{"button": True}, {}, {"until": 1.0}, None])
def test_a_cruise_drop_the_radar_did_not_make_is_no_race_fault(roots, rlog):
  # MRCC's main button drops CRZ_AVAILABLE as the radar does, without FCW_ALARM 6 (route 746d/00000150). Nor is one
  # without the alarm or the button, and one the rlog doesn't show is counted apart.
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000031--abcdef0123"
  segment(roots, route, 0)
  race_qlog(roots / f"{route}--0", 10**12, cruise=radar_drop)
  rlog_file = roots / f"{route}--0" / drives.LOG_FILE
  if rlog is None:
    rlog_file.unlink(missing_ok=True)
  else:
    drop_rlog(roots / f"{route}--0", 10**12, 1.95, **rlog)
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  unread = rlog is None or "until" in rlog
  assert "radar_ended" not in s and s.get("cruise_drops_unread", 0) == unread
  assert drive_summary.text(s) == "1 fault"
  [rep] = reports("race")
  assert rep["body"]["race_faults"] == 1 and rep["body"]["faults"] == {"accFaulted": 1}
  assert rep["body"].get("cruise_drops_unread", 0) == unread


@pytest.fixture
def mazda_features(monkeypatch):
  """Only the features a Mazda claims: lane_turn claims every car, so with it no drive goes unclaimed."""
  from openpilot.sunnypilot.zoomlink import drive_summary
  monkeypatch.setattr(drive_summary, "FEATURES", tuple(F for F in drive_summary.FEATURES if F.NAME != "lane_turn"))


def test_a_drive_without_the_race_queues_nothing_and_old_summaries_are_read_again(roots, mazda_features):
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "0000002e--abcdef0123"
  segment(roots, route, 0)
  race_qlog(roots / f"{route}--0", 10**12, race=False, brand="toyota")
  outbox.write(drive_summary.path(route), {"faults": {}, "alerts": {}, "segments": 1})   # from before "race"
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  assert s["race"] is False and "m" not in s and "fault_times" not in s
  assert not [p for p in outbox.items() if outbox.is_report(p)]


def test_a_race_fault_snapshot_reads_the_rlog_around_it(roots, monkeypatch):
  """A stale echo behind a cycle where only lower IDs came between the radar's 0x21B and 0xFD (train into the burst),
  the panda's telemetry and the lost cause."""
  import zstandard
  from openpilot.cereal import messaging
  from openpilot.sunnypilot.system.race_probe import telemetry
  from openpilot.sunnypilot.zoomlink import drive_summary, logstream, race_snapshot
  route = "0000002f--abcdef0123"
  segment(roots, route, 0)
  seg = roots / f"{route}--0"
  t0 = 10**12
  race_qlog(seg, t0)
  fault = t0 + 8 * 10**9
  crz_info = bytes([0, 0, 0, 0, 0x02, 0, 0, 0])   # accel -4, ACC_ACTIVE

  def echo_dat(e):
    return bytes([0, 0, 0, round((e + 4) / race_snapshot.ECHO_SCALE), 0, 0, 0, 0])

  msgs = []
  for i in range(-60, 20):          # 50 Hz cycles from 1.2 s before the fault
    t = fault + i * 20_000_000
    m = messaging.new_message("can", 6)
    frames = [(0, 0x21B, crz_info), (128, 0x21B, crz_info), (0, 0x78, b"\0" * 8), (0, 0xFD, b"\0" * 8),
              (0, 0x21F, echo_dat(-4. if i < 0 else 1.)), (0, 0x300, b"\0" * 8)]
    for c, (src, addr, dat) in zip(m.can, frames, strict=True):
      c.src, c.address, c.dat = src, addr, dat
    sp = messaging.new_message("carStateSP")
    sp.carStateSP.zoompilot.raceLost = "frozen" if i >= 0 else "none"
    raw = messaging.new_message(None)
    base = telemetry.MAGIC + telemetry.BASE.pack(*([i + 60] * 19), 0, 0, 0, 0)
    # the first 60 from a firmware from before most of it, the rest with the newest byte, the bus open behind 0xFD
    more = b"\0" * sum(part.size for part, _ in telemetry.PARTS[1:-2]) + telemetry.OPEN.pack(0x80 | 7)
    raw.customReservedRawData0 = base if i < 0 else base + more
    msgs += [(t, m), (t, sp), (t, raw)]
  dat = b""
  for t, m in msgs:
    m.logMonoTime = t
    dat += m.to_bytes()
  (seg / drives.LOG_FILE).write_bytes(zstandard.ZstdCompressor().compress(dat))
  monkeypatch.setattr(logstream, "CHUNK", 1000)   # message boundaries across chunks
  assert drive_summary.step(10)
  [rep] = reports("race")
  [snap] = rep["body"]["snapshots"]
  assert snap["t"] == 8.0 and snap["cause"] == "frozen"
  assert snap["echo"] == {"ours": 60, "radar": 0, "stale": 20} and snap["first_stale"] == 0.0
  assert snap["order"] == {"higher": 0, "lower": 20}
  assert len(snap["rct"]["t"]) == 80 and snap["rct"]["cal_state"][0] is None
  assert snap["rct"]["bus_open"] == [None] * 60 + [0x80 | 7] * 20
  assert "_race_faults" not in drive_summary.load(route)


def test_every_param_zoomlink_reads_exists():
  """A key Params does not know raises UnknownKeyName, which kills the daemon at its first read."""
  import re
  from openpilot.common.params import Params
  params = Params()
  here = os.path.dirname(os.path.dirname(__file__))
  for name in os.listdir(here):
    if name.endswith(".py"):
      with open(os.path.join(here, name)) as f:
        for key in re.findall(r"params\.get(?:_bool)?\(\s*\"(\w+)\"", f.read()):
          params.check_key(key)


def test_an_angle_eps_drive_reports_its_steering_miles_and_faults(roots):
  """A steer fault takes the EPS cause carStateSP showed just before it (lateral drops it as the fault comes on);
  the silent self-clearing one counts too."""
  from opendbc.car.mazda.values import MazdaFlags
  from openpilot.cereal import messaging
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000030--abcdef0123"
  segment(roots, route, 0)
  t0 = 10**12
  m = messaging.new_message("carParams")
  m.carParams.brand = "mazda"
  m.carParams.flags = int(MazdaFlags.ANGLE_EPS)
  msgs = [(t0, m)]
  for i in range(100):               # 10 s at 10 Hz, 20 m/s, steering for the last 5 s
    t = t0 + i * 100_000_000
    cc = messaging.new_message("carControl")
    cc.carControl.latActive = i >= 50
    cs = messaging.new_message("carState")
    cs.carState.vEgo = 20.
    sp = messaging.new_message("carStateSP")
    eps = sp.carStateSP.zoompilot.angleEps
    eps.cause = "callGap" if 60 <= i < 70 else "none"
    eps.feedbackCause = "stateFault" if 60 <= i < 75 else "none"
    eps.epsReason = 7 if 60 <= i < 75 else 0
    eps.firmwareBuild, eps.firmwareCalId = 5, 0x1234
    sd = messaging.new_message("selfdriveState")
    sd.selfdriveState.alertType = {70: "steerTempUnavailable/softDisable", 90: "steerTempUnavailableSilent/warning",
                                   91: "steerTempUnavailableSilent/warning"}.get(i, "")
    msgs += [(t, cc), (t, cs), (t, sp), (t, sd)]
  write_qlog(roots / f"{route}--0", msgs)
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  assert s["angle"] and not s["race"] and s["m"] == 198 and s["lat_m"] == 100
  assert s["angle_faults"] == [["steerTempUnavailable", 7.0, "fault", "callGap", "stateFault", 7, False],
                               ["steerTempUnavailableSilent", 9.0, "warning", "none", "none", 0, False]]
  [rep] = reports("angle")
  assert rep["body"]["eps_firmware"] == "5/4660" and rep["body"]["lat_m"] == 100
  # a build without the THETA trim
  assert s["trim_deg"] is None and s["trim_max_deg"] is None and s["trim_converge_s"] is None


def test_an_angle_drive_reports_the_theta_trim(roots):
  """V5.2 (0x14): learning from 2 s, the trim ramps up, overshoots past 0.6 deg and settles at 0.5 at 4.5 s: 2.5 s of
  learning to converge. Unlearned samples before the first LEARN and after the last count for nothing but the value."""
  from opendbc.car.mazda.values import MazdaFlags
  from openpilot.cereal import messaging
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000036--abcdef0123"
  segment(roots, route, 0)
  t0 = 10**12
  m = messaging.new_message("carParams")
  m.carParams.brand = "mazda"
  m.carParams.flags = int(MazdaFlags.ANGLE_EPS)
  msgs = [(t0, m)]
  for i in range(100):
    t = t0 + i * 100_000_000
    cs = messaging.new_message("carState")
    cs.carState.vEgo = 20.
    sp = messaging.new_message("carStateSP")
    eps = sp.carStateSP.zoompilot.angleEps
    eps.firmwareBuild, eps.firmwareCalId = 0x14, 0xFA90
    eps.thetaTrim = 0. if i < 20 else min(0.03 * (i - 20), 0.57) if i < 40 else 0.65 if i < 45 else 0.5
    eps.thetaTrimLearn = 20 <= i < 80
    msgs += [(t, cs), (t, sp)]
  write_qlog(roots / f"{route}--0", msgs)
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  assert (s["trim_deg"], s["trim_max_deg"], s["trim_converge_s"]) == (0.5, 0.65, 2.5)
  [rep] = reports("angle")
  assert (rep["body"]["trim_deg"], rep["body"]["trim_max_deg"], rep["body"]["trim_converge_s"]) == (0.5, 0.65, 2.5)


def test_a_trim_that_never_learned_has_no_convergence():
  from openpilot.sunnypilot.zoomlink.angle_report import Angle
  from openpilot.sunnypilot.zoomlink.feature import Drive
  a = Angle(Drive())
  assert a.summary()["trim_converge_s"] is None and a.summary()["trim_deg"] is None
  for trim in (0.2, -0.3, -0.25):
    a._trim(trim, False, 0.1)
  assert (a.summary()["trim_deg"], a.summary()["trim_max_deg"], a.summary()["trim_converge_s"]) == (-0.25, 0.3, None)
  # within TRIM_CONVERGE_DEG of the final value from the first LEARN on: 0
  a._trim(-0.2, True, 0.1)
  a._trim(-0.22, True, 0.1)
  assert a.summary()["trim_converge_s"] == 0.


def test_angle_measurement_statistics():
  """Item M (V5.3 with EN_M): per-drive statistics over the carStateSP samples that had a measurement page."""
  from openpilot.sunnypilot.zoomlink.angle_report import Angle
  from openpilot.sunnypilot.zoomlink.feature import Drive
  a = Angle(Drive())
  assert a.summary()["meas"] is None
  # (offset, conf, lag, abs_ok_b, fine_bad)
  for sample in ((-400, 900, 3, 1, 0), (-400, 900, 3, 1, 0), (-384, 700, -128, 0, 0), (-416, 800, -5, 1, 2), (-400, 800, 8, 1, 0)):
    a._meas(*sample)
  m = a.summary()["meas"]
  assert m == {"coarse_fine_deg": [-0.5, 0.3125, -0.5], "coarse_offset_deg": [-26.0, -24.0, -25.0], "conf_min": 700,
               "abs_ok_share": 0.8, "fine_bad_share": 0.2, "lag16": [-5, 3, 8], "sas_invalid_share": 0.2,
               "pass_timer_max_us": None, "pass_timer_p99_us": None}
  # only invalid lag samples: no lag statistics, the rest as before
  a = Angle(Drive())
  a._meas(0, 0, -128, 0, 0)
  m = a.summary()["meas"]
  assert m["lag16"] is None and m["coarse_fine_deg"] is None and m["sas_invalid_share"] == 1.0 and m["conf_min"] == 0


def test_angle_pass_timer_statistics():
  """rc4's pass timer: max and 99th percentile (nearest rank) over the samples with one, in us; passTimer 0 is none."""
  from openpilot.sunnypilot.zoomlink.angle_report import Angle
  from openpilot.sunnypilot.zoomlink.feature import Drive
  a = Angle(Drive())
  for i in range(200):
    a._meas(0, 0, 0, 0, 0, 0 if i < 10 else 1500 + (i % 3) if i < 199 else 5200 + i)   # 190 samples, one 5399
  m = a.summary()["meas"]
  assert (m["pass_timer_max_us"], m["pass_timer_p99_us"]) == (round(5399 * 0.8, 1), 1201.6)
  a._meas(0, 0, 0, 0, 0, 0)
  assert a.pass_timer_us() == (round(5399 * 0.8, 1), 1201.6)
  b = Angle(Drive())
  b._meas(0, 0, 0, 0, 0)
  assert b.pass_timer_us() == (None, None) and b.summary()["meas"]["pass_timer_max_us"] is None


def test_an_angle_drive_reports_its_measurements(roots):
  """A V5.3 drive whose EPS sends item M's pages from 1 s in: the report carries meas; samples before the first page
  (hasMeasurement false) count for nothing."""
  from opendbc.car.mazda.values import MazdaFlags
  from openpilot.cereal import messaging
  from openpilot.sunnypilot.zoomlink import drive_summary
  from openpilot.sunnypilot.zoomlink.angle_report import Angle
  assert Angle.VERSION == 4
  route = "00000037--abcdef0123"
  segment(roots, route, 0)
  t0 = 10**12
  m = messaging.new_message("carParams")
  m.carParams.brand = "mazda"
  m.carParams.flags = int(MazdaFlags.ANGLE_EPS)
  msgs = [(t0, m)]
  for i in range(50):
    t = t0 + i * 100_000_000
    cs = messaging.new_message("carState")
    cs.carState.vEgo = 20.
    sp = messaging.new_message("carStateSP")
    eps = sp.carStateSP.zoompilot.angleEps
    eps.firmwareBuild, eps.firmwareCalId = 0x15, 0xDEAD
    if i >= 10:
      eps.hasMeasurement = True
      eps.coarseOffset, eps.coarseConf, eps.lagSample = -400 + (i >= 30) * 16, 500 + i, (i % 5) - 2
      eps.absOkB, eps.fineBad = 1, int(i >= 40)
      eps.passTimer = 0 if i < 12 else 6000 if i == 45 else 2000   # rc4: none before the first PASS page; one 4.8 ms pass
    msgs += [(t, cs), (t, sp)]
  write_qlog(roots / f"{route}--0", msgs)
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  want = {"coarse_fine_deg": [-0.125, 0.125, -0.125], "coarse_offset_deg": [-25.0, -24.0, -24.0], "conf_min": 510,
          "abs_ok_share": 1.0, "fine_bad_share": 0.25, "lag16": [-2, 0, 2], "sas_invalid_share": 0.0,
          "pass_timer_max_us": 4800.0, "pass_timer_p99_us": 4800.0}   # 38 samples: the 99th is the largest
  assert s["meas"] == want
  [rep] = reports("angle")
  assert rep["body"]["meas"] == want


def test_an_angle_drive_without_v6_fields():
  """A drive before V6 (or before the EPS sent any of it): the four V6 keys are None."""
  from openpilot.sunnypilot.zoomlink.angle_report import Angle
  from openpilot.sunnypilot.zoomlink.feature import Drive
  s = Angle(Drive()).summary()
  assert (s["pass_timer_peak_us"], s["eps_limit"], s["speed_check"], s["wheel_rate"]) == (None, None, None, None)


def test_an_angle_drive_reports_v6_limits(roots):
  """A V6 drive (build 0x16): LIMIT pages from 1 s in (RAISED from 2 s, a ZONE burst, set 5 then 8), the EPS speed check
  on every sample from 0.5 s, two wheel-rate excursions, a pass-timer peak only the ignition max carries. The report has
  the carstate's counts (the largest), the shares over the samples with a page, and the ranges."""
  from opendbc.car.mazda.values import MazdaFlags
  from openpilot.cereal import messaging
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000038--abcdef0123"
  segment(roots, route, 0)
  t0 = 10**12
  m = messaging.new_message("carParams")
  m.carParams.brand = "mazda"
  m.carParams.flags = int(MazdaFlags.ANGLE_EPS)
  msgs = [(t0, m)]
  for i in range(50):
    t = t0 + i * 100_000_000
    cs = messaging.new_message("carState")
    cs.carState.vEgo = 20.
    sp = messaging.new_message("carStateSP")
    eps = sp.carStateSP.zoompilot.angleEps
    eps.firmwareBuild, eps.firmwareCalId = 0x16, 0x6222
    eps.passTimerMax = 0 if i < 5 else 3000 if i < 20 else 5100
    if i >= 10:
      eps.hasLimit = True
      eps.limitSetId = 5 if i < 40 else 8
      eps.limitEnvK = 512 if i < 30 else 128
      eps.limitFlags = (0x01 if i >= 20 else 0) | 0x02 | (0x04 | 0x20 if 30 <= i < 33 else 0)
      eps.limitPages, eps.zonePages, eps.flagPagesHandsOff = 2 * (i - 9), min(max(i - 29, 0), 3), min(max(i - 29, 0), 1)
      eps.appliedLimit, eps.appliedSlew = (1951, 1414) if i >= 20 else (1250, 909)
    if i >= 5:
      eps.hasSpeedCheck = True
      eps.epsSpeedDiff, eps.epsSpeedDiffMax = (0.5 if i % 2 else -1.0), 1.5
    eps.wheelRateExcursions, eps.wheelRateExcursionsHandsOff = (0 if i < 25 else 1 if i < 35 else 2), 0
    eps.wheelRateRatioMax = 0. if i < 3 else 0.8 if i < 25 else 1.42
    eps.wheelRateStopExcursionsHandsOff = 0 if i < 30 else 1
    eps.ceilingOverFrames, eps.ceilingOverMax = (0, 0) if i < 40 else (i - 39, 2)
    msgs += [(t, cs), (t, sp)]
  write_qlog(roots / f"{route}--0", msgs)
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  want_limit = {"pages": 80, "zone_pages": 3, "twin_pages": 0, "rate_pages": 0, "flag_pages_hands_off": 1, "set_ids": [5, 8],
                "env_k": [128, 512], "rel_x_max": 2, "raised_share": 0.75, "c6_ok_share": 1.0,
                "applied_limit_u": [1250, 1951], "applied_slew": [909, 1414], "ceiling_over": {"frames": 10, "max_steps": 2}}
  want = {"pass_timer_peak_us": 4080.0, "eps_limit": want_limit, "speed_check": {"diff_kph": [-1.0, 0.5, 0.5], "abs_max_kph": 1.5},
          "wheel_rate": {"excursions": 2, "hands_off": 0, "ratio_max": 1.42, "stop_hands_off": 1}}
  assert {k: s[k] for k in want} == want
  [rep] = reports("angle")
  assert {k: rep["body"][k] for k in want} == want


def test_a_feature_version_rise_rereads_only_the_drives_it_claims(roots, mazda_features):
  """Summaries from before versions: angle and lateral are new, so each drive's first qlog is read up to carParams.
  A Toyota is claimed by neither and keeps its counts; the Mazda is reread for lateral and, since race 2 counts the
  radar ending cruise, reported again for the race."""
  from openpilot.sunnypilot.zoomlink import drive_summary
  old = {"faults": {"accFaulted": 1}, "alerts": {}, "race": True, "m": 1, "segments": 1}
  assert drive_summary.stale(old) == [drive_summary.race_snapshot.Race, drive_summary.angle_report.Angle,
                                      drive_summary.lateral_report.Lateral]
  toyota, mazda = "00000031--abcdef0123", "00000032--abcdef0123"
  for route, brand in ((toyota, "toyota"), (mazda, "mazda")):
    segment(roots, route, 0)
    race_qlog(roots / f"{route}--0", 10**12, brand=brand)
    outbox.write(drive_summary.path(route), old)
  assert drive_summary.step(10) and drive_summary.step(10)
  assert drive_summary.load(toyota) == old | {"v": drive_summary.versions(), "race": False, "angle": False, "lateral": False,
                                         "bookmarks": 0, "start": None}
  s = drive_summary.load(mazda)
  assert s["lateral"] and s["race"] and s["v"] == drive_summary.versions()
  assert sorted(r["kind"] for r in reports()) == ["lateral", "race"] and not drive_summary.step(10)


def test_a_lateral_drive_reports_steering_against_its_limits(roots):
  """3 s saturated (2 s of it under steerSaturated) at 72 km/h asking 1.8 m/s^2 and getting 1.2, until the driver
  takes over: one cell, one episode."""
  from openpilot.cereal import messaging
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000033--abcdef0123"
  segment(roots, route, 0)
  t0 = 10**12
  m = messaging.new_message("carParams")
  m.carParams.brand = "mazda"
  msgs = [(t0, m)]
  for i in range(100):
    t = t0 + i * 100_000_000
    cc = messaging.new_message("carControl")
    cc.carControl.latActive = i < 60
    cs = messaging.new_message("carState")
    cs.carState.vEgo = 20.
    cs.carState.steeringPressed = i in (59, 60)
    cs.carState.steeringTorque = 150 if i == 59 else 0
    sd = messaging.new_message("selfdriveState")
    sd.selfdriveState.alertType = "steerSaturated/warning" if 40 <= i < 60 else ""
    ctl = messaging.new_message("controlsState")
    ctl.controlsState.desiredCurvature, ctl.controlsState.curvature = 0.0045, 0.003
    ctl.controlsState.lateralControlState.init("torqueState").saturated = 30 <= i < 60
    msgs += [(t, cc), (t, cs), (t, sd), (t, ctl)]
  write_qlog(roots / f"{route}--0", msgs)
  assert drive_summary.step(10)
  lat = drive_summary.load(route)["lateral"]
  assert lat["mode"] == "torque" and (lat["s"], lat["sat_s"], lat["alert_s"], lat["pressed_s"]) == (5.9, 3.0, 2.0, 0.1)
  assert lat["cells"] == {"3,3": [5.9, 3.0, 0., 2.0, 0.1, 0., 0., 0., 5.9, 0., 0.]}
  assert lat["episodes"] == [{"t": 3.0, "dur": 3.0, "kph": 72, "err": 0.6, "des": 1.8, "act": 1.2,
                              "flags": ["alert", "pressed", "sat"], "tq": 150, "end": "driver"}]
  [rep] = reports("lateral")
  assert rep["body"]["episode_count"] == 1 and rep["body"]["lat_m"] == 118 and rep["body"]["cells"] == lat["cells"]


def camera_qlog(seg_dir, seconds, camera, lat_active=lambda t: True, angle=False):
  """A Mazda at 5 m/s with its messages at the qlog's 10 Hz. camera(t): the camera's (fault class, view flag)."""
  from openpilot.cereal import messaging
  t0 = 10**12
  cp = messaging.new_message("carParams")
  cp.carParams.brand = "mazda"
  if angle:
    from opendbc.car.mazda.values import MazdaFlags
    cp.carParams.steerControlType, cp.carParams.flags = "angle", int(MazdaFlags.ANGLE_EPS)
  msgs = [(t0, cp)]
  for i in range(seconds * 10):
    t = t0 + i * 100_000_000
    cc = messaging.new_message("carControl")
    cc.carControl.latActive = lat_active(i / 10)
    cs = messaging.new_message("carState")
    cs.carState.vEgo = 5.
    sp = messaging.new_message("carStateSP")
    sp.carStateSP.zoompilot.cameraFaultClass, sp.carStateSP.zoompilot.cameraViewMonitor = camera(i / 10)
    msgs += [(t, cc), (t, cs), (t, sp), (t, messaging.new_message("controlsState"))]
  write_qlog(seg_dir, msgs)


@pytest.mark.parametrize("angle", [False, True])
def test_a_lateral_drive_lists_the_camera_faults(roots, angle):
  """Can't see (5) for 10 s, 31 s into the view flag; sun (3) that turns into an internal fault (4) with openpilot
  not steering; and that one still there at the end of the drive."""
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000037--abcdef0123"
  segment(roots, route, 0)
  camera_qlog(roots / f"{route}--0", 70, lambda t: (5 if 41 <= t < 51 else 3 if 60 <= t < 62 else 4 if t >= 62 else 0, 10 <= t < 51),
              lat_active=lambda t: t < 60, angle=angle)
  assert drive_summary.step(10)
  want = [{"t": 41.0, "class": 5, "dur": 10.0, "kph": 18, "lat": True, "view_s": 31.0},
          {"t": 60.0, "class": 3, "dur": 2.0, "kph": 18, "lat": False, "view_s": 0.0},
          {"t": 62.0, "class": 4, "dur": None, "kph": 18, "lat": False, "view_s": 0.0}]
  [rep] = reports("lateral")
  for lat in (drive_summary.load(route)["lateral"], rep["body"]):
    assert lat["camera_faults"] == want and lat["camera_fault_counts"] == {"3": 1, "4": 1, "5": 1}
  assert not rep["body"]["episodes"]


def test_a_drive_without_camera_faults_adds_nothing_to_its_report(roots):
  """The view flag alone, on at every start, is no fault."""
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000038--abcdef0123"
  segment(roots, route, 0)
  camera_qlog(roots / f"{route}--0", 5, lambda t: (0, t < 2))
  assert drive_summary.step(10)
  [rep] = reports("lateral")
  assert not [k for k in rep["body"] if k.startswith("camera")]


def test_the_camera_fault_list_is_capped_and_the_counts_are_not(roots, monkeypatch):
  from openpilot.sunnypilot.zoomlink import drive_summary
  monkeypatch.setattr(drive_summary.lateral_report, "MAX_EPISODES", 2)
  route = "00000039--abcdef0123"
  segment(roots, route, 0)
  camera_qlog(roots / f"{route}--0", 8, lambda t: (3 if int(t) % 2 else 0, False))
  assert drive_summary.step(10)
  [rep] = reports("lateral")
  assert [(f["t"], f["dur"]) for f in rep["body"]["camera_faults"]] == [(1.0, 1.0), (3.0, 1.0)]
  assert rep["body"]["camera_fault_counts"] == {"3": 4}


def bookmark_qlog(seg_dir, t0, wall_s, bookmarks):
  """initData with the clock at wall_s (0: not set), a selfdriveState, and this many userBookmarks, 1 s apart."""
  from openpilot.cereal import messaging
  init = messaging.new_message("initData")
  init.initData.wallTimeNanos = wall_s * 10**9
  msgs = [(t0, messaging.new_message("selfdriveState")), (t0 + 10**9, init)]
  for i in range(bookmarks):
    msgs.append((t0 + (i + 2) * 10**9, messaging.new_message("userBookmark")))
  write_qlog(seg_dir, msgs)


def test_a_drive_counts_its_bookmarks_and_starts_at_its_first_set_clock(roots):
  """The first segment's clock was not set yet: the start comes from the second, wound back to the first message."""
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000034--abcdef0123"
  segment(roots, route, 0)
  segment(roots, route, 1)
  bookmark_qlog(roots / f"{route}--0", 10**12, 0, 2)
  bookmark_qlog(roots / f"{route}--1", 10**12 + 60 * 10**9, 1_780_000_000, 1)
  assert drive_summary.step(10)
  s = drive_summary.load(route)
  assert s["bookmarks"] == 3 and s["start"] == 1_780_000_000 - 61
  assert drive_summary.text(s) == "3 bookmarks"
  [row] = view.rows()
  assert row.start.timestamp() == 1_780_000_000 - 61 and row.issues == "3 bookmarks"


def test_summaries_from_before_bookmarks_are_read_again_once(roots):
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000035--abcdef0123"
  segment(roots, route, 0)
  bookmark_qlog(roots / f"{route}--0", 10**12, 1_780_000_000, 1)
  old = {"faults": {}, "alerts": {}, "segments": 1, "v": {F.NAME: F.VERSION for F in drive_summary.FEATURES}}
  outbox.write(drive_summary.path(route), old)
  assert drive_summary.stale(old) == []
  assert drive_summary.step(10) and not drive_summary.step(10)
  s = drive_summary.load(route)
  assert s == old | {"v": drive_summary.versions(), "bookmarks": 1, "start": 1_780_000_000 - 1}
  assert not reports()


def test_times_show_in_the_zone_the_server_sent(roots):
  import datetime
  from openpilot.sunnypilot.zoomlink import drive_summary, local_time
  route = "00000036--abcdef0123"
  segment(roots, route, 0)
  bookmark_qlog(roots / f"{route}--0", 10**12, 1_780_000_000 + 1, 0)   # 2026-05-28 20:26:40 UTC
  drive_summary.step(10)
  assert local_time.zone() == local_time.UTC and view.rows()[0].clock() == "8:26 pm"
  assert not local_time.save("Not/AZone") and not local_time.save(None) and not local_time.save("../../etc/passwd")
  assert local_time.save("America/Los_Angeles") and not local_time.save("America/Los_Angeles")
  [row] = view.rows()
  assert row.clock() == "1:26 pm" and row.start.utcoffset() == datetime.timedelta(hours=-7)
  assert row.start.tzinfo == local_time.zone()


def lane_turn_qlog(seg_dir, seconds, plan, on=True, car=lambda t: {}, brand="toyota"):
  """A drive at 5 m/s with the car and controls at 10 Hz and the planner at 2 Hz. plan(t): the planner's (state,
  direction, trigger, turn forecast, and optionally overridden), the desire sent, the big model running and the vision
  curve control holding the speed; car(t): carState and controlsState fields off their defaults (pressed, torque, curvature, lat_active)."""
  import json
  from openpilot.cereal import messaging
  t0 = 10**12
  init = messaging.new_message("initData")
  entries = {"LaneTurnDesire": b"1" if on else b"0", "LaneTurnValue": b"25.0",
             "ModelManager_ActiveBundle": json.dumps({"displayName": "Small One"}).encode(),
             "ModelManager_ActiveBundleChestnut": json.dumps({"displayName": "Big One"}).encode(), "DongleId": b"x"}
  es = init.initData.params.init("entries", len(entries))
  for e, (k, v) in zip(es, entries.items(), strict=True):
    e.key, e.value = k, v
  cp = messaging.new_message("carParams")
  cp.carParams.brand = brand
  msgs = [(t0, init), (t0, cp)]
  for i in range(seconds * 10):
    t, at = t0 + i * 100_000_000, i / 10
    c = {"pressed": False, "torque": 0., "curvature": 0., "lat_active": True} | car(at)
    cc = messaging.new_message("carControl")
    cc.carControl.latActive = c["lat_active"]
    cs = messaging.new_message("carState")
    cs.carState.vEgo, cs.carState.steeringPressed, cs.carState.steeringTorque = 5., c["pressed"], c["torque"]
    ctl = messaging.new_message("controlsState")
    ctl.controlsState.curvature = c["curvature"]
    msgs += [(t, cc), (t, cs), (t, ctl)]
    if i % 5 == 0:
      (state, direction, trigger, prob, *overridden), sent, big, vision = plan(at)
      sp = messaging.new_message("modelDataV2SP")
      sp.modelDataV2SP.laneTurnDirection = sent
      lt = sp.modelDataV2SP.zoompilot.laneTurn
      lt.state, lt.direction, lt.trigger, lt.turnProb, lt.overridden = state, direction, trigger, prob, any(overridden)
      dm = messaging.new_message("drivingModelData")
      dm.drivingModelData.big = big
      lp = messaging.new_message("longitudinalPlanSP")
      lp.longitudinalPlanSP.longitudinalPlanSource = "sccVision" if vision else "cruise"
      msgs += [(t, dm), (t, lp), (t, sp)]
  write_qlog(seg_dir, msgs)


OFF = ("off", "none", "none", 0.)


def test_a_lane_turn_drive_reports_its_turns_and_the_blinkers_that_were_none(roots):
  """A left turn on the big model: the desire sent on arming at 2 s, the planner firing on the forecast at 6 s, the
  turn starting at 8 s and half round by 10 s, with the desire sent on to 13 s and the vision control holding the speed
  12-14 s;
  the driver held against it for a second on the approach. Then a right blinker on the small model that was no turn."""
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000040--abcdef0123"
  segment(roots, route, 0)

  def plan(t):
    if 2 <= t < 14:
      p = ("done" if t >= 10 else "fired" if t >= 6 else "armed", "turnLeft", "forecast" if t >= 6 else "none", 0.7 if t >= 6 else 0.1)
      return p, "turnLeft" if t < 13 else "none", True, 12 <= t < 14
    if 20 <= t < 23:
      return ("armed", "turnRight", "none", 0.), "turnRight", False, False
    return OFF, "none", t < 15, False

  def car(t):
    return {"pressed": 3 <= t < 4, "torque": -120. if 3 <= t < 4 else 0., "curvature": -0.1 if 8.05 <= t < 12 else 0.}

  lane_turn_qlog(roots / f"{route}--0", 30, plan, car=car)
  assert drive_summary.step(10)
  lt = drive_summary.load(route)["lane_turn"]
  assert (lt["on"], lt["mph"], lt["model"], lt["big_model"], lt["episode_count"]) == (True, 20., "Small One", "Big One", 2)
  assert lt["episodes"] == [
    {"t": 2.0, "side": "L", "big": True, "kph": 18, "turn": True, "trig": "forecast", "plan_m": 10, "sent": True, "sent_m": 30,
     "fight_s": 1.0, "peak": 0.7, "override": False, "after_s": 3.0, "vision_s": 2.0},
    {"t": 20.0, "side": "R", "big": False, "kph": 18, "turn": False, "trig": "", "plan_m": None, "sent": True, "sent_m": None,
     "fight_s": 0.0, "peak": 0.0, "override": False, "after_s": 0.0, "vision_s": 0.0}]
  left, right = lt["groups"]["Lb"], lt["groups"]["Rs"]
  assert (left["turns"], left["nonturns"], left["fought"], left["fight_s"], left["after_s"], left["vision_s"]) == (1, 0, 1, 1.0, 3.0, 2.0)
  assert (left["trig"], left["plan"], left["sent"], left["peak"]) == ([1, 0], [0, 0, 1, 0, 0], [0, 0, 0, 0, 1], [0, 0, 0, 0, 1, 0])
  assert (right["turns"], right["nonturns"], right["nt_sent"], right["nt_plan"], right["nt_peak"]) == (0, 1, 1, 0, [1, 0, 0, 0, 0, 0])
  [rep] = reports("lane_turn")
  assert rep["body"]["route"] == route and rep["body"]["groups"] == lt["groups"] and rep["body"]["bins"] == {"lead_m": [8, 15, 25],
                                                                                                         "peak": [0.1, 0.25, 0.4, 0.6, 0.8]}


def test_a_lane_turn_pulse_after_the_turn_started_counts_as_none(roots):
  """The setting off: the planner fires only once the car is turning, and the driver's torque with the turn is no fight.
  A waiting car fires at a stop and turns from it; a turn the driver's override held the desire back on."""
  from openpilot.sunnypilot.zoomlink import drive_summary
  late, held = "00000041--abcdef0123", "00000042--abcdef0123"
  segment(roots, late, 0)
  segment(roots, held, 0)

  def late_plan(t):
    if 2 <= t < 9:
      return ("done" if t >= 8 else "fired" if t >= 5 else "armed", "turnRight", "waiting" if t >= 5 else "none", 0.2), "none", False, False
    return OFF, "none", False, False

  lane_turn_qlog(roots / f"{late}--0", 12, late_plan, on=False,
                 car=lambda t: {"pressed": 2 <= t < 4, "torque": -150., "curvature": 0.1 if 4 <= t < 8 else 0.})

  def held_plan(t):
    if 2 <= t < 10:
      return ("done" if t >= 9 else "fired", "turnLeft", "forecast", 0.9, 3 <= t < 5), "turnLeft" if t < 3 or 5 <= t < 9 else "none", True, False
    return OFF, "none", True, False

  lane_turn_qlog(roots / f"{held}--0", 12, held_plan, car=lambda t: {"curvature": -0.1 if 6 <= t < 9 else 0.})
  assert drive_summary.step(10) and drive_summary.step(10)
  lt = drive_summary.load(late)["lane_turn"]
  g = lt["groups"]["Rs"]
  assert lt["on"] is False and (g["turns"], g["plan"], g["sent"], g["trig"], g["fought"], g["peak"]) == (1, [1, 0, 0, 0, 0], [0] * 5, [0, 0], 0,
                                                                                                    [0, 1, 0, 0, 0, 0])
  g = drive_summary.load(held)["lane_turn"]["groups"]["Lb"]
  assert (g["turns"], g["overrides"], g["plan"], g["sent"]) == (1, 1, [0, 0, 0, 1, 0], [0, 0, 0, 1, 0])
  assert len(reports("lane_turn")) == 2


def test_a_drive_with_no_blinker_under_the_setting_sends_no_lane_turn_report(roots):
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000043--abcdef0123"
  segment(roots, route, 0)
  lane_turn_qlog(roots / f"{route}--0", 5, lambda t: (OFF, "none", False, False))
  assert drive_summary.step(10)
  lt = drive_summary.load(route)["lane_turn"]
  assert lt["episode_count"] == 0 and lt["groups"] == {} and not reports("lane_turn")


def test_a_blinker_off_before_the_turn_is_half_round_is_still_a_turn(roots):
  """The blinker goes off 1 s into the turn, with the planner not yet done: the car turning on past 45 deg makes it a
  turn, and a second blinker with the car going straight on stays none."""
  from openpilot.sunnypilot.zoomlink import drive_summary
  route = "00000044--abcdef0123"
  segment(roots, route, 0)

  def plan(t):
    if 2 <= t < 5 or 12 <= t < 14:
      return ("fired" if 3 <= t < 5 else "armed", "turnRight", "forecast" if 3 <= t < 5 else "none", 0.5), "none", False, False
    return OFF, "none", False, False

  lane_turn_qlog(roots / f"{route}--0", 20, plan, on=False, car=lambda t: {"curvature": 0.1 if 4.05 <= t < 8 else 0.})
  assert drive_summary.step(10)
  lt = drive_summary.load(route)["lane_turn"]
  assert [(e["turn"], e["plan_m"], e["trig"]) for e in lt["episodes"]] == [(True, 5, "forecast"), (False, None, "")]
  assert (lt["groups"]["Rs"]["turns"], lt["groups"]["Rs"]["nonturns"], lt["groups"]["Rs"]["plan"]) == (1, 1, [0, 1, 0, 0, 0])
