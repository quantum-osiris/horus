# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Phase E BlueQubit adapter with dry_run=True default, validation, budget caps, and receipts."""

from __future__ import annotations

import hashlib
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from qiskit import QuantumCircuit

from horus.integrations import __name__ as _PKG  # noqa: F401
from horus.research.contracts import (
    BudgetLedger,
    BudgetViolationError,
    ExecutionTier,
    ExperimentManifest,
    ProvenanceArchive,
    SignedReceipt,
)
from horus.research.peaked_solver import (
    PeakedSolution,
    dna_file_to_qasm,
    load_qasm_circuit,
    solve_peaked_qasm,
)

# Conservative gate & qubit envelopes aligned with BlueQubit docs + SDK 0.20.0b1 metadata.
STANDARD_QASM_GATES = frozenset({
    "id", "i", "x", "y", "z", "h", "s", "sdg", "t", "tdg", "sx", "sxdg",
    "rx", "ry", "rz", "p", "u", "u1", "u2", "u3", "rxx", "ryy", "rzz",
    "cx", "cy", "cz", "ch", "cp", "crx", "cry", "crz", "swap", "iswap",
    "ccx", "cswap", "ecr", "dcx", "barrier", "delay", "measure", "reset",
})

DEVICE_QUBIT_LIMITS: dict[str, int] = {
    "cpu": 34,
    "gpu": 34,
    "mps.cpu": 96,
    "mps.gpu": 96,
    "pauli-path": 192,
    "pauli-path.cpu": 192,
    "pauli-path.gpu": 192,
    "tensor-network": 96,
    "quantum": 127,
}

PAID_DEVICES = frozenset({"gpu", "mps.gpu", "pauli-path.gpu", "quantum", "tensor-network", "pennylane.gpu", "pennylane.gpu.adjoint"})


class BlueQubitValidationError(ValueError):
    """Raised when pre-submission validation rejects a circuit, device, or shot configuration."""


class BlueQubitExecutionError(RuntimeError):
    """Raised when remote job submission, polling, or count retrieval fails."""


def _sdk_constants() -> dict[str, Any]:
    """Read metadata constants safely without touching BlueQubitEstimatorV1."""
    try:
        import bluequbit.job_metadata_constants as jmc
        from bluequbit.version import __version__ as bq_version

        return {
            "sdk_version": str(bq_version),
            "device_types": sorted(str(d) for d in jmc.DEVICE_TYPES),
            "max_shots": {str(k): int(v) for k, v in jmc.MAXIMUM_NUMBER_OF_SHOTS.items()},
            "max_statevec_qubits": int(jmc.MAX_QUBITS_WITH_STATEVEC),
            "max_serialized_circuit_bytes": int(jmc.MAXIMUM_SERIALIZED_CIRCUIT_SIZE),
            "max_two_qubit_gates": {str(k): int(v) for k, v in jmc.MAX_TWO_QUBIT_GATE_COUNT.items()},
            "terminal_ok": sorted(str(s) for s in jmc.JOB_RESULTS_READY_STATES),
            "terminal_bad": sorted(str(s) for s in jmc.JOB_NO_RESULT_TERMINAL_STATES),
        }
    except ImportError:
        return {
            "sdk_version": "unavailable",
            "device_types": sorted(DEVICE_QUBIT_LIMITS),
            "max_shots": {"cpu": 100_000, "gpu": 100_000, "mps.cpu": 1_000_000, "mps.gpu": 1_000_000, "pauli-path": 100_000, "pauli-path.gpu": 100_000, "quantum": 100_000},
            "max_statevec_qubits": 16,
            "max_serialized_circuit_bytes": 10_000_000,
            "max_two_qubit_gates": {"mps.cpu": 10_000, "pauli-path": 10_000},
            "terminal_ok": ["COMPLETED"],
            "terminal_bad": ["CANCELED", "FAILED_VALIDATION", "NOT_ENOUGH_FUNDS", "TERMINATED"],
        }


def token_fingerprint(env_var: str = "BLUEQUBIT_API_TOKEN") -> dict[str, Any]:
    """Report credential presence and SHA-256[:12] fingerprint only — never raw secrets."""
    val = os.environ.get(env_var, "")
    if not val.strip():
        return {"env_var": env_var, "present": False, "sha256_prefix": None}
    return {
        "env_var": env_var,
        "present": True,
        "sha256_prefix": hashlib.sha256(val.strip().encode("utf-8")).hexdigest()[:12],
    }


@dataclass(frozen=True)
class ValidationReport:
    """Result of offline pre-submission circuit, device, and limit validation."""

    device: str
    n_qubits: int
    total_gates: int
    two_qubit_gates: int
    serialized_bytes: int
    shots: int | None
    gates_used: list[str]


def discover_capabilities() -> dict[str, Any]:
    """Discover installed BlueQubit SDK capabilities and token presence without network calls."""
    consts = _sdk_constants()
    return {
        **consts,
        "paid_devices": sorted(PAID_DEVICES),
        "free_tier_devices": sorted(set(consts["device_types"]) - PAID_DEVICES),
        "tokens": [
            token_fingerprint("BLUEQUBIT_API_TOKEN"),
            token_fingerprint("BLUE_QUBIT_API_KEY"),
        ],
    }


def dna_to_qasm(dna_path: Path) -> str:
    """Export a DNA-Lang .dna circuit to OpenQASM 3.0."""
    return dna_file_to_qasm(dna_path)


def validate_submission(
    qasm_text: str,
    *,
    device: str = "cpu",
    shots: int | None = 1024,
    allow_hardware: bool = False,
) -> tuple[QuantumCircuit, ValidationReport]:
    """Fail closed on invalid devices, broker aliases, qubit caps, gate sets, or byte sizes."""
    consts = _sdk_constants()
    dev = str(device or "").strip()
    valid_devices = set(consts["device_types"]) | set(DEVICE_QUBIT_LIMITS)
    if dev not in valid_devices:
        raise BlueQubitValidationError(f"unsupported BlueQubit device: {dev!r}")
    if dev == "quantum" and not allow_hardware:
        raise BlueQubitValidationError(
            "broker alias 'quantum' refused without explicit allow_hardware=True & hardware approval"
        )

    raw_bytes = qasm_text.encode("utf-8")
    max_bytes = int(consts["max_serialized_circuit_bytes"])
    if len(raw_bytes) > max_bytes:
        raise BlueQubitValidationError(f"serialized circuit {len(raw_bytes)}B exceeds {max_bytes}B limit")

    qc = load_qasm_circuit(qasm_text)
    if qc.num_qubits <= 0:
        raise BlueQubitValidationError("circuit must declare at least one qubit")

    max_q = DEVICE_QUBIT_LIMITS.get(dev, 34)
    if qc.num_qubits > max_q:
        raise BlueQubitValidationError(f"{qc.num_qubits} qubits exceeds {dev} cap ({max_q})")

    if shots is None:
        if dev not in ("cpu", "gpu"):
            raise BlueQubitValidationError(f"shots=None exact statevector mode only supported on cpu/gpu, not {dev}")
        if qc.num_qubits > int(consts["max_statevec_qubits"]):
            raise BlueQubitValidationError(
                f"statevector without shots limited to {consts['max_statevec_qubits']} qubits (got {qc.num_qubits})"
            )
    else:
        if type(shots) is not int or shots < 1:
            raise BlueQubitValidationError("shots must be a positive integer or None")
        shot_cap = int(consts["max_shots"].get(dev, 100_000))
        if shots > shot_cap:
            raise BlueQubitValidationError(f"shots={shots} exceeds {dev} limit ({shot_cap})")

    gates_used: set[str] = set()
    two_q = 0
    total = 0
    for inst in qc.data:
        name = inst.operation.name.lower()
        gates_used.add(name)
        if name not in STANDARD_QASM_GATES:
            raise BlueQubitValidationError(f"unsupported gate for submission: {name!r}")
        if name not in ("barrier", "delay", "measure"):
            total += 1
        if inst.operation.num_qubits >= 2 and name not in ("barrier",):
            two_q += 1

    if total == 0:
        raise BlueQubitValidationError("circuit contains zero executable quantum gates")
    two_q_cap = consts["max_two_qubit_gates"].get(dev)
    if two_q_cap is not None and two_q > int(two_q_cap):
        raise BlueQubitValidationError(f"two-qubit gate count {two_q} exceeds {dev} limit ({two_q_cap})")

    return qc, ValidationReport(
        device=dev,
        n_qubits=qc.num_qubits,
        total_gates=total,
        two_qubit_gates=two_q,
        serialized_bytes=len(raw_bytes),
        shots=shots,
        gates_used=sorted(gates_used),
    )


def estimate_cost_cents(
    qc: QuantumCircuit,
    *,
    device: str = "cpu",
    shots: int | None = 1024,
    client: Any | None = None,
) -> dict[str, Any]:
    """Estimate runtime/cost via injected SDK client or offline conservative model (in cents)."""
    if client is not None and hasattr(client, "estimate"):
        est = client.estimate(qc, device=device)
        if getattr(est, "error_message", None):
            raise BlueQubitExecutionError(f"BlueQubit estimate error: {est.error_message}")
        dollars = float(getattr(est, "estimated_cost", 0.0) or 0.0)
        return {
            "source": "sdk_client",
            "estimated_cost_cents": int(round(dollars * 100)),
            "estimated_runtime_ms": getattr(est, "estimated_runtime", None),
            "warning": getattr(est, "warning_message", None),
        }

    # Offline conservative model when dry-running without live network
    if device not in PAID_DEVICES:
        cents = 0
    elif device == "quantum":
        cents = 30 + max(1, int(shots or 1000)) // 20
    else:
        cents = max(1, 5 + qc.num_qubits)
    return {
        "source": "offline_model",
        "estimated_cost_cents": cents,
        "estimated_runtime_ms": max(100, qc.num_qubits * 50),
        "warning": "Offline modeled estimate; call BQClient.estimate before paid execution.",
    }


class BlueQubitAdapter:
    """Decoupled BlueQubit adapter enforcing dry_run=True default, local-first, budget & receipts."""

    def __init__(
        self,
        *,
        ledger_path: Path,
        archive_root: Path,
        client_factory: Callable[[], Any] | None = None,
    ) -> None:
        self.ledger = BudgetLedger(ledger_path)
        self.archive_root = Path(archive_root).resolve()
        self._client_factory = client_factory

    def _get_client(self) -> Any:
        if self._client_factory is not None:
            return self._client_factory()
        import bluequbit

        return bluequbit.init()

    @staticmethod
    def _tier_for_device(device: str) -> ExecutionTier:
        return ExecutionTier.HARDWARE if device == "quantum" else ExecutionTier.CLOUD_SIM

    def run_circuit(
        self,
        *,
        experiment_id: str,
        question: str,
        analysis_plan_hash: str,
        qasm_text: str | None = None,
        dna_path: Path | None = None,
        device: str = "cpu",
        shots: int | None = 1024,
        seed: int = 420,
        dry_run: bool = True,
        run_local_first: bool = True,
        allow_hardware: bool = False,
        allow_paid_when_local_solves: bool = False,
        redundant_of: str | None = None,
        approval_token: str = "",
        client: Any | None = None,
        max_retries: int = 2,
        poll_interval_s: float = 0.05,
        timeout_s: float = 60.0,
    ) -> dict[str, Any]:
        """Validate, run local baseline, gate budget, optionally submit/poll, and sign receipt."""
        if dna_path is not None:
            source_bytes = Path(dna_path).resolve().read_bytes()
            qasm_resolved = dna_to_qasm(dna_path)
        elif qasm_text is not None:
            source_bytes = qasm_text.encode("utf-8")
            qasm_resolved = qasm_text
        else:
            raise BlueQubitValidationError("either qasm_text or dna_path must be supplied")

        source_hash = hashlib.sha256(source_bytes).hexdigest()
        circuit_hash = hashlib.sha256(qasm_resolved.encode("utf-8")).hexdigest()
        qc, report = validate_submission(
            qasm_resolved, device=device, shots=shots, allow_hardware=allow_hardware
        )

        local_solution: PeakedSolution | None = None
        if run_local_first:
            local_solution = solve_peaked_qasm(qasm_resolved, seed=seed)

        cost_info = estimate_cost_cents(qc, device=device, shots=shots, client=client if not dry_run else None)
        est_cents = int(cost_info["estimated_cost_cents"])
        is_hw = device == "quantum"
        tier = (
            ExecutionTier.IDEAL_SIM
            if (dry_run and local_solution is not None)
            else self._tier_for_device(device)
        )

        if dry_run:
            # Record zero-cost dry-run authorization; never touches network or wallet.
            manifest = ExperimentManifest(
                manifest_id=experiment_id,
                source_hash=source_hash,
                compiler_revision="bluequbit-dry-run",
                circuit_hash=circuit_hash,
                backend=f"bluequbit:{device}:dry_run",
                shots=int(shots or 0),
                seed=seed,
                tier=tier,
                cost_estimate_cents=est_cents,
                approval_ref="dry_run_only",
                analysis_plan_hash=analysis_plan_hash,
                extra={"validation": report.__dict__, "dry_run": True},
            )
            auth_entry = self.ledger.authorize_spend(
                provider="bluequbit",
                experiment_id=experiment_id,
                estimate_cents=0,
                question=question,
                free_baseline_sufficient=True,
                redundant_of=redundant_of,
                approval_token="dry_run",
            )
            counts = (
                {c["bitstring"]: round(c["probability"] * float(shots or 1000)) for c in local_solution.top_candidates}
                if local_solution is not None
                else {}
            )
            receipt_payload = {
                "experiment_id": experiment_id,
                "manifest_sha256": manifest.manifest_sha256(),
                "backend": manifest.backend,
                "hardware": False,
                "dry_run": True,
                "local_peak": local_solution.peak_bitstring if local_solution else None,
                "local_method": local_solution.method if local_solution else None,
                "estimated_cloud_cost_cents": est_cents,
                "budget_entry_sha256": auth_entry["entry_sha256"],
            }
            receipt = SignedReceipt.create(
                payload=receipt_payload,
                tier=tier,
                hardware=False,
                cloud=(tier == ExecutionTier.CLOUD_SIM),
                receipt_filename=str(self.archive_root / experiment_id / "receipt.json"),
            )
            archive_idx = ProvenanceArchive.write_bundle(
                self.archive_root / experiment_id,
                manifest=manifest,
                raw_counts=counts,
                analysis_code_sha256=analysis_plan_hash,
                receipt=receipt,
            )
            return {
                "status": "DRY_RUN",
                "tier": tier.value,
                "hardware": False,
                "spent_cents": 0,
                "estimated_cost_cents": est_cents,
                "local_solution": local_solution.__dict__ if local_solution else None,
                "manifest_sha256": manifest.manifest_sha256(),
                "receipt": receipt.to_dict(),
                "archive_dir": str(self.archive_root / experiment_id),
                "archive_index": archive_idx,
            }

        # Live execution path (dry_run=False)
        free_sufficient = bool(
            local_solution is not None
            and not local_solution.cloud_needed
            and not allow_paid_when_local_solves
        )
        if est_cents > 0 and free_sufficient:
            raise BudgetViolationError(
                f"free local baseline ({local_solution.method}) already solved circuit; paid cloud run refused"
            )

        auth_entry = self.ledger.authorize_spend(
            provider="bluequbit",
            experiment_id=experiment_id,
            estimate_cents=est_cents,
            question=question,
            free_baseline_sufficient=free_sufficient,
            redundant_of=redundant_of,
            approval_token=approval_token,
        )
        manifest = ExperimentManifest(
            manifest_id=experiment_id,
            source_hash=source_hash,
            compiler_revision=f"bluequbit-sdk:{discover_capabilities()['sdk_version']}",
            circuit_hash=circuit_hash,
            backend=f"bluequbit:{device}",
            shots=int(shots or 0),
            seed=seed,
            tier=tier,
            cost_estimate_cents=est_cents,
            approval_ref=auth_entry["entry_sha256"],
            analysis_plan_hash=analysis_plan_hash,
            extra={"validation": report.__dict__, "dry_run": False},
        )

        active_client = client or self._get_client()
        consts = _sdk_constants()
        terminal_ok = set(consts["terminal_ok"])
        terminal_bad = set(consts["terminal_bad"])

        job_res = self._call_with_retry(
            lambda: active_client.run(qc, device=device, shots=shots, asynchronous=True, job_name=experiment_id),
            max_retries=max_retries,
        )
        job_id = str(getattr(job_res, "job_id", "") or "")
        if not job_id:
            raise BlueQubitExecutionError("BlueQubit submit returned empty job_id")

        deadline = time.monotonic() + timeout_s
        while str(getattr(job_res, "run_status", "")) not in (terminal_ok | terminal_bad):
            if time.monotonic() > deadline:
                raise BlueQubitExecutionError(f"BlueQubit job {job_id} timed out polling")
            time.sleep(poll_interval_s)
            job_res = self._call_with_retry(lambda: active_client.get(job_id), max_retries=max_retries)

        status = str(getattr(job_res, "run_status", "UNKNOWN"))
        if status not in terminal_ok:
            actual_cents = int(round(float(getattr(job_res, "estimated_cost", 0.0) or 0.0) * 100))
            self.ledger.record_actual_spend(
                provider="bluequbit",
                experiment_id=experiment_id,
                authorization_ref=auth_entry["entry_sha256"],
                actual_cents=actual_cents if est_cents > 0 else 0,
                evaluation_note=f"job {job_id} terminated with {status}",
            )
            raise BlueQubitExecutionError(f"BlueQubit job {job_id} failed: {status}")

        counts = dict(job_res.get_counts())
        reported_dollars = getattr(job_res, "estimated_cost", None)
        actual_cents = (
            int(round(float(reported_dollars) * 100))
            if reported_dollars is not None
            else est_cents
        )
        if est_cents > 0 or actual_cents > 0:
            self.ledger.record_actual_spend(
                provider="bluequbit",
                experiment_id=experiment_id,
                authorization_ref=auth_entry["entry_sha256"],
                actual_cents=actual_cents,
                evaluation_note=f"job {job_id} COMPLETED on {device} (shots={shots})",
            )

        receipt = SignedReceipt.create(
            payload={
                "experiment_id": experiment_id,
                "job_id": job_id,
                "manifest_sha256": manifest.manifest_sha256(),
                "backend": manifest.backend,
                "hardware": is_hw,
                "raw_counts_sha256": hashlib.sha256(str(sorted(counts.items())).encode("utf-8")).hexdigest(),
                "actual_cost_cents": actual_cents,
                "budget_entry_sha256": auth_entry["entry_sha256"],
            },
            tier=tier,
            hardware=is_hw,
            cloud=not is_hw,
            receipt_filename=str(self.archive_root / experiment_id / "receipt.json"),
        )
        archive_idx = ProvenanceArchive.write_bundle(
            self.archive_root / experiment_id,
            manifest=manifest,
            raw_counts=counts,
            analysis_code_sha256=analysis_plan_hash,
            receipt=receipt,
        )
        return {
            "status": "COMPLETED",
            "job_id": job_id,
            "tier": tier.value,
            "hardware": is_hw,
            "spent_cents": actual_cents,
            "counts": counts,
            "manifest_sha256": manifest.manifest_sha256(),
            "receipt": receipt.to_dict(),
            "archive_dir": str(self.archive_root / experiment_id),
            "archive_index": archive_idx,
        }

    @staticmethod
    def _call_with_retry(fn: Callable[[], Any], *, max_retries: int) -> Any:
        last_exc: Exception | None = None
        for attempt in range(max_retries + 1):
            try:
                return fn()
            except Exception as exc:
                last_exc = exc
                if attempt >= max_retries:
                    break
                time.sleep(0.05 * (attempt + 1))
        raise BlueQubitExecutionError(f"BlueQubit API call failed after retries: {last_exc}") from last_exc
