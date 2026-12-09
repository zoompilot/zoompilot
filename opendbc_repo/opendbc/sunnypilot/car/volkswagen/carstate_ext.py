"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from opendbc.can import CANParser
from opendbc.car import structs
from opendbc.car.common.conversions import Conversions as CV

VZE_UNLIMITED = 520  # VZE_Verkehrszeichen_1 "Unbegrenzt"
VZE_MODE_USA = 1     # VZE_Anzeigemodus: the cluster shows mph
# A reading below this share of the last accepted limit is taken for a misread (a truck's "10",
# a ramp sign) rather than a real drop, and shows no limit
VZE_MIN_DROP_RATIO = 0.3
ACC_19_NO_SETPOINT = 90.  # m/s, ACC_Wunschgeschw_02 1023 "keine_Anzeige" is 327 km/h


class VzeSpeedLimit:
  """The limit the MEB cluster shows, from VZE_04: its own fusion of camera, map and legal limit."""

  def __init__(self):
    self.last_accepted = 0.   # m/s, kept through gaps with no sign

  def update(self, vze) -> float:
    raw = vze["VZE_Verkehrszeichen_1"]
    if raw <= 0 or raw >= VZE_UNLIMITED:
      return 0.

    limit = raw * (CV.MPH_TO_MS if vze["VZE_Anzeigemodus"] == VZE_MODE_USA else CV.KPH_TO_MS)
    if limit < VZE_MIN_DROP_RATIO * self.last_accepted:
      return 0.
    self.last_accepted = limit
    return limit


class CarStateExt:
  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP):
    self.CP = CP
    self.CP_SP = CP_SP
    self.vze_speed_limit = VzeSpeedLimit()

  @staticmethod
  def get_parser(cam_messages: list) -> None:
    # MEB. From the camera, so on its side of either harness. Missing on cars without sign recognition
    cam_messages.append(("VZE_04", float("nan")))

  def update_ext(self, ret: structs.CarState, ret_sp: structs.CarStateSP, cam_cp: CANParser, ext_cp: CANParser) -> None:
    """MEB, after update_meb."""
    ret_sp.speedLimit = self.vze_speed_limit.update(cam_cp.vl["VZE_04"])

    if self.CP.pcmCruise:
      # stock ACC: its set speed and limiter mode from the radar's cluster message, over update_meb's
      # Motor_51 limiter flag; update_meb leaves standstill unset
      acc_19 = ext_cp.vl["ACC_19"]
      ret.cruiseState.nonAdaptive = bool(acc_19["ACC_Limiter_Mode"])
      speed = acc_19["ACC_Wunschgeschw_02"] * CV.KPH_TO_MS
      ret.cruiseState.speed = speed if speed <= ACC_19_NO_SETPOINT else 0.
      ret.cruiseState.standstill = self.esp_hold_confirmation
