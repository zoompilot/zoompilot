"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Where lagd keeps its estimate between drives. Each steer control type has its own: an angle EPS image
switches between torque and angle steering on one fingerprint, and the two are different plants. The
CarParams an estimate was written under is stored beside it and keys the restore, so a drive steered the
other way neither restores nor discards it. An angle EPS also reports its firmware, whose delay differs
by law: the firmware an estimate was learnt on is stored beside it too (firmware_lag.py).
"""
from opendbc.car.structs import car
from openpilot.common.params import Params

TORQUE_KEY = "LiveDelay"
ANGLE_KEY = "LiveDelayAngle"
CAR_PARAMS_SUFFIX = "CarParams"
FIRMWARE_SUFFIX = "Firmware"
LAG_CACHE_KEYS = tuple(k + s for k in (TORQUE_KEY, ANGLE_KEY) for s in ("", CAR_PARAMS_SUFFIX, FIRMWARE_SUFFIX))


def lag_cache_key(CP) -> str:
  if CP is None or CP.steerControlType == car.CarParams.SteerControlType.torque:
    return TORQUE_KEY
  return ANGLE_KEY


def read_lag_cache(params: Params, CP: car.CarParams) -> tuple[bytes | None, bytes | None, bool]:
  """The stored estimate for this steer control type, the CarParams it was written under, and whether it is this type's own"""
  key = lag_cache_key(CP)
  data = params.get(key)
  if data is not None:
    # an estimate from before the CarParams were stored beside it was written by the previous route
    return data, params.get(key + CAR_PARAMS_SUFFIX) or params.get("CarParamsPrevRoute"), True
  # LiveDelay held every type's estimate until 2026-12-08. Until a torque drive claims it, it is the previous route's
  if key != TORQUE_KEY and params.get(TORQUE_KEY + CAR_PARAMS_SUFFIX) is None:
    legacy, prev_cp = params.get(TORQUE_KEY), params.get("CarParamsPrevRoute")
    if legacy is not None and _steered_by_torque(prev_cp):
      # the last torque drive's estimate: claim it for the next one instead of restoring it here
      params.put(TORQUE_KEY + CAR_PARAMS_SUFFIX, prev_cp, block=True)
      return None, None, True
    return legacy, prev_cp, False
  return None, None, True


def _steered_by_torque(cp_bytes: bytes | None) -> bool:
  if cp_bytes is None:
    return False
  try:
    with car.CarParams.from_bytes(cp_bytes) as CP:
      return CP.steerControlType == car.CarParams.SteerControlType.torque
  except Exception:
    return False


def read_firmware_tag(params: Params, CP: car.CarParams) -> str | None:
  """The firmware this steer control type's estimate was learnt on; None for one learnt before any was reported"""
  return params.get(lag_cache_key(CP) + FIRMWARE_SUFFIX)


def read_cached_steer_delay(params: Params, CP: car.CarParams) -> float | None:
  """steerActuatorDelay of the CarParams this steer control type's estimate was written under"""
  key = lag_cache_key(CP)
  cp_bytes = params.get(key + CAR_PARAMS_SUFFIX) or params.get("CarParamsPrevRoute")
  if cp_bytes is None:
    return None
  try:
    with car.CarParams.from_bytes(cp_bytes) as cached:
      return float(cached.steerActuatorDelay)
  except Exception:
    return None


def write_lag_cache(params: Params, CP: car.CarParams, cp_bytes: bytes, lag_msg_dat: bytes, firmware: str | None = None) -> None:
  key = lag_cache_key(CP)
  params.put(key, lag_msg_dat)
  params.put(key + CAR_PARAMS_SUFFIX, cp_bytes)
  if firmware is not None:
    params.put(key + FIRMWARE_SUFFIX, firmware)


def remove_lag_cache(params: Params, CP: car.CarParams) -> None:
  key = lag_cache_key(CP)
  params.remove(key)
  params.remove(key + CAR_PARAMS_SUFFIX)
  params.remove(key + FIRMWARE_SUFFIX)
