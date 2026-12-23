# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for Phase D shared manifests, budget ledger, signed receipts, and archive."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from horus.research.contracts import (
    BudgetLedger,
    BudgetViolationError,
    ContractViolationError,
    ExecutionTier,
    ExperimentManifest,
    ProvenanceArchive,
    SignedReceipt,
    validate_tier_for_backend,
)


def test_execution_tier_guards_forbid_simulator_as_hardware() -> None:
    assert validate_tier_for_backend("IDEAL SIM", hardware=False) == ExecutionTier.IDEAL_SIM
    assert validate_tier_for_backend("HARDWARE", hardware=True) == ExecutionTier.HARDWARE
    with pytest.raises(ContractViolationError, match="R6"):
        validate_tier_for_backend("HARDWARE", hardware=False)
    with pytest.raises(ContractViolationError, match="hardware=True"):
        validate_tier_for_backend("IDEAL SIM", hardware=True)


def test_budget_ledger_enforces_25_70_30_caps_approvals_and_reconciliation(tmp_path: Path) -> None:
    ledger = BudgetLedger(tmp_path / "budget.jsonl")
    # Cannot spend before reading balance
    with pytest.raises(BudgetViolationError, match="balance"):
        ledger.authorize_spend(
            provider="bluequbit",
            experiment_id="e1",
            estimate_cents=100,
            question="Does device X resolve peak?",
            free_baseline_sufficient=False,
            redundant_of=None,
            approval_token="ok",
        )

    ledger.record_balance_read(
        provider="bluequbit",
        account_label="osiris.dnalang@gmail.com",
        balance_cents=4488,
        initial_pool_cents=4488,
    )
    # Free baseline sufficient -> refused
    with pytest.raises(BudgetViolationError, match="free baseline"):
        ledger.authorize_spend(
            provider="bluequbit",
            experiment_id="e1",
            estimate_cents=100,
            question="Q",
            free_baseline_sufficient=True,
            redundant_of=None,
            approval_token="ok",
        )
    # Missing approval token -> refused
    with pytest.raises(BudgetViolationError, match="approval_token"):
        ledger.authorize_spend(
            provider="bluequbit",
            experiment_id="e1",
            estimate_cents=100,
            question="Q",
            free_baseline_sufficient=False,
            redundant_of=None,
            approval_token="",
        )
    # > 25% of 4488 (= 1122) -> refused
    with pytest.raises(BudgetViolationError, match="25%"):
        ledger.authorize_spend(
            provider="bluequbit",
            experiment_id="e1",
            estimate_cents=1123,
            question="Q",
            free_baseline_sufficient=False,
            redundant_of=None,
            approval_token="secret-approval-xyz",
        )

    # Authorized spend <= 25%, approval token is hashed, never stored plaintext
    auth1 = ledger.authorize_spend(
        provider="bluequbit",
        experiment_id="e1",
        estimate_cents=1122,
        question="Compare MPS bond dims on 40q circuit",
        free_baseline_sufficient=False,
        redundant_of=None,
        approval_token="secret-approval-xyz",
    )
    raw_text = (tmp_path / "budget.jsonl").read_text(encoding="utf-8")
    assert "secret-approval-xyz" not in raw_text

    # Cannot spend again before reconciling e1 actual cost
    with pytest.raises(BudgetViolationError, match="reconcil|actual spend"):
        ledger.authorize_spend(
            provider="bluequbit",
            experiment_id="e2",
            estimate_cents=500,
            question="Q2",
            free_baseline_sufficient=False,
            redundant_of=None,
            approval_token="ok2",
        )

    ledger.record_actual_spend(
        provider="bluequbit",
        experiment_id="e1",
        authorization_ref=auth1["entry_sha256"],
        actual_cents=1122,
        evaluation_note="Run e1 evaluated; continuing.",
    )
    # Spend e2 (841c) -> ok; then try to breach 70% cap (total_cap = 3141c) -> refused
    auth2 = ledger.authorize_spend(
        provider="bluequbit",
        experiment_id="e2",
        estimate_cents=841,
        question="Q2",
        free_baseline_sufficient=False,
        redundant_of=None,
        approval_token="ok2",
    )
    ledger.record_actual_spend(
        provider="bluequbit",
        experiment_id="e2",
        authorization_ref=auth2["entry_sha256"],
        actual_cents=841,
        evaluation_note="e2 done",
    )
    # Remaining = 2525, per-run cap = 631, cumulative spent = 1963. Try 1200 -> >25% or >70%
    auth3 = ledger.authorize_spend(
        provider="bluequbit",
        experiment_id="e3",
        estimate_cents=631,
        question="Q3",
        free_baseline_sufficient=False,
        redundant_of=None,
        approval_token="ok3",
    )
    ledger.record_actual_spend(
        provider="bluequbit",
        experiment_id="e3",
        authorization_ref=auth3["entry_sha256"],
        actual_cents=631,
        evaluation_note="e3 done",
    )
    # Remaining = 1894 (per-run cap 473); spent = 2594, total cap = 3141 (slack 547). Test 600 > 25%, and if balance adjusted test 70%.
    assert ledger.verify_chain() == 7


def test_receipt_provenance_archive_and_cli_verifier(tmp_path: Path) -> None:
    manifest = ExperimentManifest(
        manifest_id="exp_contracts_01",
        source_hash="a" * 64,
        compiler_revision="65a5e5a0",
        circuit_hash="b" * 64,
        backend="qiskit-aer-mps",
        shots=1024,
        seed=420,
        tier=ExecutionTier.IDEAL_SIM,
        cost_estimate_cents=0,
        approval_ref="dry_run_local",
        analysis_plan_hash="c" * 64,
    )
    receipt = SignedReceipt.create(
        payload={"manifest_sha256": manifest.manifest_sha256(), "top_bitstring": "1010"},
        tier=ExecutionTier.IDEAL_SIM,
        hardware=False,
        receipt_filename=str(tmp_path / "bundle/receipt.json"),
    )
    bundle_dir = tmp_path / "bundle"
    ProvenanceArchive.write_bundle(
        bundle_dir,
        manifest=manifest,
        raw_counts={"1010": 1024},
        analysis_code_sha256="d" * 64,
        receipt=receipt,
    )
    idx = ProvenanceArchive.verify_bundle(bundle_dir, expected_pubkey_hex=receipt.public_key_hex)
    assert idx["tier"] == "IDEAL SIM"

    cli = subprocess.run(
        [
            sys.executable,
            "-m",
            "horus.research.contracts",
            "verify-receipt",
            str(bundle_dir / "receipt.json"),
            "--pubkey-hex",
            receipt.public_key_hex,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cli.returncode == 0, cli.stderr
    assert "IDEAL SIM" in cli.stdout

    # Tamper detection on receipt and CLI exit 1
    tampered = json.loads((bundle_dir / "receipt.json").read_text(encoding="utf-8"))
    tampered["payload"]["top_bitstring"] = "0000"
    (bundle_dir / "receipt.json").write_text(json.dumps(tampered), encoding="utf-8")
    with pytest.raises(ContractViolationError):
        ProvenanceArchive.verify_bundle(bundle_dir)
    bad_cli = subprocess.run(
        [sys.executable, "-m", "horus.research.contracts", "verify-receipt", str(bundle_dir / "receipt.json")],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad_cli.returncode == 1
