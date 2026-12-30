"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

The Mazda angle EPS V6: "Steering is off until you restart the car" also holds when only openpilot's car process restarts.

Once that EPS has ended steering on its own checks, or gave torque that nobody asked for, opendbc sends no more angle for the
drive (AngleFeedback.steering_over). That lives in card's memory, and card starts anew with the ignition on: a changed car
setting, a big model that loads, leaving forced offroad. So it is kept in a param that the manager clears when the ignition
comes on, and given back to the new process, where it counts only once the EPS has named itself as V6.

Restarting the comma clears it as well (the manager clears these params when it starts): the car has to be switched off, not the comma.
"""
from openpilot.common.params import Params
from openpilot.common.swaglog import cloudlog

KEY = "MazdaAngleEpsOff"


class AngleEpsOff:
  def __init__(self, params: Params, car_state) -> None:
    self.params = params
    self.fb = getattr(car_state, "angle_fb", None) if getattr(car_state, "angle_eps", False) else None
    # a param that is missing, empty or damaged reads False: the car steers
    self.kept = self.fb is not None and params.get_bool(KEY)
    if self.kept:
      self.fb.kept_off = True
      cloudlog.error("the angle EPS ended steering earlier in this drive")

  def flush(self) -> None:
    """On card's params thread, every 0.1 s: the write never holds up the control loop. Once per process: written again, a process
    on its way out could lock the next drive, after the manager's clear."""
    if self.fb is not None and not self.kept and self.fb.steering_over:
      self.kept = True
      self.params.put_bool(KEY, True, block=True)
