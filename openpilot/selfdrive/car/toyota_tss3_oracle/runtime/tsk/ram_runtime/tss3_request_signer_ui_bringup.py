#!/usr/bin/env python3
"""On-device guided TSS3 request-signer bringup backend.

Stdout is a small JSONL status protocol intended for the openpilot UI. The
protocol is target-neutral: every request-signer kit reports through it. The
caller owns the cooperative direct-Panda lease for this process lifetime.
The normal path performs no peer resets: it verifies the post-install control
domain state directly and reports DRCC state as telemetry while requiring healthy
Brake/EPS communication monitors and a successful fresh-signing self-test.
Manual arm (no native catch) runs the shared startup race on the repinned
topology; the Camry was the first vehicle proven on it.
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from pathlib import Path
from typing import Any, TextIO
from tsk.common.ram_exec import _import_isotp_send, _import_uds
from tsk.ram_runtime.tss3_request_signer import install, self_test
from tsk.ram_runtime.tss3_post_install_recovery import (
    EPS_TX, control_domain_state, isotp_request, read_f181, recovery_target,
)
from tsk.ram_runtime.tss3_startup_programming import race_to_bootloader


STATUS_SCHEMA = "tss3-request-signer-ui-status-v1"
WORKER_RESULT_SCHEMA = "tss3-request-signer-warm-worker-result-v1"
STRANDED_SENTINEL_NAME = "eps-stranded-in-programming.json"
# ECUReset recovery budget. Field app-F181 return is typically <1s; 10s covers
# a worst-case slow reset without asking the driver to cycle ignition twice.
EPS_RECOVERY_TIMEOUT_SECONDS = 10.0
EPS_RECOVERY_POLL_INTERVAL_SECONDS = 0.25
_emit_stream: TextIO = sys.stdout


class UiBringupError(RuntimeError):
    pass


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def emit(stage: str, title: str, detail: str, *, progress: int,
         done: bool = False, error: bool = False, output_dir: Path | None = None) -> None:
    row = {
        "schema": STATUS_SCHEMA,
        "stage": stage,
        "title": title,
        "detail": detail,
        "progress": progress,
        "done": done,
        "error": error,
    }
    if output_dir is not None:
        row["output_dir"] = str(output_dir)
    print(json.dumps(row, separators=(",", ":")), file=_emit_stream, flush=True)


def load_native_catch(path: Path) -> dict[str, Any]:
    # pandad writes this marker only after CarParamsPersistent passes the
    # Toyota TSS3 safety check, and install() below binds the kit's exact EPS
    # F181 identity before anything is uploaded.
    native = json.loads(path.read_text(encoding="utf-8"))
    if (
        native.get("schema") != "tss3-oracle-native-catch-v1"
        or not isinstance(native.get("target"), str)
        or not native["target"]
        or native.get("verdict") != "programming_request_sent_after_exact_50_03"
    ):
        raise UiBringupError(f"invalid native startup-catch marker: {path}")
    try:
        positive_frame = bytes.fromhex(native["positive_extended_frame_hex"])
    except (KeyError, TypeError, ValueError) as exc:
        raise UiBringupError(f"invalid native startup-catch positive frame: {path}") from exc
    if positive_frame != bytes.fromhex("065003003201f400"):
        raise UiBringupError(f"invalid native startup-catch positive frame: {path}")
    for key in (
        "pandad_wrapper_pid",
        "ignition_monotonic_ns",
        "first_extended_tx_monotonic_ns",
        "positive_extended_monotonic_ns",
        "programming_tx_monotonic_ns",
    ):
        if not isinstance(native.get(key), int) or native[key] <= 0:
            raise UiBringupError(f"native startup-catch marker has invalid {key}: {path}")
    if native["programming_tx_monotonic_ns"] < native["positive_extended_monotonic_ns"]:
        raise UiBringupError(f"native startup-catch marker has reversed response/programming order: {path}")
    return native


def manual_startup_race(meta: Path, *, cancel_requested: Any) -> dict[str, Any]:
    """Run the shared startup race on the repinned topology; kit target is provenance."""
    target = json.loads(meta.read_text(encoding="utf-8"))["target"]["name"]
    return race_to_bootloader(cancel_requested=cancel_requested, target=target)


def _eps_f181_or_none(panda: Any, bus: int) -> bytes | None:
    """Read EPS F181 once; return the raw identity bytes or None on timeout/error."""
    try:
        r = read_f181(panda, EPS_TX, bus, "EPS", timeout=0.4)
        return bytes.fromhex(r["f181"])
    except Exception:
        return None


def ensure_eps_application_or_reset(
    panda: Any, meta_path: Path, output_dir: Path,
) -> dict[str, Any]:
    """Confirm EPS is in its application; if not, issue one ECUReset Hard and poll.

    Called from run()'s finally block so every exit path (success, bringup
    failure, unexpected exception) ends with the EPS known to be in its normal
    application before Panda ownership returns to pandad. The ECUReset request
    (UDS 11 01) is standard protocol-level diagnostic and carries no payload
    internals.

    Writes STRANDED_SENTINEL_NAME in output_dir on unrecoverable stranded state
    so the auto supervisor and UI can surface the condition instead of leaving
    the car silently without steering assistance at next ignition.
    """
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    transport = meta.get("request") or meta.get("control") or {}
    try:
        eps_bus = int(transport["bus"])
        expected_app = bytes.fromhex(meta["target"]["application_f181_hex"])
        expected_boot = bytes.fromhex(meta["target"]["boot_f181_hex"])
    except (KeyError, TypeError, ValueError) as exc:
        return {
            "schema": "tss3-eps-application-guard-v1",
            "verdict": "guard_misconfigured",
            "error": f"{type(exc).__name__}: {exc}",
        }

    started_ns = time.monotonic_ns()
    before = _eps_f181_or_none(panda, eps_bus)
    outcome: dict[str, Any] = {
        "schema": "tss3-eps-application-guard-v1",
        "started_monotonic_ns": started_ns,
        "eps_bus": eps_bus,
        "f181_before_hex": before.hex() if before is not None else None,
    }

    if before == expected_app:
        outcome["verdict"] = "already_application"
        outcome["reset_sent"] = False
        return outcome

    outcome["reset_sent"] = True
    outcome["f181_matched_boot"] = before == expected_boot
    try:
        isotp_request(panda, EPS_TX, eps_bus, bytes.fromhex("1101"), timeout=1.5)
        outcome["reset_accepted"] = True
    except Exception as exc:
        outcome["reset_accepted"] = False
        outcome["reset_error"] = f"{type(exc).__name__}: {exc}"

    deadline = time.monotonic() + EPS_RECOVERY_TIMEOUT_SECONDS
    samples: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        sampled = _eps_f181_or_none(panda, eps_bus)
        samples.append({
            "t_ms": (time.monotonic_ns() - started_ns) / 1e6,
            "f181_hex": sampled.hex() if sampled is not None else None,
        })
        if sampled == expected_app:
            outcome["verdict"] = "reset_recovered_application"
            outcome["f181_after_hex"] = sampled.hex()
            outcome["recovery_samples"] = samples
            return outcome
        time.sleep(EPS_RECOVERY_POLL_INTERVAL_SECONDS)

    outcome["verdict"] = "reset_failed_eps_stranded"
    outcome["recovery_samples"] = samples
    try:
        sentinel = output_dir / STRANDED_SENTINEL_NAME
        sentinel.parent.mkdir(parents=True, exist_ok=True)
        sentinel.write_text(
            json.dumps(outcome, indent=2, sort_keys=True) + "\n", encoding="utf-8",
        )
    except OSError:
        pass
    return outcome


def run(payload: Path, meta: Path, output_dir: Path, *,
        native_catch: Path | None = None, panda: Any | None = None) -> dict[str, Any]:
    if output_dir.exists() and any(output_dir.iterdir()):
        raise UiBringupError(f"output directory is not empty: {output_dir}")
    output_dir.mkdir(parents=True, exist_ok=True)

    bringup_exc: BaseException | None = None
    try:
        if native_catch is None:
            cancel_path = output_dir / "cancel-requested"
            emit(
                "armed", "Request-signer bringup armed", "Press the brake and POWER normally. Keep the vehicle in Park.",
                progress=5, output_dir=output_dir,
            )
            # UI cancellation is cooperative.  The startup catcher checks this path
            # while waiting and immediately before 10 02; after that boundary the UI
            # leaves the process alive so the EPS cannot be stranded mid-handoff.
            race = manual_startup_race(meta, cancel_requested=cancel_path.exists)
        else:
            native = load_native_catch(native_catch)
            race = {
                "schema": "tss3-startup-programming-native-v1",
                "native_catch": native,
                "verdict": "native_pandad_programming_request_dispatched",
            }
        write_json(output_dir / "startup-programming.json", race)

        emit(
            "programming", "EPS programming caught", "Installing the volatile 0x08A request signer into EPS RAM.",
            progress=20, output_dir=output_dir,
        )
        install_result = install(payload, meta, direct_boot=True, panda=panda)
        write_json(output_dir / "request-signer-install.json", install_result)
        if install_result.get("verdict") != "request_signer_live_probe_pass":
            raise UiBringupError(f"request-signer install/probe failed: {install_result.get('verdict')}")

        emit(
            "verifying", "Verifying bringup",
            "Checking FRC/Brake current faults without resets, then requesting one independently fresh signed 0x08A trailer.",
            progress=70, output_dir=output_dir,
        )
        state = control_domain_state(
            output_dir / "control-domain-state.json", recovery_target(meta), panda=panda,
        )
        health = state["peer_health"]
        if health["state"] == "fault":
            raise UiBringupError(f"peer fault observed: {', '.join(health['faults'])}")
        signer_test = self_test(meta, panda=panda)
        write_json(output_dir / "request-signer-self-test.json", signer_test)
        if signer_test.get("passed") is not True:
            raise UiBringupError("classic 0x08A fresh-signing self-test failed")

        peer_health_inconclusive = health["state"] != "healthy"
        unavailable = ", ".join(health["unavailable"])
        verdict = (
            "startup_caught_fresh_signer_peer_state_inconclusive_self_test_pass"
            if peer_health_inconclusive
            else "startup_caught_fresh_signer_peer_state_healthy_self_test_pass"
        )

        result = {
            "schema": "tss3-request-signer-ui-bringup-v1",
            "startup_programming": race,
            "request_signer_install": install_result,
            "control_domain_state": state,
            "request_signer_self_test": signer_test,
            "verdict": verdict,
        }
        write_json(output_dir / "summary.json", result)
        title = "Signer live; peer checks incomplete" if peer_health_inconclusive else "Request-signer bringup complete"
        detail = (
            f"EPS fresh signer self-test passed; unavailable peer diagnostics: {unavailable}."
            if peer_health_inconclusive
            else "EPS fresh signer and FRC/Brake current-fault checks passed without peer resets."
        )
        emit(
            "done", title, detail,
            progress=100, done=True, output_dir=output_dir,
        )
        return result
    except BaseException as exc:
        bringup_exc = exc
        raise
    finally:
        # Guarantee the EPS is in its application before Panda ownership returns
        # to pandad. Addresses the field-reported "Corolla starts without power
        # steering, recovers on next restart" lease-handoff race: without this,
        # an install() that returns the app-did-not-reappear verdict exits here
        # with the EPS still in programming session, and pandad comes back up to
        # an EPS that is not broadcasting 0x030.
        if panda is not None:
            try:
                guard = ensure_eps_application_or_reset(panda, meta, output_dir)
                write_json(output_dir / "eps-application-guard.json", guard)
                if guard.get("verdict") == "reset_failed_eps_stranded":
                    emit(
                        "error", "EPS did not return to application",
                        "ECUReset issued but application F181 did not reappear. "
                        "Power-cycle the vehicle's ignition before driving.",
                        progress=0, error=True, output_dir=output_dir,
                    )
                    # If bringup was otherwise completing cleanly, promote the
                    # stranded state to a visible failure so the auto daemon and
                    # UI report an error instead of "complete".
                    if bringup_exc is None:
                        raise UiBringupError("EPS stranded in programming after bringup")
            except UiBringupError:
                raise
            except Exception:
                # The guard must never mask a real bringup exception; swallow
                # unexpected guard failures so the primary cause reaches the UI.
                pass


def run_warm_worker(payload: Path, meta: Path, worker_socket: Path, *, parent_pid: int) -> int:
    """Pre-import the backend, then open a fresh Panda after the caught handoff."""
    global _emit_stream
    try:
        from panda import Panda
    except ImportError as exc:
        raise UiBringupError("panda module unavailable") from exc

    # Resolve the lazy protocol imports before advertising readiness. They cost
    # hundreds of milliseconds on-device and must not sit between 10 02 and the
    # first bootloader request.
    _import_uds()
    _import_isotp_send()
    worker_socket.parent.mkdir(parents=True, exist_ok=True)
    worker_socket.unlink(missing_ok=True)
    panda = None
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        server.bind(str(worker_socket))
        server.listen(1)
        server.settimeout(1.0)
        while True:
            try:
                conn, _ = server.accept()
                break
            except TimeoutError:
                try:
                    os.kill(parent_pid, 0)
                except ProcessLookupError as exc:
                    raise UiBringupError("warm worker parent exited") from exc
        with conn:
            reader = conn.makefile("r", encoding="utf-8")
            writer = conn.makefile("w", encoding="utf-8")
            _emit_stream = writer
            request = json.loads(reader.readline())
            native_catch = Path(request["native_catch"])
            output_dir = Path(request["output_dir"])
            for key in ("DIRECT_PANDA_LEASE_SUPERVISOR_PID", "DIRECT_PANDA_LEASE_ID"):
                value = request.get(key)
                if not isinstance(value, str) or not value:
                    raise UiBringupError(f"warm worker request missing {key}")
                os.environ[key] = value

            try:
                # Match the proven manual-arm lifecycle: native pandad closes its
                # catch connection, then the installer opens and configures a new
                # Panda connection. A handle opened before ignition intermittently
                # delayed both boot and application F181 by seconds.
                panda = Panda(cli=False)
                run(
                    payload, meta, output_dir,
                    native_catch=native_catch, panda=panda,
                )
                returncode = 0
            except Exception as exc:  # noqa: BLE001 - forwarded to UI protocol
                emit(
                    "error", "Request-signer bringup failed", f"{type(exc).__name__}: {exc}",
                    progress=0, error=True, output_dir=output_dir,
                )
                returncode = 2
            print(json.dumps({"schema": WORKER_RESULT_SCHEMA, "returncode": returncode}), file=writer, flush=True)
            return returncode
    finally:
        _emit_stream = sys.stdout
        server.close()
        if panda is not None:
            panda.close()
        worker_socket.unlink(missing_ok=True)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--payload", type=Path, required=True)
    ap.add_argument("--meta", type=Path, required=True)
    ap.add_argument("--output-dir", type=Path)
    ap.add_argument("--native-catch", type=Path)
    ap.add_argument("--worker-socket", type=Path)
    ap.add_argument("--worker-parent-pid", type=int)
    args = ap.parse_args()

    if args.worker_socket is not None:
        if args.output_dir is not None or args.native_catch is not None:
            raise UiBringupError("warm worker does not accept output-dir/native-catch on its command line")
        if args.worker_parent_pid is None or args.worker_parent_pid <= 1:
            raise UiBringupError("warm worker requires --worker-parent-pid")
        return run_warm_worker(
            args.payload, args.meta, args.worker_socket,
            parent_pid=args.worker_parent_pid,
        )
    if args.output_dir is None:
        raise UiBringupError("--output-dir is required outside warm-worker mode")

    try:
        run(args.payload, args.meta, args.output_dir, native_catch=args.native_catch)
        return 0
    except Exception as exc:  # noqa: BLE001 - UI must surface any bounded bringup failure
        emit(
            "error", "Request-signer bringup failed", f"{type(exc).__name__}: {exc}",
            progress=0, error=True, output_dir=args.output_dir,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
