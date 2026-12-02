"""Read-only, derived CAN/Panda evidence for physical harness diagnostics.

This process only subscribes to messages openpilot already publishes. It never
opens a Panda, changes safety mode, transmits CAN, or changes the relay.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


TRACE_NAME = "harness_trace.jsonl"
MAX_TRACE_BYTES = int(os.environ.get("DIAGNOSTIC_HARNESS_TRACE_BYTES", str(32 * 1024**2)))
MAX_TRACE_FILES = int(os.environ.get("DIAGNOSTIC_HARNESS_TRACE_FILES", "8"))
SUMMARY_INTERVAL_NS = int(float(os.environ.get("DIAGNOSTIC_HARNESS_SUMMARY_INTERVAL", "5")) * 1e9)
SILENCE_NS = int(float(os.environ.get("DIAGNOSTIC_HARNESS_SILENCE_SECONDS", "1")) * 1e9)
MIRROR_WINDOW_NS = 20_000_000

CHASSIS_MARKERS = {
  0x030: "EPS status",
  0x0AA: "wheel speeds",
  0x101: "brake module",
  0x116: "gas pedal",
  0x224: "brake status",
  0x226: "brake status alternate",
  0x260: "steering torque sensor",
}
CAMERA_MARKERS = {
  0x08A: "TSS3 control request",
  0x180: "TSS3 radar geometry A",
  0x181: "TSS3 radar geometry B",
  0x182: "TSS3 radar geometry C",
  0x183: "TSS3 radar motion A",
  0x184: "TSS3 radar motion B",
  0x185: "TSS3 radar motion C",
  0x191: "LTA steering command",
  0x2E4: "LKA steering command",
  0x412: "LKAS HUD",
}
# 0x081 and 0x08A are intentionally retained frame-by-frame so request-loss
# and lateral-ID transitions can be correlated. 0x777/0x7A1/0x7A9 capture the
# signer and EPS diagnostic handoff without recording all CAN twice.
WATCH_ADDRESSES = {0x081, 0x08A, 0x777, 0x7A1, 0x7A9}
PHYSICAL_BUSES = (0, 2)


def _utc_now() -> str:
  return datetime.now(timezone.utc).isoformat()


def decode_control_request(data: bytes) -> dict[str, Any]:
  if len(data) < 32:
    return {"short_frame": len(data)}
  return {
    "lateral_request_id": data[21] & 0x3F,
    "lateral_assist_gain_raw": data[24],
    "request_sequence": data[26] & 0x3F,
    "authenticator_tail": data[28:32].hex(),
  }


def decode_control_result(data: bytes) -> dict[str, Any]:
  if len(data) < 14:
    return {"short_frame": len(data)}
  return {
    "longitudinal_result_id": data[6] & 0x3F,
    "request_loss": bool((data[11] >> 4) & 1),
    "lateral_result_id": data[13] & 0x3F,
  }


def _enum(value: Any) -> str:
  try:
    return str(value)
  except Exception:
    return "unknown"


def _field(obj: Any, name: str, default: Any = None) -> Any:
  try:
    return getattr(obj, name)
  except Exception:
    return default


def summarize_can_state(state: Any) -> dict[str, Any]:
  return {
    "bus_off": bool(_field(state, "busOff", False)),
    "bus_off_count": int(_field(state, "busOffCnt", 0)),
    "error_warning": bool(_field(state, "errorWarning", False)),
    "error_passive": bool(_field(state, "errorPassive", False)),
    "last_error": _enum(_field(state, "lastError", "unknown")),
    "last_data_error": _enum(_field(state, "lastDataError", "unknown")),
    "rx_error_count": int(_field(state, "receiveErrorCnt", 0)),
    "tx_error_count": int(_field(state, "transmitErrorCnt", 0)),
    "total_error_count": int(_field(state, "totalErrorCnt", 0)),
    "total_tx_lost": int(_field(state, "totalTxLostCnt", 0)),
    "total_rx_lost": int(_field(state, "totalRxLostCnt", 0)),
    "total_tx": int(_field(state, "totalTxCnt", 0)),
    "total_rx": int(_field(state, "totalRxCnt", 0)),
    "total_forwarded": int(_field(state, "totalFwdCnt", 0)),
    "speed_kbps": int(_field(state, "canSpeed", 0)),
    "data_speed_kbps": int(_field(state, "canDataSpeed", 0)),
    "can_fd": bool(_field(state, "canfdEnabled", False)),
    "core_resets": int(_field(state, "canCoreResetCnt", 0)),
  }


def summarize_panda_state(state: Any) -> dict[str, Any]:
  faults = [_enum(fault) for fault in (_field(state, "faults", []) or [])]
  return {
    "type": _enum(_field(state, "pandaType", "unknown")),
    "harness_status": _enum(_field(state, "harnessStatus", "unknown")),
    "ignition_line": bool(_field(state, "ignitionLine", False)),
    "ignition_can": bool(_field(state, "ignitionCan", False)),
    "voltage_mv": int(_field(state, "voltage", 0)),
    "current_ma": int(_field(state, "current", 0)),
    "sbu1_voltage": float(_field(state, "sbu1Voltage", 0.0)),
    "sbu2_voltage": float(_field(state, "sbu2Voltage", 0.0)),
    "safety_model": _enum(_field(state, "safetyModel", "unknown")),
    "safety_param": int(_field(state, "safetyParam", 0)),
    "controls_allowed": bool(_field(state, "controlsAllowed", False)),
    "safety_rx_invalid": int(_field(state, "safetyRxInvalid", 0)),
    "safety_tx_blocked": int(_field(state, "safetyTxBlocked", 0)),
    "safety_checks_invalid": bool(_field(state, "safetyRxChecksInvalid", False)),
    "heartbeat_lost": bool(_field(state, "heartbeatLost", False)),
    "spi_error_count": int(_field(state, "spiErrorCount", 0)),
    "rx_buffer_overflow": int(_field(state, "rxBufferOverflow", 0)),
    "tx_buffer_overflow": int(_field(state, "txBufferOverflow", 0)),
    "fault_status": _enum(_field(state, "faultStatus", "unknown")),
    "faults": faults,
    "can": {
      "0": summarize_can_state(_field(state, "canState0")),
      "1": summarize_can_state(_field(state, "canState1")),
      "2": summarize_can_state(_field(state, "canState2")),
    },
  }


class JsonlWriter:
  def __init__(self, root: Path, max_bytes: int = MAX_TRACE_BYTES, max_files: int = MAX_TRACE_FILES):
    self.root = root
    self.path = root / TRACE_NAME
    self.max_bytes = max_bytes
    self.max_files = max(1, max_files)
    self._lock = threading.Lock()

  def _rotate(self) -> None:
    if not self.path.exists() or self.path.stat().st_size < self.max_bytes:
      return
    oldest = self.root / f"{TRACE_NAME}.{self.max_files}"
    oldest.unlink(missing_ok=True)
    for index in range(self.max_files - 1, 0, -1):
      source = self.root / f"{TRACE_NAME}.{index}"
      if source.exists():
        source.replace(self.root / f"{TRACE_NAME}.{index + 1}")
    self.path.replace(self.root / f"{TRACE_NAME}.1")

  def write(self, value: dict[str, Any]) -> None:
    value = {"recorded_at": _utc_now(), **value}
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n"
    with self._lock:
      self.root.mkdir(parents=True, exist_ok=True)
      self._rotate()
      with self.path.open("a", encoding="utf-8") as stream:
        stream.write(payload)


class HarnessTrace:
  def __init__(self, root: Path, writer: JsonlWriter | None = None):
    self.root = root
    self.writer = writer or JsonlWriter(root)
    self.started_ns = time.monotonic_ns()
    self.last_summary_ns = self.started_ns
    self.last_rx_ns: dict[int, int] = {}
    self.silence_active: set[int] = set()
    self.counts: dict[str, dict[int, Counter[int]]] = {
      "rx": {bus: Counter() for bus in PHYSICAL_BUSES},
      "tx": {bus: Counter() for bus in PHYSICAL_BUSES},
    }
    self.mirror_matches = 0
    self.mirror_candidates = 0
    self.recent: dict[tuple[int, int, bytes], int] = {}
    self.last_panda: list[dict[str, Any]] | None = None

  def _frame_record(self, direction: str, mono_ns: int, address: int, data: bytes, bus: int) -> None:
    record: dict[str, Any] = {
      "kind": "can_frame",
      "direction": direction,
      "mono_ns": mono_ns,
      "bus": bus,
      "address": f"0x{address:03X}",
      "data": data.hex(),
    }
    if address == 0x08A:
      record["control_request"] = decode_control_request(data)
    elif address == 0x081:
      record["control_result"] = decode_control_result(data)
    self.writer.write(record)

  def ingest_frames(self, direction: str, mono_ns: int, frames: Iterable[tuple[int, bytes, int]]) -> None:
    for address, data, bus in frames:
      address, data, bus = int(address), bytes(data), int(bus)
      if bus not in PHYSICAL_BUSES:
        continue
      self.counts[direction][bus][address] += 1
      if direction == "rx":
        self.last_rx_ns[bus] = mono_ns
        if bus in self.silence_active:
          self.silence_active.remove(bus)
          self.writer.write({"kind": "can_silence_ended", "mono_ns": mono_ns, "bus": bus})
        other_bus = 2 if bus == 0 else 0
        self.mirror_candidates += 1
        other_time = self.recent.get((other_bus, address, data))
        if other_time is not None and abs(mono_ns - other_time) <= MIRROR_WINDOW_NS:
          self.mirror_matches += 1
        self.recent[(bus, address, data)] = mono_ns
      if address in WATCH_ADDRESSES:
        self._frame_record(direction, mono_ns, address, data, bus)

  def ingest_panda_states(self, mono_ns: int, states: Iterable[Any]) -> None:
    summary = [summarize_panda_state(state) for state in states]
    # Changes are written immediately. The periodic summary also repeats the
    # latest state so a trace remains readable if an earlier rotated file is gone.
    if summary != self.last_panda:
      self.writer.write({"kind": "panda_state_change", "mono_ns": mono_ns, "pandas": summary})
      self.last_panda = summary

  def check_silence(self, mono_ns: int) -> None:
    for bus in PHYSICAL_BUSES:
      last = self.last_rx_ns.get(bus)
      if last is not None and mono_ns - last >= SILENCE_NS and bus not in self.silence_active:
        self.silence_active.add(bus)
        self.writer.write({
          "kind": "can_silence_started",
          "mono_ns": mono_ns,
          "bus": bus,
          "last_rx_mono_ns": last,
          "silence_ms": round((mono_ns - last) / 1e6, 1),
        })

  @staticmethod
  def _marker_hits(counts: Counter[int], markers: dict[int, str]) -> dict[str, str]:
    return {f"0x{address:03X}": markers[address] for address in sorted(counts.keys() & markers.keys())}

  def summary(self, mono_ns: int, reset: bool = True) -> dict[str, Any]:
    rx0, rx2 = self.counts["rx"][0], self.counts["rx"][2]
    ids0, ids2 = set(rx0), set(rx2)
    union = ids0 | ids2
    overlap = len(ids0 & ids2) / len(union) if union else 0.0
    similarity = min(sum(rx0.values()), sum(rx2.values())) / max(sum(rx0.values()), sum(rx2.values()), 1)
    chassis_hits = {str(bus): self._marker_hits(self.counts["rx"][bus], CHASSIS_MARKERS) for bus in PHYSICAL_BUSES}
    camera_hits = {str(bus): self._marker_hits(self.counts["rx"][bus], CAMERA_MARKERS) for bus in PHYSICAL_BUSES}
    chassis_bus = max(PHYSICAL_BUSES, key=lambda bus: len(chassis_hits[str(bus)]))
    camera_bus = max(PHYSICAL_BUSES, key=lambda bus: len(camera_hits[str(bus)]))
    if overlap >= 0.8 and similarity >= 0.65:
      topology = "bridged_or_mirrored"
    elif len(chassis_hits[str(chassis_bus)]) < 2 or len(camera_hits[str(camera_bus)]) < 2 or chassis_bus == camera_bus:
      topology = "mixed_or_unknown"
    elif (chassis_bus, camera_bus) == (0, 2):
      topology = "standard"
    elif (chassis_bus, camera_bus) == (2, 0):
      topology = "reversed"
    else:
      topology = "nonstandard"
    result = {
      "kind": "harness_summary",
      "mono_ns": mono_ns,
      "window_ms": round((mono_ns - self.last_summary_ns) / 1e6, 1),
      "topology": topology,
      "observed_chassis_bus": chassis_bus if topology in ("standard", "reversed") else None,
      "observed_camera_bus": camera_bus if topology in ("standard", "reversed") else None,
      "id_overlap": round(overlap, 4),
      "frame_count_similarity": round(similarity, 4),
      "mirror_payload_matches": self.mirror_matches,
      "mirror_candidates": self.mirror_candidates,
      "rx_counts": {str(bus): {f"0x{address:03X}": count for address, count in sorted(self.counts["rx"][bus].items())} for bus in PHYSICAL_BUSES},
      "tx_counts": {str(bus): {f"0x{address:03X}": count for address, count in sorted(self.counts["tx"][bus].items())} for bus in PHYSICAL_BUSES},
      "chassis_markers": chassis_hits,
      "camera_markers": camera_hits,
      "silent_buses": sorted(self.silence_active),
      "pandas": self.last_panda or [],
    }
    if reset:
      for direction in self.counts.values():
        for counter in direction.values():
          counter.clear()
      self.mirror_matches = 0
      self.mirror_candidates = 0
      self.recent.clear()
      self.last_summary_ns = mono_ns
    return result

  def maybe_write_summary(self, mono_ns: int) -> None:
    self.check_silence(mono_ns)
    if mono_ns - self.last_summary_ns >= SUMMARY_INTERVAL_NS:
      self.writer.write(self.summary(mono_ns))


def run_harness_monitor(root: Path, stop_event: threading.Event) -> None:
  """Subscribe to existing cereal streams; deliberately no direct Panda access."""
  from openpilot.cereal import messaging

  trace = HarnessTrace(root)
  trace.writer.write({"kind": "monitor_started", "mono_ns": time.monotonic_ns(), "read_only": True})
  can_sock = messaging.sub_sock("can", conflate=False, timeout=100)
  sendcan_sock = messaging.sub_sock("sendcan", conflate=False, timeout=100)
  panda_sock = messaging.sub_sock("pandaStates", conflate=True, timeout=100)
  try:
    while not stop_event.is_set():
      handled = False
      for event in messaging.drain_sock(can_sock):
        trace.ingest_frames("rx", int(event.logMonoTime), ((frame.address, frame.dat, frame.src) for frame in event.can))
        handled = True
      for event in messaging.drain_sock(sendcan_sock):
        trace.ingest_frames("tx", int(event.logMonoTime), ((frame.address, frame.dat, frame.src) for frame in event.sendcan))
        handled = True
      event = messaging.recv_sock(panda_sock)
      if event is not None:
        trace.ingest_panda_states(int(event.logMonoTime), event.pandaStates)
        handled = True
      trace.maybe_write_summary(time.monotonic_ns())
      if not handled:
        stop_event.wait(0.02)
  finally:
    trace.writer.write({"kind": "monitor_stopped", "mono_ns": time.monotonic_ns()})
