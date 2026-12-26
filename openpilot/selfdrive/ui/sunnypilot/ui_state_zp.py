"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import time

import numpy as np

from opendbc.sunnypilot.car.lateral_tune import get_steer_rail_schedule
from opendbc.sunnypilot.car.interfaces import long_offer
from opendbc.sunnypilot.car.mazda.long_mode import STOCK_CRUISE_PARAM, LongOffer
from opendbc.sunnypilot.car.stock_ecu import OWNED, StockEcuState, takes_over_every_drive
from openpilot.sunnypilot import jetlink_adapter
from openpilot.sunnypilot.selfdrive.car.intelligent_cruise_button_management.demand import needs_icbm
from openpilot.sunnypilot.selfdrive.car.intelligent_cruise_button_management.icbm_latch import icbm_active
from openpilot.selfdrive.ui.sunnypilot.onroad.lead_shown import LeadShown
from openpilot.selfdrive.ui.sunnypilot.tires import TireMonitor, car_color, sensor_car



class UIStateZP:
  """zoompilot's additions to UIStateSP: jetlink's snapshot and the USB port it holds, the
  torque bar's rail scale, the ICBM start lock, the brand the settings gate on, Set Speed Assist's
  switch, the home screens' model name, the held lead and the tire pressures."""

  def __init__(self):
    self.icbm_start_locked: bool = False
    self.icbm_running: bool = False
    # jetlink's snapshot (jetlink.openpilot.Status) from the params pass; None
    # with a chestnut fitted or no jetlink on this device
    self.jetlink = None
    # Jetlink holds the USB port, so ADB is off and its toggle greyed out
    self.adb_blocked: bool = False
    self._accelerator_state_name: str = 'none'
    # deviceState's chestnutPresent, copied in update() for the params thread
    self._device_chestnut_present: bool = False
    # carOutput's applied torque on a scale where the EPS rail is +-1, for the torque bar and
    # lane lines: a torque tune saturates at the rail, below the carcontroller's full scale
    self.torque_utilization: float = 0.0
    self._steer_rail_schedule = None
    # Set Speed Assist (ExperimentalModeSetSpeed), the quick toggles' switch since chill mode went
    self.speed_assist: bool = False
    # the carrying model's short name for the home screens; None with HomeShowActiveModel off
    self.home_model_name: str | None = None
    # lane center assist on (Blendful): its center line shows
    self.lane_center: bool = False
    # the 3X's gauge under the steering arc (LaneCenterUI); it also needs lane center on
    self.lane_center_gauge: bool = False
    # the 3X's confidence ball
    self.confidence_ball: bool = False
    # the planner's lead, held like the dash's lead icon, for the onroad lead car
    self.lead_shown: bool = False
    self._lead_shown = LeadShown()
    # how the car is offered openpilot longitudinal, with its settings as they are now (update_long_offer)
    self.long_offer: LongOffer = LongOffer()
    # the tire pressures this drive, and the car they are drawn on (TireCarColor)
    self.tires = TireMonitor()
    self.tire_car_color: int = 0
    # this car has returned a tire pressure, on this drive or before (TireSensorsCar): the settings show the page
    self.tires_page: bool = False

  def update(self) -> None:
    # read where sm is updated, so the params thread never touches a message
    self._accelerator_state_name = str(self.sm['modelDataV2SP'].zoompilot.acceleratorState)
    self._device_chestnut_present = bool(self.sm['deviceState'].chestnutPresent)
    self._update_torque_utilization()
    self._update_icbm_start_lock()
    lead = self.sm.alive['longitudinalPlan'] and self.sm['longitudinalPlan'].hasLead
    self.lead_shown = self._lead_shown.update(lead, self.started, time.monotonic())
    has_tires = self.started and self.received_since_started('carStateSP')
    self.tires.update((lambda: self.sm['carStateSP'].zoompilot.tpms) if has_tires else None, time.monotonic())

  def update_params(self) -> None:
    self.speed_assist = self.params.get_bool("ExperimentalModeSetSpeed")
    self.lane_center = self.params.get_bool("Blendful")
    self.lane_center_gauge = self.params.get_bool("LaneCenterUI")
    self.confidence_ball = self.params.get_bool("ConfidenceBall")
    self.tire_car_color = car_color(self.params.get("TireCarColor", return_default=True))
    self._update_tires_page()
    self._steer_rail_schedule = get_steer_rail_schedule(self.CP) if self.CP is not None else None
    # on the 5 Hz params pass, not per frame in a layout; a fitted chestnut owns chestnut_state
    self.jetlink = None if self._device_chestnut_present else jetlink_adapter.status()
    self._enforce_usb_port()
    # the Jetson configures the gadget ~25 s after a cold boot, after the one-shot
    # usb_unknown decision; recognising it late still clears "unknown"
    if (view := self.jetlink_view) is not None and view.present and self.usb_unknown:
      self.usb_unknown = False
    # here rather than per frame: it reads the model slots and, on a list refetch, the lists
    from openpilot.selfdrive.ui.sunnypilot.home_model import carrying_short_name
    self.home_model_name = carrying_short_name() if self.params.get_bool("HomeShowActiveModel") else None

  def update_long_offer(self) -> None:
    """How the car is offered openpilot longitudinal and whether it is on, from the car on file and the settings
    as they stand (opendbc long_offer): a Mazda's follow its settings, not the last start's CarParams."""
    self.long_offer = long_offer(self.CP, self.params.get) if self.CP is not None else LongOffer()
    if self.CP is not None:
      self.has_longitudinal_control = self.long_offer.on

  def set_mazda_stock_cruise(self, on: bool) -> None:
    self.set_car_setup_param(STOCK_CRUISE_PARAM, on)
    # rows that follow longitudinal follow it on this frame, not at the next update_params
    self.update_long_offer()

  def _update_tires_page(self) -> None:
    """Every Mazda is asked for its tire pressures and only some have the sensors, so the car itself says
    which: the first real pressure is remembered, and holds until another car is driven."""
    car = sensor_car(self.CP)
    if car and self.tires.state.reading and not self.tires_page:
      self.params.put("TireSensorsCar", car, block=True)
    self.tires_page = bool(car) and self.params.get("TireSensorsCar") == car

  def set_tire_car_color(self, index: int) -> None:
    self.tire_car_color = index
    self.params.put("TireCarColor", index)

  def cable_may_be_chestnut(self) -> bool:
    """Upstream takes a cable on the port at the onroad edge for a chestnut still
    enumerating; with Jetlink on it is the Jetson's or the phone's."""
    return jetlink_adapter.chestnut_cable(self.usb_connected)

  @property
  def cruise_engaged(self) -> bool:
    """Cruise is engaged: openpilot's longitudinal, or the car's own ACC with openpilot steering.
    False under MADS lateral-only."""
    return self.received_since_started('selfdriveState') and self.sm['selfdriveState'].enabled

  @property
  def long_engaged(self) -> bool:
    """openpilot is driving longitudinal right now. Not under MADS lateral-only."""
    return self.has_longitudinal_control and self.cruise_engaged

  @property
  def stock_ecu_owned(self) -> bool:
    """No stock ECU that openpilot longitudinal stands in for is still in charge (before a takeover,
    or handed back)."""
    if self.started and self.received_since_started('carStateSP'):
      return str(self.sm['carStateSP'].zoompilot.stockEcu) in OWNED
    # offroad and until card's first report: a car that takes over every drive has not yet, and
    # any other keeps its longitudinal UI through ignition as upstream does
    return self.CP is None or not takes_over_every_drive(self.CP)

  @property
  def stock_cruise_on(self) -> bool:
    """The car's own cruise is engaged ahead of a takeover, which holds it off."""
    return (self.started and self.received_since_started('carStateSP') and
            str(self.sm['carStateSP'].zoompilot.stockEcu) == StockEcuState.STOCK_CRUISE_ON)

  @property
  def long_ready(self) -> bool:
    """openpilot longitudinal has the car. Until it does the onroad UI is the lateral-only one."""
    return self.has_longitudinal_control and self.stock_ecu_owned

  @property
  def speed_assist_active(self) -> bool:
    return self.has_longitudinal_control and self.speed_assist

  def set_speed_assist(self, on: bool) -> None:
    """The setting; the planner and selfdrived's alert pick it up within a second."""
    self.params.put_bool("ExperimentalModeSetSpeed", on, block=True)
    self.speed_assist = on

  def toggle_speed_assist(self) -> None:
    """The quick toggles: mici home's long press and the tizi onroad button. Offroad it is a
    setting like any other; onroad it waits for the takeover, as the distance button does."""
    if self.has_longitudinal_control and (not self.started or self.stock_ecu_owned):
      self.set_speed_assist(not self.speed_assist)

  def set_alpha_longitudinal(self, on: bool) -> None:
    self.set_car_setup_param("AlphaLongitudinalEnabled", on)
    # rows that follow the switch (Set Speed Assist, the Mazda radar method) follow it on this frame, not at
    # the next update_params
    self.update_long_offer()

  def set_car_setup_param(self, key: str, value: bool | int) -> None:
    """A setting card reads at fingerprint, offroad or disengaged onroad. Onroad it cycles the
    onroad state; hardwared holds that cycle for any stock ECU hand-back first."""
    self.params.put(key, value, block=True)
    self.request_car_setup_cycle()

  def request_car_setup_cycle(self) -> None:
    """card reads car setup at fingerprint: onroad a change cycles the onroad state."""
    if self.started:
      self.params.put_bool("OnroadCycleRequested", True, block=True)

  def _update_icbm_start_lock(self) -> None:
    """card moves ICBM only between engagements (icbm_latch), so a feature that needs it,
    turned on while engaged with ICBM off, would wait for the next engage. Settings lock
    turning those on until the driver disengages; turning them off stays allowed."""
    if self.CP_SP is None or not (self.has_icbm and self.started):
      self.icbm_running = self.CP_SP is not None and not self.CP_SP.pcmCruiseSpeed
      self.icbm_start_locked = False
      return
    self.icbm_running = icbm_active(self.sm['carStateSP'], self.CP_SP)
    engaged = self.sm['selfdriveState'].enabled or self.sm['carState'].cruiseState.enabled
    self.icbm_start_locked = engaged and not self.icbm_running

  def icbm_turn_on_allowed(self, key: str, on: bool) -> bool:
    """Whether a setting may be changed to (or left at) `on` now: blocked only when that would
    bring ICBM up while engaged with it off."""
    return not (on and self.icbm_start_locked and needs_icbm(self.CP, key))

  def _update_torque_utilization(self) -> None:
    torque = self.sm['carOutput'].actuatorsOutput.torque
    if self._steer_rail_schedule is not None:
      rail = float(np.interp(self.sm['carState'].vEgo, self._steer_rail_schedule[0], self._steer_rail_schedule[1]))
      torque = min(1.0, max(-1.0, torque / rail))
    self.torque_utilization = torque

  @property
  def eps_torque_reported(self) -> bool:
    """carOutput's torque is what the EPS delivers against a rail, whatever the steer control type: an angle EPS
    that reports it (Mazda's) shows that on the torque bar rather than the lateral accel estimate."""
    return self._steer_rail_schedule is not None

  @property
  def jetlink_view(self):
    """jetlink's snapshot when the chestnut icon is the link's: no chestnut
    fitted, and something to show. Presence comes from jetlink: the comma is
    the gadget and enumerates nothing."""
    return self.jetlink if self.jetlink is not None and self.jetlink.shown else None

  def _jetlink_state(self, view):
    """ChestnutState for the link: progress and the records offroad, modelV2 and acceleratorState onroad"""
    from openpilot.selfdrive.ui.ui_state import ChestnutState  # defined by the class that mixes this in
    model_seen = self.received_since_started("modelV2")
    running_big = self.sm.alive["modelV2"] and self.sm["modelV2"].big
    return ChestnutState(view.icon(self.started, model_seen, running_big, self._accelerator_state_name))

  def offroad_brand(self) -> str:
    """Brand for settings gating: the manual platform selection while offroad, CarParams otherwise."""
    brand = ""
    if self.is_offroad():
      bundle = self.params.get("CarPlatformBundle")
      brand = bundle.get("brand", "") if isinstance(bundle, dict) else ""
    if not brand and self.CP is not None:
      brand = self.CP.brand
    return brand

  def _enforce_usb_port(self) -> None:
    """ADB and Jetlink both need the comma's USB port: the link
    on turns ADB off, and the developer panels grey its toggle out. Here, not
    in the panels, so a link set from sunnylink counts too. jetlink's owner
    retries the port in seconds while ADB's gadget still holds it."""
    self.adb_blocked = self.jetlink is not None and self.jetlink.holds_port
    if self.adb_blocked and self.params.get_bool("AdbEnabled"):
      self.params.put_bool("AdbEnabled", False, block=True)
