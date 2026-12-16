# Persistent archive and extended harness/signer diagnostics

## Optional Panda communication recovery

**Panda Communication Auto-Recovery (Experimental)** is a separate, default-off
Developer toggle. It samples existing Panda/CAN health at 1 Hz and never sends a
CAN probe. After three consecutive unhealthy samples, it waits for openpilot to
be disengaged and car/GPS speed to confirm the vehicle is stopped, then asks the
managed `pandad` wrapper to run its normal reset/recover path. It does not reboot
AGNOS or re-engage controls, is limited to three attempts per ignition cycle, and
has a 60-second retry cooldown. Persistent failures still require physical harness
repair or replacement.

Enable **Persistent diagnostic archive** in **Settings → Developer**. While it
is enabled, `diagnosticd` retains compressed loggerd `.zst` route logs
(including rlogs and qlogs) plus system logs under `/data/diagnostics`.
It also creates two derived jsonl traces that openpilot does not normally
produce, each rotating at 32 MiB with eight retained files:

- `/data/diagnostics/harness/harness_trace.jsonl` — CAN topology, marker
  evidence, bus silence, and panda health.
- `/data/diagnostics/signer/signer_trace.jsonl` — Toyota TSS3 signer-probe
  round-trip evidence, scoped to the `0x777` / `0x7A9` path on bus 0 and
  bus 2.

The harness trace records CAN0/CAN2 message inventories and rates, Toyota TSS3
camera-versus-chassis marker evidence, exact payload mirroring, bus silence and
recovery, every received/transmitted `0x081`, `0x08A`, `0x777`, `0x7A1`, and
`0x7A9` frame, decoded `0x08A` lateral request IDs, and Panda harness/safety/CAN
health changes.

The signer trace focuses on the TSS3 EPS-resident signer:

- `probe_response` — every validly-framed `0x7A9` SIGNER_RESPONSE with decoded
  sequence, inverted-sequence (framing validity flag), status, and the full
  payload hex.
- `signer_unavailable_edge` / `signer_available_edge` — fired on carState
  `signerUnavailable` transitions with a snapshot of the last 300 ms of
  responses and a verdict (`eps_silent`, `eps_spoke_but_mismatched`, or
  `recovered`) so the cause is visible in the same record.
- `signer_summary` — periodic rollup with per-bus TX/RX counts, status
  histogram, sequence-gap count, and cumulative edge totals. Matches the
  shape of `harness_summary` for parallel review.

Both monitors are read-only: they subscribe to cereal streams openpilot
already publishes (`can`, `sendcan`, `carState`, `pandaStates`). Neither
opens the Panda, transmits CAN, or changes safety mode or the relay.

The archive uses hard links when the source and archive share a filesystem, so
the retained rlogs are not a second physical copy. Camera/video streams and
loggerd thumbnails are excluded. It falls back to copying only across
filesystems. Archiving pauses before free space falls below 8 GiB or 10
percent. Existing retained captures are never automatically deleted.

On a phone connected to the same local network, open:

    http://<comma-ip>:8089

The read-only page exposes `/data/diagnostics` and Start's
`/data/signer-start` reports. The server runs only while the toggle is enabled
and rejects non-private client addresses. Logs may contain sensitive data;
disable the toggle when access is not needed.

Useful on-device commands:

    python3 -m openpilot.system.diagnostics.diagnosticd --status
    python3 -m openpilot.system.diagnostics.diagnosticd --once

Offline analysis of the signer trace lives at
`openpilot/selfdrive/car/tests/analyze_signer_probe_evidence.py`, which
reads the matching `carlog.info` fields in rlog form; the signer jsonl is
intended for direct pandas/jq style inspection.
