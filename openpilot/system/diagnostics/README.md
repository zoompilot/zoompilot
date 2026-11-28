# Persistent diagnostic archive

Enable **Persistent diagnostic archive** in **Settings → Developer**. While it
is enabled, `diagnosticd` retains all loggerd artifacts (including rlogs,
qlogs, and camera files) plus system logs under `/data/diagnostics`.

The daemon uses hard links when the source and archive share a filesystem, so
retaining a file does not immediately duplicate its storage. It falls back to
copying across filesystems. Archiving pauses before free space falls below 8
GiB or 10 percent. Existing captures are never automatically deleted.

On a phone connected to the same local network, open:

    http://<comma-ip>:8089

The read-only page exposes `/data/diagnostics` and Start's
`/data/signer-start` reports. The server runs only while the toggle is enabled
and rejects non-private client addresses. Logs and video may contain sensitive
data; disable the toggle when access is not needed.

Useful on-device commands:

    python3 -m openpilot.system.diagnostics.diagnosticd --status
    python3 -m openpilot.system.diagnostics.diagnosticd --once
