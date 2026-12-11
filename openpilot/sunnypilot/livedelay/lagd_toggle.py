"""
Copyright (c) 2021-, Haibin Wen, sunnypilot, and a number of other contributors.

This file is part of sunnypilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
from openpilot.cereal import log

from opendbc.car import structs
from openpilot.common.params import Params


class LagdToggle:
  def __init__(self, CP: structs.CarParams):
    self.CP = CP
    self.params = Params()
    self.lag = 0.0
    # CarParams', until lagd has the EPS firmware's own (firmware_lag.py)
    self.steer_actuator_delay = CP.steerActuatorDelay
    # the angle EPS's speed-band lead (firmware_lag.py speed_lead), already in what lagd publishes: added to the fixed sum too
    self.speed_lead = 0.0

    self.lagd_toggle = self.params.get_bool("LagdToggle")
    self.software_delay = self.params.get("LagdToggleDelay", return_default=True)

  def read_params(self) -> None:
    self.lagd_toggle = self.params.get_bool("LagdToggle")
    self.software_delay = self.params.get("LagdToggleDelay", return_default=True)

  def update(self, lag_msg: log.LateralDelay) -> None:
    self.read_params()

    if not self.lagd_toggle:
      steer_actuator_delay = self.steer_actuator_delay
      delay = self.software_delay
      self.lag = (steer_actuator_delay + delay + self.speed_lead)
      self.params.put("LagdValueCache", self.lag)
      return

    lateral_delay = lag_msg.lateralDelay.lateralDelay
    self.lag = lateral_delay
    self.params.put("LagdValueCache", self.lag)
