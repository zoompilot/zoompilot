"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The car as zoomlink reports it: the platform, how it was fingerprinted, and every module firmware exactly as the car
answered (bytes as hex, plus the printable text). Read from CarParamsPersistent, which card writes when the car
starts, so there is nothing to send until the first ignition. The VIN is never sent.
"""
import hashlib
import json

from opendbc.car.structs import car
from openpilot.cereal import custom, messaging
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

CP_FIELDS = (
  "brand", "carFingerprint", "fuzzyFingerprint", "fingerprintSource", "flags", "openpilotLongitudinalControl",
  "alphaLongitudinalAvailable", "pcmCruise", "steerControlType", "radarUnavailable", "networkLocation",
  "transmissionType", "dashcamOnly", "passive",
)


def _text(raw: bytes) -> str:
  return "".join(chr(b) if 32 <= b < 127 else "." for b in raw)


def _fw(f) -> dict:
  return {
    "ecu": str(f.ecu), "address": f.address, "subAddress": f.subAddress, "responseAddress": f.responseAddress,
    "bus": f.bus, "brand": f.brand, "logging": f.logging, "obdMultiplexing": f.obdMultiplexing,
    "request": [bytes(r).hex() for r in f.request], "hex": bytes(f.fwVersion).hex(), "text": _text(bytes(f.fwVersion)),
  }


def _plain(v):
  if hasattr(v, "to_dict"):
    return v.to_dict()
  if isinstance(v, bytes):
    return v.hex()
  return v if isinstance(v, (bool, int, float, str, type(None))) else str(v)


def build(params: Params) -> dict | None:
  """The fingerprint to send, or None before the car has started with zoompilot."""
  cp_bytes = params.get("CarParamsPersistent")
  if not cp_bytes:
    return None
  try:
    CP = messaging.log_from_bytes(cp_bytes, car.CarParams)
  except Exception:
    cloudlog.exception("zoomlink: could not read CarParamsPersistent")
    return None
  if not CP.carFingerprint:
    return None

  out_params = {k: _plain(getattr(CP, k)) for k in CP_FIELDS if hasattr(CP, k)}
  out_params["safetyModels"] = [str(s.safetyModel) for s in CP.safetyConfigs]
  cp_sp_bytes = params.get("CarParamsSPPersistent")
  if cp_sp_bytes:
    try:
      out_params["sp"] = messaging.log_from_bytes(cp_sp_bytes, custom.CarParamsSP).to_dict()
    except Exception:
      cloudlog.exception("zoomlink: could not read CarParamsSPPersistent")
  bundle = params.get("CarPlatformBundle")
  if bundle:
    out_params["forcedPlatform"] = bundle.get("platform")

  fw = sorted((_fw(f) for f in CP.carFw), key=lambda f: (f["ecu"], f["address"], f["subAddress"], f["bus"], f["hex"]))
  body = {"platform": CP.carFingerprint, "brand": CP.brand, "fw": fw, "params": out_params}
  body["hash"] = hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
  return body
