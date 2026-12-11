"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Following gaps matched to a brand's stock radar cruise, one per distance setting on its dash.

A car whose carstate reports the stock setting (carStateSP.zoompilot.stockGapBars, 1 closest) follows
at that setting's gap instead of the personality's. Each gap is a time on top of long_mpc.STOP_DISTANCE,
so a steady follow sits STOP_DISTANCE + gap * v behind the lead, the form the stock systems were
measured in. To add a brand: measure its stock cruise in steady following per setting, then list one
(speed m/s, gap s) table per setting, closest first.
"""
import numpy as np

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
