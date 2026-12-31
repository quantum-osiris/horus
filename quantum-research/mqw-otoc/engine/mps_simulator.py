"""Local Matrix Product State (MPS / TEBD) simulator for 1D OTOC chains (e.g. S2).

Uses exact complex128 SVD truncation with configurable bond dimension `chi`,
prefix MPS caching across probe qubits, exact von Neumann entanglement entropy
profiling per bond, and official MidQWest competition scoring against exact
ground-truth expectations.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np

from .qasm_parser import FusedOp, detect_shared_otoc_structure, fuse_1q_and_2q_blocks, load_problem_zip


def competition_metrics(pred: Sequence[float], exact: Sequence[float]) -> dict:
    """Compute official MidQWest Pearson r, r^2, rounded score (out of 100), and RMSE."""
    x = np.asarray(pred, dtype=np.float64)
    y = np.asarray(exact, dtype=np.float64)
    rmse = float(np.sqrt(np.mean((x - y) ** 2)))
    max_err = float(np.max(np.abs(x - y)))
    if np.std(x) < 1e-15 or np.std(y) < 1e-15:
        r = 0.0
        r2 = 0.0
        score = 0
    else:
        r = float(np.corrcoef(x, y)[0, 1])
        if r <= 0.0 or not math.isfinite(r):
            r2 = 0.0
            score = 0
        else:
            r2 = r * r
            score = int(math.floor(r2 * 10.0 + 1e-12) * 10)
    return {
        "pearson_r": r,
        "r_squared": r2,
        "official_score_100": score,
        "rmse": rmse,
        "max_abs_err": max_err,
    }


class MPSState:
    """Open-boundary 1D Matrix Product State in complex128.

    Each site tensor `tensors[i]` has shape `(chi_left, 2, chi_right)`.
    """

    def __init__(self, num_qubits: int, max_bond_dim: int) -> None:
        self.n = num_qubits
        self.chi = max_bond_dim
        self.tensors: list[np.ndarray] = []
        for _ in range(num_qubits):
            t = np.zeros((1, 2, 1), dtype=np.complex128)
            t[0, 0, 0] = 1.0 + 0.0j
            self.tensors.append(t)
        self.max_entropy_seen = 0.0
        self.bond_entropies: list[float] = [0.0] * max(0, num_qubits - 1)
        self.cumulative_trunc_error = 0.0

    def clone(self) -> "MPSState":
        c = MPSState(self.n, self.chi)
        c.tensors = [t.copy() for t in self.tensors]
        c.max_entropy_seen = self.max_entropy_seen
        c.bond_entropies = list(self.bond_entropies)
        c.cumulative_trunc_error = self.cumulative_trunc_error
        return c

    def apply_1q(self, q: int, mat: np.ndarray) -> None:
        # T[l, s, r] -> sum_s' mat[s, s'] T[l, s', r]
        self.tensors[q] = np.einsum("ab,lbr->lar", mat, self.tensors[q])

    def apply_2q_adjacent(self, q: int, mat4: np.ndarray) -> None:
        """Apply a 4x4 unitary to adjacent sites (q, q+1) with SVD truncation."""
        A = self.tensors[q]      # (dL, 2, dM)
        B = self.tensors[q + 1]  # (dM, 2, dR)
        dL = A.shape[0]
        dR = B.shape[2]
        # Contract bond: theta[l, s1, s2, r]
        theta = np.einsum("lam,mbr->labr", A, B)
        u4 = mat4.reshape(2, 2, 2, 2)
        theta = np.einsum("ijab,labr->lijr", u4, theta)
        mat = theta.reshape(dL * 2, 2 * dR)
        U, S, Vh = np.linalg.svd(mat, full_matrices=False)
        # Keep singular values up to self.chi (and above 1e-14)
        total_sq = float(np.sum(S * S))
        keep = min(self.chi, len(S))
        if keep < len(S):
            disc_sq = float(np.sum(S[keep:] ** 2))
            self.cumulative_trunc_error += disc_sq / max(total_sq, 1e-30)
        U = U[:, :keep]
        S = S[:keep]
        Vh = Vh[:keep, :]

        # Record von Neumann entanglement entropy (bits) across bond q
        if total_sq > 1e-30:
            probs = (S * S) / np.sum(S * S)
            probs = probs[probs > 1e-15]
            ent = float(-np.sum(probs * np.log2(probs)))
            self.bond_entropies[q] = ent
            if ent > self.max_entropy_seen:
                self.max_entropy_seen = ent

        # Re-normalize S to preserve state norm cleanly (balanced sqrt(S) split)
        norm_s = math.sqrt(float(np.sum(S * S)))
        if norm_s > 0.0:
            S = S / norm_s
        sqrt_s = np.sqrt(S)
        self.tensors[q] = (U * sqrt_s[None, :]).reshape(dL, 2, keep)
        self.tensors[q + 1] = (sqrt_s[:, None] * Vh).reshape(keep, 2, dR)

    def apply_fused_ops(self, ops: Sequence[FusedOp]) -> None:
        cz4 = np.diag([1.0, 1.0, 1.0, -1.0]).astype(np.complex128)
        for op in ops:
            if op.kind == "u1":
                assert op.matrix is not None
                self.apply_1q(op.qubits[0], op.matrix)
            elif op.kind == "cz":
                a, b = op.qubits
                if b != a + 1:
                    raise ValueError(f"Non-adjacent 2q gate ({a}, {b}) in 1D MPS")
                self.apply_2q_adjacent(a, cz4)
            elif op.kind == "u2":
                a, b = op.qubits
                if b != a + 1:
                    raise ValueError(f"Non-adjacent 2q gate ({a}, {b}) in 1D MPS")
                assert op.matrix is not None
                self.apply_2q_adjacent(a, op.matrix)

    def expectation_z(self, q: int) -> float:
        """Exact normalized <psi|Z_q|psi> / <psi|psi> via transfer matrix contraction."""
        z_op = np.array([[1.0, 0.0], [0.0, -1.0]], dtype=np.complex128)
        env_num = np.ones((1, 1), dtype=np.complex128)
        env_den = np.ones((1, 1), dtype=np.complex128)
        for i, T in enumerate(self.tensors):
            # env_den'[r, r'] = sum_{l, l', s} env_den[l, l'] T[l, s, r] conj(T[l', s, r'])
            tmp_den = np.einsum("ab,asr->bsr", env_den, T)
            env_den = np.einsum("bsr,bsk->rk", tmp_den, T.conj())
            if i == q:
                Tz = np.einsum("st,ltr->lsr", z_op, T)
                tmp_num = np.einsum("ab,asr->bsr", env_num, Tz)
                env_num = np.einsum("bsr,bsk->rk", tmp_num, T.conj())
            else:
                tmp_num = np.einsum("ab,asr->bsr", env_num, T)
                env_num = np.einsum("bsr,bsk->rk", tmp_num, T.conj())
        num = float(np.real(env_num[0, 0]))
        den = float(np.real(env_den[0, 0]))
        return num / den if abs(den) > 1e-30 else 0.0


def run_mps_bond_sweep(
    zip_path: Path,
    exact_values: Sequence[float],
    bond_dims: Sequence[int] = (4, 8, 16, 32, 64, 128),
) -> list[dict]:
    """Run an MPS bond-dimension sweep on a 1D OTOC problem and score vs exact truth."""
    circuits = load_problem_zip(zip_path)
    forensics = detect_shared_otoc_structure(circuits)
    n = circuits[0][1].num_qubits
    prefix_len = int(forensics["common_prefix_gates"])

    fused_prefix = fuse_1q_and_2q_blocks(
        circuits[0][1].gates[:prefix_len], n, fuse_2q=True
    )
    fused_suffixes = [
        (q_idx, c.circuit_id, fuse_1q_and_2q_blocks(c.gates[prefix_len:], n, fuse_2q=True))
        for q_idx, c in circuits
    ]

    results: list[dict] = []
    for chi in bond_dims:
        t0 = time.perf_counter()
        base_mps = MPSState(n, max_bond_dim=chi)
        base_mps.apply_fused_ops(fused_prefix)

        preds: list[float] = []
        max_ent = base_mps.max_entropy_seen
        max_trunc = base_mps.cumulative_trunc_error
        final_bond_entropies = list(base_mps.bond_entropies)

        for q_idx, cid, suff in fused_suffixes:
            st = base_mps.clone()
            st.apply_fused_ops(suff)
            preds.append(st.expectation_z(q_idx))
            max_ent = max(max_ent, st.max_entropy_seen)
            max_trunc = max(max_trunc, st.cumulative_trunc_error)
            if q_idx == 0:
                final_bond_entropies = list(st.bond_entropies)

        dt = time.perf_counter() - t0
        metrics = competition_metrics(preds, exact_values)
        results.append(
            {
                "bond_dim": chi,
                "wall_seconds": round(dt, 3),
                "max_entropy_bits": round(max_ent, 4),
                "max_cumulative_trunc_err": round(max_trunc, 6),
                "bond_entropies_q0": [round(e, 4) for e in final_bond_entropies],
                "predictions": preds,
                **metrics,
            }
        )
    return results
