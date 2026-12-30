"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Lane Turn Desire guard: when the driver turns a turn desire down, and when its pulse is renewed.

The model takes a turn desire as a pulse on its rising edge and decides itself when the turn is
done, so a desire armed 20-30 m early can take an earlier opening than the one signalled. Over
the owner's 224 desire drives (March to December 2026) the driver held torque against the turn on
the straight approach in 18% of big-model turns, against 8% with the desire off, and the
desire went on regardless.

- Driver override: torque against the turn on the approach, before the car has started turning,
  drops the desire on that side until the car stops, the driver starts the turn, or the blinker
  goes off. It stops the renewals, clears the alert and gives Blendful back the lane. The pulse
  already sent is erased from the model's desire input by lane_turn_erase, except on Jetlink,
  which keeps that input on the accelerator: there it stays for about 5 s.
  Dropping it mid-turn is avoided: with no desire, Blendful's lane centring would act on an
  intersection turn.
- Renewal: the pulse is re-sent each time it would leave the model's desire input, but only
  while waiting: stopped or creeping. 90% of turns start within 4.9 s of rolling from the arm or
  the last stop; past that, a fifth of the fighting happened after a rolling renewal, and turns
  that long were fought four times as often (28% against 7%). Coming to a stop renews an aged
  pulse at once, and a stop clears an override, so a turn waited for at a light is armed afresh.
  Replayed over the same drives, renewing at or below 1.5 m/s cuts the renewals sent on the
  approach to a turn from 93 to 23 and leaves 9% of turns starting more than 4.9 s after their
  last edge (stopped only: 13%); the model's own turn state carries those.
"""
from openpilot.cereal import custom
from openpilot.common.realtime import DT_MDL

TurnDirection = custom.ModelDataV2SP.TurnDirection

STOP_SPEED = 0.5  # m/s; at or below, the car has stopped
RENEW_SPEED = 1.5  # m/s; at or below (stopped or creeping in a queue) the car is waiting to turn
OVERRIDE_TIME = 0.3  # s of continuous torque against the turn
TURNING_ANGLE = 45.  # deg toward the turn: past it the car is in the turn (curvature about 0.02 1/m)

_SIDE = {TurnDirection.turnLeft: 1, TurnDirection.turnRight: -1}  # steering torque and angle are left positive


class LaneTurnGuard:
  def __init__(self):
    self.rejected = TurnDirection.none  # the side the driver turned down
    self.turning = False  # the car has started the signalled turn
    self.against_frames = 0
    self.prev_direction = TurnDirection.none
    self.pulse_frames = 0  # frames the pulse has been sent, its rising edge the first
    self.prev_out = TurnDirection.none
    self.waiting = False

  def update(self, direction, left_blinker: bool, right_blinker: bool, v_ego: float, steering_pressed: bool,
             steering_torque: float, steering_angle_deg: float):
    """direction is the turn the blinker and speed ask for; returns the one to send.
    steering_pressed is the driver's press while lateral control is active."""
    stopped = v_ego <= STOP_SPEED
    self.waiting = v_ego <= RENEW_SPEED
    if (stopped or (self.rejected == TurnDirection.turnLeft and not left_blinker) or
        (self.rejected == TurnDirection.turnRight and not right_blinker)):
      self.rejected = TurnDirection.none

    side = _SIDE.get(direction, 0)
    if direction != self.prev_direction:
      self.turning = False
      self.against_frames = 0
    self.turning = self.turning or (side != 0 and steering_angle_deg * side >= TURNING_ANGLE)
    if self.turning and self.rejected == direction:
      self.rejected = TurnDirection.none  # the driver is taking this turn

    against = side != 0 and steering_pressed and steering_torque * side < 0 and not stopped and not self.turning
    self.against_frames = self.against_frames + 1 if against else 0
    if self.against_frames * DT_MDL >= OVERRIDE_TIME:
      self.rejected = direction
      self.against_frames = 0
    self.prev_direction = direction

    out = TurnDirection.none if direction == self.rejected else direction
    self.pulse_frames = 1 if out != self.prev_out else self.pulse_frames + 1
    self.prev_out = out
    return out

  def renew(self, period: int) -> bool:
    """Called each frame a turn desire is sent: True sends the one-frame gap that gives the model
    a new rising edge, at most once per period (frames) and only while waiting."""
    if self.waiting and self.pulse_frames >= period:
      self.pulse_frames = 0
      return True
    return False
