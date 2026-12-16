# ZoomPilot Corolla TSS3 build

This branch adds the Corolla TSS3 RAM-resident signer integration to ZoomPilot
while retaining ZoomPilot's JetLink support.

## Version provenance

- ZoomPilot base: merged up to `zoompilot/openpilot:develop` at v2026.12.15
  (openpilot 1.0, sunnypilot 2026-12-14 sync).
- Corolla opendbc integration: `spanconstant5/opendbc` (submodule pin) — companion
  PR into `zoompilot/opendbc`.
- Panda: `spanconstant5/panda` (submodule pin) — carries the bus-2 same-ID
  collision reset on top of ZoomPilot's Panda; companion PR into `zoompilot/panda`.
- JetLink: unchanged from the ZoomPilot release.

## What this branch adds

- Corolla TSS3 signer: openpilot publishes the signed `CONTROL_REQUEST` (0x08A)
  on bus 2 for the repinned Corolla harness, via the EPS-resident SecOC signer
  (see `docs/tss3-port-audit.md` for the signer boundary and ownership split).
- Blind Spot Monitor read from the chassis bus (`0x3F6`), wired to the BSM toggle.
- Signer-availability hardening — no spurious "Signer Unavailable" alert and no
  ~1 s re-engage lockout at a clean disengage.
- `steerSaturated` false-positive taming for angle-controlled TSS3 (see
  `docs/steersaturated-tss3.md`).
- Panda bus-2 same-ID collision reset and post-drive/auto-recovery reliability
  daemons (see `docs/zoom-corolla-harness.md`).

## Install

```text
installer.comma.ai/spanconstant5/zoom
```

The bundled signer kit is RAM-only. It does not flash the EPS and must be brought
up again after an EPS power cycle. Its status and bring-up control are available
near the top of Device settings as well as in Developer settings.

**The signer is EPS-specimen specific.** It is validated against a particular EPS
firmware/identity and is not plug-and-play for every Corolla; a different EPS
needs its own enrollment. See `docs/zoom-corolla-harness.md`.

JetLink remains the interface for a supported Jetson host and its iOS, macOS, or
Linux clients. This branch does not change JetLink's pairing or host requirements;
follow the JetLink documentation included by ZoomPilot.

## Harness repin

The Corolla requires a harness repin so the Panda relay sits inline on the bus
carrying `CONTROL_REQUEST`. The repin, the bus-ownership this branch expects, the
same-ID collision hazard, and the first-drive safety checklist are documented in
**`docs/zoom-corolla-harness.md`**.

## Validation boundary

The source build, signer unit tests, Toyota car tests, and Toyota safety tests
pass off-device. That does not establish road safety or prove a particular harness
topology. Confirm the harness, relay behavior, bus ownership, signer status, and
steering response while stationary, then use a closed course with an immediate
manual takeover path before any normal-road evaluation.
