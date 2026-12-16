#!/usr/bin/env python3
"""Parse a Toyota TSS3 rlog.zst and summarise signer-probe evidence.

Reads `Toyota TSS3 signer probe timeout/miss`, `Toyota TSS3 signer unavailable`,
and `Toyota TSS3 signer available` lines emitted by opendbc's SignerTransport
and classifies each unavailability transition as:

  eps_silent  — probe timeout with responses_in_window=0, i.e. the EPS did not
                send any validly-framed SIGNER_RESPONSE during the whole probe
                window. Points at a wire or EPS firmware/liveness issue.
  eps_spoke   — probe timeout with responses_in_window>0, i.e. the EPS was
                answering but with a sequence we did not match. Points at
                protocol/state drift or a shared diagnostic competing for
                sequence numbers.
  can_invalid — timeout logged with canValid=False, i.e. the whole bus was
                unavailable to us for an unrelated reason.
  late_or_bad — a `probe miss` line (response arrived but was late or had
                non-zero status); not a true timeout.

Also prints the drive-wide roll-up: total probes, total timeouts, per-category
counts, per-segment counts, and the longest unavailability dwell observed.

Only deps: pycapnp, zstandard. Read-only.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

import capnp
import zstandard as zstd

TIMEOUT_RE = re.compile(
  r"Toyota TSS3 signer probe timeout: seq=(?P<seq>\d+) elapsed_ms=(?P<ms>\d+) "
  r"responses_in_window=(?P<rw>\d+) canValid=(?P<cv>True|False)")
MISS_RE = re.compile(
  r"Toyota TSS3 signer probe miss: seq=(?P<seq>\d+) status=(?P<st>\d+) "
  r"latency_ms=(?P<ms>\d+) responses_in_window=(?P<rw>\d+)")
UNAVAIL_RE = re.compile(
  r"Toyota TSS3 signer unavailable: (?P<n>\d+) probe miss\(es\), "
  r"lease_valid=(?P<lease>True|False), probes_sent_total=(?P<psent>\d+)")
AVAIL_PROBE_RE = re.compile(
  r"Toyota TSS3 signer available: probe seq=(?P<seq>\d+) status=0 "
  r"latency_ms=(?P<ms>\d+) unavail_dwell_ms=(?P<dwell>\d+)")
AVAIL_ACTIVE_RE = re.compile(
  r"Toyota TSS3 signer available: active response seq=(?P<seq>\d+) "
  r"unavail_dwell_ms=(?P<dwell>\d+)")


@dataclass
class Totals:
  timeouts: int = 0
  eps_silent: int = 0
  eps_spoke: int = 0
  can_invalid: int = 0
  late_or_bad: int = 0
  transitions_to_unavail: int = 0
  recoveries_probe: int = 0
  recoveries_active: int = 0
  dwells_ms: list[int] = field(default_factory=list)


def parse_one(path: Path, log_capnp) -> list[dict]:
  """Walk an rlog's logMessages and return per-event rows."""
  blob = zstd.ZstdDecompressor(max_window_size=2**31).stream_reader(path.open("rb")).read()
  rows = []
  recent_timeout = None  # last timeout or miss before the unavail transition
  first_mono = None
  for ev in log_capnp.Event.read_multiple_bytes(blob):
    mono = ev.logMonoTime
    if first_mono is None: first_mono = mono
    ts = (mono - first_mono) / 1e9
    which = ev.which()
    if which != "logMessage":
      continue
    try:
      m = ev.logMessage
    except (AttributeError, capnp.lib.capnp.KjException):
      continue
    if "Toyota TSS3 signer" not in m:
      continue
    # The actual rendered carlog payload is embedded in a JSON blob.
    try:
      body = json.loads(m)
      msg = body.get("msg", "")
    except (ValueError, TypeError):
      msg = m

    mm = TIMEOUT_RE.search(msg)
    if mm:
      recent_timeout = ("timeout", int(mm["rw"]), mm["cv"] == "True", int(mm["ms"]))
      continue
    mm = MISS_RE.search(msg)
    if mm:
      recent_timeout = ("miss", int(mm["rw"]), True, int(mm["ms"]))
      continue
    mm = UNAVAIL_RE.search(msg)
    if mm:
      if recent_timeout is None:
        verdict = "no_evidence"
      else:
        kind, rw, can_valid, _ = recent_timeout
        if not can_valid:
          verdict = "can_invalid"
        elif kind == "miss":
          verdict = "late_or_bad"
        elif rw == 0:
          verdict = "eps_silent"
        else:
          verdict = "eps_spoke"
      rows.append({"t": ts, "event": "unavailable", "verdict": verdict,
                   "misses": int(mm["n"]), "lease_valid": mm["lease"] == "True",
                   "probes_total": int(mm["psent"])})
      recent_timeout = None
      continue
    mm = AVAIL_PROBE_RE.search(msg)
    if mm:
      rows.append({"t": ts, "event": "available_via_probe",
                   "latency_ms": int(mm["ms"]), "unavail_dwell_ms": int(mm["dwell"])})
      continue
    mm = AVAIL_ACTIVE_RE.search(msg)
    if mm:
      rows.append({"t": ts, "event": "available_via_active",
                   "unavail_dwell_ms": int(mm["dwell"])})
      continue
  return rows


def load_schema():
  """Locate cereal/log.capnp and load it with the imports path opendbc needs."""
  for cand in [
    Path(__file__).resolve().parents[3] / "cereal",
    Path(__file__).resolve().parents[4] / "cereal",
    Path("/data/openpilot/cereal"),
    Path("cereal"),
  ]:
    log = cand / "log.capnp"
    if log.exists():
      opendbc_car = (cand.parent / "opendbc_repo" / "opendbc" / "car"
                     if (cand.parent / "opendbc_repo").exists()
                     else cand.parent / "opendbc" / "car")
      return capnp.load(str(log), imports=[str(opendbc_car), str(cand)])
  raise SystemExit("could not find cereal/log.capnp — run from an openpilot checkout.")


def main() -> int:
  ap = argparse.ArgumentParser()
  ap.add_argument("rlog", nargs="+", help="one or more rlog.zst files or a route directory")
  ap.add_argument("--verbose", action="store_true", help="dump every parsed row")
  args = ap.parse_args()

  paths: list[Path] = []
  for a in args.rlog:
    p = Path(a)
    if p.is_dir():
      paths.extend(sorted(p.glob("*/rlog.zst")))
    else:
      paths.append(p)
  if not paths:
    print("no rlog.zst files found", file=sys.stderr)
    return 2

  schema = load_schema()
  totals = Totals()
  verdict_counts: dict[str, int] = {}
  for p in paths:
    try:
      rows = parse_one(p, schema)
    except (OSError, zstd.ZstdError) as exc:
      print(f"{p}: {exc}", file=sys.stderr)
      continue
    seg = p.parent.name
    seg_unavail = 0
    seg_recov_probe = 0
    seg_recov_active = 0
    seg_verdicts: dict[str, int] = {}
    max_dwell = 0
    for r in rows:
      if r["event"] == "unavailable":
        totals.transitions_to_unavail += 1
        v = r["verdict"]
        verdict_counts[v] = verdict_counts.get(v, 0) + 1
        seg_verdicts[v] = seg_verdicts.get(v, 0) + 1
        seg_unavail += 1
        if v == "eps_silent": totals.eps_silent += 1
        elif v == "eps_spoke": totals.eps_spoke += 1
        elif v == "can_invalid": totals.can_invalid += 1
        elif v == "late_or_bad": totals.late_or_bad += 1
      elif r["event"] == "available_via_probe":
        totals.recoveries_probe += 1
        seg_recov_probe += 1
        totals.dwells_ms.append(r["unavail_dwell_ms"])
        max_dwell = max(max_dwell, r["unavail_dwell_ms"])
      elif r["event"] == "available_via_active":
        totals.recoveries_active += 1
        seg_recov_active += 1
        totals.dwells_ms.append(r["unavail_dwell_ms"])
        max_dwell = max(max_dwell, r["unavail_dwell_ms"])
      if args.verbose:
        print(f"{seg}  {r['t']:7.2f}  {r}")
    verdict_fmt = ", ".join(f"{k}={v}" for k, v in sorted(seg_verdicts.items()))
    print(f"{seg:<42}  unavail={seg_unavail:3d}  recov(probe/active)={seg_recov_probe:3d}/{seg_recov_active:3d}  "
          f"max_dwell_ms={max_dwell:6d}  {verdict_fmt}")

  print("-" * 110)
  print(f"transitions to unavailable: {totals.transitions_to_unavail}")
  for v, n in sorted(verdict_counts.items(), key=lambda kv: -kv[1]):
    print(f"  {v:<16} {n}")
  print(f"recoveries: probe={totals.recoveries_probe}  active={totals.recoveries_active}")
  if totals.dwells_ms:
    d = sorted(totals.dwells_ms)
    p50 = d[len(d) // 2]
    p95 = d[int(len(d) * 0.95)]
    print(f"unavailability dwell ms: min={min(d)}  p50={p50}  p95={p95}  max={max(d)}  n={len(d)}")
  return 0


if __name__ == "__main__":
  sys.exit(main())
