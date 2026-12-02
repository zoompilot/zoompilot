# ZoomPilot Corolla TSS3 signer handoff

Status date: 2026-12-02

This is an evidence and implementation handoff for an independent AI/code reviewer. The goal is to review and improve the Corolla TSS3 RAM-resident signer integration on ZoomPilot, using the road-functional sunnypilot port as the behavioral reference while preserving ZoomPilot's own architecture.

This is safety-critical vehicle-control code. Do not road-test an unvalidated topology or weaken Panda safety to make a test pass.

## Assignment

1. Independently audit the current `zoom` implementation.
2. Trace the exact changes that made the `sun` branch function relative to vanilla sunnypilot.
3. Compare those changes with the ZoomPilot adaptation instead of blindly cherry-picking sunnypilot commits.
4. Preserve a fail-closed active signer failure while eliminating false critical alerts during an intentional brake, CANCEL, or steering handoff.
5. Keep physical harness faults separate from software signer-state faults.

## Exact repositories and revisions

| Role | Repository/branch | Revision |
| --- | --- | --- |
| Current ZoomPilot integration | `spanconstant5/openpilot:zoom` | `4161dfb35b860738643663f650cb195064832770` |
| Current ZoomPilot opendbc | `spanconstant5/opendbc:zoom` | `917b98006a0189e9fb89fd7ef3156f3937e41f0a` |
| Road-functional sunnypilot reference | `spanconstant5/openpilot:sun` | `a019f4ccef9c4bdab958598b5b538dd83ece2a24` |
| Sunnypilot reference opendbc | `spanconstant5/opendbc:sun` | `e8ea663b434603890c67eabf397c5d2d6edb89a5` |
| Vanilla sunnypilot baseline for the reference | sunnypilot commit | `d48439aa3e107f30357f14fd74960df1d2ad83c6` |
| Opendbc at that vanilla baseline | commaai/opendbc commit | `2f514586b291e8a4aebbd7fb7093b4d56ad4f596` |
| ZoomPilot source baseline | ZoomPilot master commit | `f628686b278675501933c8b9aba9efcb43534648` |

Remote refs were verified on 2026-12-02. The public ZoomPilot `main` revision `62258a0d7c` is an orphan prebuilt snapshot whose commit message identifies `f628686b27` as its master source revision; compare the source revision, not ancestry with the snapshot.

The working `sun` baseline is not current sunnypilot master. As of this handoff, upstream sunnypilot master is `1d8788e9d5`, 230 commits after `d48439aa3e`. First reproduce and understand the working behavior; treat an upstream rebase as a separate change.

Useful comparisons:

```bash
git log --reverse --oneline d48439aa3e..a019f4ccef
git diff --stat d48439aa3e..a019f4ccef
git log --reverse --oneline f628686b27..4161dfb35b
git diff --stat f628686b27..4161dfb35b
```

## What changed from vanilla sunnypilot to the working `sun` branch

The runtime chain is below. The opendbc revision is often more important than the small parent commit that only updates the gitlink.

| Parent commit | Opendbc after commit | Functional change |
| --- | --- | --- |
| `d48439aa3e` | `2f514586b2` | Vanilla sunnypilot baseline; no Corolla RAM-signer port. |
| `e30f4b1b42` | `b54f5133b0` | Initial Corolla TSS3 fingerprint, state/radar parsing, signer transport, signed `0x08A`, Toyota safety, DBCs, RAM-loader/oracle lifecycle, UI, and `signerUnavailable` glue. |
| `481ebbba13` | `1b0ada2b18` | Keeps signer availability coherent when a driver takeover rejects the last in-flight publication. |
| `d064f937fd` | `aa339cbf69` | Adds Corolla TSS3 Intelligent Cruise Button Management, DBC fields, controller integration, and Panda safety checks. |
| `7972eced3b` | `ada1eda0a1` | Aligns CarState and Panda safety to the EPS actual-angle reference and Toyota sensor-offset calibration. Cherry-picked from Kai's `1ecc65a4...`. |
| `a019f4ccef` | `e8ea663b43` | Probes every 200 ms while disengaged and tolerates one missed 90 ms response instead of declaring unavailable after the first miss. |

Additional parent commits that are not required to make the signer drive the car:

- `ee60b00689`: places TSS3 bringup on sunnypilot's Device settings page. Useful UI, not control logic.
- `cc6f80cfb4` plus opendbc `b193e8a5d6`: decodes and logs Toyota road-speed signs. Optional research functionality.
- `1ac550b4db`: persistent diagnostic archive and read-only LAN viewer. Optional diagnostics.
- `35f80d1416`, `39cf0a5e8f`, `b21e68db63`, and `8794d3f90e`: milestone/README documentation only.

### Important warning about `e30f4b1b42`

The initial sunnypilot commit is monolithic: about 7,000 added lines. It includes the real signer port but also includes files that are not necessary for signer operation:

- replacement engage/disengage/startup/prompt sounds;
- historical audit documentation;
- the complete RAM-loader/oracle and reporting tools;
- Developer UI and pandad lifecycle integration;
- the actual openpilot schema/event glue;
- the opendbc gitlink containing the vehicle port and safety implementation.

Do not treat every file in that commit as a required control change. In particular, do not propagate sound/chime or unrelated visual changes into ZoomPilot merely because they share the commit.

The minimum functional categories that must exist somewhere in ZoomPilot are:

1. A reliable RAM-signer loader/bringup path for the exact EPS target.
2. Corolla fingerprint and CarParams support.
3. Correct physical-bus parsing for this subject harness.
4. `SignerTransport` request/response handling and signed host `0x08A` publication.
5. Independent Panda safety validation and bounded forwarding behavior.
6. An availability signal exposed to selfdrived as a no-entry condition.
7. Correct disengagement lifecycle: release ownership, restore stock behavior, and allow recovery without misreporting a fresh active failure.

## Current ZoomPilot implementation lineage

| Commit | Effect |
| --- | --- |
| `0236da53fd` | Adapts the Corolla TSS3 signer and bundled bringup tooling to ZoomPilot; pins opendbc `52bad7d69b`. That opendbc commit is a ZoomPilot-specific combined port and is not descended from the sunnypilot commits above. |
| `eb28a1c07c` | Temporarily increases Panda's MPU safety region after the larger Toyota safety state overflows the stock region. |
| `1d341b1701` | Pins opendbc `a53dd398c9`, reducing approved signer slots from eight to four. |
| `560c7d0a6a` | Returns Panda to ZoomPilot's stock 2 KiB MPU region after verifying the trimmed state fits with 203 bytes headroom. Current Panda pin is again upstream ZoomPilot `d56a4d501e`. |
| `067ba42d2b` | Pins opendbc `fb256cbd10`: 200 ms disengaged probes and one-miss tolerance. |
| `a7e91d8ace` | Experimental standard Toyota-B bus-0 routing. It caused `Unknown Vehicle Variant` and prevented engagement on the subject car. |
| `ebbe580520` | Reverts the standard-topology experiment and restores the observed Corolla bus-2 arrangement with opendbc `d1d03145d2`. Do not reintroduce the fixed bus-0 assumption without new physical evidence. |
| `63e2c44583` | Splits quiet `signerUnavailable` no-entry state from critical `signerLost` active-control loss. |
| `baa6c799fc` | Pins opendbc `917b98006a`, adding a one-second health lease after a proven active signer response for immediate RES after a normal handoff. |
| `4161dfb35b` | Requires a new available-to-unavailable edge while `CarControl.enabled` is true before raising critical `signerLost`; stale `latActive`/`longActive` fields no longer create a false critical handoff. |

ZoomPilot's initial opendbc `52bad7d69b` already combines the sunnypilot-era Corolla signer, ICBM, steering-reference, and speed-sign changes with ZoomPilot's newer opendbc tree. It is therefore usually safer to review semantic diffs between `52bad7d69b` and the sunnypilot revisions than to cherry-pick `b54f5133`, `aa339cbf`, or `ada1eda0` directly.

## Observed topology: preserve until proven otherwise

The subject 2025 Corolla currently works with the Corolla-specific full-rate chassis/PT stream on physical bus 2. The signer request and applied signed-control path are also routed on bus 2 in the current branch.

An attempted conversion to the standard Toyota-B assumption (car/chassis on bus 0 and camera/FRC on bus 2) produced `Unknown Vehicle Variant` and no engagement, and was reverted. This does not prove the harness is universally correct; it proves only that the current car/build combination requires the observed bus-2 adaptation.

Do not infer topology from connector labels alone. If adding automatic topology selection, require passive observations before safety activation and lock the choice for the drive. Never probe both publication sides with active steering commands.

## Latest log evidence

The eight most recent qlog/rlog pairs all ran Zoom commit `baa6c799fc`.

### False critical handoffs

Four critical `signerLost` alerts were found. None began during genuine active control loss:

- three began after the signer was already unavailable during a brake/steering disengagement, when the brake was later released;
- one began with overall `CarControl.enabled == false` while `latActive` remained stale for one cycle.

This is the direct evidence behind `4161dfb35b`. That revision has not yet been road-validated at the time of this handoff.

### Remaining quiet no-entry behavior

After the one-second active-health lease expires, idle signer probes can still alternate between available and unavailable. `signerUnavailable` must remain a no-entry gate. Do not hide this by making the UI always engageable. Instrument probe request, response status, sequence, latency, timeout, and release reason before changing the availability model again.

### Separate physical CAN dropout

One route had a real `CAN Bus Disconnected` event at approximately 2026-12-01 5:53:36 PM EST:

- bus 2 fell from about 1,400 received frames/second to essentially zero;
- bus 1 continued around 400 frames/second;
- Panda remained connected and powered;
- ignition remained asserted;
- voltage stayed around 12.3--12.4 V;
- no receive-buffer overflow was present;
- bus 2 did not recover before shutdown about 31 seconds later.

That signature is consistent with a physical CAN pair, terminal, cable, harness box, or CAN2 transceiver failure. It is not a signer-state transition and must not be papered over in software. The other signer-unavailable intervals retained roughly 1,350 bus-2 frames/second, so a replacement harness might fix the hard dropout but is not proven to fix idle signer probing.

## Safety invariants

- A real signer loss while openpilot is actively controlling must remain an immediate driver-takeover condition.
- A signer that cannot be confirmed healthy must remain no-entry.
- Cold start must not inherit the one-second active-health lease; only a successful active signed response can grant it.
- Panda must continue to validate signer fragments and host `0x08A` independently.
- Do not increase steering authority, bypass angle limits, or weaken brake/gas/cancel checks as part of this investigation.
- Do not change bus topology and signer-state semantics in the same experiment.
- Keep GPU/JetLink/model work out of this control-path investigation.

## Suggested independent review plan

1. Reproduce the sunnypilot functional diff from `d48439aa3e` through `a019f4ccef`, following each opendbc gitlink listed above.
2. Review ZoomPilot opendbc `52bad7d69b` against the final sunnypilot functional revision, then review the incremental ZoomPilot opendbc commits through `917b98006a`.
3. Confirm all state ownership boundaries: loader, CarState, CarController, SignerTransport, Panda safety, and selfdrived events.
4. Add diagnostic logging for disengaged probes before changing their health semantics again.
5. Replay the supplied logs through the proposed event logic. A previously unavailable disabled state must never become a new critical event merely because brake/steering input clears.
6. Run the full Toyota car and safety suites plus focused parent event tests.
7. Validate parked first. Confirm exact fingerprint, CAN validity, signer status-zero responses, accepted signed publication, clean brake/CANCEL/steering handoff, and re-entry behavior before any road test.
8. Rebase onto newer sunnypilot/ZoomPilot only after the behavior is reproduced on the known reference. Keep the rebase in a separate commit series.

## Acceptance criteria

- Exact `TOYOTA_COROLLA_TSS3` fingerprint; no manual-selection dependency.
- No `canBusMissing`, `controlsMismatch`, or safety RX invalidation during a parked validation session.
- Continuous valid signer responses under active control.
- Signed host `0x08A` is accepted on the one proven physical side; no dual-side active publication.
- Brake, CANCEL, steering takeover, and normal cruise cancellation disengage without a false red signer alert.
- Immediate RES works while the proven active-health lease is valid.
- Persistent signer failure blocks entry.
- A deliberately simulated active signer failure still raises a critical takeover alert.
- The current Panda MPU/linker constraints remain satisfied with the stock ZoomPilot Panda pin.

## Copyable prompt for the reviewing AI

> Independently audit `spanconstant5/openpilot:zoom` at `4161dfb35b` and `spanconstant5/opendbc:zoom` at `917b9800` for the 2025 Corolla TSS3 RAM-resident signer. Use `spanconstant5/openpilot:sun` at `a019f4ccef` and its opendbc chain (`b54f5133`, `1b0ada2b`, `aa339cbf`, `ada1eda0`, `e8ea663b`) as the known road-functional reference. First trace exactly what changed from vanilla sunnypilot `d48439aa3e`; do not blindly cherry-pick the monolithic `e30f4b1b42`, which also contains sounds, docs, and tooling. Preserve the subject car's currently observed bus-2 topology unless new passive evidence proves otherwise. Review the latest Zoom event fixes (`63e2c44583`, `baa6c799fc`, `4161dfb35b`) and independently verify that intentional disengagement cannot become a delayed critical signer loss, while genuine active signer failure remains fail-closed and no-entry. Treat the recorded full bus-2 dropout as a separate likely hardware fault. Leave detailed commit notes, tests, assumptions, and unresolved risks for the next agent.
