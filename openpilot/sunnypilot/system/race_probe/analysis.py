"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

Where a Mazda PCM reads the radar's CRZ_INFO, from a parked radar race test (raceprobed.py).

The panda races each radar frame with the bus hold off and openpilot's accel moving, and reports its own
microsecond timestamps of every cycle: the radar's frame end, ours, and the start of the PCM's ENGINE_DATA
(0xFD), which opens the burst the PCM sends each 20 ms. The PCM echoes the accel it took in CRZ_EVENTS. It takes
ours unless its read falls between the radar's frame and ours; then the echo stops moving (the PCM holds an old
value, or the radar's). The radar and the PCM drift against each other, so over a full turn of that drift the
read is found as the offset from 0xFD that best explains which cycles lost.

The PX2G firmware allows four reads, q = 4, 9, 14 or 19 ms from the read's tick to 0xFD, fixed at power-up
(opendbc mazda_race.h). The race's bus hold is built for q = 19, the read inside the PCM's own burst.
"""
import numpy as np

PERIOD_US = 20000
STEP_US = 5                     # resolution of the read offset
# the reads the PX2G allows, before 0xFD's start: q ms less the transmit interrupt's latency
READ_OFFSET_US, READ_STEP_US = 3930, 5000
Q_MS = (4, 9, 14, 19)
HOLD_Q_MS = 19                  # the read the bus hold covers
FIT_TOL_US = 100
FIT_MARGIN = 0.01               # a q fits when it scores within this of the best offset
# The PCM's echo changes every 50 ms (2-3 of its 20 ms frames), 5 when a request was late, so only a value
# held for this many frames is a lost read (on the car, 2026-12-09).
FROZEN_RUN = 6
RADAR_SENTINEL = 254            # the echo of the radar's own idle command (+4.0)
MIN_CYCLES, MIN_ECHOES = 500, 500
MIN_LOST, MIN_TAKEN = 50, 50
MIN_CONTRAST = 0.2


def signed32(x):
  """A difference of two of the panda's 32-bit microsecond timestamps."""
  return (np.asarray(x, dtype=np.int64) + 2**31) % 2**32 - 2**31


def frozen_mask(echo: np.ndarray) -> np.ndarray:
  """Per echo frame: it belongs to a run of FROZEN_RUN or more equal values."""
  if len(echo) == 0:
    return np.zeros(0, dtype=bool)
  edges = np.flatnonzero(np.diff(echo) != 0) + 1
  bounds = np.concatenate(([0], edges, [len(echo)]))
  runs = np.diff(bounds)
  return np.repeat(runs >= FROZEN_RUN, runs)


def wrap_period(d):
  """A phase difference, wrapped to +-10 ms."""
  return (np.asarray(d, dtype=np.int64) + PERIOD_US // 2) % PERIOD_US - PERIOD_US // 2


def phase_us(sender_end, beacon_start) -> np.ndarray:
  """0xFD's start after the radar's frame end, 0..20 ms."""
  return signed32(np.asarray(beacon_start, dtype=np.int64) - np.asarray(sender_end, dtype=np.int64)) % PERIOD_US


def turns(sender_end, beacon_start) -> float:
  """How far the radar has drifted against the PCM over the run, in 20 ms turns (signed)."""
  p = phase_us(sender_end, beacon_start)
  if len(p) < 2:
    return 0.0
  return float(wrap_period(np.diff(p)).sum()) / PERIOD_US


def analyze(tel_t, sender_end, ours_end, beacon_start, echo_t, echo) -> dict:
  """tel_*: one row per raced cycle (seconds, and the panda's microseconds). echo_t, echo: each CRZ_EVENTS frame
  (seconds on the same clock, byte 3). Returns a dict with "outcome":

    read          the read was found: read_us (before 0xFD's start), q_ms (the allowed read it fits, or None),
                  covered (the bus hold covers it)
    takes_all     the PCM never lost a read over a full drift turn
    inconclusive  too little data, too little of the drift seen, or no offset stands out; "why" says which
  """
  t = np.asarray(tel_t, dtype=np.float64)
  et = np.asarray(echo_t, dtype=np.float64)
  eb = np.asarray(echo, dtype=np.int64)
  out: dict = {"cycles": int(len(t)), "echoes": int(len(eb))}
  if len(t) < MIN_CYCLES or len(eb) < MIN_ECHOES:
    return out | {"outcome": "inconclusive", "why": "short"}
  se = np.asarray(sender_end, dtype=np.int64)
  oe = np.asarray(ours_end, dtype=np.int64)
  bs = np.asarray(beacon_start, dtype=np.int64)
  turn = abs(turns(se, bs))
  frozen = frozen_mask(eb)
  out |= {"turns": round(turn, 3), "lost_echoes": int(frozen.sum()),
          "lost_radar": int((frozen & (eb == RADAR_SENTINEL)).sum())}

  # signed, not mod 2**32: the timer's wrap is not a whole number of 20 ms periods
  gap = np.clip(signed32(oe - se), 0, PERIOD_US - STEP_US)
  rel = signed32(bs - se)  # 0xFD's start after the radar's end
  # A cycle puts the read in the gap for every offset in [rel - gap, rel] (mod 20 ms): count, per offset bin,
  # the cycles whose interval covers it, with +1/-1 at each interval's ends and a cumsum.
  bins = PERIOD_US // STEP_US
  first = -((gap - rel) // STEP_US)  # ceil((rel - gap) / STEP_US)
  count = rel // STEP_US - first + 1
  start = first % bins
  offsets = np.arange(bins) * STEP_US

  def covered(mask):
    d = np.zeros(2 * bins + 1, dtype=np.int64)
    np.add.at(d, start[mask], 1)
    np.add.at(d, start[mask] + count[mask], -1)
    c = np.cumsum(d)
    return c[:bins] + c[bins:2 * bins]

  best_top, best_score, best_lag, most_lost = -1.0, None, 0.0, 0
  # lost cycles are a few percent, so score by balanced accuracy (the mean of the hit rates on lost and on taken
  # cycles): plain agreement rewards an offset that never predicts a loss
  for lag in np.arange(0.0, 0.15, 0.005):
    # each cycle against the first echo after it + lag (one echo per 20 ms)
    k = np.searchsorted(et, t + lag)
    use = k < len(et)
    label = np.zeros(len(t), dtype=bool)
    label[use] = frozen[k[use]]
    n_lost, n_taken = int(label.sum()), int((use & ~label).sum())
    most_lost = max(most_lost, n_lost)
    if use.sum() < 200 or n_lost < MIN_LOST or n_taken < MIN_TAKEN:
      continue
    score = 0.5 * (covered(label) / n_lost + (n_taken - covered(use & ~label)) / n_taken)
    if score.max() > best_top:
      best_top, best_score, best_lag = float(score.max()), score, float(lag)
  out["lost_cycles"] = most_lost
  if best_score is None:
    if turn >= 1.0:
      return out | {"outcome": "takes_all"}
    return out | {"outcome": "inconclusive", "why": "partial"}

  read_us = int(offsets[int(best_score.argmax())])
  fits = {}
  for i, q in enumerate(Q_MS):
    c = (READ_OFFSET_US + i * READ_STEP_US) % PERIOD_US
    near = np.abs(wrap_period(offsets - c)) <= FIT_TOL_US
    fits[q] = round(float(best_score[near].max()), 4)
  out |= {"read_us": read_us, "score": round(best_top, 4), "echo_lag_ms": round(1e3 * best_lag),
          "fits": {str(q): s for q, s in fits.items()}}
  if best_top - FIT_MARGIN <= float(best_score.min()) + MIN_CONTRAST:
    return out | {"outcome": "inconclusive", "why": "contrast"}
  fitting = [q for q in Q_MS if fits[q] >= best_top - FIT_MARGIN]
  q_ms = max(fitting, key=lambda q: fits[q]) if fitting else None
  return out | {"outcome": "read", "q_ms": q_ms, "covered": q_ms == HOLD_Q_MS}
