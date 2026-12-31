"""Automated verification suite for MQW OTOC exact solvers, approximations, and Antigravity governance."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.bluequbit_graded_runner import (  # noqa: E402
    build_execution_plan,
    pauli_z_label,
    validate_submission_csv,
)
from engine.qasm_parser import (  # noqa: E402
    CZ_MAT,
    GateOp,
    X_MAT,
    Z_MAT,
    fuse_1q_and_2q_blocks,
    u3_matrix,
)
from engine.pauli_path import Y_MAT, _compile_heisenberg_ops, compute_1q_ptm  # noqa: E402


# ---------- 1. Exact Submission CSV & Oracle Provenance Tests ----------

@pytest.mark.parametrize(
    "problem,expected_ids",
    [("S1", 4), ("S2", 16), ("S3", 25)],
)
def test_exact_submission_csv_valid_and_verified(problem: str, expected_ids: int) -> None:
    csv_path = ROOT / "submissions" / f"MQW_{problem}.csv"
    art_path = ROOT / "artifacts" / f"exact_{problem}.json"
    assert csv_path.exists(), f"Missing submission CSV: {csv_path}"
    assert art_path.exists(), f"Missing exact artifact: {art_path}"

    report = validate_submission_csv(csv_path, problem, expected_ids)
    assert report["valid"] is True
    assert report["num_rows"] == expected_ids
    assert -1.000001 <= report["min_val"] < report["max_val"] <= 1.000001

    art = json.loads(art_path.read_text(encoding="utf-8"))
    assert art["csv_sha256"] == report["csv_sha256"]
    assert art["oracle_verification"]["passed"] is True
    assert art["oracle_verification"]["max_abs_diff"] < 1e-12
    assert art["max_norm_drift"] < 1e-12


# ---------- 2. Quantum Algebra & Gate Fusion Invariance Tests ----------

def test_gate_fusion_preserves_exact_unitary() -> None:
    rng = np.random.default_rng(42)
    gates = []
    for _ in range(3):
        for q in (0, 1):
            th, ph, la = rng.uniform(-math.pi, math.pi, size=3)
            gates.append(GateOp("u3", (q,), (float(th), float(ph), float(la))))
        gates.append(GateOp("cz", (0, 1)))
    gates.append(GateOp("u3", (0,), (0.3, -0.7, 1.1)))
    gates.append(GateOp("x", (1,)))

    # Reference 4x4 product
    u_ref = np.eye(4, dtype=np.complex128)
    for g in gates:
        if g.name == "cz":
            u_ref = CZ_MAT @ u_ref
        elif g.qubits == (0,):
            u_ref = np.kron(g.matrix_1q(), np.eye(2)) @ u_ref
        else:
            u_ref = np.kron(np.eye(2), g.matrix_1q()) @ u_ref

    fused = fuse_1q_and_2q_blocks(gates, num_qubits=2, fuse_2q=True)
    assert len(fused) == 1
    assert fused[0].kind == "u2"
    assert np.allclose(fused[0].matrix, u_ref, atol=1e-13)


def test_cz_symplectic_conjugation_all_16_paulis() -> None:
    """Verify bit-packed CZ Heisenberg update against exact 4x4 matrix conjugation."""
    I_MAT = np.eye(2, dtype=np.complex128)
    paulis = {(0, 0): I_MAT, (1, 0): X_MAT, (1, 1): Y_MAT, (0, 1): Z_MAT}
    for (xa, za), pa in paulis.items():
        for (xb, zb), pb in paulis.items():
            # Symplectic formula
            nza = za ^ xb
            nzb = zb ^ xa
            sign = -1.0 if (xa and xb and (za != zb)) else 1.0
            mat_symp = sign * np.kron(paulis[(xa, nza)], paulis[(xb, nzb)])
            mat_exact = CZ_MAT @ np.kron(pa, pb) @ CZ_MAT
            assert np.allclose(mat_symp, mat_exact, atol=1e-14), (
                f"CZ mismatch for ({xa},{za})x({xb},{zb})"
            )


def test_1q_ptm_clifford_detection() -> None:
    # Hadamard = u3(pi/2, 0, pi) is Clifford
    _, is_c_h = compute_1q_ptm(u3_matrix(math.pi / 2, 0.0, math.pi))
    assert is_c_h is True
    # Rz(0.17) = u3(0, 0, 0.17) is non-Clifford
    trans, is_c_rz = compute_1q_ptm(u3_matrix(0.0, 0.0, 0.17))
    assert is_c_rz is False
    # Z row (idx 2) stays exact Z
    assert len(trans[2]) == 1 and trans[2][0] == (0, 1, pytest.approx(1.0))


# ---------- 3. BlueQubit G4 38-char Pauli Invariant & Calibration Tests ----------

def test_g4_38_char_pauli_invariant_and_dryrun_plan() -> None:
    plan = build_execution_plan("G4")
    assert plan["num_qubits"] == 38
    assert plan["num_ids"] == 36
    assert len(plan["jobs"]) == 36
    # q=0 is rightmost char; q=35 is at index 37-35 = 2
    assert plan["jobs"][0]["pauli_sum"][0][0] == "I" * 37 + "Z"
    assert plan["jobs"][35]["pauli_sum"][0][0] == "IIZ" + "I" * 35
    for job in plan["jobs"]:
        assert len(job["pauli_sum"][0][0]) == 38

    with pytest.raises(ValueError):
        pauli_z_label(38, 38)


def test_calibration_benchmarks_converge() -> None:
    mps = json.loads((ROOT / "artifacts" / "calibration_S2_mps.json").read_text(encoding="utf-8"))
    pp = json.loads((ROOT / "artifacts" / "calibration_S3_pauli_path.json").read_text(encoding="utf-8"))
    assert mps[-1]["bond_dim"] == 128
    assert mps[-1]["r_squared"] > 0.99
    assert pp[-1]["threshold"] == pytest.approx(0.002)
    assert pp[-1]["r_squared"] > 0.99
