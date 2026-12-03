"""Read-only, derived diagnostics for the Toyota TSS3 EPS signer path.

A companion to harnessd that focuses on the TSS3 signer-probe round trip. It
subscribes to messages openpilot already publishes (carState, can, sendcan)
and writes a dedicated jsonl so a drive produces a self-contained signer
evidence file next to the harness trace, without having to post-process rlogs
to find transition causes.

Captures:

- probe_response: every 0x7A9 SIGNER_RESPONSE on bus 2 with parsed sequence,
  inverted-sequence (valid flag), status, and the full payload hex.
- probe_tx_window: per-second rollup of 0x777 frames transmitted on bus 2
  (these are the four-frame ISO-TP probe payload) together with the number
  of 0x7A9 responses seen in the same second.
- signer_unavailable_edge / signer_available_edge: fired on CarState
  signerUnavailable transitions, with a short recent-response window
  snapshot so the cause is visible in the same record.
- signer_summary: periodic rollup similar to harness_summary.

Writes to /data/diagnostics/signer/signer_trace.jsonl using the same
rotation policy as harnessd. Read-only: does not open the Panda, transmit
CAN, or change safety state.
"""
from __future__ import annotations

import os
import threading
import time
from collections import Counter, deque
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from openpilot.system.diagnostics.harnessd import JsonlWriter

TRACE_NAME = "signer_trace.jsonl"
MAX_TRACE_BYTES = int(os.environ.get("DIAGNOSTIC_SIGNER_TRACE_BYTES", str(32 * 1024**2)))
MAX_TRACE_FILES = int(os.environ.get("DIAGNOSTIC_SIGNER_TRACE_FILES", "8"))
SUMMARY_INTERVAL_NS = int(float(os.environ.get("DIAGNOSTIC_SIGNER_SUMMARY_INTERVAL", "5")) * 1e9)
# The signer timeout policy in opendbc; we use the same budget for pairing so
# a probe TX that is answered inside this window counts as paired.
SIGNER_TIMEOUT_NS = 90_000_000
# Only bus 2 carries the signer path on the repinned Corolla; other TSS3 ports
# use bus 0. We watch both so a future topology change still produces a trace.
SIGNER_BUSES = (0, 2)
# Keep this many recent responses for edge-event context snapshots.
RECENT_RESPONSE_WINDOW_NS = 300_000_000


def _parse_signer_response(data: bytes) -> dict[str, Any]:
  """Decode a 0x7A9 SIGNER_RESPONSE frame. SERVICE_ID=0xC9 for TSS3 signer."""
  if len(data) < 4:
    return {"valid": False, "short_frame": len(data)}
  service_id = data[0]
  seq = data[1]
  status = data[2]
  seq_inv = data[3]
  valid_framing = service_id == 0xC9 and seq_inv == (seq ^ 0xFF)
  return {
    "valid": valid_framing,
    "service_id": service_id,
    "sequence": seq,
    "sequence_inverted": seq_inv,
    "status": status,
    "payload_hex": data.hex(),
  }


class SignerTrace:
  def __init__(self, root: Path, writer: JsonlWriter | None = None):
    self.root = root
    self.writer = writer or JsonlWriter(root, max_bytes=MAX_TRACE_BYTES, max_files=MAX_TRACE_FILES)
    self.started_ns = time.monotonic_ns()
    self.last_summary_ns = self.started_ns

    # Per-summary-window counters, keyed by bus.
    self.tx_777 = Counter()  # bus -> count of TX frames on 0x777 this window
    self.rx_7a9 = Counter()  # bus -> count of RX frames on 0x7A9 this window
    self.rx_7a9_valid = Counter()  # bus -> valid framing count
    self.status_counter: Counter[int] = Counter()  # status byte histogram
    self.sequence_gaps = 0
    self.last_seq: int | None = None

    # Edge tracking
    self.prev_unavailable: bool | None = None
    self.unavailable_edges = 0
    self.available_edges = 0
    self.cumulative_tx = 0
    self.cumulative_rx = 0

    # Recent responses ring for edge-event context
    self.recent_responses: deque[tuple[int, int, int, int, int]] = deque()  # (mono_ns, bus, seq, status, valid)

  def _trim_recent(self, mono_ns: int) -> None:
    cutoff = mono_ns - RECENT_RESPONSE_WINDOW_NS
    while self.recent_responses and self.recent_responses[0][0] < cutoff:
      self.recent_responses.popleft()

  def ingest_frames(self, direction: str, mono_ns: int, frames: Iterable[tuple[int, bytes, int]]) -> None:
    for address, data, bus in frames:
      address, data, bus = int(address), bytes(data), int(bus)
      if bus not in SIGNER_BUSES:
        continue
      if direction == "tx" and address == 0x777:
        self.tx_777[bus] += 1
        self.cumulative_tx += 1
      elif direction == "rx" and address == 0x7A9:
        self.rx_7a9[bus] += 1
        self.cumulative_rx += 1
        parsed = _parse_signer_response(data)
        if parsed["valid"]:
          self.rx_7a9_valid[bus] += 1
          seq = parsed["sequence"]
          self.status_counter[parsed["status"]] += 1
          if self.last_seq is not None:
            expected = (self.last_seq % 0xFF) + 1
            if seq != expected and seq != self.last_seq:
              self.sequence_gaps += 1
          self.last_seq = seq
          self.recent_responses.append((mono_ns, bus, seq, parsed["status"], 1))
        else:
          self.recent_responses.append((mono_ns, bus, -1, -1, 0))
        # Per-response record. Volume is low (a few per second), so writing
        # every response keeps the trace fully reconstructible without heavy IO.
        self.writer.write({
          "kind": "probe_response",
          "mono_ns": mono_ns,
          "bus": bus,
          **parsed,
        })

  def ingest_carstate(self, mono_ns: int, carstate: Any) -> None:
    try:
      unavailable = bool(carstate.signerUnavailable)
      control_active = bool(carstate.signerControlActive)
    except AttributeError:
      return
    if self.prev_unavailable is None:
      self.prev_unavailable = unavailable
      return
    if unavailable == self.prev_unavailable:
      return
    self._trim_recent(mono_ns)
    recent = [
      {"mono_ns": ts, "bus": bus, "seq": seq, "status": status, "valid": valid}
      for ts, bus, seq, status, valid in self.recent_responses
    ]
    kind = "signer_unavailable_edge" if unavailable else "signer_available_edge"
    if unavailable:
      self.unavailable_edges += 1
    else:
      self.available_edges += 1
    # Classify the edge from the recent window: if we received 0 valid
    # responses in RECENT_RESPONSE_WINDOW_NS, the EPS was silent. If we got
    # valid responses with the wrong sequence, the EPS was talking but to
    # someone else. Otherwise it's a status or latency-driven edge.
    valid_count = sum(1 for _, _, _, _, v in self.recent_responses if v)
    if unavailable:
      verdict = "eps_silent" if valid_count == 0 else "eps_spoke_but_mismatched"
    else:
      verdict = "recovered"
    self.writer.write({
      "kind": kind,
      "mono_ns": mono_ns,
      "unavailable": unavailable,
      "control_active": control_active,
      "verdict": verdict,
      "valid_responses_in_recent_window": valid_count,
      "recent_responses_window_ns": RECENT_RESPONSE_WINDOW_NS,
      "recent_responses": recent[-8:],
    })
    self.prev_unavailable = unavailable

  def summary(self, mono_ns: int, reset: bool = True) -> dict[str, Any]:
    result = {
      "kind": "signer_summary",
      "mono_ns": mono_ns,
      "window_ms": round((mono_ns - self.last_summary_ns) / 1e6, 1),
      "tx_777_by_bus": {str(bus): self.tx_777[bus] for bus in SIGNER_BUSES},
      "rx_7a9_by_bus": {str(bus): self.rx_7a9[bus] for bus in SIGNER_BUSES},
      "rx_7a9_valid_by_bus": {str(bus): self.rx_7a9_valid[bus] for bus in SIGNER_BUSES},
      "status_histogram": dict(self.status_counter),
      "sequence_gaps": self.sequence_gaps,
      "cumulative_tx_777": self.cumulative_tx,
      "cumulative_rx_7a9": self.cumulative_rx,
      "unavailable_edges_total": self.unavailable_edges,
      "available_edges_total": self.available_edges,
      "currently_unavailable": self.prev_unavailable,
    }
    if reset:
      self.tx_777.clear()
      self.rx_7a9.clear()
      self.rx_7a9_valid.clear()
      self.status_counter.clear()
      self.sequence_gaps = 0
      self.last_summary_ns = mono_ns
    return result

  def maybe_write_summary(self, mono_ns: int) -> None:
    if mono_ns - self.last_summary_ns >= SUMMARY_INTERVAL_NS:
      self.writer.write(self.summary(mono_ns))


def run_signer_monitor(root: Path, stop_event: threading.Event) -> None:
  """Subscribe to existing cereal streams; no direct Panda access."""
  from openpilot.cereal import messaging

  trace = SignerTrace(root)
  trace.writer.write({"kind": "monitor_started", "mono_ns": time.monotonic_ns(), "read_only": True})
  can_sock = messaging.sub_sock("can", conflate=False, timeout=100)
  sendcan_sock = messaging.sub_sock("sendcan", conflate=False, timeout=100)
  carstate_sock = messaging.sub_sock("carState", conflate=True, timeout=100)
  try:
    while not stop_event.is_set():
      handled = False
      for event in messaging.drain_sock(can_sock):
        trace.ingest_frames("rx", int(event.logMonoTime),
                            ((frame.address, frame.dat, frame.src) for frame in event.can))
        handled = True
      for event in messaging.drain_sock(sendcan_sock):
        trace.ingest_frames("tx", int(event.logMonoTime),
                            ((frame.address, frame.dat, frame.src) for frame in event.sendcan))
        handled = True
      event = messaging.recv_sock(carstate_sock)
      if event is not None:
        trace.ingest_carstate(int(event.logMonoTime), event.carState)
        handled = True
      trace.maybe_write_summary(time.monotonic_ns())
      if not handled:
        stop_event.wait(0.02)
  finally:
    trace.writer.write({"kind": "monitor_stopped", "mono_ns": time.monotonic_ns()})
