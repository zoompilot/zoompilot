"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

zoompilot's alerts: its own events (OnroadEventZP, EVENTS_ZP, raised on EventsSP.zp), and its
text for some of sunnypilot's (EVENTS_SP_ZP, which events.py merges over EVENTS_SP at import).
"""
import bisect

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log, custom
from opendbc.car.structs import car
from opendbc.sunnypilot.car.stock_ecu import StockEcuState
from openpilot.common.constants import CV
from openpilot.common.hardware import HARDWARE
from openpilot.selfdrive.selfdrived.events import get_display_speed
from openpilot.sunnypilot.selfdrive.selfdrived.events_base import EventsBase, Priority, ET, Alert, NoEntryAlert, \
  EngagementAlert, ImmediateDisableAlert, NormalPermanentAlert, AlertCallbackType
from openpilot.sunnypilot.selfdrive.controls.lib.speed_limit.helpers import pcm_machine_owns_sla
from openpilot.sunnypilot.selfdrive.selfdrived.selfdrived_zp import SelfdrivedZP
from openpilot.sunnypilot.system.eps_flash.release import OFFERED_NAME

AlertSize = log.SelfdriveState.AlertSize
AlertStatus = log.SelfdriveState.AlertStatus
VisualAlert = car.CarControl.HUDControl.VisualAlert
AudibleAlert = car.CarControl.HUDControl.AudibleAlert
AudibleAlertSP = custom.SelfdriveStateSP.AudibleAlert
EventNameSP = custom.OnroadEventSP.EventName
EventNameZP = custom.OnroadEventZP.EventName
AssistState = custom.LongitudinalPlanSP.SpeedLimit.AssistState
IcbmActivation = custom.CarStateZP.IcbmActivation

IS_MICI = HARDWARE.get_device_type() == 'mici'
# the angle EPS's update hint: the current release, by its name in the flasher (eps_flash releases.json)
EPS_UPDATE_TEXT = f"Update the EPS to {OFFERED_NAME} in Developer settings"

EVENT_NAME_ZP = {v: k for k, v in EventNameZP.schema.enumerants.items()}


# What the driver has to do, per stock ECU state that does not engage normally, in the shape of
# upstream's no-entry alerts ("Gear not D"). Main off has no entry: the cluster's MRCC
# indicator is the car's own.
STOCK_ECU_ALERT_TEXT = {
  StockEcuState.STARTING: ("Longitudinal Enabling", "Stay stopped"),
  StockEcuState.PARK_TO_TAKE_OVER: ("Longitudinal Not Ready", "Stop to enable"),
  StockEcuState.STOCK_CRUISE_ON: ("Longitudinal Not Ready", "Turn off cruise"),
  StockEcuState.RESTORING: ("Longitudinal Disabling", "Wait a few seconds"),
  StockEcuState.FAILED: ("Longitudinal Failed", "Restart the car"),
}


# The same states while the radar race waits for the panda to measure where the PCM reads the radar's frame
# (a car's first race drive, a few seconds at a stop with the cruise off).
RACE_READ_ALERT_TEXT = {
  StockEcuState.STARTING: ("Calibrating Radar", "Stay stopped"),
  StockEcuState.PARK_TO_TAKE_OVER: ("Radar Not Ready", "Stop to calibrate"),
  StockEcuState.STOCK_CRUISE_ON: ("Radar Not Ready", "Turn off cruise"),
}


def road_edge_alert(CP: car.CarParams, CS: car.CarState, sm: messaging.SubMaster, metric: bool, soft_disable_time: int, personality) -> Alert:
  # mici renders text1 above 16 chars at the smallest font and clips; silent mode keeps the
  # alert and drops its chime
  audible = AudibleAlert.none if SelfdrivedZP.road_edge_silent else AudibleAlert.prompt
  return Alert("Road Edge Ahead" if IS_MICI else "Lane Change Unavailable: Road Edge", "",
               AlertStatus.userPrompt, AlertSize.small,
               Priority.LOW, VisualAlert.none, audible, 0.1)


# What ends it stands on the screen: a frightened driver brakes first (eps_angle BLIND_warning_line.md, amendment 3). One press of
# either is enough while the law is suspect, whatever the settings (mads.py end_suspect_steering)
LAW_SUSPECT_ALERT = ("STEERING STUCK", "Hold wheel, press CANCEL or brake", AlertStatus.critical, AlertSize.full, Priority.HIGHEST, VisualAlert.steerRequired)


def speed_assist_switched_alert(CP: car.CarParams, CS: car.CarState, sm: messaging.SubMaster, metric: bool, soft_disable_time: int, personality) -> Alert:
  state = "On" if SelfdrivedZP.switched_to else "Off"
  return NormalPermanentAlert(f"Speed Assist {state}", duration=1.5)


def big_model_ready_alert(CP: car.CarParams, CS: car.CarState, sm: messaging.SubMaster, metric: bool, soft_disable_time: int, personality) -> Alert:
  # an accelerator's comes a second after its swap, when the driver can engage;
  # its offer to switch is the one titled "Big Model Ready"
  accelerator = sm['modelDataV2SP'].zoompilot.acceleratorState != custom.ModelDataV2ZP.AcceleratorState.none
  return Alert("Big Model Active" if accelerator else "Big Model Ready", "",
               AlertStatus.normal, AlertSize.small,
               Priority.LOW, VisualAlert.none, AudibleAlert.prompt, 2.)


def stock_ecu_text(sm: messaging.SubMaster, state: str) -> tuple[str, str]:
  """What to tell the driver in this state: the takeover's words, or the radar race's while it waits for its read."""
  text = RACE_READ_ALERT_TEXT if str(sm['carStateSP'].zoompilot.raceRead) == "waiting" else STOCK_ECU_ALERT_TEXT
  return text.get(state, text[StockEcuState.STARTING])


def stock_ecu_not_ready_alert(CP: car.CarParams, CS: car.CarState, sm: messaging.SubMaster, metric: bool, soft_disable_time: int, personality) -> Alert:
  state = str(sm['carStateSP'].zoompilot.stockEcu)
  if state == StockEcuState.STARTING and not CS.standstill:
    state = StockEcuState.PARK_TO_TAKE_OVER  # the takeover needs a stop either way
  title, line = stock_ecu_text(sm, state)
  return NoEntryAlert(line, alert_text_1=title)


def stock_ecu_initializing_alert(CP: car.CarParams, CS: car.CarState, sm: messaging.SubMaster, metric: bool, soft_disable_time: int, personality) -> Alert:
  return NormalPermanentAlert(*stock_ecu_text(sm, StockEcuState.STARTING), priority=Priority.MID)


def _set_speed_ms(CS: car.CarState, sm: messaging.SubMaster) -> float:
  v_cruise_cluster = CS.vCruiseCluster
  set_speed = sm['controlsState'].deprecated.vCruise if v_cruise_cluster == 0.0 else v_cruise_cluster
  # vCruise/vCruiseCluster are kph; the resolver speeds are m/s
  return set_speed * CV.KPH_TO_MS


def speed_limit_adjust_alert(CP: car.CarParams, CS: car.CarState, sm: messaging.SubMaster, metric: bool, soft_disable_time: int, personality) -> Alert:
  speed = sm['longitudinalPlanSP'].speedLimit.assist.vTarget  # the cap that moved, in this event's message
  # the plan never runs above the set speed, so a limit over it settles there
  set_speed = _set_speed_ms(CS, sm)
  if set_speed > 0:
    speed = min(speed, set_speed)
  # mici wraps the unit off its number; break before the speed instead
  sep = "\n" if IS_MICI else " "
  # the planner's machine applies a lower limit unasked and the gas declines it while it slows
  # the car (speed_limit_assist_zp); the arbiter confirms with the buttons instead
  planner_owns = pcm_machine_owns_sla(CP, sm['carStateSP'].zoompilot.icbmActivation == IcbmActivation.active)
  slowing = sm['longitudinalPlanSP'].speedLimit.assist.state == AssistState.adapting
  keep = "Tap gas to keep speed" if planner_owns and slowing else ""
  return Alert(
    f'Adjusting to{sep}{get_display_speed(speed, metric)}',
    keep,
    AlertStatus.normal, AlertSize.mid if keep else AlertSize.small,
    Priority.LOW, VisualAlert.none, AudibleAlertSP.promptSingleHigh, 5.)


def speed_limit_pre_active_alert(CP: car.CarParams, CS: car.CarState, sm: messaging.SubMaster, metric: bool, soft_disable_time: int, personality) -> Alert:
  speed_conv = CV.MS_TO_KPH if metric else CV.MS_TO_MPH
  set_speed_conv = round(_set_speed_ms(CS, sm) * speed_conv)

  speed_limit_final_last = sm['longitudinalPlanSP'].speedLimit.resolver.speedLimitFinalLast
  speed_limit_final_last_conv = round(speed_limit_final_last * speed_conv)
  alert_1_str = ""
  alert_size = AlertSize.small

  # only the cruise arbiter prompts: the pcm machine needs no confirming (speed_limit_assist_zp)
  if IS_MICI:
    # the target is the limit plus any offset; the break keeps the unit with its number
    if set_speed_conv < speed_limit_final_last_conv:
      alert_1_str = f"Press + for\n{get_display_speed(speed_limit_final_last, metric)}"
    elif set_speed_conv > speed_limit_final_last_conv:
      alert_1_str = f"Press - for\n{get_display_speed(speed_limit_final_last, metric)}"
  else:
    alert_size = AlertSize.none

  return Alert(
    alert_1_str,
    "",
    AlertStatus.normal, alert_size,
    Priority.LOW, VisualAlert.none, AudibleAlertSP.promptSingleLow, .1)


# zoompilot's text for sunnypilot's events
EVENTS_SP_ZP: dict[int, dict[str, Alert | AlertCallbackType]] = {
  # the speed limit alerts name the speed the car settles at
  EventNameSP.speedLimitActive: {
    ET.WARNING: speed_limit_adjust_alert,
  },

  EventNameSP.speedLimitChanged: {
    ET.WARNING: speed_limit_adjust_alert,
  },

  EventNameSP.speedLimitPreActive: {
    ET.WARNING: speed_limit_pre_active_alert,
  },

  EventNameSP.laneChangeRoadEdge: {
    ET.WARNING: road_edge_alert,
  },

  EventNameSP.bigModelReady: {
    ET.PERMANENT: big_model_ready_alert,
  },
}

EVENTS_ZP: dict[int, dict[str, Alert | AlertCallbackType]] = {
  EventNameZP.stockLkasOff: {
    # Mazda: invalidLkasSetting is swapped for this when MADS is on (CarSpecificEventsSP); MADS
    # holds lateral paused on it (mads.py). mici gets a standing alert, tizi only its border.
    ET.NO_ENTRY: Alert(
      "Lateral Disabled",
      "LKAS is off",
      AlertStatus.normal, AlertSize.mid,
      Priority.LOW, VisualAlert.none, AudibleAlert.refuse, 3.),
    **({ET.PERMANENT: NormalPermanentAlert("Lateral Disabled", "LKAS is off", priority=Priority.LOW)} if IS_MICI else {}),
  },

  # LKA back on with lateral resuming, the EPS not delivering yet: still disabled to the driver.
  EventNameZP.stockLkasArming: {
    ET.PERMANENT: NormalPermanentAlert("Lateral Disabled", "Waiting for steering", priority=Priority.LOW),
  } if IS_MICI else {},

  # Sound-only mirrors of the longitudinal selfdrive transitions while a declared MADS
  # button owns lateral. PERMANENT carries no state-machine meaning, so the chime cannot
  # enable or disable anything.
  EventNameZP.longitudinalEnableChime: {
    ET.PERMANENT: EngagementAlert(AudibleAlert.engage),
  },

  EventNameZP.longitudinalDisableChime: {
    ET.PERMANENT: EngagementAlert(AudibleAlert.disengage),
  },

  # pause-on-brake engagement with the brake already down: MADS enters paused and resumes on
  # release, the same moment the panda arms its pending request
  EventNameZP.silentPedalPressed: {
    ET.NO_ENTRY: Alert(
      "",
      "",
      AlertStatus.normal, AlertSize.none,
      Priority.LOWEST, VisualAlert.none, AudibleAlert.none, 0.),
  },

  # The panda is rejecting our steering while MADS thinks it is steering: the wheel is
  # unsteered from the first rejected frame, not from the disable 2 s later (Mazda routes
  # 00000116/117: 2 s of rejected 0x243 with the camera relay-blocked latched the EPS fault)
  EventNameZP.controlsMismatchLateralWarning: {
    ET.WARNING: Alert(
      "Take Control",
      "Steering Blocked by Panda Safety",
      AlertStatus.userPrompt, AlertSize.mid,
      Priority.LOW, VisualAlert.steerRequired, AudibleAlert.prompt, .5),
  },

  # The stock ECU alerts are PERMANENT, not the *AlertOnly WARNING convention: WARNING
  # shows only while cruise or MADS lateral is active, and these must reach a driver whose
  # lateral is off or paused (brake held at the stop where the takeover happens; route
  # 0000021b showed nothing for three minutes). Each press is one frame; the alert's own
  # duration keeps it up.
  EventNameZP.stockEcuNotReady: {
    ET.PERMANENT: stock_ecu_not_ready_alert,
  },

  # Stopped with the takeover still starting: unprompted, re-raised every frame it holds. MID so
  # the startup and big model banners (LOWER/LOW) cannot cover it while the driver waits.
  EventNameZP.stockEcuInitializing: {
    ET.PERMANENT: stock_ecu_initializing_alert,
  },

  # the radar race's wait for its read ends in notNeeded, not ready: its own line when the measurement lands
  EventNameZP.raceReadReady: {
    ET.PERMANENT: NormalPermanentAlert("Radar Ready", "Calibrated", duration=2.),
  },

  # The radar race lost the PCM's command (car_specific): the engagement ends and none starts until the race is
  # back, a moment later.
  EventNameZP.raceLost: {
    ET.IMMEDIATE_DISABLE: ImmediateDisableAlert("Longitudinal Fault: Engage Again"),
    ET.NO_ENTRY: NoEntryAlert("Longitudinal Fault"),
  },

  # The car lost its race trial (race_trial.py): openpilot disengages on that loss, and the car's own cruise is the
  # driver's to set until the next start.
  EventNameZP.raceOff: {
    ET.IMMEDIATE_DISABLE: ImmediateDisableAlert("Longitudinal Failed: Use Mazda Cruise"),
    ET.PERMANENT: Alert("Longitudinal Failed", "Using Mazda cruise this drive",
                        AlertStatus.userPrompt, AlertSize.mid,
                        Priority.MID, VisualAlert.none, AudibleAlert.none, 10.),
  },

  # the takeover landed: the car's own emergency braking went with the radar
  EventNameZP.stockEcuReady: {
    ET.PERMANENT: NormalPermanentAlert("Longitudinal Ready", "Car's radar disabled", duration=2.),
  },

  # The last session's hand-back failed and its stop went ahead anyway: the radar is left to
  # recover on its own, which blocks stock cruise until the next ignition. Held the whole session.
  EventNameZP.stockCruiseFailed: {
    ET.PERMANENT: Alert(
      "Stock Cruise Failed",
      "Restart the car",
      AlertStatus.normal, AlertSize.mid,
      Priority.LOW, VisualAlert.none, AudibleAlert.prompt, .2),
  },

  # DRIVE ended on the car side three times within 10 s (panda refused, the EPS never steered, its
  # target clamp): each retries on its own and raises no fault. Held until 10 s pass without one.
  EventNameZP.angleEpsNotSteering: {
    ET.WARNING: Alert(
      "Take Control",
      "EPS Is Not Accepting Steering",
      AlertStatus.userPrompt, AlertSize.mid,
      Priority.MID, VisualAlert.steerRequired, AudibleAlert.prompt, .2),
  },

  # The EPS found its own state corrupt and re-initialised (reason 13): steering resumes after the
  # re-arm. One frame per occurrence; the alert's duration keeps it up.
  EventNameZP.angleEpsStateFault: {
    ET.WARNING: Alert(
      "EPS Reset Its Steering",
      "Steering resumes on its own",
      AlertStatus.normal, AlertSize.mid,
      Priority.LOW, VisualAlert.steerRequired, AudibleAlert.prompt, 3.),
  },

  # An EPS build or calibration this openpilot does not speak: steerFaultPermanent, so upstream's
  # steerUnavailable already refuses entry and disables, but its "restart the car" does not help.
  # These say which side to update. PERMANENT and MID, over steerUnavailable's LOWER / LOW texts.
  # Every angle car runs the current release (v4), so an older build or any other calibration is
  # an EPS to update; eps_flash recognises the older releases and updates them.
  EventNameZP.angleEpsBuildOld: {
    ET.PERMANENT: NormalPermanentAlert("EPS Firmware Needs Updating", EPS_UPDATE_TEXT, priority=Priority.MID),
  },
  # EpsFlashLock (sunnypilot/system/eps_flash): a flash or restore from the developer page has not ended with the
  # expected image, or a check or backup there found firmware we do not know. steerUnavailable refuses steering,
  # this says why and where to look; true for both causes.
  EventNameZP.angleEpsFlashLocked: {
    ET.PERMANENT: NormalPermanentAlert("EPS Firmware Not Verified", "No openpilot steering. See EPS page in Developer", priority=Priority.MID),
  },
  EventNameZP.angleEpsBuildNew: {
    ET.PERMANENT: NormalPermanentAlert("openpilot Older Than EPS Firmware", "Update openpilot", priority=Priority.MID),
  },
  EventNameZP.angleEpsCalUnknown: {
    ET.PERMANENT: NormalPermanentAlert("Unknown EPS Calibration", EPS_UPDATE_TEXT, priority=Priority.MID),
  },
  # The EPS refuses its own calibration block (reason 10 with FAULT): it never clears, a restart
  # does not help, only a reflash of the calibration.
  EventNameZP.angleEpsCalInvalid: {
    ET.PERMANENT: NormalPermanentAlert("EPS Rejected Its Calibration", "Reflash the EPS calibration", priority=Priority.MID),
  },
  # A feedback frame that breaks the EPS protocol (a call-gap frame with a counter or ARMED set): not
  # the EPS build this openpilot speaks.
  EventNameZP.angleEpsProtocol: {
    ET.PERMANENT: NormalPermanentAlert("EPS Firmware Not Recognized", EPS_UPDATE_TEXT, priority=Priority.MID),
  },

  # V6 never steers by torque: its raised limit would work past its own checks (opendbc values.V6_EPS_FW)
  EventNameZP.angleEpsAngleModeOff: {
    ET.PERMANENT: NormalPermanentAlert("Steer by Angle Is Off", "Turn it on, or flash the stock EPS", priority=Priority.MID),
  },

  # The EPS suspects its own steering law and goes on steering (V6, 0x6B3 LAW_SUSPECT). Warnings on purpose: openpilot keeps
  # sending its target, since letting go would take the torque away in the bend. It stays while openpilot is engaged, also
  # where steering has ended by itself and does not come back (AngleSender.law_off).
  EventNameZP.angleEpsLawSuspect: {
    ET.WARNING: Alert(*LAW_SUSPECT_ALERT, log.SelfdriveState.AudibleAlert.warningImmediateSystem, .2),
  },
  EventNameZP.angleEpsLawSuspectHeld: {
    ET.WARNING: Alert(*LAW_SUSPECT_ALERT, AudibleAlert.none, .2),
  },
  # the driver was already holding against it when it came: he needs to know why, not a siren
  EventNameZP.angleEpsLawSuspectHolding: {
    ET.WARNING: Alert(
      "Keep Holding",
      "Steering stuck, press CANCEL or brake",
      AlertStatus.userPrompt, AlertSize.mid,
      Priority.HIGH, VisualAlert.steerRequired, AudibleAlert.prompt, .2),
  },
  # for the rest of the drive (ENGAGEMENT_EVENTS_ZP refuses the entry)
  EventNameZP.angleEpsLawSuspectRestart: {
    ET.NO_ENTRY: NoEntryAlert("Restart the Car"),
    ET.PERMANENT: NormalPermanentAlert("Steering Suspect", "Restart the car to use openpilot", priority=Priority.MID),
  },

  # The EPS ended steering itself, for the rest of the drive (V6, TRACK_FAULT; car_specific ANGLE_EPS_ENDED_FRAMES). Its check can also end
  # healthy steering in a hard S-bend, so no word of a fault. Permanent: shown in every state, and nothing in it ends cruise
  EventNameZP.angleEpsEnded: {
    ET.NO_ENTRY: NoEntryAlert("Restart the Car"),
    ET.PERMANENT: Alert(
      "HOLD THE WHEEL",
      "Steering is off until you restart the car",
      AlertStatus.critical, AlertSize.full,
      Priority.HIGHEST, VisualAlert.steerRequired, log.SelfdriveState.AudibleAlert.warningImmediateSystem, .2),
  },
  EventNameZP.angleEpsEndedRestart: {
    ET.NO_ENTRY: NoEntryAlert("Restart the Car"),
    ET.PERMANENT: NormalPermanentAlert("Steering Is Off", "Restart the car to use openpilot", priority=Priority.MID),
  },

  # The EPS gives steering torque that nobody asked for. Openpilot can end nothing here, engaged or not: hold it, and stop
  EventNameZP.angleEpsUnaskedTorque: {
    ET.PERMANENT: Alert(
      "HOLD THE WHEEL",
      "Steering fault, stop the car",
      AlertStatus.critical, AlertSize.full,
      Priority.HIGHEST, VisualAlert.steerRequired, log.SelfdriveState.AudibleAlert.warningImmediateSystem, .2),
  },
  EventNameZP.angleEpsUnaskedTorqueRestart: {
    ET.NO_ENTRY: NoEntryAlert("Restart the Car"),
    ET.PERMANENT: NormalPermanentAlert("Steering Fault", "Restart the car to use openpilot", priority=Priority.MID),
  },

  # Set Speed Assist switched, from the distance button or the UI (selfdrived_zp)
  EventNameZP.speedAssistSwitched: {
    ET.WARNING: speed_assist_switched_alert,
  },

  # an accelerator ready while something is in control: it swaps in only when
  # nothing is, so the next engagement after a full disengage drives it. Raised
  # for 3 s (accelerator_events), and no longer than the wait for the swap
  EventNameZP.bigModelAvailable: {
    ET.PERMANENT: Alert(
      "Big Model Ready",
      "Re-engage to switch",
      AlertStatus.normal, AlertSize.mid,
      Priority.LOW, VisualAlert.none, AudibleAlert.prompt, .2),
  },

  # an accelerator lost or too slow while engaged: the small model drives on
  # from a reset history and nothing disengages. As loud as a soft disable for
  # 5 s (accelerator_events), but it says what happened, not TAKE CONTROL:
  # nothing has let go, and a driver told to take control on every drop reads
  # it as a disengage. A disengage ends it
  EventNameZP.bigModelLinkLost: {
    ET.WARNING: Alert(
      "Big Model Lost",
      "Using small model",
      AlertStatus.userPrompt, AlertSize.mid,
      Priority.MID, VisualAlert.steerRequired, AudibleAlert.warningSoft, .2),
  },
}


class EventsZP(EventsBase):
  def __init__(self):
    super().__init__()
    self.event_counters = dict.fromkeys(EVENTS_ZP.keys(), 0)

  def get_events_mapping(self) -> dict[int, dict[str, Alert | AlertCallbackType]]:
    return EVENTS_ZP

  def get_event_name(self, event: int):
    return EVENT_NAME_ZP[event]

  def get_event_msg_type(self):
    return custom.OnroadEventZP.Event


# Ours that end or refuse an engagement, as an upstream event of the same type does. The rest only word alerts
# (and steer MADS): a no-entry of theirs must not keep openpilot from engaging. For disable and no-entry types
# only: onroadEvents carries upstream's events alone, so an override of ours would reach nothing that reads it.
ENGAGEMENT_EVENTS_ZP = (EventNameZP.raceLost, EventNameZP.raceOff, EventNameZP.angleEpsLawSuspectRestart,
                        EventNameZP.angleEpsUnaskedTorqueRestart, EventNameZP.angleEpsEnded, EventNameZP.angleEpsEndedRestart)


class EngagementEvents:
  """What selfdrived asks of the events to engage: upstream's, and ENGAGEMENT_EVENTS_ZP."""
  def __init__(self, events, events_sp) -> None:
    self.events, self.zp = events, events_sp.zp

  def contains(self, event_type: str) -> bool:
    return self.events.contains(event_type) or any(event_type in EVENTS_ZP[e] for e in ENGAGEMENT_EVENTS_ZP if self.zp.has(e))


class EventsWithZP(EventsBase):
  """EventsSP's base: sunnypilot's events, with zoompilot's beside them in `zp`. The two enums share
  int values, so add/has/remove/contains_in_list take a name of their own list (events_sp.zp.add for
  ours); what selfdrived asks of all of them at once (clear, contains an event type, create_alerts,
  names for its log-on-change check, add_from_msg) covers both, sunnypilot's first. to_msg stays
  sunnypilot's list, as published (onroadEventsSP.events, longitudinalPlanSP.events)."""
  def __init__(self):
    super().__init__()
    self.zp = EventsZP()

  @property
  def names(self) -> list:
    return self.events + [EVENT_NAME_ZP[e] for e in self.zp.events] if self.zp.events else self.events

  def clear(self) -> None:
    super().clear()
    self.zp.clear()

  def contains(self, event_type: str) -> bool:
    return super().contains(event_type) or self.zp.contains(event_type)

  def create_alerts(self, event_types: list[str], callback_args=None):
    return super().create_alerts(event_types, callback_args) + self.zp.create_alerts(event_types, callback_args)

  def add_from_msg(self, events):
    super().add_from_msg(events)
    for e in getattr(events, 'zp', ()):
      bisect.insort(self.zp.events, e)

  def to_msg_with_zp(self):
    # car_specific's events reach selfdrived through to_msg -> add_from_msg (CarEventsSP)
    return EventsMsgZP(super().to_msg(), self.zp.events)


class EventsMsgZP(list):
  """to_msg's list with zoompilot's event names beside it, which add_from_msg takes too."""
  def __init__(self, events, zp: list[int]):
    super().__init__(events)
    self.zp = zp
