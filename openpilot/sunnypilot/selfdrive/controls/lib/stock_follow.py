"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Stop distances and following gaps matched to a brand's stock radar cruise.

Behind a lead both sensors agree on, radar_stop earns the brand's STOCK_STOP_DISTANCE in place of
long_mpc.STOP_DISTANCE; every other lead keeps upstream's. A car whose carstate reports the stock
distance setting (carStateSP.zoompilot.stockGapBars, 1 closest) follows at that setting's gap instead of
the personality's. Each gap is a time on top of the stop distance, so a steady follow behind an agreed
lead sits STOCK_STOP_DISTANCE + gap * v behind it, the form the stock systems were measured in. To add
a brand: measure where its stock cruise stops behind a lead and how it follows per setting, then list
the stop distance and one (speed m/s, gap s) table per setting, closest first.
"""
import numpy as np

# Where the stock radar cruise stops behind a lead, m by radarState dRel. MRCC: median 3.9 m over 51
# logged stops.
STOCK_STOP_DISTANCE = {
  'mazda': 4.0,
}

# Stock MRCC on the 2022 CX-5, from 29.6 h of logged drives: radar lead, speeds matched within 0.5 m/s,
# |aEgo| < 0.25, held 3 s, set speed above ego. Median (dRel - 4 m) / v per 5 m/s band. 1 bar opens up
# below 20 m/s (1.8 s total gap at 5-10 m/s); the longer settings held flat from 15 to 35 m/s.
MAZDA_GAPS = (
  ([7.5, 12.5, 17.5, 22.5], [1.36, 1.25, 1.05, 0.97]),  # 1 bar
  ([0.], [1.28]),  # 2 bars
  ([0.], [1.77]),  # 3 bars
  ([0.], [2.25]),  # 4 bars
)

STOCK_FOLLOW_GAPS = {
  'mazda': MAZDA_GAPS,
}

# Bounds on any brand's table. 0.95 s sits just under MRCC's closest setting, which openpilot answers
# with at least the braking MRCC has (ACCEL_MIN -3.5 against MRCC's -3.0 clamp).
MIN_T_FOLLOW = 0.95
MAX_T_FOLLOW = 3.0


def stock_t_follow(brand: str, gap_bars: int, v_ego: float) -> float | None:
  """The stock setting's gap at this speed, or None to keep the personality's."""
  gaps = STOCK_FOLLOW_GAPS.get(brand)
  if gaps is None or not 1 <= gap_bars <= len(gaps):
    return None
  speeds, times = gaps[gap_bars - 1]
  return float(np.clip(np.interp(v_ego, speeds, times), MIN_T_FOLLOW, MAX_T_FOLLOW))
