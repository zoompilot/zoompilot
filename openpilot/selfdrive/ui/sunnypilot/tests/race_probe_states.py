"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

RaceProbeStatus as raceprobed writes it, one per thing the Radar race test page can show. Shared by the mici and
the tizi page tests. "t" is far in the future so no state reads as stale.
"""
T = 1e12

READ_Q9 = {"outcome": "read", "q_ms": 9, "covered": False, "read_us": 8930, "score": 0.97, "cycles": 52000,
           "time": "2026-12-16 09:30"}

STATES: dict[str, dict] = {
  "idle": {"t": T, "state": "idle"},
  "waiting_engine": {"t": T, "state": "waiting", "blocker": "engine"},
  "waiting_park": {"t": T, "state": "waiting", "blocker": "park"},
  "waiting_mrcc": {"t": T, "state": "waiting", "blocker": "mrcc"},
  "waiting_panda": {"t": T, "state": "waiting", "blocker": "panda"},
  "running_early": {"t": T, "state": "running", "progress": 0.01, "elapsed": 10, "cycles": 500, "ours_pct": 99},
  "running": {"t": T, "state": "running", "progress": 0.42, "elapsed": 420, "eta_s": 600, "cycles": 21000, "ours_pct": 99},
  "interrupted": {"t": T, "state": "idle", "end": "interrupted", "why": "park"},
  "failed": {"t": T, "state": "idle", "end": "error", "why": "no_race"},
  "read_not_covered": {"t": T, "state": "idle", "end": "done", "result": READ_Q9},
  "read_covered": {"t": T, "state": "idle", "end": "done",
                   "result": READ_Q9 | {"q_ms": 19, "covered": True, "read_us": 18930}},
  "read_elsewhere": {"t": T, "state": "idle", "end": "done", "result": READ_Q9 | {"q_ms": None, "read_us": 11500}},
  "takes_all": {"t": T, "state": "idle", "end": "done", "result": {"outcome": "takes_all", "cycles": 52000}},
  "no_result": {"t": T, "state": "idle", "end": "done", "result": {"outcome": "inconclusive", "why": "partial"}},
}
