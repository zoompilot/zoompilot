"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.
"""
import openpilot.cereal.messaging as messaging

MANEUVER_PLAN = 'lateralManeuverPlan'

# controlsd frames (100 Hz) a plan may be old and still steer. lateral_excitationd sends every
# carState (100 Hz), lateral_maneuversd every modelV2 (20 Hz, 5 frames apart): this rides out one
# dropped model frame and nothing longer.
MANEUVER_PLAN_MAX_AGE_FRAMES = 15


def maneuver_plan_live(sm: messaging.SubMaster) -> bool:
  """The latest lateralManeuverPlan asks to steer and its sender is still sending. SubMaster's valid
  is sticky: it keeps the last message's flag after the publisher dies or is stopped by manager, and
  alive takes 10 periods (0.5 s) to drop, so an override must also be fresh by frame count."""
  return bool(sm.valid[MANEUVER_PLAN] and sm.alive[MANEUVER_PLAN] and
              sm.frame - sm.recv_frame[MANEUVER_PLAN] <= MANEUVER_PLAN_MAX_AGE_FRAMES)
