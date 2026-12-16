# Toyota TSS3 signer probe-evidence logging

Context: on the repinned Corolla harness the EPS-resident SecOC signer answers
`CONTROL_REQUEST` signing on CAN bus 2 via UDS-style responses on `0x7A9`. While
openpilot is disengaged the controller probes the signer at `PROBE_INTERVAL_NS`
(200 ms). A probe is a single signed request whose response is matched by its
`SIGNER_SEQUENCE`; after two consecutive misses (`PROBE_MISS_LIMIT=2`) the
transport flips `available` to `False` and the CarState publishes
`signerUnavailable=True`, which `car_events` turns into a `signerUnavailable`
no-entry event. `car_events` then additionally fires `signerLost`
(`IMMEDIATE_DISABLE`) only on the available → unavailable edge during real
signed-control intent (see `signerControlActive`).

Field drives in December 2026 showed intermittent probe misses that appeared
identical to a bus-wire fault we had previously corrected: ~80% of fresh RES/+
presses returned "Signer Unavailable" as a no-entry alert, and one real active
signer timeout fired `signerLost` correctly. Because the code path only logged
on *transitions* to unavailable, there was not enough per-probe evidence in the
recorded rlogs to distinguish three different physical causes:

- the EPS stayed silent across the whole `SIGNER_TIMEOUT_NS` (90 ms) window,
- the EPS answered but with a sequence we didn't match (protocol/state drift),
- `CS.out.canValid` dropped for an unrelated reason during the window.

The `tss3.py` SignerTransport now writes these details at `carlog.info` so a
replay can tell them apart.

## New / changed log messages

All at `carlog.info`. Each line below is the full message after the daemon prefix.

```
Toyota TSS3 signer probe timeout: seq=S elapsed_ms=M responses_in_window=K canValid=V
```

A probe went unanswered for longer than `SIGNER_TIMEOUT_NS`. Fired from
`SignerTransport.receive()`. `K` counts every validly-framed `SIGNER_RESPONSE`
(service `0xC9`, matching sequence-inverted byte) observed on `0x7A9` since
this probe was transmitted, whether or not we matched it to a pending request.
`K=0` means the EPS was silent across the whole window; `K>0` means it spoke
but with a sequence we didn't expect. `V` is `CS.out.canValid` at the moment
we noticed the timeout.

```
Toyota TSS3 signer probe miss: seq=S status=X latency_ms=L responses_in_window=K
```

A probe response arrived but was rejected because `status != 0` or
`latency > SIGNER_TIMEOUT_NS`. Same `K` meaning as above.

```
Toyota TSS3 signer unavailable: N probe miss(es), lease_valid=L, probes_sent_total=P
```

The transition line. `P` is the cumulative probe count across this process
lifetime; comparing `P` deltas between transitions tells you how many probes
fit between two unavailability events (which is useful when probes fire at a
non-constant rate because of the `request_immediate_probe()` path).

```
Toyota TSS3 signer available: probe seq=S status=0 latency_ms=L unavail_dwell_ms=D
Toyota TSS3 signer available: active response seq=S unavail_dwell_ms=D
```

Recovery lines, now with the time the signer spent unavailable. `D=0` when the
process has not yet seen an unavailable transition (first boot recovery).

The `_record_probe_miss()`, `_release()`, `signer_timeout`, and
`control_request_rejected` paths are unchanged in behavior.

## New state (SignerTransport)

Four counters, all zeroed at init, zero runtime cost:

- `_responses_total` — number of validly-framed `SIGNER_RESPONSE` entries
  processed by `receive()`, across probes and active signing. Incremented at
  the top of the response loop so every response (matched or not) counts.
- `_probe_tx_resp_baseline` — snapshot of `_responses_total` at probe TX
  (set at the end of `probe()`).
- `_probes_sent_total` — count of probes transmitted (incremented at the end
  of `probe()`).
- `_last_unavail_ns` — monotonic ns of the most recent transition to
  unavailable; cleared only by process restart.

## Semantics preserved

No gate, timeout, probe cadence, lease, or safety field changed. The
`available` flag flips on the same conditions as before; `signerUnavailable`,
`signerLost`, NO_ENTRY, and IMMEDIATE_DISABLE classification are untouched;
panda safety is untouched. Only the information written to rlog changed. The
replay harness `openpilot/selfdrive/car/tests/replay_signer_events.py` still
passes all 14 scenarios.

## Analysis

Two paths, both read-only:

**On-device** — the **Persistent diagnostic archive** toggle in
**Settings → Developer** runs `diagnosticd`, which now also starts
`signerd`. `signerd` writes a dedicated jsonl file at
`/data/diagnostics/signer/signer_trace.jsonl` with the same rotation policy
as the harness trace (32 MiB / 8 files). Every validly-framed `0x7A9`
response appears as a `probe_response` record with parsed sequence, inverted
sequence (framing flag), status, and payload hex; every carState
`signerUnavailable` transition produces a `signer_unavailable_edge` /
`signer_available_edge` record with a verdict (`eps_silent`,
`eps_spoke_but_mismatched`, `recovered`) computed from the preceding 300 ms
of responses. A periodic `signer_summary` mirrors the harness summary shape.
See `openpilot/system/diagnostics/README.md` for details.

**Offline** — `openpilot/selfdrive/car/tests/analyze_signer_probe_evidence.py`
is a read-only script that parses an rlog's `carlog.info` lines (the fields
this commit adds) and produces:

- per-segment transition counts with verdicts,
- unavailability windows with start/end times and dwell,
- a drive-wide roll-up with `eps_silent` / `eps_spoke` / `can_invalid` /
  `late_or_bad` percentages.

Run it with an rlog path argument. Deps: `pycapnp` and `zstandard`; no
openpilot runtime import.

## Rolling this back

Revert the opendbc commit that added these lines and bump the `opendbc_repo`
pin in `openpilot` back. The additions are additive and local to
`SignerTransport.__init__`, `probe()`, `_record_probe_miss()`, and `receive()`.

## What this does not do

- It does not change probe behavior. In particular, it does not shorten
  `SIGNER_TIMEOUT_NS`, lengthen `DISENGAGED_HEALTH_LEASE_NS`, retry probes
  in-cycle, or widen `PROBE_MISS_LIMIT`. Those are policy choices that need
  physical-path evidence before adjusting, which is what this logging is
  meant to collect.
- It does not log every probe TX. Logging 5 lines/s of probe TX for the whole
  drive adds nothing beyond what a timeout line already tells you (the TX
  time is reconstructible from the response or timeout `elapsed_ms`).
- It does not emit a new cereal event. Keeping the information in `carlog`
  avoids a schema/version churn.
