"""Symplectic bit-packed Heisenberg-picture Pauli Propagation (Pauli-path) simulator.

Designed for Clifford + sparse non-Clifford OTOC circuits (such as S3 25-qubit 5x5 grid,
and calibrating thresholds for hidden graded circuits G3 and G4).

Representation:
- Every n-qubit Pauli operator P_{x, z} is encoded by two Python integers (x_mask, z_mask):
    (x_q, z_q) == (0,0) -> I, (1,0) -> X, (1,1) -> Y, (0,1) -> Z.
- An evolving Hermitian observable is `dict[tuple[int, int], float]` mapping
  `(x_mask, z_mask) -> real coefficient c`.
- Clifford 1-qubit gates and CZ gates propagate EVERY Pauli string in O(1) with
  ZERO branching. Only non-Clifford single-qubit rotations branch (up to 2 or 3 terms),
  followed by truncation of terms with `|c| < threshold` (and optional `max_terms`).
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Sequence

import numpy as np

from .mps_simulator import competition_metrics
from .qasm_parser import FusedOp, X_MAT, Z_MAT, fuse_1q_and_2q_blocks, load_problem_zip


Y_MAT = np.array([[0.0, -1j], [1j, 0.0]], dtype=np.complex128)
_PAULIS_1Q = (X_MAT, Y_MAT, Z_MAT)  # indices 0=X(1,0), 1=Y(1,1), 2=Z(0,1)
_IDX_TO_BITS = ((1, 0), (1, 1), (0, 1))


def compute_1q_ptm(u: np.ndarray) -> tuple[list[list[tuple[int, int, float]]], bool]:
    """Compute exact 1-qubit Heisenberg Pauli transfer transitions for U^dagger P U.

    Returns:
      transitions: list of length 3 (indexed by 0=X, 1=Y, 2=Z), where each entry is
        a list of `(new_x_bit, new_z_bit, coeff)` with `|coeff| > 1e-12`.
      is_clifford: True iff every Pauli maps to exactly one Pauli with |coeff| == 1.
    """
    u_dag = u.conj().T
    transitions: list[list[tuple[int, int, float]]] = []
    is_cliff = True
    for p in _PAULIS_1Q:
        conj = u_dag @ p @ u
        row: list[tuple[int, int, float]] = []
        for idx, target in enumerate(_PAULIS_1Q):
            val = np.trace(conj @ target) * 0.5
            c = float(np.real(val))
            if abs(c) > 1e-12:
                nx, nz = _IDX_TO_BITS[idx]
                row.append((nx, nz, c))
        if len(row) != 1 or abs(abs(row[0][2]) - 1.0) > 1e-9:
            is_cliff = False
        transitions.append(row)
    return transitions, is_cliff


def _compile_heisenberg_ops(fused_1q: Sequence[FusedOp]) -> list[tuple]:
    """Precompile fused 1q + CZ ops into fast Heisenberg backward instructions."""
    compiled = []
    for op in reversed(fused_1q):
        if op.kind == "cz":
            a, b = op.qubits
            compiled.append(("cz", a, b, 1 << a, 1 << b))
        elif op.kind == "u1":
            assert op.matrix is not None
            q = op.qubits[0]
            trans, is_cliff = compute_1q_ptm(op.matrix)
            bit = 1 << q
            if is_cliff:
                # Direct lookup table indexed by local_code = (x_q << 1) | z_q in {1(Z), 2(X), 3(Y)}
                # Map code -> (nx, nz, sign)
                lut = [None, None, None, None]
                # 2 -> X (idx 0), 3 -> Y (idx 1), 1 -> Z (idx 2)
                for code, idx in ((2, 0), (3, 1), (1, 2)):
                    nx, nz, c = trans[idx][0]
                    lut[code] = (nx, nz, 1.0 if c > 0 else -1.0)
                compiled.append(("cliff1", q, bit, ~bit, lut))
            else:
                # General non-Clifford 1q transition LUT
                lut = [None, trans[2], trans[0], trans[1]]
                compiled.append(("noncliff1", q, bit, ~bit, lut))
        else:
            raise ValueError(f"Pauli-path requires fuse_2q=False ops, got {op.kind}")
    return compiled


def propagate_pauli_z(
    compiled_back_ops: Sequence[tuple],
    probe_qubit: int,
    threshold: float,
    max_terms: int = 200_000,
) -> tuple[float, int, int]:
    """Backpropagate Z_{probe_qubit} through compiled reverse ops.

    Returns: `(expectation_value, peak_terms, final_terms)`.
    """
    terms: dict[tuple[int, int], float] = {(0, 1 << probe_qubit): 1.0}
    peak_terms = 1
    thr = float(threshold)

    for instr in compiled_back_ops:
        kind = instr[0]
        if kind == "cz":
            _, a, b, bit_a, bit_b = instr
            new_terms: dict[tuple[int, int], float] = {}
            for (xm, zm), coeff in terms.items():
                xa = 1 if (xm & bit_a) else 0
                xb = 1 if (xm & bit_b) else 0
                if xa == 0 and xb == 0:
                    new_terms[(xm, zm)] = coeff
                    continue
                nzm = zm
                if xb:
                    nzm ^= bit_a
                if xa:
                    nzm ^= bit_b
                if xa and xb:
                    za = 1 if (zm & bit_a) else 0
                    zb = 1 if (zm & bit_b) else 0
                    if za != zb:
                        coeff = -coeff
                new_terms[(xm, nzm)] = coeff
            terms = new_terms

        elif kind == "cliff1":
            _, q, bit, inv_bit, lut = instr
            new_terms = {}
            for (xm, zm), coeff in terms.items():
                xq = 1 if (xm & bit) else 0
                zq = 1 if (zm & bit) else 0
                code = (xq << 1) | zq
                if code == 0:
                    new_terms[(xm, zm)] = coeff
                    continue
                nx, nz, sign = lut[code]
                nxm = (xm & inv_bit) | (bit if nx else 0)
                nzm = (zm & inv_bit) | (bit if nz else 0)
                new_terms[(nxm, nzm)] = coeff * sign
            terms = new_terms

        elif kind == "noncliff1":
            _, q, bit, inv_bit, lut = instr
            new_terms = {}
            for (xm, zm), coeff in terms.items():
                xq = 1 if (xm & bit) else 0
                zq = 1 if (zm & bit) else 0
                code = (xq << 1) | zq
                if code == 0:
                    key = (xm, zm)
                    new_terms[key] = new_terms.get(key, 0.0) + coeff
                    continue
                base_x = xm & inv_bit
                base_z = zm & inv_bit
                for nx, nz, r_c in lut[code]:
                    nc = coeff * r_c
                    if abs(nc) < thr * 0.25:
                        # Minor micro-pruning during accumulation; full prune below
                        pass
                    key = (
                        base_x | (bit if nx else 0),
                        base_z | (bit if nz else 0),
                    )
                    new_terms[key] = new_terms.get(key, 0.0) + nc
            # Threshold pruning
            if thr > 0.0:
                terms = {k: v for k, v in new_terms.items() if abs(v) >= thr}
            else:
                terms = {k: v for k, v in new_terms.items() if abs(v) > 1e-14}
            if len(terms) > max_terms:
                # Keep top `max_terms` by |coeff|
                top = sorted(terms.items(), key=lambda kv: abs(kv[1]), reverse=True)[:max_terms]
                terms = dict(top)
            if len(terms) > peak_terms:
                peak_terms = len(terms)

    # Evaluate <0...0| O |0...0> = sum of coefficients with x_mask == 0
    exp_val = sum(c for (xm, zm), c in terms.items() if xm == 0)
    return float(exp_val), peak_terms, len(terms)


def run_pauli_path_sweep(
    zip_path: Path,
    exact_values: Sequence[float],
    thresholds: Sequence[float] = (0.1, 0.05, 0.02, 0.01, 0.005, 0.002),
    max_terms: int = 150_000,
) -> list[dict]:
    """Run a Pauli-path threshold sweep on a Clifford + sparse-Rz OTOC problem (e.g. S3)."""
    circuits = load_problem_zip(zip_path)
    n = circuits[0][1].num_qubits

    # Precompile each circuit once (1q fused, CZ intact)
    compiled_circuits = []
    for q_idx, circ in circuits:
        fused_1q = fuse_1q_and_2q_blocks(circ.gates, n, fuse_2q=False)
        compiled_circuits.append((q_idx, circ.circuit_id, _compile_heisenberg_ops(fused_1q)))

    results: list[dict] = []
    for thr in thresholds:
        t0 = time.perf_counter()
        preds: list[float] = []
        peak_terms_all = 0
        mean_peak_terms = 0.0
        for q_idx, cid, ops in compiled_circuits:
            val, peak_t, _ = propagate_pauli_z(ops, q_idx, threshold=thr, max_terms=max_terms)
            preds.append(val)
            peak_terms_all = max(peak_terms_all, peak_t)
            mean_peak_terms += peak_t
        mean_peak_terms /= len(compiled_circuits)
        dt = time.perf_counter() - t0
        metrics = competition_metrics(preds, exact_values)
        results.append(
            {
                "threshold": thr,
                "max_terms_cap": max_terms,
                "wall_seconds": round(dt, 3),
                "max_peak_paulis": peak_terms_all,
                "mean_peak_paulis": round(mean_peak_terms, 1),
                "predictions": preds,
                **metrics,
            }
        )
    return results
