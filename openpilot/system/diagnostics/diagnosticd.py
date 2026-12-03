#!/usr/bin/env python3
from __future__ import annotations

import argparse
import errno
import html
import json
import logging
import os
import shutil
import socket
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


logger = logging.getLogger("diagnosticd")


ARCHIVE_ROOT = Path(os.environ.get("DIAGNOSTIC_ARCHIVE_ROOT", "/data/diagnostics"))
START_ROOT = Path(os.environ.get("SIGNER_START_ROOT", "/data/signer-start"))
PORT = int(os.environ.get("DIAGNOSTIC_ARCHIVE_PORT", "8089"))
MIN_FREE_BYTES = int(os.environ.get("DIAGNOSTIC_MIN_FREE_BYTES", str(8 * 1024**3)))
MIN_FREE_PERCENT = float(os.environ.get("DIAGNOSTIC_MIN_FREE_PERCENT", "10"))
SCAN_INTERVAL = float(os.environ.get("DIAGNOSTIC_SCAN_INTERVAL", "2"))
COPY_CHUNK = 1024 * 1024
VIDEO_SUFFIXES = frozenset({".avi", ".hevc", ".mkv", ".mov", ".mp4", ".ts"})


def _utc_now() -> str:
  return datetime.now(timezone.utc).isoformat()


def _atomic_json(path: Path, value: dict) -> None:
  path.parent.mkdir(parents=True, exist_ok=True)
  temporary = path.with_name(f".{path.name}.tmp")
  temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
  os.replace(temporary, path)


def _private_client(address: str) -> bool:
  # The server is intentionally LAN-only. IPv6 mapped IPv4 addresses are
  # normalized so a phone on the same Wi-Fi is accepted on dual-stack hosts.
  import ipaddress
  try:
    ip = ipaddress.ip_address(address.removeprefix("::ffff:"))
    return ip.is_private or ip.is_loopback or ip.is_link_local
  except ValueError:
    return False


def local_ip() -> str | None:
  # This does not send traffic; connect() only asks the kernel which local
  # address would be used. Fall back to hostname resolution when offline.
  sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
  try:
    sock.connect(("8.8.8.8", 80))
    address = sock.getsockname()[0]
    return None if address.startswith("127.") else address
  except OSError:
    try:
      address = socket.gethostbyname(socket.gethostname())
      return None if address.startswith("127.") else address
    except OSError:
      return None
  finally:
    sock.close()


class DiagnosticArchiver:
  def __init__(self, archive_root: Path = ARCHIVE_ROOT, source_roots: dict[str, Path] | None = None,
               min_free_bytes: int = MIN_FREE_BYTES, min_free_percent: float = MIN_FREE_PERCENT):
    self.archive_root = archive_root
    if source_roots is None:
      if os.environ.get("LOG_ROOT"):
        log_root = Path(os.environ["LOG_ROOT"])
      elif Path("/data").exists():
        log_root = Path("/data/media/0/realdata")
      else:
        log_root = Path.home() / ".comma" / "media" / "0" / "realdata"
      system_root = Path("/data/log") if Path("/data").exists() else Path.home() / ".comma" / "log"
      source_roots = {"loggerd": log_root, "system": system_root}
    self.source_roots = source_roots
    self.min_free_bytes = min_free_bytes
    self.min_free_percent = min_free_percent

  def storage_status(self) -> tuple[bool, int, float]:
    self.archive_root.mkdir(parents=True, exist_ok=True)
    stat = os.statvfs(self.archive_root)
    free_bytes = stat.f_bavail * stat.f_frsize
    free_percent = 100.0 * stat.f_bavail / stat.f_blocks if stat.f_blocks else 0.0
    safe = free_bytes >= self.min_free_bytes and free_percent >= self.min_free_percent
    return safe, free_bytes, free_percent

  @staticmethod
  def _same_file(source: Path, destination: Path) -> bool:
    try:
      return os.path.samefile(source, destination)
    except OSError:
      return False

  @staticmethod
  def _include_file(source_name: str, filename: str) -> bool:
    suffix = Path(filename).suffix.lower()
    if suffix in VIDEO_SUFFIXES:
      return False
    # Route directories also contain camera streams, thumbnails, and assorted
    # logger bookkeeping. Only compressed cereal logs are needed for the
    # offline CAN/signer analysis this archive exists to support.
    if source_name == "loggerd":
      return suffix == ".zst"
    return not filename.endswith(".lock")

  def archive_file(self, source: Path, destination: Path) -> str:
    if not source.is_file() or source.is_symlink():
      return "skipped"
    destination.parent.mkdir(parents=True, exist_ok=True)

    if destination.exists() and self._same_file(source, destination):
      return "linked"

    try:
      if destination.exists():
        source_stat, destination_stat = source.stat(), destination.stat()
        if (source_stat.st_size, source_stat.st_mtime_ns) == (destination_stat.st_size, destination_stat.st_mtime_ns):
          return "copied"
        destination.unlink()
      os.link(source, destination)
      return "linked"
    except OSError as exc:
      if exc.errno not in (errno.EXDEV, errno.EPERM, errno.EACCES, errno.ENOTSUP):
        raise

    # Cross-filesystem fallback. Re-copy growing active logs on a later scan.
    temporary = destination.with_name(f".{destination.name}.tmp")
    try:
      with source.open("rb") as src, temporary.open("wb") as dst:
        shutil.copyfileobj(src, dst, COPY_CHUNK)
      shutil.copystat(source, temporary)
      os.replace(temporary, destination)
    finally:
      temporary.unlink(missing_ok=True)
    return "copied"

  def scan_once(self) -> dict:
    safe, free_bytes, free_percent = self.storage_status()
    result = {
      "updated_at": _utc_now(),
      "state": "archiving" if safe else "paused_low_storage",
      "free_bytes": free_bytes,
      "free_percent": round(free_percent, 2),
      "minimum_free_bytes": self.min_free_bytes,
      "minimum_free_percent": self.min_free_percent,
      "files_seen": 0,
      "files_skipped": 0,
      "files_linked": 0,
      "files_copied": 0,
      "errors": [],
      "sources": {name: str(path) for name, path in self.source_roots.items()},
    }
    if not safe:
      _atomic_json(self.archive_root / "status.json", result)
      return result

    for source_name, source_root in self.source_roots.items():
      if not source_root.is_dir():
        continue
      for directory, _, filenames in os.walk(source_root):
        directory_path = Path(directory)
        for filename in filenames:
          if not self._include_file(source_name, filename):
            result["files_skipped"] += 1
            continue
          source = directory_path / filename
          try:
            relative = source.relative_to(source_root)
            destination = self.archive_root / source_name / relative
            outcome = self.archive_file(source, destination)
            result["files_seen"] += 1
            if outcome == "linked":
              result["files_linked"] += 1
            elif outcome == "copied":
              result["files_copied"] += 1
          except (OSError, ValueError) as exc:
            result["errors"].append(f"{source}: {exc}")
            if len(result["errors"]) >= 50:
              break
    _atomic_json(self.archive_root / "status.json", result)
    return result


class DiagnosticRequestHandler(BaseHTTPRequestHandler):
  server_version = "comma-diagnostics/1"

  @property
  def roots(self) -> dict[str, Path]:
    return self.server.roots  # type: ignore[attr-defined]

  def _reject_non_lan(self) -> bool:
    if _private_client(self.client_address[0]):
      return False
    self.send_error(HTTPStatus.FORBIDDEN, "LAN access only")
    return True

  def _resolve(self, url_path: str) -> tuple[Path, str] | None:
    clean = urllib.parse.unquote(url_path).strip("/")
    if not clean:
      return None
    source_name, _, relative = clean.partition("/")
    root = self.roots.get(source_name)
    if root is None:
      return None
    candidate = (root / relative).resolve()
    try:
      candidate.relative_to(root.resolve())
    except ValueError:
      return None
    return candidate, source_name

  def _send_html(self, content: str, status: HTTPStatus = HTTPStatus.OK) -> None:
    payload = content.encode()
    self.send_response(status)
    self.send_header("Content-Type", "text/html; charset=utf-8")
    self.send_header("Content-Length", str(len(payload)))
    self.send_header("Cache-Control", "no-store")
    self.end_headers()
    self.wfile.write(payload)

  def _directory(self, path: Path | None, source_name: str | None = None) -> None:
    title = "comma diagnostics"
    rows: list[str] = []
    if path is None:
      for name, root in self.roots.items():
        if root.exists():
          rows.append(f'<li><a href="/{name}/">{html.escape(name)}</a> — {html.escape(str(root))}</li>')
    else:
      base_url = f"/{source_name}/"
      relative_dir = path.relative_to(self.roots[source_name]).as_posix() if source_name else ""
      if relative_dir != ".":
        parent = str(Path(relative_dir).parent)
        parent_url = base_url if parent == "." else base_url + urllib.parse.quote(parent) + "/"
        rows.append(f'<li><a href="{parent_url}">..</a></li>')
      for child in sorted(path.iterdir(), key=lambda item: (not item.is_dir(), item.name)):
        relative = child.relative_to(self.roots[source_name]).as_posix()
        href = base_url + urllib.parse.quote(relative)
        suffix = "/" if child.is_dir() else ""
        size = "" if child.is_dir() else f" ({child.stat().st_size:,} bytes)"
        rows.append(f'<li><a href="{href}{suffix}">{html.escape(child.name)}{suffix}</a>{size}</li>')
    body = "".join(rows) or "<li>No files yet.</li>"
    self._send_html(
      f"<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'>"
      f"<title>{title}</title><style>body{{font:16px system-ui;max-width:900px;margin:2rem auto;padding:0 1rem}}"
      "li{padding:.35rem;overflow-wrap:anywhere}</style>"
      f"<h1>{title}</h1><p>Read-only local archive. Disable the Developer toggle to stop archiving and this server.</p><ul>{body}</ul>"
    )

  def do_GET(self) -> None:
    if self._reject_non_lan():
      return
    resolved = self._resolve(urllib.parse.urlsplit(self.path).path)
    if resolved is None:
      if urllib.parse.urlsplit(self.path).path in ("", "/"):
        self._directory(None)
      else:
        self.send_error(HTTPStatus.NOT_FOUND)
      return
    path, source_name = resolved
    if not path.exists() or path.is_symlink():
      self.send_error(HTTPStatus.NOT_FOUND)
    elif path.is_dir():
      self._directory(path, source_name)
    elif path.is_file():
      self.send_response(HTTPStatus.OK)
      self.send_header("Content-Type", "application/octet-stream")
      self.send_header("Content-Length", str(path.stat().st_size))
      self.send_header("Content-Disposition", f'attachment; filename="{path.name.replace(chr(34), "")}"')
      self.end_headers()
      with path.open("rb") as file:
        shutil.copyfileobj(file, self.wfile, COPY_CHUNK)
    else:
      self.send_error(HTTPStatus.NOT_FOUND)

  def log_message(self, format: str, *args) -> None:
    logger.debug("diagnostic web: " + format, *args)


def _run_server(archive_root: Path, start_root: Path, port: int) -> ThreadingHTTPServer:
  server = ThreadingHTTPServer(("0.0.0.0", port), DiagnosticRequestHandler)
  server.daemon_threads = True
  server.roots = {"diagnostics": archive_root, "start": start_root}  # type: ignore[attr-defined]
  threading.Thread(target=server.serve_forever, name="diagnostic-http", daemon=True).start()
  return server


def daemon_main() -> None:
  from openpilot.common.params import Params
  from openpilot.common.swaglog import cloudlog
  from openpilot.system.diagnostics.harnessd import run_harness_monitor
  from openpilot.system.diagnostics.signerd import run_signer_monitor

  params = Params()
  archiver = DiagnosticArchiver()
  server = _run_server(archiver.archive_root, START_ROOT, PORT)
  harness_stop = threading.Event()
  harness_thread = threading.Thread(
    target=run_harness_monitor,
    args=(archiver.archive_root / "harness", harness_stop),
    name="harness-diagnostics",
    daemon=True,
  )
  harness_thread.start()
  # The signer monitor is a companion to the harness trace, scoped to the
  # Toyota TSS3 0x777/0x7A9 round trip. It writes its own jsonl under
  # /data/diagnostics/signer/ so the two traces can be reviewed independently
  # and rotate independently; both are read-only subscribers to existing
  # cereal streams.
  signer_stop = threading.Event()
  signer_thread = threading.Thread(
    target=run_signer_monitor,
    args=(archiver.archive_root / "signer", signer_stop),
    name="signer-diagnostics",
    daemon=True,
  )
  signer_thread.start()
  address = local_ip()
  url = f"http://{address}:{PORT}" if address else f"http://<comma-ip>:{PORT}"
  params.put("DiagnosticArchiveUrl", url)
  cloudlog.info(f"diagnostic archive, harness trace, and signer trace enabled at {url}")
  try:
    while True:
      result = archiver.scan_once()
      state = result["state"]
      free_gib = result["free_bytes"] / 1024**3
      params.put("DiagnosticArchiveStatus", f"{state}; harness + signer traces active; {free_gib:.1f} GiB free; {url}")
      time.sleep(SCAN_INTERVAL)
  finally:
    harness_stop.set()
    signer_stop.set()
    harness_thread.join(timeout=2)
    signer_thread.join(timeout=2)
    server.shutdown()
    params.remove("DiagnosticArchiveStatus")
    params.remove("DiagnosticArchiveUrl")


def main() -> None:
  parser = argparse.ArgumentParser(description="Preserve and serve comma diagnostic data")
  parser.add_argument("--once", action="store_true", help="archive one snapshot and exit")
  parser.add_argument("--status", action="store_true", help="print the current archive status")
  args = parser.parse_args()
  if args.status:
    status = ARCHIVE_ROOT / "status.json"
    print(status.read_text() if status.exists() else "Diagnostic archive has not run yet.")
  elif args.once:
    print(json.dumps(DiagnosticArchiver().scan_once(), indent=2))
  else:
    daemon_main()


if __name__ == "__main__":
  main()
