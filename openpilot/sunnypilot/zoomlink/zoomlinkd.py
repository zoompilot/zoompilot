#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

zoomlinkd: sends to zoompilot's server whenever there is a connection.

- check-in: right after boot, again when the car fingerprint changes, then as often as the server says (daily).
  It carries the version, device and car, which is how the install base is counted. The reply carries the user's
  time zone (local_time).
- the outbox: reports first, then the segments of the drives users picked, one request at a time.

It never touches anything the car needs. A failed request just waits and tries again; the server can tell it to
stop sending (check-ins still go out, so it hears when to start again).
"""
import os
import random
import time

import requests

from openpilot.common.hardware import HARDWARE
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog
from openpilot.common.version import get_build_metadata
from openpilot.sunnypilot.zoomlink import drive_summary, drives, fingerprint, identity, local_time, outbox
from openpilot.sunnypilot.zoomlink.api import ZoomlinkApi
from openpilot.sunnypilot.zoomlink.view import MAX_ROWS

IDLE_S = 5            # outbox poll when there is nothing to send
RETRY_MAX_S = 60      # longest wait after a failed request: a new pick goes out within a minute of a connection


def checkin_body(params: Params, ident: identity.Identity, fp: dict | None) -> dict:
  build = get_build_metadata()
  return {
    "name": ident.name,
    "comma_dongle_id": params.get("DongleId"),
    "serial": params.get("HardwareSerial") or HARDWARE.get_serial(),
    "device_type": HARDWARE.get_device_type(),
    "agnos": HARDWARE.get_os_version(),
    "version": build.openpilot.version,
    "git_branch": params.get("GitBranch") or build.channel,
    "git_commit": build.openpilot.git_commit,
    "git_remote": build.openpilot.git_origin,
    "dirty": build.openpilot.is_dirty,
    "fingerprint": fp,
  }


def send_report(api: ZoomlinkApi, path: str) -> bool:
  item = outbox.read(path)
  if item is not None:
    r = api.report(item["kind"], item["t"], item["body"])
    if r.status_code in (400, 413):   # never will be sent
      cloudlog.error(f"zoomlink: server refused report {path}: {r.status_code}")
    else:
      r.raise_for_status()
  os.unlink(path)
  return True


def send_drive_segment(api: ZoomlinkApi, path: str) -> bool:
  """Upload the next segment of a picked drive. False once the drive is done (moved to sent/)."""
  item = outbox.read(path)
  if item is None:
    os.unlink(path)
    return False
  route, done = item["route"], set(item.get("done", []))
  logs, recording = drives.segment_logs(route)
  todo = [(n, p) for n, p in logs if n not in done]
  if not todo:
    if not recording:
      # the deleter can take a drive before it goes; with nothing sent it is dropped, not shown as sent
      if done:
        outbox.write(outbox.sent_path(route), {**item, "sent": time.time()})  # noqa: TID251
        # what the drive had, so its faults are known before anyone opens the logs
        outbox.report("drive", {"route": route, "segments_sent": len(done), **(drive_summary.load(route) or {})})
      else:
        cloudlog.warning(f"zoomlink: {route} was deleted before it was sent")
      os.unlink(path)
    return False

  n, log = todo[0]
  r = api.upload(log, route, n)
  if r.status_code == 429:
    cloudlog.error(f"zoomlink: upload quota reached, {route} stays queued")
  r.raise_for_status()
  item["done"] = sorted(done | {n})
  item["total"] = len(logs)
  outbox.write(path, item)
  return True


def main() -> None:
  params = Params()
  ident = identity.load()
  if ident is None:
    cloudlog.warning("zoomlink: no device key, nothing to do")
    while True:
      time.sleep(3600)
  os.nice(10)
  api = ZoomlinkApi(ident, params.get("DongleId"))
  cp_path = params.get_param_path("CarParamsPersistent")

  fp = None
  fp_mtime: float | None = None
  sent_hash: str | None = None
  last_checkin = 0.0
  interval = 86400
  enabled = True
  failures = 0

  while True:
    now = time.monotonic()
    summarized = False
    if params.get_bool("IsOffroad"):   # a drive's faults, for the send list: a few seconds of CPU, so offroad
      try:
        summarized = drive_summary.step(MAX_ROWS, onroad=lambda: not params.get_bool("IsOffroad"))
      except Exception:
        cloudlog.exception("zoomlink: drive summary")
    try:
      mtime: float | None = os.path.getmtime(cp_path)
    except OSError:
      mtime = None
    if mtime != fp_mtime:   # written once per car start
      fp, fp_mtime = fingerprint.build(params), mtime
    try:
      busy = False
      fp_hash = fp["hash"] if fp else None
      if not last_checkin or fp_hash != sent_hash or now - last_checkin > interval:
        resp = api.checkin(checkin_body(params, ident, fp))
        last_checkin, sent_hash = now, fp_hash
        enabled = bool(resp.get("enabled", True))
        interval = int(resp.get("checkin_interval_s", interval))
        if local_time.save(tz := resp.get("timezone")):
          cloudlog.info(f"zoomlink: time zone {tz}")

      if enabled:   # one request per pass, so a new check-in is never stuck behind a long drive
        send = {True: send_report, False: send_drive_segment}
        busy = any(send[outbox.is_report(p)](api, p) for p in outbox.items())
      failures = 0
      time.sleep(0 if busy or summarized else IDLE_S)
    except (requests.RequestException, OSError) as e:
      failures += 1
      wait = min(RETRY_MAX_S, 5 * 2 ** min(failures, 6)) * random.uniform(0.5, 1.0)
      cloudlog.info(f"zoomlink: {type(e).__name__}, retry in {wait:.0f} s")
      time.sleep(wait)


if __name__ == "__main__":
  main()
