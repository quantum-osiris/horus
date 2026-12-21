# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Track 3 offline verification: A1/E1 DNA-Lang QPU starter packet, HeavyHexMPS, and HorusJobCardGate."""

from __future__ import annotations

import dataclasses
import math
import subprocess
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from horus.research.qpu_qualification import (
    HeavyHexMPS,
    HeavyHexOp,
    HorusJobCard,
    HorusJobCardGate,
    JobCardDenialError,
    compute_job_card_action_digest,
    estimate_bluequbit_batch,
)
from horus.research.toolchain import discover as discover_dnalang
from horus.research.toolchain import run_dnalang


def test_a1_and_e1_qpu_starter_packet_and_live_dnalang_compilation(tmp_path: Path) -> None:
    repo_root = Path(__file__).resolve().parents[1]
    starter_zip = repo_root / "AGILE/Backlog/HORUS_DNA_QPU_Starter.zip"
    assert starter_zip.is_file(), f"Missing {starter_zip}"

    with zipfile.ZipFile(starter_zip) as zf:
        zf.extractall(tmp_path)

    unpacked = tmp_path / "HORUS_DNA_QPU_Starter"
    verify_py = unpacked / "verify.py"
    assert verify_py.is_file()

    # 1. Run the packet's stdlib integrity, 10-circuit ideal distribution, and 3-mutation checks
    proc = subprocess.run(
        [sys.executable, "-I", "-B", str(verify_py), "--details"],
        cwd=str(unpacked),
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    # 2. Cross-compile all 10 A1 + E1 .dna circuits through the active dnalang-core toolchain
    tc = discover_dnalang()
    if tc.available:
        dna_files = sorted((unpacked / "circuits").glob("*.dna"))
        assert len(dna_files) == 10
        for dna_file in dna_files:
            rc, qasm, err, _ = run_dnalang(tc, "qasm", dna_file)
            assert rc == 0, f"{dna_file.name} failed compilation: {err}"
            assert "OPENQASM 3.0;" in qasm


def test_heavy_hex_mps_little_endian_canary_and_non_adjacent_cz() -> None:
    # 3-qubit little-endian canary: X on q2 -> |q2 q1 q0> = |100>
    canary = HeavyHexMPS.from_operations(3, [HeavyHexOp("x", (2,))])
    probs = canary.evaluate_probabilities(["100", "001", "000"])
    assert math.isclose(probs["100"], 1.0, rel_tol=1e-12)
    assert math.isclose(probs["001"], 0.0, abs_tol=1e-12)

    # Non-adjacent GHZ-like phase check via H - CZ - H across bridge wires (0, 5) on 6Q
    ops = [
        HeavyHexOp("h", (0,)),
        HeavyHexOp("h", (5,)),
        HeavyHexOp("cz", (0, 5)),
        HeavyHexOp("h", (5,)),
    ]
    mps6 = HeavyHexMPS.from_operations(6, ops)
    p6 = mps6.evaluate_probabilities(["000000", "100001", "100000", "000001"])
    assert math.isclose(p6["000000"], 0.5, rel_tol=1e-11)
    assert math.isclose(p6["100001"], 0.5, rel_tol=1e-11)
    assert math.isclose(p6["100000"] + p6["000001"], 0.0, abs_tol=1e-12)


def test_horus_job_card_gate_free_tier_metered_and_fail_closed_denials(tmp_path: Path) -> None:
    ledger = tmp_path / "consumed_nonces.jsonl"
    gate = HorusJobCardGate(nonce_ledger_path=ledger)
    hashes = ["a" * 64, "b" * 64]

    # 1. Free-tier cpu <= 34Q and mps.cpu require no spend and no card
    free_cpu = gate.authorize_batch(device="cpu", num_qubits=34, shots_per_circuit=2048, circuit_hashes=hashes)
    assert free_cpu["billing_tier"] == "FREE_TIER" and free_cpu["estimated_total_usd"] == 0.0
    free_mps = gate.authorize_batch(device="mps.cpu", num_qubits=48, shots_per_circuit=2048, circuit_hashes=hashes)
    assert free_mps["billing_tier"] == "FREE_TIER" and free_mps["requires_job_card"] is False

    # 2. CPU > 34Q, Pauli-only pps.cpu, and physical QPU targets fail closed
    with pytest.raises(JobCardDenialError) as exc_ceil:
        estimate_bluequbit_batch(device="cpu", num_qubits=35, shots_per_circuit=1000, circuit_count=1)
    assert exc_ceil.value.reason_code == "QUBIT_CEILING_EXCEEDED"

    with pytest.raises(JobCardDenialError) as exc_pauli:
        estimate_bluequbit_batch(device="pps.cpu", num_qubits=40, shots_per_circuit=1000, circuit_count=1)
    assert exc_pauli.value.reason_code == "ANOM-UNSUPPORTED-MEASUREMENT-MODE"

    for qpu_dev in ("quantum", "ibm_fez", "ibm_marrakesh"):
        with pytest.raises(JobCardDenialError) as exc_qpu:
            estimate_bluequbit_batch(device=qpu_dev, num_qubits=16, shots_per_circuit=1000, circuit_count=1)
        assert exc_qpu.value.reason_code == "OFFLINE_PREREG_QPU_BLOCKED"

    # 3. Metered gpu requires valid single-use digest-bound card and blocks replay across restart
    now = datetime(2026, 12, 21, 15, 0, tzinfo=timezone.utc)
    digest = compute_job_card_action_digest(
        provider="bluequbit",
        device="gpu",
        num_qubits=32,
        shots_per_circuit=4096,
        circuit_hashes=hashes,
    )
    with pytest.raises(JobCardDenialError) as exc_missing:
        gate.authorize_batch(device="gpu", num_qubits=32, shots_per_circuit=4096, circuit_hashes=hashes, now_utc=now)
    assert exc_missing.value.reason_code == "JOB_CARD_REQUIRED"

    valid_card = HorusJobCard(
        card_id="jcard_001",
        approved=True,
        approval_nonce="nonce_unique_001",
        expires_at_utc=(now + timedelta(minutes=30)).isoformat(),
        provider="bluequbit",
        device="gpu",
        num_qubits=32,
        shots_per_circuit=4096,
        max_circuits=2,
        max_cost_usd=1.00,
        action_digest_sha256=digest,
    )

    # Circuit substitution refused
    with pytest.raises(JobCardDenialError) as exc_sub:
        gate.authorize_batch(
            device="gpu",
            num_qubits=32,
            shots_per_circuit=4096,
            circuit_hashes=["c" * 64, "b" * 64],
            job_card=valid_card,
            now_utc=now,
        )
    assert exc_sub.value.reason_code == "JOB_CARD_DIGEST_MISMATCH"

    # Budget & expiry mutations via dataclasses.replace
    over_budget_card = dataclasses.replace(valid_card, max_cost_usd=0.01, approval_nonce="nonce_budget")
    with pytest.raises(JobCardDenialError) as exc_bud:
        gate.authorize_batch(
            device="gpu",
            num_qubits=32,
            shots_per_circuit=4096,
            circuit_hashes=hashes,
            job_card=over_budget_card,
            now_utc=now,
        )
    assert exc_bud.value.reason_code == "JOB_CARD_BUDGET_EXCEEDED"

    # Valid approval succeeds once
    ok = gate.authorize_batch(
        device="gpu",
        num_qubits=32,
        shots_per_circuit=4096,
        circuit_hashes=hashes,
        job_card=valid_card,
        now_utc=now,
    )
    assert ok["authorization"] == "JOB_CARD_CONSUMED"

    # Replay across fresh gate instance sharing persistent nonce ledger is refused!
    gate_restarted = HorusJobCardGate(nonce_ledger_path=ledger)
    with pytest.raises(JobCardDenialError) as exc_replay:
        gate_restarted.authorize_batch(
            device="gpu",
            num_qubits=32,
            shots_per_circuit=4096,
            circuit_hashes=hashes,
            job_card=valid_card,
            now_utc=now,
        )
    assert exc_replay.value.reason_code == "JOB_CARD_NONCE_REPLAY"
