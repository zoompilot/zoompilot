# Corolla TSS3 — harness repin and bring-up

Maintainer / contributor guide for bringing the Toyota Corolla TSS3 signer up on
a repinned Toyota-B harness. This is research integration, not a shipped product;
read it together with `docs/zoom-corolla.md` (validation boundary) and
`docs/tss3-port-audit.md` (ownership and the in-repo signer boundary).

## Why a repin is required

TSS3 lateral and longitudinal control is carried by **one signed message,
`CONTROL_REQUEST` (0x08A)**, produced by the forward radar/camera (FRC).
openpilot replaces that message with its own signed copy, but only while the
EPS signer is armed.

A frame that changes actuation while the stock producer is still transmitting
the same ID does not work: the two transmitters contend for the same arbitration
ID and the car ignores (or faults on) the result. The stock producer has to be
**suppressed on the segment openpilot drives**, which on Toyota means the Panda
relay must sit **inline on the bus that carries 0x08A**. That requires a harness
repin so the FRC/control conductors route through the Panda connector.

Reading and signing need no repin — the EPS signer exchange is diagnostic — but
*publishing control* does.

## Bus ownership this branch expects

| Bus | Owner (Corolla) |
| --- | --- |
| 0 — chassis / state | vehicle state, Blind Spot Monitor (`0x3F6`) |
| 2 — control / FRC (`TSS3_SOURCE_BUS`) | camera + VMC, and the signed `CONTROL_REQUEST` |

The Corolla platform sets the `TSS3_RX_BUS_2` safety flag so Panda enforces the
TSS3 allowlist on bus 2. (The Camry/Crown TSS3 wiring differs — the bus-2 control
routing is Corolla-specific.)

> `canState` index is the **physical CAN core**, not the logical bus number, and
> the harness orientation can be flipped. Confirm the mapping with the passive
> topology reader before trusting any index.

## The collision hazard, and the two mitigations

Two layouts have been seen in the field:

- **Stock:** EPS/control sits on bus 0.
- **Current repin:** camera + VMC on bus 2. In that layout the signed `0x08A`
  can share a segment with a stock producer of the same ID. When both transmit,
  FDCAN arbitration loses and the Panda core can wedge into transmit-error-counter
  growth and eventually bus-off — observed as *CAN Bus Disconnected* followed by
  `signerUnavailable`.

Mitigations, in order of preference:

1. **Physical (preferred):** a clean layout that puts the signed producer **alone
   on its segment**, so there is no same-ID contention.
2. **Firmware (safety net):** the Panda same-ID collision-reset in this PR drops
   openpilot's own pending frame after a bit0/bit1 error when another node
   recently sent that ID, bounded to ≤20 resets/s per core. A transient collision
   no longer latches bus-off. This is a backstop, **not** a substitute for the
   correct physical layout.

## Mapping the harness safely

- **Map every conductor with power-off continuity first. Never trial terminal
  swaps in the car.** A wrong live swap can disable steering assist or brakes.
- Use the passive Toyota-B topology reader to confirm which physical core each
  bus index maps to before committing a pinout.
- Keep a written pin map with power-off continuity readings; treat it as the
  source of truth for the relay/bus-ownership checks below.

## Install and bring-up

- Install from `installer.comma.ai/spanconstant5/zoom` (or the maintainer's fork
  once merged).
- The signer kit is **RAM-only**: it does not flash the EPS and must be re-armed
  after an EPS power cycle. Status and manual bring-up are on the main Device
  settings page and under Developer settings.
- Two reliability daemons help it survive a drive (each gated by its own toggle):
  a post-drive reboot that re-arms the signer at the next vehicle wake, and a
  Panda auto-recovery that resets a wedged Panda.

## EPS specimen specificity

The signed request path is validated against a **specific EPS firmware/identity**.
It is **not plug-and-play for every Corolla**: a different EPS specimen requires
its own enrollment, and one car's signer kit must not be assumed to transfer to
another. Treat specimen enrollment as a prerequisite, not a given.

## First-drive safety checklist

Before any normal-road evaluation, with an immediate manual-takeover path and a
closed course:

1. Harness pin map verified against power-off continuity.
2. Relay opens (NO_OUTPUT) with the car off / offroad; closes only onroad.
3. Bus ownership matches the table above (state on 0, control on 2).
4. Signer status reads available; no `signerUnavailable` / `signerLost`.
5. Steering response sane while stationary (command small angles, watch the wheel).
6. No TEC growth / bus-off under a few minutes of engaged driving.
