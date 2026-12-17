"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

zoomlink's three calls. Every request carries a short JWT signed with the device key, with the public key inside
(`pk`): the server takes the device id from that key, so there is no registration step. A token is signed per
request, so one made before the clock was set never outlives the clock fix.
"""
import os

import requests

from openpilot.common.api.base import BaseApi
from openpilot.common.utils import get_upload_stream
from openpilot.sunnypilot.zoomlink.identity import Identity

API_HOST = os.getenv("ZOOMLINK_API_HOST", "https://zoomlink.zephleggett.workers.dev")
TIMEOUT = 20
LOG_FILE = "rlog.zst"


class ZoomlinkApi(BaseApi):
  def __init__(self, ident: Identity, dongle_id: str | None = None, host: str = API_HOST):
    super().__init__(dongle_id, host.rstrip("/"), user_agent="zoompilot-")
    self.ident = ident
    self.session = requests.Session()

  def _token(self) -> str:
    return self._get_token(pk=self.ident.pk)

  def checkin(self, body: dict) -> dict:
    r = self.post("v1/checkin", json=body, access_token=self._token(), session=self.session, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json()

  def report(self, kind: str, t: float, body) -> requests.Response:
    return self.post("v1/report", json={"kind": kind, "t": int(t), "body": body}, access_token=self._token(),
                     session=self.session, timeout=TIMEOUT)

  def upload(self, path: str, route: str, segment: int) -> requests.Response:
    stream, size = get_upload_stream(path, False)
    with stream:
      headers = {"Authorization": "JWT " + self._token(), "Content-Length": str(size), "Content-Type": "application/octet-stream"}
      return self.session.put(f"{self.api_host}/v1/upload/{route}/{segment}/{LOG_FILE}", data=stream, headers=headers,
                              timeout=(TIMEOUT, 120))
