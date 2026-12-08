"""
ZoomPilot speed-limit slowdown profiles.

Profile indices are shared with the SpeedLimitSlowdownProfile UI parameter:
0 Gentle, 1 Normal, 2 Sporty.
"""

PROFILES = (
  (150., -0.8),  # Gentle: start distance (m), target deceleration (m/s^2)
  (100., -1.2),  # Normal
  (50., -1.8),   # Sporty
)
DEFAULT_PROFILE = 1
PARAM = "SpeedLimitSlowdownProfile"


def read_profile(params) -> tuple[float, float]:
  try:
    index = int(params.get(PARAM, return_default=True))
  except (TypeError, ValueError):
    index = DEFAULT_PROFILE

  index = min(max(index, 0), len(PROFILES) - 1)
  return PROFILES[index]
