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


class TestDiagnosticArchiver(unittest.TestCase):
  def setUp(self):
    self.temporary = tempfile.TemporaryDirectory()
    self.root = Path(self.temporary.name)

  def tearDown(self):
    self.temporary.cleanup()

  def test_archive_hardlinks_all_regular_files(self):
    source = self.root / "source"
    archive = self.root / "archive"
    route = source / "route--0"
    route.mkdir(parents=True)
    original = route / "rlog.zst"
    original.write_bytes(b"log data")
    (route / "segment.lock").write_text("")

    archiver = DiagnosticArchiver(archive, {"loggerd": source}, min_free_bytes=0, min_free_percent=0)
    result = archiver.scan_once()

    preserved = archive / "loggerd" / "route--0" / "rlog.zst"
    self.assertEqual(preserved.read_bytes(), b"log data")
    self.assertTrue(os.path.samefile(original, preserved))
    self.assertFalse((archive / "loggerd" / "route--0" / "segment.lock").exists())
    self.assertEqual(result["state"], "archiving")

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


if __name__ == "__main__":
  unittest.main()
