import errno
import json
import os
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from openpilot.system.diagnostics.diagnosticd import DiagnosticArchiver, DiagnosticRequestHandler, _private_client
from openpilot.system.diagnostics.harnessd import HarnessTrace, JsonlWriter, decode_control_request, decode_control_result


class TestDiagnosticArchiver(unittest.TestCase):
  def setUp(self):
    self.temporary = tempfile.TemporaryDirectory()
    self.root = Path(self.temporary.name)

  def tearDown(self):
    self.temporary.cleanup()

  def test_archive_hardlinks_zst_route_logs_without_video(self):
    source = self.root / "source"
    archive = self.root / "archive"
    route = source / "route--0"
    route.mkdir(parents=True)
    original = route / "rlog.zst"
    original.write_bytes(b"log data")
    (route / "qlog.zst").write_bytes(b"qlog data")
    (route / "fcamera.hevc").write_bytes(b"video")
    (route / "qcamera.ts").write_bytes(b"video")
    (route / "thumbnail.jpg").write_bytes(b"image")
    (route / "segment.lock").write_text("")

    archiver = DiagnosticArchiver(archive, {"loggerd": source}, min_free_bytes=0, min_free_percent=0)
    result = archiver.scan_once()

    preserved = archive / "loggerd" / "route--0" / "rlog.zst"
    self.assertEqual(preserved.read_bytes(), b"log data")
    self.assertTrue(os.path.samefile(original, preserved))
    self.assertEqual((archive / "loggerd" / "route--0" / "qlog.zst").read_bytes(), b"qlog data")
    self.assertFalse((archive / "loggerd" / "route--0" / "fcamera.hevc").exists())
    self.assertFalse((archive / "loggerd" / "route--0" / "qcamera.ts").exists())
    self.assertFalse((archive / "loggerd" / "route--0" / "thumbnail.jpg").exists())
    self.assertFalse((archive / "loggerd" / "route--0" / "segment.lock").exists())
    self.assertEqual(result["files_seen"], 2)
    self.assertEqual(result["files_skipped"], 4)
    self.assertEqual(result["state"], "archiving")

  def test_system_logs_remain_archived_but_video_is_rejected(self):
    source = self.root / "system"
    archive = self.root / "archive"
    source.mkdir()
    (source / "swaglog.0000000001").write_bytes(b"system log")
    (source / "unexpected.mp4").write_bytes(b"video")

    archiver = DiagnosticArchiver(archive, {"system": source}, min_free_bytes=0, min_free_percent=0)
    result = archiver.scan_once()

    self.assertEqual((archive / "system" / "swaglog.0000000001").read_bytes(), b"system log")
    self.assertFalse((archive / "system" / "unexpected.mp4").exists())
    self.assertEqual(result["files_seen"], 1)
    self.assertEqual(result["files_skipped"], 1)

  def test_cross_filesystem_falls_back_to_copy(self):
    source = self.root / "source"
    archive = self.root / "archive"
    source.mkdir()
    original = source / "qlog.zst"
    original.write_bytes(b"qlog")

    def fail_link(src, dst):
      raise OSError(errno.EXDEV, "different filesystem")

    archiver = DiagnosticArchiver(archive, {"loggerd": source}, min_free_bytes=0, min_free_percent=0)
    with patch("os.link", side_effect=fail_link):
      archiver.scan_once()
    copied = archive / "loggerd" / "qlog.zst"
    self.assertEqual(copied.read_bytes(), b"qlog")
    self.assertFalse(os.path.samefile(original, copied))

  def test_low_storage_pauses_without_deleting(self):
    source = self.root / "source"
    archive = self.root / "archive"
    source.mkdir()
    (source / "rlog.zst").write_bytes(b"keep me")
    existing = archive / "loggerd" / "old-rlog.zst"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"old")

    archiver = DiagnosticArchiver(archive, {"loggerd": source}, min_free_bytes=2**63, min_free_percent=100)
    result = archiver.scan_once()
    self.assertEqual(result["state"], "paused_low_storage")
    self.assertEqual(existing.read_bytes(), b"old")
    self.assertFalse((archive / "loggerd" / "rlog.zst").exists())
    self.assertEqual(json.loads((archive / "status.json").read_text())["state"], "paused_low_storage")

  def test_web_path_resolution_cannot_escape(self):
    handler = object.__new__(DiagnosticRequestHandler)
    server = type("Server", (), {"roots": {"diagnostics": self.root}})()
    handler.server = server
    self.assertIsNone(handler._resolve("/diagnostics/../../etc/passwd"))
    self.assertIsNone(handler._resolve("/unknown/file"))

  def test_read_only_web_listing_and_download(self):
    archive = self.root / "archive"
    archive.mkdir()
    (archive / "report.json").write_bytes(b"diagnostic")
    server = ThreadingHTTPServer(("127.0.0.1", 0), DiagnosticRequestHandler)
    server.roots = {"diagnostics": archive}  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
      port = server.server_address[1]
      with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as response:
        self.assertIn(b"diagnostics", response.read())
      with urllib.request.urlopen(f"http://127.0.0.1:{port}/diagnostics/report.json", timeout=2) as response:
        self.assertEqual(response.read(), b"diagnostic")
    finally:
      server.shutdown()
      server.server_close()

  def test_lan_filter(self):
    self.assertTrue(_private_client("127.0.0.1"))
    self.assertTrue(_private_client("192.168.1.20"))
    self.assertTrue(_private_client("::ffff:10.0.0.4"))
    self.assertFalse(_private_client("8.8.8.8"))

  def test_harness_trace_decodes_and_classifies_standard_topology(self):
    trace_root = self.root / "harness"
    trace = HarnessTrace(trace_root, JsonlWriter(trace_root, max_bytes=1024 * 1024, max_files=2))
    request = bytearray(32)
    request[21] = 11
    request[24] = 100
    request[26] = 9
    result = bytearray(32)
    result[11] = 1 << 4
    result[13] = 11

    frames0 = [(address, bytes(8), 0) for address in (0x030, 0x0AA, 0x101, 0x116)]
    frames2 = [(address, bytes(8), 2) for address in (0x180, 0x181, 0x182, 0x191)]
    trace.ingest_frames("rx", 1_000_000_000, frames0 + frames2 + [(0x08A, request, 2), (0x081, result, 0)])
    summary = trace.summary(2_000_000_000, reset=False)

    self.assertEqual(summary["topology"], "standard")
    self.assertEqual(summary["observed_chassis_bus"], 0)
    self.assertEqual(summary["observed_camera_bus"], 2)
    self.assertEqual(decode_control_request(request)["lateral_request_id"], 11)
    self.assertTrue(decode_control_result(result)["request_loss"])
    records = [json.loads(line) for line in (trace_root / "harness_trace.jsonl").read_text().splitlines()]
    self.assertEqual([record["address"] for record in records], ["0x08A", "0x081"])

  def test_harness_trace_detects_mirroring_and_silence(self):
    trace_root = self.root / "harness"
    trace = HarnessTrace(trace_root)
    frame = (0x180, b"12345678")
    trace.ingest_frames("rx", 1_000_000_000, [(frame[0], frame[1], 0), (frame[0], frame[1], 2)])
    summary = trace.summary(1_100_000_000, reset=False)
    self.assertEqual(summary["mirror_payload_matches"], 1)
    trace.check_silence(2_100_000_001)
    self.assertEqual(trace.silence_active, {0, 2})


if __name__ == "__main__":
  unittest.main()
