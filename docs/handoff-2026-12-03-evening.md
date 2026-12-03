# Handoff — 2026-12-03 evening supplement

Supplements `docs/handoff-2026-12-03.md` (morning handoff) after Codex's
afternoon session landed substantial additional work on sun/op/star. The
morning handoff's decisions, hard constraints, and attribution rules still
apply unchanged.

## Current tips

- `sun` → `13a5fa11a` — Codex's "toyota: distinguish active signer loss from handoff"
- `op` → `e2e526d75` — Codex's "toyota: harden signer health and handoff on current openpilot"
- `star` → `a2f0cb616` — commaai master's AGNOS 20.7 commit, merged
- `op-dev` → `61186a184` — morning handoff doc; Codex planned audit not yet done
- `zoom` → `8c9af6fc8` — shelved per pivot; morning state
- `frog` → `7ff8a4aaa` — not touched by Codex; morning state

Submodule pins:
- opendbc `sun` → `53570a151` — "retain proven signer health while disengaged"
- opendbc `op` → `cbb7fe32a` — same fix
- opendbc `zoom-tss3-corolla` → `95049a92f` — 150ms timeout bump (morning)

## What Codex changed on top of the morning work

### Cereal schema ordinal collisions (the real install-hang cause)

Found on `sun`: `signerUnavailable` was on ordinal 105 colliding with
upstream `startupCruiseCanceled`; custom startup chime on ordinal 11 colliding
with upstream `warningImmediateUser`. Collisions prevented cereal schema
compilation → no onroad process could start → **comma stuck at boot logo
indefinitely**.

Resolved by moving both to free ordinals. On `op` (rebased to current comma
master) ordinals land at **107/108** because upstream now owns 106 for
`sleepWarning`.

The morning handoff fingered AGNOS downgrade as the primary install-hang
suspect. That was wrong. **The schema collisions were the dominant cause**
of the device sitting at the boot logo for over an hour on `sun`. The AGNOS
downgrade is a secondary factor (adds minutes, not an hour).

### Signer loss vs handoff classification (sun and op)

`signerLost` IMMEDIATE_DISABLE is now reserved for *fresh active-control
failure* — a true loss of signed control. Brake, cancel, steering takeover,
and stock-cruise cancellation are treated as ordinary handoffs, not critical
events. `signerUnavailable` continues to block new engagement.

New `openpilot/selfdrive/car/tests/test_signer_events.py` (73 lines,
4 event tests pass).

### opendbc tss3.py: retain proven signer health while disengaged

Field-measured miss rate: **65.7% on silent disengaged probes vs 0.18%
during active signed control**. The disengaged-miss rate is structural —
the EPS doesn't answer consistently while disengaged — so reinterpreting
those misses as failure was the dominant cause of RES/+ engagement being
blocked by `signerUnavailable`.

The opendbc change: once active signed traffic has proven the signer
healthy, do not reinterpret silent disengaged probes as failure. Still
fail-closed at startup, on invalid CAN, on explicit signer error, and on
active-control timeout. Publishes new signed-CAN transmit intent. Requests
a fresh startup/recovery probe on RES/SET.

Tests cover startup, repeated silent probes, CAN invalidation, active
timeout, cadence bypass, and the published intent field.

### Branch rebase status

- `sun` sits on commaai master's AGNOS 20.7 commit as a merge parent.
- `op` is a clean fast-forward merge with current comma master, then one
  "harden signer health" commit.
- `star` is bumped to upstream AGNOS 20.7 but *no code changes* because
  the StarPilot source is unavailable; its fork code is "latest known"
  only. Launch script, manifest, Python import, cereal schema validate.

## Morning work (preserved intact in every current tip)

All of this is still live:

- `ensure_eps_application_or_reset()` in `tss3_request_signer_ui_bringup.py`
  called from `run()`'s finally block on every exit path.
- `APPLICATION_REAPPEAR_TIMEOUT_SECONDS = 6.0` in `tss3_request_signer.py`.
- `SIGNER_TIMEOUT_NS = 150_000_000` in opendbc `tss3.py`.
- `signerd` daemon and probe-evidence instrumentation.
- Harness topology trace (`harnessd`) and persistent archive.
- `/data/diagnostics/signer/signer_trace.jsonl` is the canonical place to
  validate the next drive against (probe-response latency distribution,
  edge verdicts, EPS application guard outcomes).

## How the two fixes interact at runtime

The 150 ms `SIGNER_TIMEOUT_NS` and the "retain health across disengaged
misses" change are complementary, not redundant:

- `SIGNER_TIMEOUT_NS 150 ms` is the hard wall for *active control* and
  *startup* paths. Fail-closed at startup is preserved exactly; there is no
  retention of state across process restart. A probe that takes >150 ms
  during control is still a timeout and still revokes health.
- "Retain health across disengaged misses" only applies *after* active
  signed traffic has already proven the signer healthy at least once in
  this process lifetime. First-boot, post-restart, and the first active
  cycle are all unchanged.

So the startup / active paths keep the tight timeout + fail-closed
invariant; only the disengaged-probe path is relaxed to match its
structurally lower response rate.

## Still open

1. **op-dev boot audit** — Codex planned this but it did not ship. Goal:
   make sure an old dev installer cannot downgrade the device back to
   AGNOS 20.6. Primary risk: op-dev still pins 20.6 (verified earlier
   today); on a 20.7 device the install will attempt a 4-partition
   downgrade. If Codex's schema collision fix hasn't been picked up on
   op-dev yet, it will also sit at the boot logo even if the flash
   succeeds.

2. **Validate the next drive's signer_trace.jsonl** against the new
   model: look for `signerUnavailable` edges only during startup or
   active-control timeout, not during ordinary disengagement.

3. **StarPilot source** — star is on the "latest known" fork code with
   upstream AGNOS 20.7 layered on top. If the upstream StarPilot repo
   becomes available, a proper rebase is needed before driving.

4. **zoom** — shelved. If big-model experimentation starts, it will need
   to catch up on Codex's schema ordinal fixes and signer health work
   before it can boot post-20.7.

## Hard constraints (unchanged from morning handoff)

- No payload internals, no RAM addresses, no exploit payload details.
- No automated capture→inject pipeline work.
- Do not shorten `SIGNER_TIMEOUT_NS` below 150 ms without field evidence
  of consistently-fast responses.
- Do not remove the EPS application-return guard without equivalent
  replacement.
- Do not re-collide cereal ordinals; check upstream commaai master before
  publishing a new event.
