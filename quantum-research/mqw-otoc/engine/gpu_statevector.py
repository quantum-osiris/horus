"""Exact GPU/CPU double-precision (complex128) statevector simulator for MQW OTOC circuits.

Features:
- Full IEEE-754 complex128 precision on NVIDIA CUDA GPU (RTX 5070 Ti) with
  automatic CPU fallback.
- Exact 1-qubit and 2-qubit block fusion (zero approximation error).
- Provably exact common-prefix statevector caching across all circuits in a
  problem (computes the shared prefix once, branches from the cached state for
  each probe qubit q).
- Independent unoptimized full-circuit gate-by-gate oracle + Qiskit Aer
  Statevector cross-verification.
- Explicit VRAM cleanup (`torch.cuda.empty_cache()`) after runs so local Ollama
  models suffer zero GPU contention.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import time
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Sequence

import numpy as np
import torch

from .qasm_parser import (
    FusedOp,
    GateOp,
    ParsedCircuit,
    detect_shared_otoc_structure,
    fuse_1q_and_2q_blocks,
    load_problem_zip,
)


def _apply_u1_inplace(state: torch.Tensor, q: int, mat: torch.Tensor, n: int) -> torch.Tensor:
    """Apply a 2x2 complex128 unitary to qubit `q` (big-endian axis q in [2]*n).

    Convention: state has shape `(2, 2, ..., 2)` where axis `k` corresponds to
    qubit `k` (`q[k]` in OpenQASM 2.0). This matches OpenQASM qubit indices
    1-to-1 with zero bit-reversal ambiguity.
    """
    # Move axis q to last dim -> (..., 2), matmul by mat.T -> move back
    # Even faster on CUDA: reshape to (left, 2, right) and do linear comb!
    left = 1 << q
    right = 1 << (n - 1 - q)
    v = state.view(left, 2, right)
    v0 = v[:, 0, :]
    v1 = v[:, 1, :]
    m00, m01 = mat[0, 0], mat[0, 1]
    m10, m11 = mat[1, 0], mat[1, 1]
    new0 = m00 * v0 + m01 * v1
    new1 = m10 * v0 + m11 * v1
    v[:, 0, :] = new0
    v[:, 1, :] = new1
    return state


def _apply_cz_inplace(state: torch.Tensor, a: int, b: int, n: int) -> torch.Tensor:
    """Apply CZ on qubits a < b in-place by negating the |1,1> slice."""
    if a > b:
        a, b = b, a
    d0 = 1 << a
    d1 = 1 << (b - a - 1)
    d2 = 1 << (n - 1 - b)
    v = state.view(d0, 2, d1, 2, d2)
    v[:, 1, :, 1, :].neg_()
    return state


def _apply_u2_inplace(
    state: torch.Tensor, a: int, b: int, mat4: torch.Tensor, n: int
) -> torch.Tensor:
    """Apply a 4x4 complex128 unitary to qubits a < b (basis |q_a, q_b>)."""
    if a > b:
        raise ValueError("Expected a < b for fused 2-qubit unitary")
    d0 = 1 << a
    d1 = 1 << (b - a - 1)
    d2 = 1 << (n - 1 - b)
    v = state.view(d0, 2, d1, 2, d2)
    v00 = v[:, 0, :, 0, :]
    v01 = v[:, 0, :, 1, :]
    v10 = v[:, 1, :, 0, :]
    v11 = v[:, 1, :, 1, :]

    n00 = mat4[0, 0] * v00 + mat4[0, 1] * v01 + mat4[0, 2] * v10 + mat4[0, 3] * v11
    n01 = mat4[1, 0] * v00 + mat4[1, 1] * v01 + mat4[1, 2] * v10 + mat4[1, 3] * v11
    n10 = mat4[2, 0] * v00 + mat4[2, 1] * v01 + mat4[2, 2] * v10 + mat4[2, 3] * v11
    n11 = mat4[3, 0] * v00 + mat4[3, 1] * v01 + mat4[3, 2] * v10 + mat4[3, 3] * v11

    v[:, 0, :, 0, :] = n00
    v[:, 0, :, 1, :] = n01
    v[:, 1, :, 0, :] = n10
    v[:, 1, :, 1, :] = n11
    return state


def _apply_z_inplace(state: torch.Tensor, q: int, n: int) -> torch.Tensor:
    left = 1 << q
    right = 1 << (n - 1 - q)
    v = state.view(left, 2, right)
    v[:, 1, :].neg_()
    return state


def _expectation_z(state: torch.Tensor, q: int, n: int) -> tuple[float, float]:
    """Compute exact <Z_q> and norm^2 = <psi|psi> in float64."""
    left = 1 << q
    right = 1 << (n - 1 - q)
    v = state.view(left, 2, right)
    # Sum |a|^2 for q=0 and q=1 in float64
    p0 = (v[:, 0, :].real.square() + v[:, 0, :].imag.square()).sum(dtype=torch.float64)
    p1 = (v[:, 1, :].real.square() + v[:, 1, :].imag.square()).sum(dtype=torch.float64)
    p0_f = float(p0.item())
    p1_f = float(p1.item())
    return p0_f - p1_f, p0_f + p1_f


def _run_fused_ops(
    state: torch.Tensor, ops: Sequence[FusedOp], n: int, device: torch.device
) -> torch.Tensor:
    for op in ops:
        if op.kind == "u1":
            assert op.matrix is not None
            mat = torch.as_tensor(op.matrix, dtype=torch.complex128, device=device)
            _apply_u1_inplace(state, op.qubits[0], mat, n)
        elif op.kind == "cz":
            _apply_cz_inplace(state, op.qubits[0], op.qubits[1], n)
        elif op.kind == "u2":
            assert op.matrix is not None
            mat4 = torch.as_tensor(op.matrix, dtype=torch.complex128, device=device)
            _apply_u2_inplace(state, op.qubits[0], op.qubits[1], mat4, n)
        else:
            raise ValueError(f"Unknown fused op: {op.kind}")
    return state


def simulate_circuit_unoptimized(
    circuit: ParsedCircuit,
    probe_qubit: int,
    device_str: str = "cuda",
) -> tuple[float, float]:
    """Independent zero-fusion, zero-cache full-circuit reference simulation."""
    device = torch.device(device_str if (device_str == "cuda" and torch.cuda.is_available()) else "cpu")
    n = circuit.num_qubits
    state = torch.zeros(1 << n, dtype=torch.complex128, device=device)
    state[0] = 1.0 + 0.0j
    for g in circuit.gates:
        if g.name == "cz":
            _apply_cz_inplace(state, g.qubits[0], g.qubits[1], n)
        elif g.name == "z":
            _apply_z_inplace(state, g.qubits[0], n)
        else:
            mat = torch.as_tensor(g.matrix_1q(), dtype=torch.complex128, device=device)
            _apply_u1_inplace(state, g.qubits[0], mat, n)
    z_val, norm2 = _expectation_z(state, probe_qubit, n)
    del state
    if device.type == "cuda":
        torch.cuda.empty_cache()
    return z_val, norm2


def simulate_circuit_qiskit_aer(qasm_text: str, probe_qubit: int) -> float:
    """Completely independent oracle using Qiskit QuantumCircuit + Statevector."""
    from qiskit import QuantumCircuit
    from qiskit.quantum_info import SparsePauliOp, Statevector

    qc = QuantumCircuit.from_qasm_str(qasm_text)
    sv = Statevector.from_instruction(qc)
    n = qc.num_qubits
    # Qiskit Pauli string convention: qubit 0 is RIGHTMOST character!
    label = "I" * (n - 1 - probe_qubit) + "Z" + "I" * probe_qubit
    exp_val = sv.expectation_value(SparsePauliOp(label))
    return float(np.real(exp_val))


@dataclass
class ProblemSolveResult:
    problem: str
    num_qubits: int
    num_circuits: int
    device: str
    gpu_name: str
    dtype: str
    total_wall_seconds: float
    prefix_cache_used: bool
    common_prefix_gates: int
    max_norm_drift: float
    oracle_verification: dict
    values: list[dict]
    csv_path: str
    csv_sha256: str
    forensics: dict


def solve_problem_exact_gpu(
    problem_label: str,
    zip_path: Path,
    out_csv_path: Path,
    *,
    device_str: str = "cuda",
    verify_qiskit_all: bool = False,
    verify_unopt_qubits: Sequence[int] = (0,),
) -> ProblemSolveResult:
    """Solve all circuits in a problem zip in exact complex128 on GPU and verify."""
    t0 = time.perf_counter()
    circuits = load_problem_zip(zip_path)
    forensics = detect_shared_otoc_structure(circuits)
    n = circuits[0][1].num_qubits
    use_cuda = device_str == "cuda" and torch.cuda.is_available()
    device = torch.device("cuda" if use_cuda else "cpu")
    gpu_name = torch.cuda.get_device_name(0) if use_cuda else "cpu"

    common_prefix_len = int(forensics["common_prefix_gates"])
    use_prefix_cache = common_prefix_len > 0

    # Prepare cached prefix statevector once
    prefix_state: torch.Tensor | None = None
    if use_prefix_cache:
        prefix_gates = circuits[0][1].gates[:common_prefix_len]
        fused_prefix = fuse_1q_and_2q_blocks(prefix_gates, n, fuse_2q=True)
        prefix_state = torch.zeros(1 << n, dtype=torch.complex128, device=device)
        prefix_state[0] = 1.0 + 0.0j
        _run_fused_ops(prefix_state, fused_prefix, n, device)
        if use_cuda:
            torch.cuda.synchronize()

    values: list[dict] = []
    max_norm_drift = 0.0

    for q_idx, circ in circuits:
        t_q = time.perf_counter()
        if use_prefix_cache and prefix_state is not None:
            state = prefix_state.clone()
            suffix_gates = circ.gates[common_prefix_len:]
            fused_suffix = fuse_1q_and_2q_blocks(suffix_gates, n, fuse_2q=True)
            _run_fused_ops(state, fused_suffix, n, device)
        else:
            state = torch.zeros(1 << n, dtype=torch.complex128, device=device)
            state[0] = 1.0 + 0.0j
            fused_all = fuse_1q_and_2q_blocks(circ.gates, n, fuse_2q=True)
            _run_fused_ops(state, fused_all, n, device)

        z_val, norm2 = _expectation_z(state, q_idx, n)
        if use_cuda:
            torch.cuda.synchronize()
        dt_q = time.perf_counter() - t_q
        norm_drift = abs(norm2 - 1.0)
        max_norm_drift = max(max_norm_drift, norm_drift)
        values.append(
            {
                "qubit": q_idx,
                "circuit_id": circ.circuit_id,
                "expectation_z": z_val,
                "norm2": norm2,
                "norm_drift": norm_drift,
                "wall_seconds": round(dt_q, 4),
                "qasm_sha256": circ.qasm_sha256,
            }
        )
        del state

    if prefix_state is not None:
        del prefix_state
    if use_cuda:
        torch.cuda.empty_cache()

    # Independent oracle cross-verification
    oracle_checks: list[dict] = []
    if verify_qiskit_all:
        import zipfile

        with zipfile.ZipFile(zip_path, "r") as zf:
            for row in values:
                q_idx = row["qubit"]
                cid = row["circuit_id"]
                qasm_text = zf.read(f"{cid}.qasm").decode("utf-8")
                qiskit_z = simulate_circuit_qiskit_aer(qasm_text, q_idx)
                abs_err = abs(row["expectation_z"] - qiskit_z)
                oracle_checks.append(
                    {
                        "oracle": "qiskit_statevector",
                        "circuit_id": cid,
                        "qubit": q_idx,
                        "gpu_z": row["expectation_z"],
                        "oracle_z": qiskit_z,
                        "abs_diff": abs_err,
                    }
                )
    else:
        circ_map = {q: c for q, c in circuits}
        val_map = {r["qubit"]: r for r in values}
        for q_idx in verify_unopt_qubits:
            if q_idx not in circ_map:
                continue
            unopt_z, unopt_norm2 = simulate_circuit_unoptimized(
                circ_map[q_idx], q_idx, device_str=device_str
            )
            abs_err = abs(val_map[q_idx]["expectation_z"] - unopt_z)
            oracle_checks.append(
                {
                    "oracle": "unoptimized_full_circuit_gpu",
                    "circuit_id": circ_map[q_idx].circuit_id,
                    "qubit": q_idx,
                    "gpu_z": val_map[q_idx]["expectation_z"],
                    "oracle_z": unopt_z,
                    "oracle_norm2": unopt_norm2,
                    "abs_diff": abs_err,
                }
            )

    max_oracle_err = max((c["abs_diff"] for c in oracle_checks), default=0.0)
    oracle_passed = max_oracle_err < 1e-11 and max_norm_drift < 1e-11

    # Write submission CSV (exact competition format: circuit_id,value)
    out_csv_path.parent.mkdir(parents=True, exist_ok=True)
    with out_csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["circuit_id", "value"])
        for row in values:
            w.writerow([row["circuit_id"], f"{row['expectation_z']:.15g}"])

    csv_sha256 = hashlib.sha256(out_csv_path.read_bytes()).hexdigest()
    total_wall = time.perf_counter() - t0

    return ProblemSolveResult(
        problem=problem_label,
        num_qubits=n,
        num_circuits=len(values),
        device=str(device),
        gpu_name=gpu_name,
        dtype="complex128",
        total_wall_seconds=round(total_wall, 3),
        prefix_cache_used=use_prefix_cache,
        common_prefix_gates=common_prefix_len,
        max_norm_drift=max_norm_drift,
        oracle_verification={
            "passed": oracle_passed,
            "max_abs_diff": max_oracle_err,
            "num_checked": len(oracle_checks),
            "checks": oracle_checks,
        },
        values=values,
        csv_path=str(out_csv_path),
        csv_sha256=csv_sha256,
        forensics=forensics,
    )
