"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from opendbc.car import structs
from opendbc.car.can_definitions import CanData
from opendbc.sunnypilot.car.stock_ecu import ENGAGES_NORMALLY, StockEcuState
from openpilot.cereal import custom
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.selfdrive.car.angle_eps_off import AngleEpsOff
from openpilot.sunnypilot.selfdrive.car.race_read import RaceRead
from openpilot.sunnypilot.selfdrive.car.race_trial import RaceTrial
from openpilot.sunnypilot.selfdrive.car.stock_ecu_handback import StockEcuHandBackServer
from openpilot.sunnypilot.selfdrive.car.vehicle_info import VehicleInfoPublisher

# card's frames into a drive before the vehicle page may ask the car anything
FIRST_READ_FRAME = int(30 / DT_CTRL)

ANGLE_EPS_CAUSES = set(custom.CarStateZP.AngleEps.Cause.schema.enumerants)


def angle_eps_cause_name(cause) -> str:
  """opendbc's angle.Cause (an IntEnum, SNAKE_CASE) as the schema's enumerant: mapped by name, so
  a cause added on the car side before the schema names it is logged as other, never as a
  different cause that happens to share its value."""
  name = getattr(cause, "name", None)
  if name is None:
    return "none" if not cause else "other"
  head, *rest = name.lower().split("_")
  camel = head + "".join(part.title() for part in rest)
  return camel if camel in ANGLE_EPS_CAUSES else "other"


def fill_angle_eps(angle_eps, car_state, controller) -> None:
  """CarStateZP.angleEps from a carstate that has an angle EPS (angle_eps true); untouched otherwise.
  The sender's cause is the controller's (angle_sender.cause), the EPS's own the carstate's
  feedback. Read by attribute, as lkasArming is: nothing brand-specific is imported here."""
  if not getattr(car_state, "angle_eps", False):
    return
  sender = getattr(controller, "angle_sender", None)
  angle_eps.cause = angle_eps_cause_name(getattr(sender, "cause", None))
  fb = getattr(car_state, "angle_fb", None)
  angle_eps.feedbackCause = angle_eps_cause_name(getattr(fb, "cause", 0))
  reason = getattr(fb, "reason", None)
  angle_eps.epsReason = int(reason) if reason is not None else 0
  angle_eps.atLimit = bool(getattr(car_state, "angle_at_limit", False))
  # whether the angle path's steerFaultTemporary may go behind the silent banner (car_specific)
  angle_eps.faultSelfClearing = bool(getattr(car_state, "angle_fault_self_clearing", False))
  seeds = getattr(fb, "seeds", None)
  angle_eps.seeds = int(seeds) & 0xFF if seeds is not None else 0
  delay = getattr(fb, "steer_actuator_delay", None)
  angle_eps.steerActuatorDelay = float(delay) if delay is not None else 0.0
  firmware = getattr(fb, "firmware", None)
  angle_eps.firmwareBuild, angle_eps.firmwareCalId = (int(firmware[0]) & 0xFF, int(firmware[1]) & 0xFFFF) if firmware else (0, 0)
  # the latest 0x6B3 flags and LAW / MOTOR pages (opendbc angle.Page 1 / 3), for logs
  slow = getattr(fb, "slow", None)
  if slow:
    angle_eps.dSat, angle_eps.stockClip, angle_eps.targetClamp = bool(slow["d_sat"]), bool(slow["stock_clip"]), bool(slow["tgt_clamp"])
  pages = getattr(fb, "pages", {})
  if law := pages.get(1):
    angle_eps.authority = int(law["authority"]) & 0xFF
  if motor := pages.get(3):
    angle_eps.motor = int(motor["motor"])   # decode_slow: signed 16 bit
    angle_eps.hands = int(motor["hands"]) & 0xFF
    angle_eps.driverAssist, angle_eps.driverOppose = bool(motor["assist"]), bool(motor["drv_oppose"])
  # the THETA trim the EPS learned (page TRIM, build 0x14), for logs
  trim = getattr(fb, "trim_deg", None)
  angle_eps.thetaTrim = float(trim) if trim is not None else 0.0
  angle_eps.thetaTrimLearn = bool(getattr(fb, "trim_learn", False))
  # item M's measurement pages (build 0x15 with EN_M), raw, for logs; untouched until the first of them
  offset, conf, lag = getattr(fb, "coarse_offset", None), getattr(fb, "coarse_conf", None), getattr(fb, "meas_lag", None)
  ok_b, fine_bad = getattr(fb, "abs_ok_b", None), getattr(fb, "fine_bad_raw", None)
  if any(v is not None for v in (offset, conf, lag, ok_b, fine_bad)):
    angle_eps.hasMeasurement = True
    angle_eps.coarseOffset = int(offset) if offset is not None else 0
    angle_eps.coarseConf = int(conf) & 0xFFFF if conf is not None else 0
    angle_eps.lagSample = int(lag) if lag is not None else -128
    angle_eps.absOkB = int(ok_b) & 0xFF if ok_b is not None else 0
    angle_eps.fineBad = int(fine_bad) & 0xFF if fine_bad is not None else 0
  timer = getattr(fb, "pass_timer", None)   # MEAS_PASS: TCNT_1 counts of 0.8 us into the main tick. V6 sends it without the others
  angle_eps.passTimer = int(timer) & 0xFFFF if timer is not None else 0
  timer_max = getattr(fb, "pass_timer_max", None)
  angle_eps.passTimerMax = int(timer_max) & 0xFFFF if timer_max is not None else 0
  # V6's LIMIT page and the log-only checks (opendbc angle_v6.LimitWatch), for logs; untouched until there is something
  if limit := getattr(fb, "limit", None):
    angle_eps.hasLimit = True
    angle_eps.limitSetId = int(limit["set_id"]) & 0xFF
    angle_eps.limitEnvK = int(limit["env_k"]) & 0xFFFF
    angle_eps.limitFlags = int(limit["limit_flags"]) & 0xFF
  # V6's word that its steering law is suspect (car_specific.update_angle_eps makes the alerts of it)
  angle_eps.lawSuspect, angle_eps.lawFault = bool(getattr(fb, "law_suspect", False)), bool(getattr(fb, "law_fault", False))
  if getattr(sender, "lat_active", False):
    angle_eps.lawWarning = int(getattr(car_state, "angle_law_warning", 0))
  if unasked := getattr(car_state, "unasked_torque", None):
    angle_eps.unaskedTorque, angle_eps.unaskedTorqueSeen = unasked.on, unasked.seen
  watch = getattr(car_state, "angle_watch", None)
  if watch is None or not getattr(watch, "enabled", False):
    return
  angle_eps.limitPages, angle_eps.zonePages = int(watch.limit_pages), int(watch.zone_pages)
  angle_eps.twinPages, angle_eps.ratePages = int(watch.twin_pages), int(watch.rate_pages)
  angle_eps.flagPagesHandsOff = int(watch.flag_pages_hands_off)
  angle_eps.appliedLimit = int(watch.dlim) & 0xFFFF if watch.dlim is not None else 0
  angle_eps.appliedSlew = int(watch.slew) & 0xFFFF if watch.slew is not None else 0
  if watch.speed_diff is not None:
    angle_eps.hasSpeedCheck = True
    angle_eps.epsSpeedDiff, angle_eps.epsSpeedDiffMax = float(watch.speed_diff), float(watch.speed_diff_max)
  angle_eps.wheelRateExcursions = int(watch.rate_excursions)
  angle_eps.wheelRateExcursionsHandsOff = int(watch.rate_excursions_hands_off)
  angle_eps.wheelRateRatioMax = float(watch.rate_ratio_max)
  angle_eps.ceilingOverFrames = int(watch.ceiling_over_frames)
  angle_eps.ceilingOverMax = max(-0x8000, min(0x7FFF, int(watch.ceiling_over_max)))
  angle_eps.wheelRateStopExcursionsHandsOff = int(watch.rate_excursions_stop_hands_off)


def fill_coast_model(coast_model, car_state) -> None:
  """CarStateZP.coastModel from a carstate that models the PCM's coast line (coast is not None); untouched
  otherwise. Read by attribute: nothing brand-specific is imported here."""
  coast = getattr(car_state, "coast", None)
  if coast is None:
    return
  coast_model.valid = bool(coast.valid)
  coast_model.coastFlat = float(coast.coast_flat)
  coast_model.grade = float(coast.grade)
  coast_model.coast = float(coast.coast)
  coast_model.brakeLine = float(coast.brake_line)
  coast_model.gear = int(coast.gear) & 0xFF
  coast_model.fuelCut = bool(coast.fuel_cut)
  coast_model.observerFrozen = bool(coast.observer_frozen)


def fill_camera_fault(zp, car_state) -> None:
  """The car's own camera's fault class and view flag, on the brands whose carstate reads them (logged only)."""
  zp.cameraFaultClass = int(getattr(car_state, "camera_fault_class", 0))
  zp.cameraViewMonitor = bool(getattr(car_state, "camera_view_monitor", False))


class CardExt:
  """sunnypilot's per-frame hooks into card, one object so card.py carries one-line call sites.

  Ordering contract with card.state_update: update_v_cruise_post runs after update_v_cruise
  and initialize_v_cruise and before CS.vCruise is read, so the reconciled setpoint is the
  one published. sm is card's SubMaster, already updated this frame.
  """

  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP, params: Params, sm, v_cruise_helper, CI) -> None:
    self.sm = sm
    self.v_cruise_helper = v_cruise_helper
    # The stock ECU transition contract (opendbc/sunnypilot/car/stock_ecu.py): a controller that
    # silences a stock ECU under openpilot longitudinal exposes `stock_ecu_state`; nothing
    # brand-specific is read here. The hand-back server answers the lifecycle's requests off it.
    self.controller = CI.CC
    self.car_state = CI.CS
    self.handback = StockEcuHandBackServer(params)
    # A controller racing the stock radar's frames (`radar_race`) has the panda measure where the receiver reads
    # them. Built before card signals pandad, which hands the panda the read an earlier drive measured.
    self.race_read = RaceRead(CP, params, bool(getattr(CI.CC, "radar_race", False)))
    # and its first drives under the race decide whether the car keeps it (race_trial.py)
    self.race_trial = RaceTrial(self.race_read)
    # an angle EPS that is done steering for this drive stays so when card restarts
    self.angle_eps_off = AngleEpsOff(params, self.car_state)
    # the vehicle page's readings, fed by card with every CAN packet
    self.vehicle_info = VehicleInfoPublisher(CI, params)
    # the controller is sending the panda's measurement of the PCM's read
    self.measuring = False

  def update_v_cruise_post(self, CS, CS_SP) -> None:
    helper = self.v_cruise_helper
    # the regime the reconciler gates on, from the same messages this frame saw
    helper.update_plan_regime(self.sm['longitudinalPlanSP'], self.sm['carControlSP'])
    helper.reconcile_setpoint_with_dash(CS)
    # publish the arbiter's session (plannerd mirrors it; the ICBM servo freezes on a prompt)
    helper.cruise_arbiter.fill_msg(CS_SP)
    # whether ICBM drives the set speed: card's call, read by every other process
    CS_SP.zoompilot.icbmActivation = helper.icbm_latch.activation
    # the race's first drives, counted here so a car taken off it is reported handed back in this frame
    race_lost = getattr(self.car_state, "race_lost_cause", "none")
    self.race_trial.update(self.sm['carControl'].longActive, CS.vEgo, race_lost)
    # the driver's view of the stock ECU, for the engage-press alert (stockEcuNotReady)
    CS_SP.zoompilot.stockEcu = str(self.stock_ecu_state)
    # and whether that is the radar race waiting for its read, which has its own wording
    CS_SP.zoompilot.raceRead = self.race_read.state
    # why the radar race was lost, on the brands whose carstate races (logged for zoomlink's fault snapshot)
    CS_SP.zoompilot.raceLost = race_lost
    # a second, opposite-direction distance button, on the brands whose carstate exposes one
    CS_SP.zoompilot.distanceFarther = bool(getattr(self.car_state, "distance_more_button", 0))
    # the stock cruise's own distance setting, on the brands where it still follows the wheel
    CS_SP.zoompilot.stockGapBars = int(getattr(self.car_state, "gap_bars", 0))
    # the EPS re-arming after the car's lane keep came back on, on the brands that track it
    CS_SP.zoompilot.lkasArming = bool(getattr(self.car_state, "lkas_arming", False))
    # the car's own key-off, on the brands whose carstate reads one
    CS_SP.zoompilot.keyOff = bool(getattr(self.car_state, "key_off", False))
    # an angle EPS's state, on the brands whose carstate has one
    fill_angle_eps(CS_SP.zoompilot.angleEps, self.car_state, self.controller)
    # the PCM's coast line, on the brands whose carstate models it (logged only)
    fill_coast_model(CS_SP.zoompilot.coastModel, self.car_state)
    fill_camera_fault(CS_SP.zoompilot, self.car_state)

  @property
  def stock_ecu_state(self) -> StockEcuState:
    if self.race_trial.off:   # the controller says so itself from its next frame
      return StockEcuState.HANDED_BACK
    return getattr(self.controller, "stock_ecu_state", StockEcuState.NOT_NEEDED)

  def controls_update(self, CS, CC, CC_SP: structs.CarControlSP) -> structs.CarControlSP:
    """Runs just before CI.apply on the converted CarControlSP struct, which it may edit."""
    self.v_cruise_helper.cruise_arbiter.gate_send_button(CC_SP)
    self.race_read.update(CC_SP)
    self.race_trial.apply(CC_SP)
    # when Mazda's controller sends it. The panda asks from the moment the car moves until it has measured at a stop
    self.measuring = CC_SP.raceReadMeasure and CS.standstill and not getattr(self.car_state, "radar_acc_active", False)
    # a state that silences nothing (stock_ecu.py) leaves no stock ECU to hand back
    silenced = getattr(self.controller, "stock_ecu_silenced", True)
    # MADS stays enabled, paused, in Park, where it cannot steer: a parked stop (the EPS page) goes ahead
    engaged = CC.enabled or (CC_SP.mads.enabled and CS.gearShifter != structs.CarState.GearShifter.park)
    self.handback.update(engaged, self.stock_ecu_state if silenced else StockEcuState.NOT_NEEDED, CC_SP)
    return CC_SP

  def can_sends(self) -> list[CanData]:
    """What card sends beside the controller's frames: the vehicle page's diagnostic reads. Call every controls frame.
    They keep out of the way of a stock ECU changing hands and of the panda measuring the PCM's read."""
    quiet = self.stock_ecu_state in ENGAGES_NORMALLY and not self.measuring
    return self.vehicle_info.can_sends(quiet and self.sm.frame >= FIRST_READ_FRAME)

  def update_params(self) -> None:
    # rides card's params thread, keeping param reads off the 100 Hz path
    self.handback.update_params()
    self.race_read.flush()
    self.race_trial.flush()
    self.angle_eps_off.flush()
    self.vehicle_info.update_params()
