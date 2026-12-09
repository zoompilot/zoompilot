"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Shared builders for the Mazda tests. Everything the controller and carstate read is a real
object here: CarParams from CarInterface.get_params, capnp CarState / CarControl messages,
the port's own CarState class seeded through its public attributes, and CANPacker /
CANParser round trips for the frames on the wire.
"""
import inspect

import pytest

from opendbc.can import CANPacker, CANParser
from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.mazda.carcontroller import CarController
from opendbc.car.mazda.carstate import CarState, CAM_LANEINFO_FRESH_FRAMES, FSC_SETTLE_FRAMES, STOCK_RADAR_ALIVE_FRAMES, STOCK_RADAR_GUARD_FRAMES
from opendbc.car.mazda.interface import CarInterface
from opendbc.car.mazda.values import CAR, CarControllerParams

DBC_NAME = "mazda_2017"

Ecu = structs.CarParams.Ecu

LongCtrlState = structs.CarControl.Actuators.LongControlState
VisualAlert = structs.CarControl.HUDControl.VisualAlert
SendButtonState = structs.IntelligentCruiseButtonManagement.SendButtonState

# addresses the tests read back off the bus
CRZ_BTNS = 0x9d
CRZ_INFO = 0x21b
CRZ_CTRL = 0x21c
CAM_LKAS = 0x243
CAM_LANEINFO = 0x440
RADAR_STATIC = 0x499
RADAR_UDS = 0x764

MSG_NAMES = {
  CRZ_BTNS: "CRZ_BTNS",
  CRZ_INFO: "CRZ_INFO",
  CRZ_CTRL: "CRZ_CTRL",
  CAM_LKAS: "CAM_LKAS",
  CAM_LANEINFO: "CAM_LANEINFO",
  0x21f: "CRZ_EVENTS",
}

SESSION_PROG_DAT = bytes([0x02, 0x10, 0x02, 0, 0, 0, 0, 0])
SESSION_DFLT_DAT = bytes([0x02, 0x10, 0x01, 0, 0, 0, 0, 0])
TESTER_PRESENT_DAT = bytes([0x02, 0x3e, 0x80, 0, 0, 0, 0, 0])


# CarParams and port objects

def car_fw(ecu, address: int, version: bytes) -> structs.CarParams.CarFw:
  fw = structs.CarParams.CarFw()
  fw.ecu = ecu
  fw.address = address
  fw.subAddress = 0
  fw.fwVersion = version
  fw.brand = 'mazda'
  return fw


def eps_fw(version: bytes) -> list[structs.CarParams.CarFw]:
  return [car_fw(Ecu.eps, 0x730, version)]


def radar_fw(version: bytes) -> structs.CarParams.CarFw:
  return car_fw(Ecu.fwdRadar, 0x764, version)


def car_params(candidate=CAR.MAZDA_CX5_2022, alpha_long=False, car_fw=None) -> structs.CarParams:
  return CarInterface.get_params(candidate, gen_empty_fingerprint(), car_fw or [],
                                 alpha_long=alpha_long, is_release=False, docs=False)


def car_params_sp(CP, candidate=CAR.MAZDA_CX5_2022, alpha_long=False, car_fw=None) -> structs.CarParamsSP:
  return CarInterface.get_params_sp(CP, candidate, gen_empty_fingerprint(), car_fw or [],
                                    alpha_long=alpha_long, is_release_sp=False, docs=False)


def cx5_2022_params(alpha_long=False) -> structs.CarParams:
  return car_params(CAR.MAZDA_CX5_2022, alpha_long=alpha_long)


def controller_params(candidate=CAR.MAZDA_CX5_2022, car_fw=None) -> CarControllerParams:
  """CarControllerParams for a real CarParams: the CX-5 2022 tune, a swapped EPS, or stock."""
  return CarControllerParams(car_params(candidate, car_fw=car_fw))


def car_interface(alpha_long=True, candidate=CAR.MAZDA_CX5_2022, car_fw=None) -> CarInterface:
  CP = car_params(candidate, alpha_long=alpha_long, car_fw=car_fw)
  CP_SP = car_params_sp(CP, candidate, alpha_long=alpha_long, car_fw=car_fw)
  return CarInterface(CP, CP_SP)


def car_controller(alpha_long=True, candidate=CAR.MAZDA_CX5_2022) -> CarController:
  CP = car_params(candidate, alpha_long=alpha_long)
  CP_SP = car_params_sp(CP, candidate, alpha_long=alpha_long)
  assert CP.openpilotLongitudinalControl == alpha_long
  return CarController({Bus.pt: DBC_NAME}, CP, CP_SP)


# capnp messages

def car_state(standstill=False, gas=False, brake_pressed=False, v_ego=0., driver_torque=0.,
              steering_pressed=False, available=True, cruise_engaged=False, can_valid=True) -> structs.CarState:
  """structs.CarState with the fields the controller reads off CS.out."""
  ret = structs.CarState()
  ret.canValid = can_valid
  ret.standstill = standstill
  ret.gasPressed = gas
  ret.brakePressed = brake_pressed
  ret.vEgoRaw = v_ego
  ret.vEgo = v_ego
  ret.steeringTorque = driver_torque
  ret.steeringPressed = steering_pressed
  ret.cruiseState.available = available
  ret.cruiseState.enabled = cruise_engaged
  return ret


def car_control(enabled=None, long_active=True, lat_active=False, accel=0.5, torque=0.,
                long_state=LongCtrlState.pid, cancel=False, resume=False, lead_visible=True, gap=2,
                visual_alert=VisualAlert.none):
  """structs.CarControl reader, as card hands it to the controller. openpilot is enabled
  whenever it is longitudinally active; a gas override is the case where it stays enabled
  with longActive low."""
  cc = structs.CarControl()
  cc.enabled = long_active if enabled is None else enabled
  cc.longActive = long_active
  cc.latActive = lat_active
  cc.actuators.accel = accel
  cc.actuators.torque = torque
  cc.actuators.longControlState = long_state
  cc.cruiseControl.cancel = cancel
  cc.cruiseControl.resume = resume
  cc.hudControl.leadVisible = lead_visible
  cc.hudControl.leadDistanceBars = gap
  cc.hudControl.visualAlert = visual_alert
  return cc.as_reader()


def car_control_sp(handback=False, lead_d_rel=12.0, lead_v_rel=0.0, send_button=SendButtonState.none,
                    mads_active=False) -> structs.CarControlSP:
  cc_sp = structs.CarControlSP()
  cc_sp.stockEcuHandBack = handback
  cc_sp.leadOne.dRel = lead_d_rel
  cc_sp.leadOne.vRel = lead_v_rel
  cc_sp.intelligentCruiseButtonManagement.sendButton = send_button
  cc_sp.mads.active = mads_active
  return cc_sp


# CarState seeded without a bus

def set_car_state(cs: CarState, out=None, *, body_hold=False, friction_braking=False, stock_radar_alive=False, stock_radar_gone=None,
                  fsc_settled=True, radar_was_silenced=False, radar_session_refused=False,
                  radar_bus_healthy=True,
                  lkas_blocked=False, lkas_effective=0, steer_startup_hold=False, lkas_allowed_speed=True, hud_fitted=True, lkas_rejected=0,
                  crz_btns_counter=0, hbc_request=False,
                  cancel_button=0, accel_button=0, decel_button=0,
                  tja_button=0, mrcc_button=0,
                  mrcc_armed_raw=False, cruise_available=None, cruise_enabled=None,
                  cam_laneinfo_raw=None, cam_laneinfo_live=False,
                  **out_kwargs) -> CarState:
  """Put the controller-facing state of a real CarState where a test wants it.

  Every keyword is reset to its default on each call, so a test that drives frame by frame
  gets the same semantics as a fresh state each frame. The stock-radar and FSC properties are
  derived from their frame counters, so those are what get seeded: a silent radar reads as
  gone (guard-long silence) unless a test is about the gap between the two windows.
  The filtered cruise fields mirror cruiseState unless a test overrides them explicitly,
  which is how a brake-dropout (raw low, filtered held) is staged.
  """
  cs.out = out if out is not None else car_state(**out_kwargs)
  cs.eps_speed = cs.out.vEgoRaw
  cs.body_hold = body_hold
  cs.friction_braking = friction_braking
  cs.cruise_enabled = cs.out.cruiseState.enabled if cruise_enabled is None else cruise_enabled
  cs.cruise_available = cs.out.cruiseState.available if cruise_available is None else cruise_available
  cs.stock_radar_seen = True
  cs.radar_bus_healthy = radar_bus_healthy
  if stock_radar_gone is None:
    stock_radar_gone = not stock_radar_alive
  if stock_radar_alive:
    cs.stock_radar_silent_frames = 0
  elif stock_radar_gone:
    cs.stock_radar_silent_frames = STOCK_RADAR_GUARD_FRAMES
  else:
    cs.stock_radar_silent_frames = STOCK_RADAR_ALIVE_FRAMES
  cs.fsc_settled_frames = FSC_SETTLE_FRAMES if fsc_settled else 0
  cs.radar_was_silenced = radar_was_silenced
  cs.radar_session_refused = radar_session_refused
  cs.lkas_blocked = lkas_blocked
  cs.lkas_effective = lkas_effective
  cs.steer_startup_hold = steer_startup_hold
  cs.lkas_allowed_speed = lkas_allowed_speed
  cs.hud_fitted = hud_fitted
  cs.lkas_rejected = lkas_rejected
  cs.crz_btns_counter = crz_btns_counter
  cs.hbc_request = hbc_request
  cs.cancel_button = cancel_button
  cs.accel_button = accel_button
  cs.decel_button = decel_button
  cs.tja_button = tja_button
  cs.mrcc_button = mrcc_button
  cs.mrcc_armed_raw = mrcc_armed_raw
  cs.cam_laneinfo_raw = cam_laneinfo_raw
  cs.cam_laneinfo_stale_frames = 0 if cam_laneinfo_live else CAM_LANEINFO_FRESH_FRAMES
  return cs


def mazda_car_state(CP, CP_SP, **kwargs) -> CarState:
  """The port's own CarState, with the camera pass-through dicts a real parser hands it."""
  cs = CarState(CP, CP_SP)
  parsers = CarState.get_can_parsers(CP, CP_SP)
  cs.cam_lkas = parsers[Bus.cam].vl["CAM_LKAS"]
  cs.cam_laneinfo = parsers[Bus.cam].vl["CAM_LANEINFO"]
  return set_car_state(cs, **kwargs)


_CC_KEYS = set(inspect.signature(car_control).parameters)
_CC_SP_KEYS = set(inspect.signature(car_control_sp).parameters)
_OUT_KEYS = set(inspect.signature(car_state).parameters)
_CS_KEYS = set(inspect.signature(set_car_state).parameters) - {"cs", "out", "out_kwargs"}


def split_inputs(kwargs):
  """Route one flat keyword set to car_control, car_control_sp and set_car_state."""
  cc_kw, cc_sp_kw, cs_kw = {}, {}, {}
  for k, v in kwargs.items():
    if k in _CC_KEYS:
      cc_kw[k] = v
    elif k in _CC_SP_KEYS:
      cc_sp_kw[k] = v
    elif k in _CS_KEYS or k in _OUT_KEYS:
      cs_kw[k] = v
    else:
      raise TypeError(f"unknown input {k!r}")
  return cc_kw, cc_sp_kw, cs_kw


def step(cc: CarController, cs: CarState, **kwargs):
  """One full CarController.update() frame. Returns (actuators, can_sends)."""
  cc_kw, cc_sp_kw, cs_kw = split_inputs(kwargs)
  set_car_state(cs, **cs_kw)
  return cc.update(car_control(**cc_kw), car_control_sp(**cc_sp_kw), cs, 0)


def step_long(cc: CarController, cs: CarState, **kwargs):
  """One update_longitudinal() frame, advancing the controller's frame counter."""
  cc_kw, cc_sp_kw, cs_kw = split_inputs(kwargs)
  set_car_state(cs, **cs_kw)
  sends = cc.update_longitudinal(car_control(**cc_kw), car_control_sp(**cc_sp_kw), cs)
  cc.frame += 1
  return sends


# Wire frames

def packer() -> CANPacker:
  return CANPacker(DBC_NAME)


def parse_frame(addr, dat, bus=0) -> dict:
  """The DBC's view of one frame, so a test can assert on signal values."""
  msg = MSG_NAMES[addr]
  cp = CANParser(DBC_NAME, [(msg, float("nan"))], bus)
  cp.update([(0, [(addr, dat, bus)])])
  return dict(cp.vl[msg])


def frames(sends, addr, bus=0) -> list[bytes]:
  return [d for a, d, b in sends if a == addr and b == bus]


def frame(sends, addr, bus=0) -> bytes | None:
  return next(iter(frames(sends, addr, bus)), None)


def addrs(sends) -> list[int]:
  return [a for a, _, _ in sends]


def hands_code(dat) -> tuple[int, int, int]:
  """(HANDS_WARN_3_BITS, HANDS_ON_STEER_WARN, HANDS_ON_STEER_WARN_2) from a CAM_LANEINFO frame."""
  v = parse_frame(CAM_LANEINFO, dat)
  return int(v["HANDS_WARN_3_BITS"]), int(v["HANDS_ON_STEER_WARN"]), int(v["HANDS_ON_STEER_WARN_2"])


def crz_info(dat) -> tuple[int, bool, bool]:
  """(ACCEL_CMD raw, STOPPING, RESUME_UNLATCHING) from a CRZ_INFO frame."""
  v = parse_frame(CRZ_INFO, dat)
  return round(v["ACCEL_CMD"] * 1024), bool(v["STOPPING"]), bool(v["RESUME_UNLATCHING"])


def accel_cmd_raw(sends, bus=0) -> int | None:
  dat = frame(sends, CRZ_INFO, bus)
  return None if dat is None else crz_info(dat)[0]


def crz_ctrl_lead(dat) -> tuple[int, int]:
  """(RADAR_HAS_LEAD, RADAR_LEAD_RELATIVE_DISTANCE) from a CRZ_CTRL frame."""
  v = parse_frame(CRZ_CTRL, dat)
  return int(v["RADAR_HAS_LEAD"]), int(v["RADAR_LEAD_RELATIVE_DISTANCE"])


def crz_ctrl_hands_off(dat) -> tuple[int, int]:
  """(HANDS_OFF_STEERING, HANDS_ON_STEER_WARN) from a CRZ_CTRL frame."""
  v = parse_frame(CRZ_CTRL, dat)
  return int(v["HANDS_OFF_STEERING"]), int(v["HANDS_ON_STEER_WARN"])


# fixtures

@pytest.fixture(name="packer")
def packer_fixture() -> CANPacker:
  return packer()


@pytest.fixture
def cc() -> CarController:
  """An alpha-long CX-5 2022 controller."""
  return car_controller(alpha_long=True)


@pytest.fixture
def stock_cc() -> CarController:
  """A CX-5 2022 controller with the stock MRCC still in charge of longitudinal."""
  return car_controller(alpha_long=False)


@pytest.fixture
def cs(cc) -> CarState:
  return mazda_car_state(cc.CP, cc.CP_SP)


@pytest.fixture
def stock_cs(stock_cc) -> CarState:
  return mazda_car_state(stock_cc.CP, stock_cc.CP_SP)
