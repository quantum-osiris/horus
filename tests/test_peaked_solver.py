# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for the local-first peaked-circuit solver (IDEAL SIM)."""

from __future__ import annotations

import pytest

# peaked_solver imports these at module level; they come with the "full" extra and are absent on Termux.
pytest.importorskip("numpy")
pytest.importorskip("qiskit")
pytest.importorskip("qiskit_aer")

from horus.research.contracts import ExecutionTier
from horus.research.peaked_solver import (
    PeakedSolverError,
    generate_peaked_qasm,
    solve_peaked_qasm,
)


def test_product_lightcone_solves_36q_peaked_circuit_linearly() -> None:
    target = "101100101011100010100110110010101101"
    qasm = generate_peaked_qasm(36, target, kind="product", peak_rotation_rad=0.1)
    sol = solve_peaked_qasm(qasm)
    assert sol.tier == ExecutionTier.IDEAL_SIM
    assert sol.hardware is False
    assert sol.method == "product_lightcone"
    assert sol.n_qubits == 36
    assert sol.two_qubit_gate_count == 0
    assert sol.peak_bitstring == target
    assert sol.peak_probability > 0.90
    assert sol.cloud_needed is False


def test_clifford_stabilizer_solves_26q_peaked_circuit() -> None:
    target = "11001010110100110101100101"
    qasm = generate_peaked_qasm(26, target, kind="clifford")
    sol = solve_peaked_qasm(qasm, seed=420, mps_shots=256)
    assert sol.tier == ExecutionTier.IDEAL_SIM
    assert sol.method == "clifford_stabilizer"
    assert sol.n_qubits == 26
    assert sol.peak_bitstring == target
    assert sol.peak_probability == pytest.approx(1.0)
    assert sol.cloud_needed is False


def test_exact_statevector_solves_entangled_non_clifford_peaked_circuit() -> None:
    target = "1010110011"
    qasm = generate_peaked_qasm(10, target, kind="entangled_shallow", peak_rotation_rad=0.15)
    sol = solve_peaked_qasm(qasm)
    assert sol.tier == ExecutionTier.IDEAL_SIM
    assert sol.method == "statevector_exact"
    assert sol.two_qubit_gate_count > 0
    assert sol.peak_bitstring == target
    assert sol.peak_probability > 0.90
    assert sol.peak_probability > sol.second_probability
    assert sol.cloud_needed is False


def test_mps_aer_solves_large_entangled_circuit_without_cloud() -> None:
    target = "10110010110010110010"  # 20q forced to MPS with exact_max_qubits=12
    qasm = generate_peaked_qasm(20, target, kind="entangled_shallow", peak_rotation_rad=0.12)
    sol = solve_peaked_qasm(qasm, exact_max_qubits=12, mps_shots=512, seed=7)
    assert sol.tier == ExecutionTier.IDEAL_SIM
    assert sol.method == "mps_aer"
    assert sol.peak_bitstring == target
    assert sol.peak_probability > 0.70
    assert sol.cloud_needed is False


def test_empty_qasm_fails_closed() -> None:
    with pytest.raises(PeakedSolverError):
        solve_peaked_qasm("")
