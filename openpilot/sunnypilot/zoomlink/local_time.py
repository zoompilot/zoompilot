"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The user's time zone, for showing when a drive happened. The device clock runs in UTC and nothing on it picks a zone
(upstream dropped that in 2024), so the zoomlink server sends one with every check-in: Cloudflare's guess from the
connection's address. No location leaves the device for it. Kept in <zoomlink root>/timezone.json; UTC until the
first check-in.
"""
import os
from zoneinfo import ZoneInfo

from openpilot.sunnypilot.zoomlink import outbox

UTC = ZoneInfo("UTC")
_cached: tuple[tuple, ZoneInfo] | None = None   # ((path, mtime), zone): the UI asks every second, the zone changes daily


def path() -> str:
  return os.path.join(outbox.root(), "timezone.json")


def _zone(name) -> ZoneInfo | None:
  if not isinstance(name, str) or not name or len(name) > 64:
    return None
  try:
    return ZoneInfo(name)
  except (KeyError, ValueError, OSError):   # not found is a KeyError; a malformed key, a ValueError
    return None


def _name() -> str | None:
  return (outbox.read(path()) or {}).get("timezone")


def save(name) -> bool:
  """Keep the zone the server sent, if it is a real one and differs. True when it changed."""
  if _zone(name) is None or name == _name():
    return False
  outbox.write(path(), {"timezone": name})
  return True


def zone() -> ZoneInfo:
  global _cached
  try:
    key = (path(), os.stat(path()).st_mtime)
  except OSError:
    return UTC
  if _cached is None or _cached[0] != key:
    _cached = (key, _zone(_name()) or UTC)
  return _cached[1]
