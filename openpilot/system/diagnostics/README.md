# Persistent archive and extended harness diagnostics

Enable **Persistent diagnostic archive** in **Settings → Developer**. While it
is enabled, `diagnosticd` retains compressed loggerd `.zst` route logs
(including rlogs and qlogs) plus system logs under `/data/diagnostics`.
It also creates `/data/diagnostics/harness/harness_trace.jsonl`, a compact,
derived trace that openpilot does not normally produce.

The harness trace records CAN0/CAN2 message inventories and rates, Toyota TSS3
camera-versus-chassis marker evidence, exact payload mirroring, bus silence and
recovery, every received/transmitted `0x081`, `0x08A`, `0x777`, `0x7A1`, and
`0x7A9` frame, decoded `0x08A` lateral request IDs, and Panda harness/safety/CAN
health changes. It is receive-only: it does not open the Panda, transmit CAN,
or operate the relay. Trace files rotate at 32 MiB with eight retained files.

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
