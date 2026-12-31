"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from openpilot.cereal import log, custom
from opendbc.car import structs

from opendbc.car.chrysler.values import RAM_DT
from opendbc.car.mazda.values import MazdaFlags, radar_teardown
from openpilot.selfdrive.selfdrived.events import Events
from openpilot.sunnypilot.mads.mads import SET_SPEED_BUTTONS
from opendbc.sunnypilot.car.stock_ecu import ENGAGES_NORMALLY
from openpilot.common.params import Params
from openpilot.common.realtime import DT_CTRL
from openpilot.sunnypilot.selfdrive.car.race_trial import RACE_LOSSES
from openpilot.sunnypilot.selfdrive.car.stock_ecu_handback import FAILED_KEY
from openpilot.sunnypilot.selfdrive.selfdrived.events import EventsSP

EventName = log.OnroadEvent.EventName
EPS_FLASH_LOCK_KEY = "EpsFlashLock"    # sunnypilot/system/eps_flash: a flash or restore not finished
EventNameSP = custom.OnroadEventSP.EventName
EventNameZP = custom.OnroadEventZP.EventName
GearShifter = structs.CarState.GearShifter
StockEcuState = custom.CarStateZP.StockEcuState
RaceRead = custom.CarStateZP.RaceRead
ButtonType = structs.CarState.ButtonEvent.Type
AngleEpsCause = custom.CarStateZP.AngleEps.Cause

# A cruise drop this long after the driver's brake, cancel press or main-off is the car's own.
MAZDA_OWN_CANCEL_FRAMES = 50  # 0.5 s of carState
# DRIVE ending on the sender's side (the panda refused it, the EPS never steered, its target clamp)
# retries by itself; this many times within the window is no longer a one-off. The alert holds until
# the window passes with no new one.
ANGLE_EPS_DROP_COUNT = 3
ANGLE_EPS_DROP_WINDOW_FRAMES = round(10. / DT_CTRL)
ANGLE_EPS_DROP_CAUSES = (AngleEpsCause.pandaRefused, AngleEpsCause.notRunning, AngleEpsCause.targetClamp)
# a fault that comes and goes while the driver presses on the wheel is told once in this long
ANGLE_FAULT_PRESS_GAP_FRAMES = round(5. / DT_CTRL)
# the feedback's causes nothing on the car fixes: which side to update, or the calibration. An EPS build or calibration
# other than the one listed pair (opendbc angle.py BUILD_ID / CAL_ID) says to update the EPS (eps_flash, Developer settings)
ANGLE_EPS_PERMANENT_EVENTS = {
  AngleEpsCause.buildOld: EventNameZP.angleEpsBuildOld,
  AngleEpsCause.buildNew: EventNameZP.angleEpsBuildNew,
  AngleEpsCause.calUnknown: EventNameZP.angleEpsCalUnknown,
  AngleEpsCause.calInvalid: EventNameZP.angleEpsCalInvalid,
  AngleEpsCause.protocol: EventNameZP.angleEpsProtocol,
}
LawWarning = custom.CarStateZP.AngleEps.LawWarning
# From V6's own end of steering: longer than any healthy fall of its torque (2.0 s at most by its design), and long enough to read. What is left after it is
# angleEpsUnaskedTorque's to tell. Only then does openpilot end lateral (mads.py): until then its STANDBY keeps the camera's frames off the EPS
ANGLE_EPS_ENDED_FRAMES = round(2.5 / DT_CTRL)

LAW_WARNING_EVENTS = {
  LawWarning.takeControl: EventNameZP.angleEpsLawSuspect,
  LawWarning.takeControlHeld: EventNameZP.angleEpsLawSuspectHeld,
  LawWarning.holding: EventNameZP.angleEpsLawSuspectHolding,
}



class CarEventsSP(EventsSP):
  """selfdrived takes these through to_msg -> add_from_msg, so zoompilot's ride along beside sunnypilot's."""
  def to_msg(self):
    return self.to_msg_with_zp()


class CarSpecificEventsSP:
  def __init__(self, CP: structs.CarParams, CP_SP: structs.CarParamsSP, params=None):
    self.CP = CP
    self.CP_SP = CP_SP

    self.low_speed_alert = False
    self.cruise_prev = False
    self.driver_cancel_frames = 0
    self.stock_ecu_prev = StockEcuState.notNeeded
    self.race_read_prev = RaceRead.none
    self.angle_frame = 0
    self.angle_cause_prev = AngleEpsCause.none
    self.angle_feedback_cause_prev = AngleEpsCause.none
    self.angle_drop_frames: list[int] = []         # the sender's drops within the window
    self.angle_drop_pending: int | None = None     # last frame's drop edge, counted if lateral stayed on
    self.angle_drop_alert = False
    self.angle_ended_frames = 0                    # since the EPS ended steering itself for the drive (lawFault)
    self.angle_fault_press = False                 # the driver is told of a fault that came while they were pressing on the wheel
    self.angle_fault_press_age = ANGLE_FAULT_PRESS_GAP_FRAMES    # since they last were
    params = params or Params()
    # set by the stop that ended the last session; selfdrived starts fresh every session
    self.stock_cruise_failed = params.get_bool(FAILED_KEY)
    # an EPS flash or restore from the developer page that has not ended with the expected image
    # (sunnypilot/system/eps_flash): no Mazda steering until it is finished, read once per session
    self.eps_flash_locked = params.get_bool(EPS_FLASH_LOCK_KEY)

  def update(self, CS: structs.CarState, events: Events, CS_SP, mads_enabled_toggle: bool = False, mads_enabled: bool = False):
    events_sp = CarEventsSP()

    if self.CP.brand == 'chrysler':
      if self.CP.carFingerprint in RAM_DT:
        # remove belowSteerSpeed event from CarSpecificEvents as RAM_DT uses a different logic
        if events.has(EventName.belowSteerSpeed):
          events.remove(EventName.belowSteerSpeed)

        # TODO-SP: use if/elif to have the gear shifter condition takes precedence over the speed condition
        # TODO-SP: add 1 m/s hysteresis
        if CS.vEgo >= self.CP.minEnableSpeed:
          self.low_speed_alert = False
        if self.CP.minEnableSpeed >= 14.5 and CS.gearShifter != GearShifter.drive:
          self.low_speed_alert = True
      if self.low_speed_alert:
        events.add(EventName.belowSteerSpeed)

    elif self.CP.brand == 'toyota':
      if self.CP.openpilotLongitudinalControl:
        if CS.cruiseState.standstill and not CS.brakePressed and self.CP_SP.enableGasInterceptor:
          if events.has(EventName.resumeRequired):
            events.remove(EventName.resumeRequired)

    elif self.CP.brand == 'mazda':
      if CS.stockFcw:
        # The car's own collision warning gets openpilot's alert: upstream shows nothing for stockFcw, and the
        # radar's comes with no model or planner warning beside it (route 000001a8 t=416.4).
        events.add(EventName.fcw)
      if str(CS_SP.zoompilot.raceLost) in RACE_LOSSES:
        # A lost race (Mazda carstate.update_race) is a cruise fault to the car interface, and upstream's words
        # for one are "Restart the Car". It clears by itself in a moment: its own event says what is true.
        # The loss that takes the car off the race (race_trial.py) is raceOff's to tell, below.
        events.remove(EventName.accFaulted)
        if CS_SP.zoompilot.stockEcu != StockEcuState.handedBack:
          events_sp.zp.add(EventNameZP.raceLost)
      if self.eps_flash_locked:
        events.add(EventName.steerUnavailable)
        events_sp.zp.add(EventNameZP.angleEpsFlashLocked)
      if events.has(EventName.steerTempUnavailable) and self.steer_fault_silent(CS_SP):
        # steerFaultTemporary on the torque EPS is the non-delivery latch reporting a sustained
        # road-speed block. The latch has already zeroed the command, so there is nothing
        # for a soft disable to protect; it only costs MADS its lateral after 3 s and
        # shouts at the driver. Keep the banner, drop the escalation.
        events.remove(EventName.steerTempUnavailable)
        events.add(EventName.steerTempUnavailableSilent)
      elif (self.CP.steerControlType == structs.CarParams.SteerControlType.angle and
            events.has(EventName.steerTempUnavailableSilent) and not self.steer_fault_silent(CS_SP)):
        # Upstream goes silent for a fault that rose at a standstill or near a press, and stays silent
        # while it lasts. The angle EPS's faults are not the driver's, and all but a self-clearing one
        # can last indefinitely (the reference check from a stop): the full alert, as at speed.
        events.remove(EventName.steerTempUnavailableSilent)
        events.add(EventName.steerTempUnavailable)
      elif self.angle_fault_while_pressing(CS, events):
        events.add(EventName.steerTempUnavailableSilent)
      if self.CP.steerControlType == structs.CarParams.SteerControlType.angle:
        if CS_SP.zoompilot.angleEps.lawFault:
          # Over until the car is restarted, not "temporarily": angleEpsEnded says so, also with the driver's hand on the wheel,
          # where upstream says nothing. steerFaultTemporary itself still ends latActive
          for name in (EventName.steerTempUnavailable, EventName.steerTempUnavailableSilent):
            if events.has(name):
              events.remove(name)
        self.update_angle_eps(CS_SP, events_sp)
      if self.CP.openpilotLongitudinalControl and not radar_teardown(self.CP):
        # The car dropping out of cruise on its own is silent otherwise: pcmDisable only chimes. At
        # a stop that means the brakes let go with nobody told (route 98673c0899e64dff/00000189
        # t+72: the car crept 4 m toward a stopped lead before the driver braked). The race's: the
        # radar teardown keeps develop's events.
        # The main button is looked for itself: the radar drops CRZ_ACTIVE a frame before CRZ_AVAILABLE.
        driver = (CS.brakePressed or not CS.cruiseState.available or
                  any(be.type in (ButtonType.cancel, ButtonType.mainCruise) for be in CS.buttonEvents))
        self.driver_cancel_frames = 0 if driver else self.driver_cancel_frames + 1
        if self.cruise_prev and not CS.cruiseState.enabled and self.driver_cancel_frames > MAZDA_OWN_CANCEL_FRAMES:
          events.add(EventName.cruiseDisabled)
        self.cruise_prev = CS.cruiseState.enabled
      if mads_enabled_toggle and CS.invalidLkasSetting:
        # MADS on: the car's own lane-keep setting off (CAM_SETTINGS or LANE_LINES 0) is the
        # driver's choice about steering, not about cruise. The selfdrive machine still
        # engages on the stock cruise; the MADS machine alone refuses lateral. With MADS off
        # upstream's no-entry stands.
        events.remove(EventName.invalidLkasSetting)
        events_sp.zp.add(EventNameZP.stockLkasOff)
      if mads_enabled and CS_SP.zoompilot.lkasArming:
        # LKA back on with lateral coming back, the EPS not delivering yet
        events_sp.zp.add(EventNameZP.stockLkasArming)

    self.update_stock_ecu(CS, CS_SP, events_sp)
    return events_sp

  def angle_fault_while_pressing(self, CS: structs.CarState, events: Events) -> bool:
    """Upstream adds no event at all for a steerFaultTemporary that rises while the driver presses on the wheel, for as long as they
    press: it takes the fault for their doing. The angle EPS's is not, and it has let go of the wheel. They get the silent banner with
    its chime, not the full alert: that one is a soft disable, which would end lateral for good while they are steering. Once they let go,
    upstream's event comes and the swap above makes the full alert of it."""
    unsaid = (self.CP.steerControlType == structs.CarParams.SteerControlType.angle and CS.steerFaultTemporary and
              not events.has(EventName.steerTempUnavailable) and not events.has(EventName.steerTempUnavailableSilent))
    self.angle_fault_press_age = min(self.angle_fault_press_age + 1, ANGLE_FAULT_PRESS_GAP_FRAMES)
    self.angle_fault_press = unsaid and (self.angle_fault_press or self.angle_fault_press_age >= ANGLE_FAULT_PRESS_GAP_FRAMES)
    if self.angle_fault_press:
      self.angle_fault_press_age = 0
    return self.angle_fault_press

  def steer_fault_silent(self, CS_SP) -> bool:
    """Whether a Mazda's steerFaultTemporary may go behind the silent banner. The torque EPS with the
    steer-to-zero firmware: always (its non-delivery latch). The angle EPS: only while the car side says
    the fault rests on a cause the EPS clears by itself within 5 s (CarStateZP.angleEps.faultSelfClearing).
    Every other angle fault can last indefinitely and gets upstream's steerTempUnavailable, even where
    upstream itself would have gone silent."""
    if self.CP.steerControlType == structs.CarParams.SteerControlType.torque:
      return bool(self.CP.flags & MazdaFlags.STEER_TO_ZERO_EPS)
    return CS_SP.zoompilot.angleEps.faultSelfClearing

  def update_angle_eps(self, CS_SP, events_sp: EventsSP) -> None:
    """The Mazda angle EPS (opendbc car/mazda/angle.py). What its carstate turns into steer faults
    reaches the driver through upstream's events: steerFaultTemporary (steerTempUnavailable; the silent
    one only for a self-clearing cause, steer_fault_silent), steerFaultPermanent (steerUnavailable).
    These say what those cannot:
    - an EPS build or calibration this side does not speak, a calibration the EPS refuses, or a
      feedback frame that breaks the protocol: steerUnavailable's "restart" will not help, the
      driver has to update or reflash one side;
    - DRIVE ending on the sender's side again and again with lateral still on (panda refused, EPS not
      steering, target clamp): each retries by itself and raises no fault either;
    - the EPS re-initialising its own state (stateFault): once per occurrence;
    - the EPS suspecting its own steering law while it goes on steering (V6): the driver has to take over. Nothing here ends
      steering; once steering is off, by whatever, openpilot does not engage again until the car is restarted.
    - the EPS ending steering itself for the rest of the drive (V6, TRACK_FAULT): one alert while its torque runs out, then the restart line.
    - the EPS giving steering torque that nobody asked for, openpilot engaged or not: the driver has to hold the wheel and stop, and
      openpilot does not engage again until the car is restarted.
    A call gap (callGap) is logged in CarStateZP only. All of them are keyed on causes that the
    stock LKAS gate (a stop, its 3 s re-arm, a driver override) does not produce."""
    angle_eps = CS_SP.zoompilot.angleEps
    cause, feedback_cause = angle_eps.cause.raw, angle_eps.feedbackCause.raw
    self.angle_frame += 1

    if feedback_cause in ANGLE_EPS_PERMANENT_EVENTS:
      events_sp.zp.add(ANGLE_EPS_PERMANENT_EVENTS[feedback_cause])

    if angle_eps.lawWarning.raw in LAW_WARNING_EVENTS:
      events_sp.zp.add(LAW_WARNING_EVENTS[angle_eps.lawWarning.raw])
    if angle_eps.lawFault:
      self.angle_ended_frames += 1
      events_sp.zp.add(EventNameZP.angleEpsEnded if self.angle_ended_frames <= ANGLE_EPS_ENDED_FRAMES else EventNameZP.angleEpsEndedRestart)
    elif angle_eps.lawSuspect:
      events_sp.zp.add(EventNameZP.angleEpsLawSuspectRestart)

    if angle_eps.unaskedTorque:
      events_sp.zp.add(EventNameZP.angleEpsUnaskedTorque)
    if angle_eps.unaskedTorqueSeen:
      events_sp.zp.add(EventNameZP.angleEpsUnaskedTorqueRestart)

    # the sender's cause holds from a DRIVE ending until DRIVE resumes: a new one is an edge
    new_cause = cause != self.angle_cause_prev

    # A drop cause is only set where a DRIVE ends, so the frame before every edge was DRIVE. The driver's own
    # disengage ends one too: the panda drops lateral on the press a frame or two before the host does (drive
    # 00000200, both lateral-off presses). The frame after tells them apart: lateral off clears the cause at
    # once, with lateral on the sender holds it STANDBY_HOLD_FRAMES or more until DRIVE resumes. A drop counts,
    # at its own frame, once the next frame still holds a cause.
    if self.angle_drop_pending is not None and cause != AngleEpsCause.none:
      self.angle_drop_frames.append(self.angle_drop_pending)
    self.angle_drop_pending = self.angle_frame if new_cause and cause in ANGLE_EPS_DROP_CAUSES else None
    self.angle_drop_frames = [f for f in self.angle_drop_frames if self.angle_frame - f < ANGLE_EPS_DROP_WINDOW_FRAMES]
    if len(self.angle_drop_frames) >= ANGLE_EPS_DROP_COUNT:
      self.angle_drop_alert = True
    elif not self.angle_drop_frames:
      self.angle_drop_alert = False
    if self.angle_drop_alert:
      events_sp.zp.add(EventNameZP.angleEpsNotSteering)

    if feedback_cause == AngleEpsCause.stateFault and self.angle_feedback_cause_prev != AngleEpsCause.stateFault:
      events_sp.zp.add(EventNameZP.angleEpsStateFault)

    self.angle_cause_prev = cause
    self.angle_feedback_cause_prev = feedback_cause

  def update_stock_ecu(self, CS: structs.CarState, CS_SP, events_sp: EventsSP) -> None:
    """Also run by selfdrived before it initializes: card reports the takeover from its first
    frame, up to 6 s before the init gate lets car events through."""
    # A SET/RES press before the stock ECU openpilot stands in for is owned lands on a body
    # that will not engage (Mazda route 0000020d: six presses, nothing shown): name what the
    # driver has to do. Alert-only; the press itself does nothing.
    if self.stock_cruise_failed:
      events_sp.zp.add(EventNameZP.stockCruiseFailed)
    stock_ecu = CS_SP.zoompilot.stockEcu
    if str(stock_ecu) not in ENGAGES_NORMALLY and any(be.pressed and be.type in SET_SPEED_BUTTONS for be in CS.buttonEvents):
      events_sp.zp.add(EventNameZP.stockEcuNotReady)
    # Unprompted only where waiting changes the outcome: stopped with the takeover still
    # starting (route 0000021b pulled away 5 s short of it). Rolling, the press alert carries
    # "stop to engage"; a standing banner would nag a whole drive. One line on the ready edge.
    # Not for the second the radar race takes to hear from the panda on a drive with a stored read.
    race_read = CS_SP.zoompilot.raceRead
    if stock_ecu == StockEcuState.starting and CS.standstill and race_read != RaceRead.linking:
      events_sp.zp.add(EventNameZP.stockEcuInitializing)
    # The radar race waiting for the panda to measure the PCM's read uses the same states (the alerts word
    # it from raceRead), and ends in notNeeded, not ready: its own line when the measurement lands.
    if race_read == RaceRead.measured and self.race_read_prev == RaceRead.waiting:
      events_sp.zp.add(EventNameZP.raceReadReady)
    self.race_read_prev = race_read
    # longitudinal handed back to the car's cruise for the drive (the radar race's trial, race_trial.py): said once
    if stock_ecu == StockEcuState.handedBack and self.stock_ecu_prev != StockEcuState.handedBack:
      events_sp.zp.add(EventNameZP.raceOff)
    if stock_ecu == StockEcuState.ready and self.stock_ecu_prev != StockEcuState.ready:
      events_sp.zp.add(EventNameZP.stockEcuReady)
    self.stock_ecu_prev = stock_ecu
