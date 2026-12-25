"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""

from openpilot.cereal import log, custom

from opendbc.car import structs
from opendbc.car.hyundai.values import HyundaiFlags
from opendbc.sunnypilot.car.mazda.values import MazdaFlagsSP
from openpilot.common.params import Params
from openpilot.selfdrive.selfdrived.events import ET
from openpilot.sunnypilot.mads.helpers import MadsSteeringModeOnBrake, read_steering_mode_param, MADS_NO_ACC_MAIN_BUTTON
from openpilot.sunnypilot.mads.state import StateMachine, paused_silent

State = custom.ModularAssistiveDrivingSystem.ModularAssistiveDrivingSystemState
ButtonType = structs.CarState.ButtonEvent.Type
EventName = log.OnroadEvent.EventName
EventNameSP = custom.OnroadEventSP.EventName
EventNameZP = custom.OnroadEventZP.EventName
GearShifter = structs.CarState.GearShifter
SafetyModel = structs.CarParams.SafetyModel

SET_SPEED_BUTTONS = (ButtonType.accelCruise, ButtonType.resumeCruise, ButtonType.decelCruise, ButtonType.setCruise)
IGNORED_SAFETY_MODES = (SafetyModel.silent, SafetyModel.noOutput)

# Frames of MADS steering with the panda reporting lateral not allowed. pandaStates arrives at
# 10 Hz on its own socket, so a fresh engagement can read stale for up to ~10 frames; the
# warning waits twice that, the disable the same 200 frames as upstream's controlsMismatch.
LATERAL_MISMATCH_WARN_FRAMES = 20
LATERAL_MISMATCH_DISABLE_FRAMES = 200


class ModularAssistiveDrivingSystem:
  def __init__(self, selfdrive):
    self.CP = selfdrive.CP
    self.CP_SP = selfdrive.CP_SP
    self.params = selfdrive.params

    self.enabled = False
    self.active = False
    self.available = False
    self.lateral_mismatch_counter = 0
    self.allow_always = False
    self.no_main_cruise = False
    self.lateral_held = False
    self.steering_law_suspect = False
    self.selfdrive = selfdrive
    self.selfdrive.enabled_prev = False
    self.state_machine = StateMachine(self)
    self.events = self.selfdrive.events
    self.events_sp = self.selfdrive.events_sp
    self.disengage_on_accelerator = Params().get_bool("DisengageOnAccelerator")
    if self.CP.brand == "hyundai":
      if self.CP.flags & (HyundaiFlags.HAS_LDA_BUTTON | HyundaiFlags.CANFD):
        self.allow_always = True
    if self.CP.brand == "tesla":
      self.allow_always = True

    if self.CP.brand in MADS_NO_ACC_MAIN_BUTTON:
      self.no_main_cruise = True

    # A declared button (Mazda's TJA) is the only lateral switch: engage regardless of ACC main,
    # keep ACC main from enabling or disabling, and leave unified engagement uncoupled from it.
    # Mirrors the panda-side safety param.
    self.button_owns_lateral = self.CP.brand == "mazda" and bool(self.CP_SP.flags & MazdaFlagsSP.TJA_BUTTON)
    if self.button_owns_lateral:
      self.allow_always = True
      self.no_main_cruise = True

    # read params on init
    self.enabled_toggle = self.params.get_bool("Mads")
    self.main_enabled_toggle = self.params.get_bool("MadsMainCruiseAllowed")
    self.steering_mode_on_brake = read_steering_mode_param(self.CP, self.CP_SP, self.params)
    self.unified_engagement_mode = self.params.get_bool("MadsUnifiedEngagementMode")

  def read_params(self):
    self.main_enabled_toggle = self.params.get_bool("MadsMainCruiseAllowed")
    self.unified_engagement_mode = self.params.get_bool("MadsUnifiedEngagementMode")

  def pedal_pressed_non_gas_pressed(self, CS: structs.CarState) -> bool:
    # ignore `pedalPressed` events caused by gas presses
    if self.events.has(EventName.pedalPressed) and not (CS.gasPressed and not self.selfdrive.CS_prev.gasPressed and self.disengage_on_accelerator):
      return True

    return False

  def should_silent_lkas_enable(self, CS: structs.CarState) -> bool:
    if self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE and (CS.brakePressed or CS.regenBraking or self.pedal_pressed_non_gas_pressed(CS)):
      return False

    if paused_silent(self.events_sp):
      return False

    return True

  def block_unified_engagement_mode(self) -> bool:
    # UEM disabled
    if not self.unified_engagement_mode:
      return True

    # Longitudinal engagement must not re-enable lateral behind the button's back.
    if self.button_owns_lateral:
      return True

    if self.enabled:
      return True

    if self.selfdrive.enabled and self.selfdrive.enabled_prev:
      return True

    return False

  def get_wrong_car_mode(self, alert_only: bool) -> None:
    if alert_only:
      if self.events.has(EventName.wrongCarMode):
        self.replace_event(EventName.wrongCarMode, EventNameSP.wrongCarModeAlertOnly)
    else:
      self.events.remove(EventName.wrongCarMode)

  def update_stock_lkas(self) -> None:
    # The car's own lane keep switched off (stockLkasOff) pauses lateral rather than disabling
    # it, cruise engaged or not: MADS stays enabled, so the panda keeps lateral allowed through
    # the MADS heartbeat, and switching it back on resumes through the paused state's silent
    # enable with no cruise cycle. A request for lateral while it is off enters paused the same
    # way (GEARS_ALLOW_PAUSED_SILENT). A disable on the same frame (the MADS button, main off,
    # the brake under disengage) wins: the pause would otherwise mask it.
    if self.events_sp.zp.has(EventNameZP.stockLkasOff) and self.enabled and not self.events_sp.contains(ET.USER_DISABLE):
      self.transition_paused_state()

  def end_suspect_steering(self, CS: structs.CarState) -> None:
    """The angle EPS suspects its own steering law and goes on steering (Mazda, angleEpsLawSuspectRestart: for the rest of the drive).
    One press of CANCEL or of the brake ends steering then, whatever cruise is doing and whatever the brake is set to do for
    steering: it is what a frightened driver presses. A new press of the brake: with the foot already on it when the warning
    comes, the warning would otherwise take the steering away at that moment. The panda has no part in it: it lets the angle
    EPS's STANDBY through while it still allows lateral, and its MADS heartbeat ends that."""
    suspect = self.events_sp.zp.has(EventNameZP.angleEpsLawSuspectRestart)
    cancel = any(be.type == ButtonType.cancel and be.pressed for be in CS.buttonEvents)
    brake = CS.brakePressed and not self.selfdrive.CS_prev.brakePressed and self.steering_law_suspect
    if suspect and self.enabled and (cancel or brake):
      self.events_sp.add(EventNameSP.lkasDisable)
    self.steering_law_suspect = suspect
    # the EPS ended it itself and its torque has run out: openpilot must not look as if it steered
    if self.enabled and self.events_sp.zp.has(EventNameZP.angleEpsEndedRestart):
      self.events_sp.add(EventNameSP.lkasDisable)

  def transition_paused_state(self):
    if self.state_machine.state != State.paused:
      self.events_sp.add(EventNameSP.silentLkasDisable)

  def replace_event(self, old_event: int, new_event: int):
    self.events.remove(old_event)
    self.events_sp.add(new_event)

  def data_sample(self):
    # When the safety and selfdrived do not agree on controls_allowed_lateral
    # we want to disengage sunnypilot. However the status from the panda goes through
    # another socket other than the CAN messages and one can arrive earlier than the other.
    # Therefore we allow a mismatch for two samples, then we trigger the disengagement.
    if not self.active or self.selfdrive.enabled:
      self.lateral_mismatch_counter = 0
    elif any(not ps.controlsAllowedLateral for ps in self.selfdrive.sm['pandaStates']
             if ps.safetyModel not in IGNORED_SAFETY_MODES):
      self.lateral_mismatch_counter += 1

  def update_events(self, CS: structs.CarState):
    if not self.selfdrive.enabled and self.enabled:
      if CS.standstill:
        if self.events.has(EventName.doorOpen):
          self.replace_event(EventName.doorOpen, EventNameSP.silentDoorOpen)
          self.transition_paused_state()
        if self.events.has(EventName.seatbeltNotLatched):
          self.replace_event(EventName.seatbeltNotLatched, EventNameSP.silentSeatbeltNotLatched)
          self.transition_paused_state()
      if self.events.has(EventName.wrongGear) and (CS.vEgo < 2.5 or CS.gearShifter == GearShifter.reverse):
        self.replace_event(EventName.wrongGear, EventNameSP.silentWrongGear)
        self.transition_paused_state()
      if self.events.has(EventName.reverseGear):
        self.replace_event(EventName.reverseGear, EventNameSP.silentReverseGear)
        self.transition_paused_state()
      if self.events.has(EventName.brakeHold):
        self.replace_event(EventName.brakeHold, EventNameSP.silentBrakeHold)
        self.transition_paused_state()
      if self.events.has(EventName.parkBrake):
        self.replace_event(EventName.parkBrake, EventNameSP.silentParkBrake)
        self.transition_paused_state()

      if self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE:
        if CS.brakePressed or CS.regenBraking or self.pedal_pressed_non_gas_pressed(CS):
          self.transition_paused_state()

      self.events.remove(EventName.preEnableStandstill)
      self.events.remove(EventName.belowEngageSpeed)
      self.events.remove(EventName.speedTooLow)
      self.events.remove(EventName.cruiseDisabled)
      self.events.remove(EventName.manualRestart)
      self.events.remove(EventName.espActive)

    selfdrive_enable_events = self.events.has(EventName.pcmEnable) or self.events.has(EventName.buttonEnable)
    set_speed_btns_enable = any(be.type in SET_SPEED_BUTTONS for be in CS.buttonEvents)

    # wrongCarMode alert only or actively block control
    self.get_wrong_car_mode(selfdrive_enable_events or set_speed_btns_enable)

    if selfdrive_enable_events:
      if self.pedal_pressed_non_gas_pressed(CS):
        self.events_sp.add(EventNameSP.pedalPressedAlertOnly)

      if self.block_unified_engagement_mode():
        self.events.remove(EventName.pcmEnable)
        self.events.remove(EventName.buttonEnable)
    else:
      if self.main_enabled_toggle and not self.button_owns_lateral:
        if CS.cruiseState.available and not self.selfdrive.CS_prev.cruiseState.available:
          self.events_sp.add(EventNameSP.lkasEnable)

    for be in CS.buttonEvents:
      if be.type == ButtonType.cancel:
        if not self.selfdrive.enabled and self.selfdrive.enabled_prev:
          self.events_sp.add(EventNameSP.manualLongitudinalRequired)
      if be.type == ButtonType.lkas and be.pressed and (CS.cruiseState.available or self.allow_always):
        if self.enabled:
          if self.selfdrive.enabled:
            self.events_sp.add(EventNameSP.manualSteeringRequired)
          else:
            self.events_sp.add(EventNameSP.lkasDisable)
        else:
          self.events_sp.add(EventNameSP.lkasEnable)

    if not CS.cruiseState.available and not self.no_main_cruise:
      self.events.remove(EventName.buttonEnable)
      # Where ACC main is the only MADS off-switch, enforce its level as well as its falling
      # edge. Platforms with a separate MADS button keep edge-only behavior.
      if self.selfdrive.CS_prev.cruiseState.available or (self.enabled and not self.allow_always):
        self.events_sp.add(EventNameSP.lkasDisable)

    if self.steering_mode_on_brake == MadsSteeringModeOnBrake.DISENGAGE:
      if self.pedal_pressed_non_gas_pressed(CS):
        if self.enabled:
          self.events_sp.add(EventNameSP.lkasDisable)
        else:
          # block lkasEnable if being sent, then send pedalPressedAlertOnly event
          if self.events_sp.contains(EventNameSP.lkasEnable):
            self.events_sp.remove(EventNameSP.lkasEnable)
            self.events_sp.add(EventNameSP.pedalPressedAlertOnly)

    elif self.steering_mode_on_brake == MadsSteeringModeOnBrake.PAUSE:
      # the panda holds a lateral request while the brake is down and arms on release; a brake
      # already held at standstill raises no pedalPressed, so engage into paused on the brake level
      if (CS.brakePressed or CS.regenBraking) and self.events_sp.has(EventNameSP.lkasEnable):
        self.events_sp.zp.add(EventNameZP.silentPedalPressed)

    self.end_suspect_steering(CS)
    self.update_stock_lkas()

    if self.should_silent_lkas_enable(CS):
      if self.state_machine.state == State.paused:
        self.events_sp.add(EventNameSP.silentLkasEnable)

    # every rejected frame is an unsteered frame (the camera's own steering is relay-blocked
    # while we control), so the driver hears about it well before the disable
    if self.lateral_mismatch_counter >= LATERAL_MISMATCH_WARN_FRAMES:
      self.events_sp.zp.add(EventNameZP.controlsMismatchLateralWarning)
    if self.lateral_mismatch_counter >= LATERAL_MISMATCH_DISABLE_FRAMES:
      self.events_sp.add(EventNameSP.controlsMismatchLateral)

    self.events.remove(EventName.pcmDisable)
    self.events.remove(EventName.buttonCancel)
    self.events.remove(EventName.pedalPressed)
    self.events.remove(EventName.wrongCruiseMode)

    # The strips above land after the standard machine's transition but before alert
    # creation, so a declared MADS button silences the longitudinal engage and disable
    # chimes with them. Mirror the already-computed selfdrive transition as a PERMANENT
    # SP event: sound-only, and no state machine reads PERMANENT.
    if self.button_owns_lateral:
      if self.selfdrive.enabled and not self.selfdrive.enabled_prev:
        self.events_sp.zp.add(EventNameZP.longitudinalEnableChime)
      elif not self.selfdrive.enabled and self.selfdrive.enabled_prev:
        self.events_sp.zp.add(EventNameZP.longitudinalDisableChime)

  def update(self, CS: structs.CarState, *, handback: bool = False):
    if not self.enabled_toggle:
      return

    self.data_sample()

    self.update_events(CS)

    if not self.CP.passive and self.selfdrive.initialized:
      self.enabled, self.active = self.state_machine.update(handback=handback)

    self.lateral_held = ((self.state_machine.state == State.paused and self.events_sp.zp.has(EventNameZP.stockLkasOff)) or
                         (self.enabled and self.events_sp.zp.has(EventNameZP.stockLkasArming)))

    # Copy of previous SelfdriveD states for MADS events handling
    self.selfdrive.enabled_prev = self.selfdrive.enabled
