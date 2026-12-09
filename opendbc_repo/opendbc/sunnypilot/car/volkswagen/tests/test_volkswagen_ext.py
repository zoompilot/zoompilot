"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

MEB extensions: the cluster speed limit (VZE_04), stock ACC with openpilot longitudinal behind the
alpha toggle, and ICBM's GRA_ACC_01 taps.
"""
from types import SimpleNamespace

import pytest

from opendbc.can import CANPacker, CANParser
from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.volkswagen.interface import CarInterface
from opendbc.car.volkswagen.values import CAR, DBC, NetworkLocation
from opendbc.sunnypilot.car.volkswagen.carstate_ext import VzeSpeedLimit
from opendbc.sunnypilot.car.volkswagen.icbm_meb import MebIntelligentCruiseButtonManagement
from opendbc.sunnypilot.car.volkswagen.values_ext import VolkswagenSafetyFlagsSP

SendButtonState = structs.IntelligentCruiseButtonManagement.SendButtonState
MEB = CAR.VOLKSWAGEN_ID4_MK1
DBC_PT = DBC[MEB]["pt"]


def vze(raw, mode=1):
  return {"VZE_Verkehrszeichen_1": raw, "VZE_Anzeigemodus": mode}


class TestVzeSpeedLimit:
  def test_units(self):
    assert VzeSpeedLimit().update(vze(55, mode=1)) == pytest.approx(55 * CV.MPH_TO_MS)
    assert VzeSpeedLimit().update(vze(100, mode=0)) == pytest.approx(100 * CV.KPH_TO_MS)

  def test_no_sign_and_unlimited(self):
    limit = VzeSpeedLimit()
    assert limit.update(vze(0)) == 0.
    assert limit.update(vze(520, mode=0)) == 0.

  def test_misread_drop_rejected_until_sign_changes(self):
    limit = VzeSpeedLimit()
    assert limit.update(vze(55)) > 0.
    assert limit.update(vze(10)) == 0.        # under 30% of 55: a misread
    assert limit.update(vze(10)) == 0.        # still the same reading
    assert limit.update(vze(0)) == 0.         # sign gone
    assert limit.update(vze(10)) == 0.        # judged against the last accepted limit again
    assert limit.update(vze(40)) == pytest.approx(40 * CV.MPH_TO_MS)
    assert limit.update(vze(25)) == pytest.approx(25 * CV.MPH_TO_MS)

  def test_decodes_from_can(self):
    packer = CANPacker(DBC_PT)
    parser = CANParser(DBC_PT, [("VZE_04", float("nan"))], 0)
    msg = packer.make_can_msg("VZE_04", 0, {"VZE_Verkehrszeichen_1": 55, "VZE_Anzeigemodus": 1})
    parser.update([(0, [msg])])
    assert VzeSpeedLimit().update(parser.vl["VZE_04"]) == pytest.approx(55 * CV.MPH_TO_MS)


def get_params(alpha_long: bool, gateway: bool = True):
  fingerprint = gen_empty_fingerprint()
  if gateway:
    fingerprint[1][0x13D] = 32  # QFK_01 behind the gateway harness
  CP = CarInterface.get_params(MEB, fingerprint, [], alpha_long, False, False)
  CP_SP = CarInterface.get_params_sp(CP, MEB, fingerprint, [], alpha_long, False, False)
  return CP, CP_SP


class TestMebLongitudinal:
  def test_stock_acc_by_default(self):
    CP, CP_SP = get_params(alpha_long=False)
    assert CP.networkLocation == NetworkLocation.gateway
    assert CP.alphaLongitudinalAvailable
    assert not CP.openpilotLongitudinalControl and CP.pcmCruise
    assert CP_SP.safetyParam & VolkswagenSafetyFlagsSP.MEB_STOCK_ACC
    assert CP_SP.intelligentCruiseButtonManagementAvailable

  def test_alpha_long(self):
    CP, CP_SP = get_params(alpha_long=True)
    assert CP.openpilotLongitudinalControl and not CP.pcmCruise
    assert not CP_SP.safetyParam & VolkswagenSafetyFlagsSP.MEB_STOCK_ACC
    assert not CP_SP.intelligentCruiseButtonManagementAvailable

  def test_camera_harness_stays_stock(self):
    CP, CP_SP = get_params(alpha_long=True, gateway=False)
    assert not CP.alphaLongitudinalAvailable
    assert not CP.openpilotLongitudinalControl
    assert CP_SP.safetyParam & VolkswagenSafetyFlagsSP.MEB_STOCK_ACC


GRA_IDLE = {"COUNTER": 3, "GRA_Hauptschalter": 1, "GRA_Typ_Hauptschalter": 0, "GRA_Codierung": 2, "GRA_Tip_Stufe_2": 0,
            "GRA_ButtonTypeInfo": 0, "GRA_Abbrechen": 0, "GRA_Tip_Setzen": 0, "GRA_Tip_Hoch": 0, "GRA_Tip_Runter": 0,
            "GRA_Tip_Wiederaufnahme": 0, "GRA_Verstellung_Zeitluecke": 0}


class TestIcbm:
  def setup_method(self):
    CP, CP_SP = get_params(alpha_long=False)
    self.icbm = MebIntelligentCruiseButtonManagement(CP, CP_SP)
    self.packer = CANPacker(DBC_PT)
    self.parser = CANParser(DBC_PT, [("GRA_ACC_01", float("nan"))], 2)

  def send(self, button, frame=100, enabled=True, gra=None, ready=True):
    CC_SP = structs.CarControlSP()
    CC_SP.intelligentCruiseButtonManagement.sendButton = button
    CS = SimpleNamespace(out=SimpleNamespace(cruiseState=SimpleNamespace(enabled=enabled)), gra_stock_values=gra or GRA_IDLE)
    return self.icbm.update_icbm(CC_SP, CS, self.packer, frame, 2, ready)

  @pytest.mark.parametrize("button, signal", [(SendButtonState.increase, "GRA_Tip_Hoch"),
                                              (SendButtonState.decrease, "GRA_Tip_Runter")])
  def test_tap(self, button, signal):
    sends = self.send(button)
    assert len(sends) == 1
    self.parser.update([(0, sends)])
    gra = self.parser.vl["GRA_ACC_01"]
    assert gra[signal] == 1
    assert gra["COUNTER"] == 4
    assert gra["GRA_Hauptschalter"] == 1 and gra["GRA_Codierung"] == 2
    assert sum(gra[s] for s in ("GRA_Abbrechen", "GRA_Tip_Setzen", "GRA_Tip_Hoch", "GRA_Tip_Runter", "GRA_Tip_Wiederaufnahme")) == 1

  def test_tap_pacing(self):
    assert len(self.send(SendButtonState.increase, frame=100)) == 1
    assert len(self.send(SendButtonState.increase, frame=110)) == 0  # 0.1 s: under the 5 Hz floor
    assert len(self.send(SendButtonState.increase, frame=120)) == 1

  def test_suppressed(self):
    assert self.send(SendButtonState.none) == []
    assert self.send(SendButtonState.increase, enabled=False) == []
    assert self.send(SendButtonState.increase, ready=False) == []
    assert self.send(SendButtonState.increase, gra={**GRA_IDLE, "GRA_Tip_Hoch": 1}) == []
    assert self.send(SendButtonState.increase, gra={**GRA_IDLE, "GRA_Verstellung_Zeitluecke": 3}) == []


class TestMadsButtonEvents:
  """update_mads appends to the cruise button events update_meb already set on a capnp builder"""

  def test_cruise_events_survive_the_lkas_button(self):
    from opendbc.sunnypilot.car.volkswagen.mads import MadsCarState
    ButtonType = structs.CarState.ButtonEvent.Type
    mads = MadsCarState(structs.CarParams(), structs.CarParamsSP())
    ret = structs.CarState()
    ret.buttonEvents = [structs.CarState.ButtonEvent(type=ButtonType.setCruise, pressed=False)]
    mads.update_mads(ret, SimpleNamespace(vl={"SMLS_01": {"FAS_Taster": 1}}))
    assert [(be.type, be.pressed) for be in ret.buttonEvents] == [(ButtonType.setCruise, False), (ButtonType.lkas, True)]

  def test_cruise_events_untouched_without_the_lkas_button(self):
    from opendbc.sunnypilot.car.volkswagen.mads import MadsCarState
    ButtonType = structs.CarState.ButtonEvent.Type
    mads = MadsCarState(structs.CarParams(), structs.CarParamsSP())
    ret = structs.CarState()
    ret.buttonEvents = [structs.CarState.ButtonEvent(type=ButtonType.resumeCruise, pressed=True)]
    mads.update_mads(ret, SimpleNamespace(vl={"SMLS_01": {"FAS_Taster": 0}}))
    assert [(be.type, be.pressed) for be in ret.buttonEvents] == [(ButtonType.resumeCruise, True)]
