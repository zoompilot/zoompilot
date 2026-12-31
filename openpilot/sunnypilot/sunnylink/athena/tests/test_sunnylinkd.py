"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import base64
import gzip
import json
from types import SimpleNamespace
from unittest import mock

import pytest

from openpilot.sunnypilot import jetlink_adapter
from openpilot.sunnypilot.models.model_name import DEFAULT_BIG_MODEL
from openpilot.sunnypilot.sunnylink.athena import sunnylinkd
from openpilot.common.params import Params
from openpilot.common.test import OpenpilotTestCase


class TestSunnylinkdMethods(OpenpilotTestCase):
  def setup_method(self):
    self.saved_params = []

    self.original_save = sunnylinkd.save_param_from_base64_encoded_string

    def mock_save_param(key, value, compression=False):
      self.saved_params.append((key, value, compression))

    sunnylinkd.save_param_from_base64_encoded_string = mock_save_param  # ty: ignore[invalid-assignment]

  def teardown_method(self):
    sunnylinkd.save_param_from_base64_encoded_string = self.original_save  # ty: ignore[invalid-assignment]

  def test_saveParams_blocked(self):
    blocked_params = {
      "GithubUsername": "attacker",
      "GithubSshKeys": "ssh-rsa attacker_key",
      "OnroadCycleRequested": "1",
    }

    sunnylinkd.saveParams(blocked_params)

    assert len(self.saved_params) == 0

  def test_saveParams_allowed(self):
    allowed_params = {
      "SpeedLimitOffset": "5",
      "MyCustomParam": "123"
    }

    sunnylinkd.saveParams(allowed_params)

    # verify content
    assert len(self.saved_params) == 2
    keys_saved = [p[0] for p in self.saved_params]
    assert "SpeedLimitOffset" in keys_saved
    assert "MyCustomParam" in keys_saved

  def test_saveParams_alpha_longitudinal(self):
    p = Params()
    alpha = base64.b64encode(b"1").decode()
    try:
      # engaged: refused
      p.put_bool("IsEngaged", True, block=True)
      sunnylinkd.saveParams({"AlphaLongitudinalEnabled": alpha})
      assert self.saved_params == []

      # offroad: saved, no cycle
      p.put_bool("IsEngaged", False, block=True)
      p.put_bool("IsOffroad", True, block=True)
      sunnylinkd.save_param_from_base64_encoded_string = self.original_save  # ty: ignore[invalid-assignment]
      sunnylinkd.saveParams({"AlphaLongitudinalEnabled": alpha})
      assert p.get_bool("AlphaLongitudinalEnabled")
      assert not p.get_bool("OnroadCycleRequested")

      # onroad, disengaged: a change cycles onroad, a repeat does not
      p.put_bool("IsOffroad", False, block=True)
      sunnylinkd.saveParams({"AlphaLongitudinalEnabled": alpha})
      assert not p.get_bool("OnroadCycleRequested")
      sunnylinkd.saveParams({"AlphaLongitudinalEnabled": base64.b64encode(b"0").decode()})
      assert not p.get_bool("AlphaLongitudinalEnabled")
      assert p.get_bool("OnroadCycleRequested")
    finally:
      for k in ("IsEngaged", "IsOffroad", "AlphaLongitudinalEnabled", "OnroadCycleRequested"):
        p.remove(k)

  def test_onroad_cycle_params_come_from_the_settings_schema(self):
    from openpilot.sunnypilot.sunnylink.athena.params_guard import onroad_cycle_params
    assert {"AlphaLongitudinalEnabled", "MazdaStockCruise", "ToyotaEnhancedBsm"} <= onroad_cycle_params()
    assert "IsMetric" not in onroad_cycle_params()

  def test_saveParams_blocked_eps_flash_and_test_modes(self):
    on = base64.b64encode(b"1").decode()
    keys = ("EpsFlashCommand", "EpsFlashLock", "EpsFlashPage", "EpsFlashSession", "EpsFlashStatus",
            "LateralExcitationMode", "LateralManeuverMode")
    p = Params()
    for k in keys:
      p.check_key(k)  # a real param: a misspelt entry would block nothing
    sunnylinkd.saveParams(dict.fromkeys(keys, on))
    assert self.saved_params == []

  def test_saveParams_angle_mode_offroad_only(self):
    """Refused onroad, engaged or not."""
    p = Params()
    off, on = base64.b64encode(b"0").decode(), base64.b64encode(b"1").decode()
    sunnylinkd.save_param_from_base64_encoded_string = self.original_save  # ty: ignore[invalid-assignment]
    try:
      p.put_bool("MazdaEpsAngleMode", True, block=True)
      p.put_bool("IsOffroad", False, block=True)
      for engaged in (True, False):
        p.put_bool("IsEngaged", engaged, block=True)
        sunnylinkd.saveParams({"MazdaEpsAngleMode": off})
        assert p.get_bool("MazdaEpsAngleMode") and not p.get_bool("OnroadCycleRequested")

      p.put_bool("IsEngaged", False, block=True)
      p.put_bool("IsOffroad", True, block=True)
      sunnylinkd.saveParams({"MazdaEpsAngleMode": off})
      assert not p.get_bool("MazdaEpsAngleMode") and not p.get_bool("OnroadCycleRequested")
      sunnylinkd.saveParams({"MazdaEpsAngleMode": on})
      assert p.get_bool("MazdaEpsAngleMode") and not p.get_bool("OnroadCycleRequested")
    finally:
      for k in ("IsEngaged", "IsOffroad", "MazdaEpsAngleMode", "OnroadCycleRequested"):
        p.remove(k)

  def test_saveParams_map_download_request(self):
    # as sunnylink sent it: the country title is plain text, the rest base64
    req = {"OsmLocationName": "VVM=", "OsmLocationTitle": "United States", "OsmLocal": "MQ==",
           "OsmDbUpdatesCheck": "MQ==", "OsmStateName": "T1I=", "OsmStateTitle": "T3JlZ29u"}
    sunnylinkd.save_param_from_base64_encoded_string = self.original_save  # ty: ignore[invalid-assignment]
    p = Params()
    try:
      sunnylinkd.dispatcher["saveParams"](req, False)
      assert p.get("OsmLocationName") == "US"
      assert p.get("OsmLocationTitle") == "United States"
      assert p.get("OsmStateName") == "OR"
      assert p.get("OsmStateTitle") == "Oregon"
      assert p.get_bool("OsmLocal") and p.get_bool("OsmDbUpdatesCheck")
    finally:
      for k in req:
        p.remove(k)

  def test_saveParams_plain_text_that_reads_as_base64(self):
    sunnylinkd.save_param_from_base64_encoded_string = self.original_save  # ty: ignore[invalid-assignment]
    p = Params()
    try:
      sunnylinkd.dispatcher["saveParams"]({"OsmLocationTitle": "Peru"}, False)
      assert p.get("OsmLocationTitle") == "Peru"
    finally:
      p.remove("OsmLocationTitle")

  def test_saveParams_rejects_control_chars(self):
    with pytest.raises(TypeError):
      sunnylinkd.dispatcher["saveParams"]({"SpeedLimitOffset": "5\n"}, False)

  def test_saveParams_offroad_mode_redirected(self):
    sunnylinkd.saveParams({"OffroadMode": "MQ=="})
    assert self.saved_params == [("OffroadModeRequested", "MQ==", False)]

  def test_saveParams_force_offroad_only_turns_off_while_engaged(self):
    p = Params()
    off, on = base64.b64encode(b"0").decode(), base64.b64encode(b"1").decode()
    sunnylinkd.save_param_from_base64_encoded_string = self.original_save  # ty: ignore[invalid-assignment]
    try:
      p.put_bool("IsEngaged", True, block=True)
      for key in ("OffroadMode", "OffroadModeRequested"):
        sunnylinkd.saveParams({key: on})
        assert not p.get_bool("OffroadModeRequested")

      p.put_bool("IsEngaged", False, block=True)
      sunnylinkd.saveParams({"OffroadModeRequested": on})
      assert p.get_bool("OffroadModeRequested")

      p.put_bool("IsEngaged", True, block=True)
      sunnylinkd.saveParams({"OffroadModeRequested": off})
      assert not p.get_bool("OffroadModeRequested")
    finally:
      for k in ("IsEngaged", "OffroadModeRequested"):
        p.remove(k)

  def test_saveParams_mixed(self):
    mixed_params = {
      "GithubUsername": "attacker",
      "SpeedLimitOffset": "10"
    }

    sunnylinkd.saveParams(mixed_params)

    # should save allowed one
    assert len(self.saved_params) == 1
    assert self.saved_params[0][0] == "SpeedLimitOffset"
    assert self.saved_params[0][1] == "10"

  def test_getParamsMetadata_default_big_model(self):
    jetlink = SimpleNamespace(default_model="Cinque Terre V3 Model")
    for chestnut, expected in ((False, "Cinque Terre V3 Model"), (True, DEFAULT_BIG_MODEL)):
      with mock.patch.object(sunnylinkd, 'chestnut_present', return_value=chestnut), \
           mock.patch.object(jetlink_adapter, 'status', return_value=jetlink):
        schema = json.loads(gzip.decompress(base64.b64decode(sunnylinkd.getParamsMetadata())))
      assert schema["default_big_model"] == expected

  def test_saveParams_refuses_local_and_bluetooth_params(self):
    sunnylinkd.saveParams({
      "SunnylinkLocalBleGrants": "e30=",
      "SunnylinkLocalConnectPhoneRequest": "e30=",
      "AthenadUploadQueue": "W10=",
      "BluetoothAllowed": "MQ==",
      "BluetoothEnabled": "MQ==",
      "SpeedLimitOffset": "5",
    })

    assert [p[0] for p in self.saved_params] == ["SpeedLimitOffset"]

  def test_local_params_are_hidden(self, mocker):
    params = mocker.patch.object(sunnylinkd, "Params").return_value
    params.all_keys.return_value = [b"SunnylinkEnabled", b"SunnylinkLocalBleGrants", b"SunnylinkLocalConnectPhoneWindow"]
    mocker.patch.object(sunnylinkd, "get_param_as_byte", return_value=b"1")

    assert sunnylinkd.getParamsAllKeys() == ["SunnylinkEnabled"]
    response = sunnylinkd.getParams(["SunnylinkEnabled", "SunnylinkLocalBleGrants", "SunnylinkLocalConnectPhoneWindow"])
    assert set(response) == {"SunnylinkEnabled", "params"}
    assert "SunnylinkLocal" not in response["params"]

  def test_toggleLogUpload_survives_session_process(self):
    sunnylinkd.DISALLOW_LOG_UPLOAD.clear()
    session = sunnylinkd.fork(sunnylinkd.toggleLogUpload, False)
    session.join()
    assert sunnylinkd.DISALLOW_LOG_UPLOAD.is_set()
    sunnylinkd.DISALLOW_LOG_UPLOAD.clear()
