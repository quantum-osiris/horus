# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Mocked offline unit tests for Phase E BlueQubit adapter (zero network calls)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import pytest

# peaked_solver imports these at module level; they come with the "full" extra and are absent on Termux.
pytest.importorskip("numpy")
pytest.importorskip("qiskit")
pytest.importorskip("qiskit_aer")

from horus.integrations.bluequbit_adapter import (
    BlueQubitAdapter,
    BlueQubitExecutionError,
    BlueQubitValidationError,
    discover_capabilities,
    token_fingerprint,
    validate_submission,
)
from horus.research.contracts import BudgetViolationError, ProvenanceArchive
from horus.research.peaked_solver import generate_peaked_qasm


@dataclass
class _MockJob:
    job_id: str
    run_status: str
    estimated_cost: float | None = 0.50
    counts: dict[str, int] | None = None

    def get_counts(self) -> dict[str, int]:
        return dict(self.counts or {})


class _MockBQClient:
    def __init__(self, *, estimate_cents: int = 120, fail_run_once: bool = False) -> None:
        self.estimate_cents = estimate_cents
        self.fail_run_once = fail_run_once
        self.calls: list[str] = []
        self._polls = 0
        self._run_attempts = 0

    def estimate(self, _qc, device: str = "cpu"):  # type: ignore[no-untyped-def]
        self.calls.append(f"estimate:{device}")
        return SimpleNamespace(
            device=device,
            estimated_cost=self.estimate_cents / 100.0,
            estimated_runtime=250,
            warning_message=None,
            error_message=None,
        )

    def run(self, _qc, device: str = "cpu", shots: int | None = None, asynchronous: bool = True, job_name: str | None = None):  # type: ignore[no-untyped-def]
        self.calls.append(f"run:{device}:{shots}")
        self._run_attempts += 1
        if self.fail_run_once and self._run_attempts == 1:
            raise ConnectionError("transient 502")
        return _MockJob(job_id="bq-job-001", run_status="QUEUED", estimated_cost=self.estimate_cents / 100.0)

    def get(self, job_id: str) -> _MockJob:
        self.calls.append(f"get:{job_id}")
        self._polls += 1
        if self._polls < 2:
            return _MockJob(job_id=job_id, run_status="RUNNING", estimated_cost=self.estimate_cents / 100.0)
        return _MockJob(
            job_id=job_id,
            run_status="COMPLETED",
            estimated_cost=self.estimate_cents / 100.0,
            counts={"101010": 950, "000000": 74},
        )


def test_discover_capabilities_never_leaks_secret_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BLUEQUBIT_API_TOKEN", "bq-super-secret-value-999")
    fp = token_fingerprint("BLUEQUBIT_API_TOKEN")
    assert fp["present"] is True and len(fp["sha256_prefix"]) == 12
    caps = discover_capabilities()
    assert "bq-super-secret-value-999" not in repr(caps)
    assert "mps.gpu" in caps["device_types"]


def test_pre_submission_validation_blocks_broker_alias_and_limits() -> None:
    qasm = generate_peaked_qasm(6, "101010", kind="entangled_shallow")
    with pytest.raises(BlueQubitValidationError, match="broker alias"):
        validate_submission(qasm, device="quantum", shots=100, allow_hardware=False)
    with pytest.raises(BlueQubitValidationError, match="unsupported BlueQubit device"):
        validate_submission(qasm, device="unknown-device", shots=100)
    with pytest.raises(BlueQubitValidationError, match="shots=999999999"):
        validate_submission(qasm, device="cpu", shots=999_999_999)
    with pytest.raises(BlueQubitValidationError, match="unsupported gate"):
        validate_submission("OPENQASM 3.0;\nqubit[1] q;\nbit[1] c;\ngate foo a {}\nfoo q[0];\n", device="cpu")


def test_adapter_defaults_to_dry_run_and_writes_signed_archive(tmp_path: Path) -> None:
    qasm = generate_peaked_qasm(8, "10101010", kind="entangled_shallow", peak_rotation_rad=0.1)
    adapter = BlueQubitAdapter(
        ledger_path=tmp_path / "budget.jsonl",
        archive_root=tmp_path / "archive",
    )
    mock_client = _MockBQClient()
    res = adapter.run_circuit(
        experiment_id="exp_bq_dry",
        question="Verify dry run solves 8q locally with 0 spend",
        analysis_plan_hash="a" * 64,
        qasm_text=qasm,
        device="mps.gpu",
        shots=1024,
        client=mock_client,
    )
    assert res["status"] == "DRY_RUN"
    assert res["spent_cents"] == 0
    assert res["tier"] == "IDEAL SIM"
    assert res["hardware"] is False
    assert res["local_solution"]["peak_bitstring"] == "10101010"
    assert mock_client.calls == []  # zero network calls in default dry-run mode
    idx = ProvenanceArchive.verify_bundle(Path(res["archive_dir"]))
    assert idx["tier"] == "IDEAL SIM"


def test_paid_cloud_run_requires_budget_and_blocks_redundant_local_solve(tmp_path: Path) -> None:
    qasm = generate_peaked_qasm(8, "10101010", kind="entangled_shallow", peak_rotation_rad=0.1)
    adapter = BlueQubitAdapter(
        ledger_path=tmp_path / "budget.jsonl",
        archive_root=tmp_path / "archive",
    )
    adapter.ledger.record_balance_read(
        provider="bluequbit",
        account_label="osiris.dnalang@gmail.com",
        balance_cents=4488,
        initial_pool_cents=4488,
    )
    mock_client = _MockBQClient(estimate_cents=350, fail_run_once=True)

    # Blocked when local solver already suffices cleanly
    with pytest.raises(BudgetViolationError, match="free local baseline"):
        adapter.run_circuit(
            experiment_id="exp_bq_blocked_local",
            question="Paid run blocked because free baseline suffices",
            analysis_plan_hash="b" * 64,
            qasm_text=qasm,
            device="mps.gpu",
            shots=1024,
            dry_run=False,
            approval_token="op-token-1",
            client=mock_client,
        )

    # Allowed ONLY with explicit calibration override, approval token, and within 25% cap; retries transient 502
    res = adapter.run_circuit(
        experiment_id="exp_bq_paid_mock",
        question="Cross-tier CLOUD SIM calibration comparison beyond local baseline",
        analysis_plan_hash="b" * 64,
        qasm_text=qasm,
        device="mps.gpu",
        shots=1024,
        dry_run=False,
        allow_paid_when_local_solves=True,
        approval_token="op-token-1",
        client=mock_client,
        poll_interval_s=0.001,
    )
    assert res["status"] == "COMPLETED"
    assert res["tier"] == "CLOUD SIM"
    assert res["hardware"] is False
    assert res["spent_cents"] == 350
    assert res["counts"]["101010"] == 950
    assert mock_client.calls.count("run:mps.gpu:1024") == 2  # retried once cleanly
    summary = adapter.ledger.summary("bluequbit")
    assert summary["spent_cents"] == 350
    assert summary["pending_reconciliations"] == []


def test_paid_run_blocks_exceeding_25_percent_cap_and_terminal_failure_reconciles(tmp_path: Path) -> None:
    qasm = generate_peaked_qasm(6, "101010", kind="entangled_shallow")
    adapter = BlueQubitAdapter(
        ledger_path=tmp_path / "budget.jsonl",
        archive_root=tmp_path / "archive",
    )
    adapter.ledger.record_balance_read(
        provider="bluequbit",
        account_label="osiris.dnalang@gmail.com",
        balance_cents=4488,
        initial_pool_cents=4488,
    )
    # 1200 cents > 1122 cents (25% of 4488)
    expensive = _MockBQClient(estimate_cents=1200)
    with pytest.raises(BudgetViolationError, match="25%"):
        adapter.run_circuit(
            experiment_id="exp_bq_over_cap",
            question="Should be blocked by 25% cap",
            analysis_plan_hash="c" * 64,
            qasm_text=qasm,
            device="mps.gpu",
            dry_run=False,
            allow_paid_when_local_solves=True,
            approval_token="op-token-2",
            client=expensive,
        )

    class _FailedClient(_MockBQClient):
        def get(self, job_id: str) -> _MockJob:
            return _MockJob(job_id=job_id, run_status="FAILED_VALIDATION", estimated_cost=0.0)

    failing = _FailedClient(estimate_cents=100)
    with pytest.raises(BlueQubitExecutionError, match="FAILED_VALIDATION"):
        adapter.run_circuit(
            experiment_id="exp_bq_fail",
            question="Verify failed job still closes ledger",
            analysis_plan_hash="c" * 64,
            qasm_text=qasm,
            device="mps.gpu",
            dry_run=False,
            allow_paid_when_local_solves=True,
            approval_token="op-token-3",
            client=failing,
            poll_interval_s=0.001,
        )
    assert adapter.ledger.summary("bluequbit")["pending_reconciliations"] == []
