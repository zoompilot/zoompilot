#!/usr/bin/env python3
"""
Copyright (c) 2026-, Zeph Leggett.

This file is part of zoompilot and is licensed under the MIT License.
See the LICENSE.md file in the root directory for more details.

One Mazda PCM's bus around the radar race, from race drives' rlogs, as a fixture for the panda's race tests
(panda tests/race_pcms/<pcm>.json, tests/test_race_pcms.py).

The rlogs carry no bus times, so the times come from the panda's race telemetry (customReservedRawData0, RCT1,
telemetry.py): its microsecond starts of the latest 0xFD and of the radar's CRZ_INFO after it, their periods and the
gap to ours, every 50 ms. The CAN log adds only the order frames went out in on the main bus, and that sample's
cycle is the last one the log shows before it. A frame's start after 0xFD is found from that order as the radar's
frame drifts past it: the PCM's CRZ_EVENTS (0x21F) went ahead of the radar's frame exactly when it started first, so
over unheld samples the share of 0x21F first, against the radar's start, is the share of 0x21F's starts before then.
The DSC's 0x21E runs on its own clock and drifts against both: its drift comes from its place in the CAN log, its
lateness from the same share against a line fitted to it. Frames' places in the log scaled to bus time also give the
radar's drift a second time, which checks that against the telemetry's.

  pcm_fixture.py <route dir> [<route dir> ...] [--out panda/tests/race_pcms]

A route dir holds <n>_rlog.zst or is the stem of <route>--<n>/rlog.zst segment dirs. Only routes with RCT1 and the
race's safety flag count; every route given must be from cars with one engine part. The fixture names the route and
the time span used, never the device.
"""
import argparse
import bisect
import glob
import itertools
import json
import math
import os
import re
import statistics
import sys
from multiprocessing import Pool

from openpilot.sunnypilot.system.race_probe.telemetry import CAL_DONE, CAL_SWEEP, READ_BURST, READ_EVERY, READ_NONE, READ_TIMED, parse

PERIOD_US = 20000
BEACON, CRZ_INFO, DSC, CRZ_EVENTS = 0xFD, 0x21B, 0x21E, 0x21F
KEEPS = (CRZ_EVENTS, DSC)
RADAR_RACE = 8                # MazdaSafetyFlags.RADAR_RACE
KINDS = {READ_BURST: "burst", READ_TIMED: "timed", READ_NONE: "none", READ_EVERY: "every"}
LOCK_TOL_US = 2.0             # a tracker's period this close to 20 ms is locked
TEL_GAP_NS = 120_000_000      # telemetry samples further apart than this are not neighbours
BIT_US = 2.0                  # 500 kbit/s
NOMINAL_GAP_US = 440          # radar's frame end to ours on a free bus: queue latency + our frame (~410-430)
BURST_CLEAR_US = 2500         # the radar's frame starting this far from 0xFD is clear of the PCM's burst
KEEP_BIN_US = 100
LATE_WINDOW = 20              # samples either side whose earliest start is a start's line (2 s)
DRIFT_WINDOW_S = 4
OWN_CLOCK_US = 0.1            # a frame drifting this much a cycle against 0xFD runs on another ECU's clock (0x21F: < 0.05)
GAP_MAX_US = 5000             # a longer gap to ours is a measurement's placement, not the bus
GAP_MIN_SAMPLES = 50
OWN_FIT_SAMPLES, OWN_FIT_STEP_US = 4000, 50
OWN_FIT_SPAN, OWN_FIT_V_STEP = 0.4, 0.02   # us a cycle
OWN_CHUNK, OWN_CHUNK_MIN = 3000, 60        # cycles (60 s) the line is placed again over, with samples enough to
OWN_NEAR_US, OWN_NEAR_MIN = 3000, 200      # samples this near the line place its lateness; this many within a third of it
SOURCES = {0: None, 1: "measured", 2: "seed", 3: "echo"}   # RACE_CAL_SRC_*


def frame_us(addr: int, dlc: int) -> float:
  """A frame's time on the bus with average bit stuffing and the 3-bit gap."""
  bits = (67 if addr > 0x7FF else 47) + 8 * dlc
  return (bits + (bits - 13) / 10) * BIT_US


def segments(route: str) -> list[str]:
  numbered = glob.glob(os.path.join(route, "*_rlog.zst"))
  if numbered:
    return sorted(numbered, key=lambda p: int(os.path.basename(p).split("_")[0]))
  return sorted(glob.glob(f"{route.rstrip('/')}--*/rlog*"), key=lambda p: int(p.split("--")[-1].split("/")[0]))


def route_name(route: str) -> str:
  """The route's own name, <count>--<hash>: never the device or the folder it was copied to."""
  m = re.search(r"([0-9a-f]{8}--[0-9a-f]{10})", os.path.basename(route.rstrip("/")))
  return m.group(1) if m else "unknown"


TEL_KEYS = ("seq", "fires", "holds", "hold_misses", "sender_start", "beacon_start", "sender_next", "beacon_next",
            "sender_per_q8", "beacon_per_q8", "gap_us", "read", "read_phase", "cal_state", "cal_source", "cal_lo",
            "cal_width", "cal_renew", "cal_runs", "echo_frames", "echo_stale")


def read_segment(path: str) -> dict:
  """What one segment gives: the car, the telemetry, and per cycle on the main bus (0xFD to 0xFD) the order of the
  race's frames and the bus time spent ahead of each."""
  from openpilot.tools.lib.logreader import LogReader
  out: dict = {"pcm": None, "car": None, "flags": [], "commit": None, "t0": None, "tel": [], "cycles": []}
  cur = None
  for m in LogReader(path):
    t = m.logMonoTime
    if out["t0"] is None or t < out["t0"]:
      out["t0"] = t
    w = m.which()
    if w == "can":
      for c in m.can:
        if c.src != 0:
          continue
        addr = c.address
        if addr == BEACON:
          if cur is not None:
            out["cycles"].append(cur)
          cur = {"t": t, "bus_us": 0.0, "at": {}, "after_radar": []}
        elif cur is not None:
          if addr in (CRZ_INFO, *KEEPS) and addr not in cur["at"]:
            cur["at"][addr] = cur["bus_us"]
          elif CRZ_INFO in cur["at"] and len(cur["after_radar"]) < 3 and addr not in KEEPS:
            cur["after_radar"].append(addr)
        if cur is not None:
          cur["bus_us"] += frame_us(addr, len(c.dat))
    elif w == "customReservedRawData0":
      tel = parse(bytes(m.customReservedRawData0))
      if tel is not None:
        out["tel"].append((t, tuple(tel.get(k, 0) for k in TEL_KEYS)))
    elif w == "carParams" and out["pcm"] is None:
      cp = m.carParams
      out["pcm"] = next((bytes(f.fwVersion).rstrip(b"\x00").decode(errors="replace") for f in cp.carFw if str(f.ecu) == "engine"), None)
      out["car"] = str(cp.carFingerprint)
      out["flags"] = [int(s.safetyParam) for s in cp.safetyConfigs]
    elif w == "initData" and out["commit"] is None:
      out["commit"] = m.initData.gitCommit[:10]
  for c in out["cycles"]:
    c["after_radar"] = [a for a in c["after_radar"] if a < CRZ_INFO]
  return out


def pct(xs, ps=(5, 50, 95)) -> dict:
  if not xs:
    return {}
  s = sorted(xs)
  return {f"p{p}": round(s[min(len(s) - 1, int(p / 100 * len(s)))]) for p in ps}


def s32(x: int) -> int:
  """A difference of two of the panda's 32-bit microsecond timestamps."""
  return ((x + 2**31) % 2**32) - 2**31


def locked(tel: dict) -> bool:
  return abs(tel["sender_per_q8"] / 256 - PERIOD_US) < LOCK_TOL_US and abs(tel["beacon_per_q8"] / 256 - PERIOD_US) < LOCK_TOL_US


def lateness(starts: list[tuple[int, int, bool]], per: float) -> list[float]:
  """How late each start is against its line: (time, panda start, counts) in order. A start is never early, so the
  line is the lowest start (on the period's grid) within LATE_WINDOW samples either side."""
  out: list[float] = []
  if not starts:
    return out
  base = starts[0][1]
  resid = []
  for _, start, _ in starts:
    d = s32(start - base)
    resid.append(d - round(d / per) * per)
  for i, (_, _, counts) in enumerate(starts):
    if counts:
      out.append(resid[i] - min(resid[max(0, i - LATE_WINDOW):i + LATE_WINDOW + 1]))
  return out


def runs_of(tel: list[tuple[int, dict]]) -> list[list[tuple[int, dict]]]:
  """Telemetry split where a sample is missing or the panda restarted."""
  runs: list[list] = []
  for t, x in tel:
    if runs and t - runs[-1][-1][0] < TEL_GAP_NS and x["seq"] > runs[-1][-1][1]["seq"]:
      runs[-1].append((t, x))
    else:
      runs.append([(t, x)])
  return runs


def drift_of(cycles: list[dict], addr: int, t0: int) -> tuple[float | None, int | None]:
  """A frame's drift against 0xFD in us per cycle, and its spread in one cycle (us): from its place among the cycle's
  frames, as a share of the cycle's bus time, per DRIFT_WINDOW_S. A frame on the PCM's clock does not drift."""
  win: dict[int, list[tuple[float, float]]] = {}
  for c in cycles:
    if addr in c["at"] and c["bus_us"] > 0:
      win.setdefault(int((c["t"] - t0) / 1e9 // DRIFT_WINDOW_S), []).append((c["at"][addr], c["bus_us"]))
  pts, spreads = [], []
  for k in sorted(win):
    v = win[k]
    if len(v) < DRIFT_WINDOW_S * 25:
      continue
    # the phase as an angle, averaged as one: a frame near 0xFD shows at either end of the cycle
    ang = [2 * math.pi * a / b for a, b in v]
    ph = math.atan2(sum(math.sin(x) for x in ang), sum(math.cos(x) for x in ang)) % (2 * math.pi) * PERIOD_US / (2 * math.pi)
    pts.append((k * DRIFT_WINDOW_S, ph))
    scale = PERIOD_US / statistics.median(b for _, b in v)
    at = sorted(a for a, _ in v)
    spreads.append((at[len(at) * 9 // 10] - at[len(at) // 10]) * scale)
  if len(pts) < 10:
    return None, None
  unwrapped, prev = [], None
  for t, ph in pts:
    if prev is not None:
      ph += round((prev - ph) / PERIOD_US) * PERIOD_US
    unwrapped.append((t, ph))
    prev = ph
  n = len(unwrapped)
  mt = sum(t for t, _ in unwrapped) / n
  mp = sum(p for _, p in unwrapped) / n
  slope = sum((t - mt) * (p - mp) for t, p in unwrapped) / sum((t - mt) ** 2 for t, _ in unwrapped)  # us per s
  return slope * PERIOD_US / 1e6, round(statistics.median(spreads))


def judge_route(segs: list[dict]) -> dict:
  """The route's telemetry against its cycles. Each telemetry sample names the latest 0xFD's start and the radar's
  frame's after it: the cycle the CAN log shows last before the sample. In that cycle, unheld, a kept frame went
  ahead of the radar's frame or behind it. Also: the periods, how late each start was, the gap to ours, the reads."""
  t0 = min(s["t0"] for s in segs)
  tel = sorted(((t, dict(zip(TEL_KEYS, v, strict=True))) for s in segs for t, v in s["tel"]), key=lambda x: x[0])
  cycles = sorted((c for s in segs for c in s["cycles"]), key=lambda c: c["t"])
  cts = [c["t"] for c in cycles]
  out: dict = {"keep": {a: [] for a in KEEPS}, "beacon_per": [], "radar_per": [], "beacon_late": [], "radar_late": [],
               "gap": [], "after_radar": [], "reads": [], "in_use": [], "used_s": [None, None], "samples": 0, "cycles": len(cycles),
               "drift": {}, "spread": {}}

  for run in runs_of(tel):
    pairs = list(itertools.pairwise(run))
    racing = [(a, b) for a, b in pairs if b[1]["fires"] > a[1]["fires"] and locked(b[1])]
    for _, (_, b) in racing:   # the trackers only follow while the race runs
      out["beacon_per"].append(b["beacon_per_q8"] / 256)
      out["radar_per"].append(b["sender_per_q8"] / 256)
    if racing:
      bper, rper = statistics.median(b["beacon_per_q8"] for _, (_, b) in racing) / 256, statistics.median(b["sender_per_q8"] for _, (_, b) in racing) / 256
    else:
      bper = rper = PERIOD_US
    out["beacon_late"] += lateness([(t, x["beacon_start"], True) for t, x in run], bper)
    unheld = [True] + [a[1]["holds"] == b[1]["holds"] for a, b in pairs]
    out["radar_late"] += lateness([(t, x["sender_start"], u) for (t, x), u in zip(run, unheld, strict=True)], rper)

    for (_, a), (tb, b) in pairs:
      if a["holds"] != b["holds"]:
        continue
      off = s32(b["sender_start"] - b["beacon_start"])
      if not 0 < off < PERIOD_US:
        continue
      clear = BURST_CLEAR_US < off < PERIOD_US - BURST_CLEAR_US
      if b["fires"] > a["fires"] and clear and b["cal_state"] != CAL_SWEEP and b["gap_us"] < GAP_MAX_US:
        out["gap"].append(b["gap_us"])
      j = bisect.bisect_right(cts, tb) - 1
      if j < 0 or tb - cts[j] > PERIOD_US * 3000:
        continue
      c = cycles[j]
      radar_at = c["at"].get(CRZ_INFO)
      if radar_at is None:
        continue
      out["samples"] += 1
      t_s = (tb - t0) / 1e9
      out["used_s"] = [t_s if out["used_s"][0] is None else min(out["used_s"][0], t_s), max(out["used_s"][1] or 0, t_s)]
      for addr in KEEPS:
        if addr in c["at"]:
          out["keep"][addr].append((off, c["at"][addr] < radar_at, (tb - t0) / 1e9 * 1e6 / PERIOD_US))
      if clear:
        out["after_radar"].extend(c["after_radar"][:2])

  for addr in (*KEEPS, CRZ_INFO):
    out["drift"][addr], out["spread"][addr] = drift_of(cycles, addr, t0)

  # reads: each measurement that ended, and the reads in use
  runs = None
  for t, x in tel:
    if x["cal_runs"] != runs:
      if runs is not None and x["cal_state"] == CAL_DONE:
        off = s32(x["sender_start"] - x["beacon_start"]) % PERIOD_US
        out["reads"].append({"t_s": round((t - t0) / 1e9, 1), "kind": KINDS.get(x["read"], str(x["read"])),
                             "phase_us": x["read_phase"] if x["read"] == READ_TIMED else None, "lo_us": x["cal_lo"],
                             "width_us": x["cal_width"], "renew": x["cal_renew"], "radar_after_beacon_us": off})
      runs = x["cal_runs"]
    use = (KINDS.get(x["read"], str(x["read"])), x["read_phase"] if x["read"] == READ_TIMED else None, SOURCES.get(x["cal_source"]))
    if not out["in_use"] or out["in_use"][-1][1:] != use:
      out["in_use"].append((round((t - t0) / 1e9, 1), *use))
  return out


def keep_place(points: list[tuple[float, bool]]) -> dict:
  """Where a kept frame starts after its line, from (the radar's frame's start after that line, the kept frame went
  first) over unheld cycles: it went first exactly when it started before the radar's frame, so the share going first,
  made monotone (pool adjacent violators), is the share of its starts before that time. Its 5, 50 and 95 % points."""
  bins: dict[int, list[int]] = {}
  for off, first in points:
    b = bins.setdefault(int(off // KEEP_BIN_US), [0, 0])
    b[0] += first
    b[1] += 1
  pooled: list[list] = []
  for k in sorted(bins):
    pooled.append([[k], *bins[k]])
    while len(pooled) > 1 and pooled[-2][1] * pooled[-1][2] > pooled[-1][1] * pooled[-2][2]:
      ks, f, n = pooled.pop()
      pooled[-1][0] += ks
      pooled[-1][1] += f
      pooled[-1][2] += n
  curve = [(k, f / n) for ks, f, n in pooled for k in ks]

  def cross(p):
    return next(((k + 1) * KEEP_BIN_US for k, share in curve if share >= p), None)
  return {"p5": cross(0.05), "p50": cross(0.5), "p95": cross(0.95), "samples": len(points)}


def centre_of_best(score) -> int:
  """The middle of the longest run of grid points that score best (a tie when no sample is near the line)."""
  best = score == score.max()
  runs, start = [], None
  for i, b in enumerate(list(best) + [False]):
    if b and start is None:
      start = i
    elif not b and start is not None:
      runs.append((i - start, start))
      start = None
  length, start = max(runs)
  return start + length // 2


def own_clock(points: list[tuple[int, bool, float]], drift: float) -> tuple[float, list[tuple[float, bool]], float]:
  """A kept frame on another ECU's clock: its line after 0xFD moves by v us a cycle from e0. Found as the line that
  best tells, sample by sample, whether it went ahead of the radar's frame (v searched around the drift its place in
  the CAN log shows). Returns v, the samples against that line, and the share of samples the line explains."""
  import numpy as np
  rng = np.random.default_rng(0)
  pts = np.array([(o, f, n) for o, f, n in points], dtype=float)
  fit = pts[rng.choice(len(pts), min(len(pts), OWN_FIT_SAMPLES), replace=False)]
  off, first, n = fit[:, 0], fit[:, 1].astype(bool), fit[:, 2]
  e0 = np.arange(0, PERIOD_US, OWN_FIT_STEP_US)[:, None]
  best = (-1.0, 0.0, 0.0)
  for v in np.arange(drift - OWN_FIT_SPAN, drift + OWN_FIT_SPAN + 1e-9, OWN_FIT_V_STEP):
    e = (e0 + v * n[None, :]) % PERIOD_US
    score = ((e < off[None, :]) == first[None, :]).mean(axis=1)
    i = int(score.argmax())
    if score[i] > best[0]:
      best = (float(score[i]), float(v), float(e0[i, 0]))
  score, v, e0_best = best
  # the line again over each OWN_CHUNK cycles with v kept: what v cannot follow over a long drive is not lateness
  pts_all = np.array([(o, f, n) for o, f, n in points], dtype=float)
  line = (e0_best + v * pts_all[:, 2]) % PERIOD_US
  e0f = np.arange(0, PERIOD_US, OWN_FIT_STEP_US / 2)[:, None]
  chunk = (pts_all[:, 2] // OWN_CHUNK).astype(int)
  for c in np.unique(chunk):
    m = chunk == c
    if m.sum() < OWN_CHUNK_MIN:
      continue
    o, f, n = pts_all[m, 0], pts_all[m, 1].astype(bool), pts_all[m, 2]
    e = (e0f + v * n[None, :]) % PERIOD_US
    sc = ((e < o[None, :]) == f[None, :]).mean(axis=1)
    line[m] = (e0f[centre_of_best(sc), 0] + v * n) % PERIOD_US
  return v, [(o - e, bool(f)) for (o, f, _), e in zip(points, line, strict=True)], score


def load(routes: list[str], procs: int = 8) -> list[tuple[str, list[dict]]]:
  """Each route's segments, read in parallel."""
  with Pool(procs) as pool:
    return [(route_name(r), [s for s in pool.map(read_segment, segments(r)) if s["t0"] is not None]) for r in routes]


def build(routes: list[tuple[str, list[dict]]]) -> dict:
  per_route, pcm, car = [], None, None
  for name, segs in routes:
    if not segs:
      continue
    head = next((s for s in segs if s["pcm"]), segs[0])
    if not any(f & RADAR_RACE for f in head["flags"]) or not any(s["tel"] for s in segs):
      print(f"{name}: no race telemetry, skipped", file=sys.stderr)
      continue
    if pcm is not None and head["pcm"] != pcm:
      raise SystemExit(f"{name} has engine part {head['pcm']}, not {pcm}")
    pcm, car = head["pcm"], head["car"]
    per_route.append((name, head["commit"], len(segs), judge_route(segs)))
  if not per_route:
    raise SystemExit("no race drives")

  def all_of(key):
    return [x for *_, j in per_route for x in j[key]]

  beacon_per = statistics.median(all_of("beacon_per"))
  radar_per = statistics.median(all_of("radar_per"))
  keep = {}
  for addr in KEEPS:
    drifts = [j["drift"][addr] for *_, j in per_route if j["drift"][addr] is not None]
    drift = statistics.median(drifts) if drifts else None
    if drift is not None and abs(drift) < OWN_CLOCK_US:
      keep[f"0x{addr:x}"] = {"clock": "pcm", "drift_us_per_cycle": round(drift, 2),
                             "start_us": keep_place([(o, f) for *_, j in per_route for o, f, _ in j["keep"][addr]])}
      continue
    # another ECU's clock: per route its own line (the phase differs per drive), the lateness after it pooled from
    # the samples near it (a line no unheld radar frame came near says nothing of how late the frame goes)
    fits = [own_clock(j["keep"][addr], j["drift"][addr]) for *_, j in per_route if j["drift"][addr] is not None and len(j["keep"][addr]) > 200]
    near = [(x, f) for _, pts, _ in fits for x, f in pts if abs(x) <= OWN_NEAR_US]
    keep[f"0x{addr:x}"] = {"clock": "own", "drift_us_per_cycle": round(drift, 2) if drift is not None else None,
                           "fit_drift_us_per_cycle": [round(v, 2) for v, _, _ in fits], "explained": [round(sc, 3) for *_, sc in fits],
                           "late_us": keep_place(near) if sum(abs(x) <= OWN_NEAR_US / 3 for x, _ in near) >= OWN_NEAR_MIN else {}}
  after = all_of("after_radar")
  ids = sorted(set(after), key=lambda a: (-after.count(a), a))[:8]
  gaps = all_of("gap")
  gap = pct(gaps, (10, 50, 90, 99)) if len(gaps) >= GAP_MIN_SAMPLES else {}
  reads = [{"route": name, **r} for name, _, _, j in per_route for r in j["reads"]]
  radar_drift = [j["drift"][CRZ_INFO] for *_, j in per_route if j["drift"][CRZ_INFO] is not None]
  return {
    "pcm": pcm,
    "car": car,
    "made_by": "openpilot/sunnypilot/system/race_probe/pcm_fixture.py",
    "source": [{"route": name, "commit": commit, "segments": n, "used_s": [None if x is None else round(x, 1) for x in j["used_s"]],
                "cycles": j["cycles"], "unheld_samples": j["samples"],
                "reads_in_use": [{"t_s": t, "kind": k, "phase_us": p, "source": src} for t, k, p, src in j["in_use"]]}
               for name, commit, n, j in per_route],
    "beacon": {"period_us": round(beacon_per, 3), "late_us": pct(all_of("beacon_late"), (50, 90, 99))},
    "radar": {"period_us": round(radar_per, 3), "drift_us_per_cycle": round(radar_per - beacon_per, 3),
              "drift_from_can_us_per_cycle": round(statistics.median(radar_drift), 2) if radar_drift else None,
              "late_us": pct(all_of("radar_late"), (50, 90, 99))},
    "keep": keep,
    "train": {"gap_us": gap, "gap_samples": len(gaps), "train_us": max(0, gap["p90"] - NOMINAL_GAP_US) if gap else None,
              "ids_after_radar": [f"0x{a:x}" for a in ids]},
    "reads": reads,
  }


def main():
  ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1], formatter_class=argparse.RawDescriptionHelpFormatter)
  ap.add_argument("routes", nargs="+")
  ap.add_argument("--out", help="directory to write <pcm>.json to (default: stdout)")
  ap.add_argument("-j", type=int, default=8)
  args = ap.parse_args()
  fx = build(load(args.routes, args.j))
  text = json.dumps(fx, indent=1) + "\n"
  if args.out:
    path = os.path.join(args.out, re.sub(r"[^a-z0-9]+", "_", fx["pcm"].lower()).strip("_") + ".json")
    with open(path, "w") as f:
      f.write(text)
    print(path, file=sys.stderr)
  else:
    sys.stdout.write(text)


if __name__ == "__main__":
  main()
