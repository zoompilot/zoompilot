"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from opendbc.car import DT_CTRL, structs
from opendbc.car.can_definitions import CanData
from opendbc.car.volkswagen.values import CarControllerParams
from opendbc.sunnypilot.car.icbm_actuation_profile import get_actuation_profile
from opendbc.sunnypilot.car.intelligent_cruise_button_management_interface_base import IntelligentCruiseButtonManagementInterfaceBase

SendButtonState = structs.IntelligentCruiseButtonManagement.SendButtonState

# The +/- tips step the set speed (1 mph or km/h a tap on an ID.4). Not set or resume: engaged,
# the set tip sets the current speed, so a "decrease" would drop the set speed to it
BUTTON_SIGNALS = {
  SendButtonState.increase: "GRA_Tip_Hoch",
  SendButtonState.decrease: "GRA_Tip_Runter",
}
# GRA_ACC_01 signals copied from the stalk so the frame reads as its own
GRA_PASSTHROUGH = ("GRA_Hauptschalter", "GRA_Typ_Hauptschalter", "GRA_Codierung", "GRA_Tip_Stufe_2", "GRA_ButtonTypeInfo")


def create_set_speed_button(packer, bus, gra_stock_values, signal: str) -> CanData:
  values = {s: gra_stock_values[s] for s in GRA_PASSTHROUGH}
  values.update({
    "COUNTER": (gra_stock_values["COUNTER"] + 1) % 16,
    signal: 1,
  })
  return packer.make_can_msg("GRA_ACC_01", bus, values)


class MebIntelligentCruiseButtonManagement(IntelligentCruiseButtonManagementInterfaceBase):
  """MEB stock ACC. A tap is one GRA_ACC_01 frame right after the stalk's own, as the stock
  cancel and resume go; the safety passes the set speed buttons only while ACC is engaged.
  The car controller holds one beside sunnypilot's ICBM (icbm.py), which covers the other platforms."""

  def __init__(self, CP, CP_SP):
    super().__init__(CP, CP_SP)
    self.tap_period = 1. / get_actuation_profile(CP.brand).tap_rate_hz
    # GRA_ACC_01's driver buttons: a forged frame would hide the driver's own press
    self.gra_buttons = [b for b in CarControllerParams(CP).BUTTONS if b.can_addr == "GRA_ACC_01"]

  def update_icbm(self, CC_SP, CS, packer, frame, bus, gra_frame_free: bool) -> list[CanData]:
    """gra_frame_free: a GRA_ACC_01 frame is due and the stock cancel or resume doesn't own it."""
    can_sends: list[CanData] = []
    self.CC_SP = CC_SP
    self.ICBM = CC_SP.intelligentCruiseButtonManagement
    self.frame = frame

    if self.ICBM.sendButton == SendButtonState.none or not gra_frame_free or not CS.out.cruiseState.enabled:
      return can_sends
    if any(CS.gra_stock_values[b.can_msg] in b.values for b in self.gra_buttons):
      return can_sends

    if (self.frame - self.last_button_frame) * DT_CTRL >= self.tap_period:
      can_sends.append(create_set_speed_button(packer, bus, CS.gra_stock_values, BUTTON_SIGNALS[self.ICBM.sendButton]))
      self.last_button_frame = self.frame

    return can_sends
