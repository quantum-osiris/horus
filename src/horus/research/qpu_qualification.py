# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Offline QPU qualification (A1/E1), bounded-cutwidth HeavyHexMPS, and fail-closed HorusJobCardGate.

Zero network calls and zero provider spend:
- Free-tier bitstring devices (`cpu` <= 34Q, `mps.cpu`) estimate $0.00.
- Metered bitstring devices (`gpu` <= 36Q, `mps.gpu`) require an approved, unexpired,
  single-use RFC 8785 action-digest-bound `HorusJobCard` within `max_cost_usd`.
- Physical QPU targets (`quantum`, `ibm_fez`, `ibm_marrakesh`, `ibm_torino`, `ibm_kingston`)
  and non-bitstring Pauli devices (`pps.cpu`, `pps.gpu`) fail closed before any SDK call.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover
    _fcntl = None  # type: ignore[assignment]

if TYPE_CHECKING:
    import numpy as np


def _np() -> Any:
    try:
        import numpy as np
        if np is None:
            raise ModuleNotFoundError("numpy disabled")
        return np
    except ModuleNotFoundError:
        from horus.research._pure_linalg import PureNumPy

        return PureNumPy

FREE_BITSTRING_DEVICES = frozenset({"cpu", "mps.cpu"})
METERED_BITSTRING_DEVICES = frozenset({"gpu", "mps.gpu"})
UNSUPPORTED_PAULI_DEVICES = frozenset({"pps.cpu", "pps.gpu"})
BLOCKED_QPU_DEVICES = frozenset({"quantum", "qpu", "ibm_fez", "ibm_marrakesh", "ibm_torino", "ibm_kingston"})

DEFAULT_METERED_RATE_TABLE_USD: Mapping[str, float] = {
    "cpu": 0.0,
    "mps.cpu": 0.0,
    "gpu": 0.15,
    "mps.gpu": 0.08,
}


def _sanitize_jcs(obj: Any) -> Any:
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    mod = type(obj).__module__
    if mod.startswith("numpy"):
        np = _np()
        if isinstance(obj, np.bool_):
            return bool(obj)
        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            obj = float(obj)
    if isinstance(obj, int):
        return int(obj)
    if isinstance(obj, float):
        val = float(obj)
        if math.isnan(val) or math.isinf(val):
            raise ValueError(f"Non-finite float {val!r} rejected by canonical JSON serializer")
        return 0.0 if val == 0.0 else val
    if isinstance(obj, Mapping):
        return {str(k): _sanitize_jcs(v) for k, v in obj.items()}
    if isinstance(obj, (Sequence, set, frozenset)) and not isinstance(obj, (bytes, bytearray)):
        if isinstance(obj, (set, frozenset)):
            return [_sanitize_jcs(v) for v in sorted(obj, key=str)]
        return [_sanitize_jcs(v) for v in obj]
    raise TypeError(f"Unsupported type {type(obj).__name__} in canonical JSON payload")


def canonical_jcs_bytes(payload: Mapping[str, Any]) -> bytes:
    clean = _sanitize_jcs(payload)
    return json.dumps(clean, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def jcs_sha256(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_jcs_bytes(payload)).hexdigest()


@dataclass(frozen=True)
class HeavyHexOp:
    """Native Heron r2 basis operation ('sx', 'x', 'h', 'z', 'rz', 'cz')."""

    name: str
    qubits: tuple[int, ...]
    param: float = 0.0


def _single_qubit_matrix(op: HeavyHexOp) -> np.ndarray:
    np = _np()
    if op.name == "sx":
        return 0.5 * np.array([[1.0 + 1.0j, 1.0 - 1.0j], [1.0 - 1.0j, 1.0 + 1.0j]], dtype=np.complex128)
    if op.name == "x":
        return np.array([[0.0, 1.0], [1.0, 0.0]], dtype=np.complex128)
    if op.name == "z":
        return np.array([[1.0, 0.0], [0.0, -1.0]], dtype=np.complex128)
    if op.name == "h":
        s2 = 1.0 / math.sqrt(2.0)
        return s2 * np.array([[1.0, 1.0], [1.0, -1.0]], dtype=np.complex128)
    if op.name == "rz":
        half = 0.5 * op.param
        return np.array([[np.exp(-1.0j * half), 0.0], [0.0, np.exp(1.0j * half)]], dtype=np.complex128)
    raise ValueError(f"Unsupported 1Q gate '{op.name}'")


class HeavyHexMPS:
    """Mixed-canonical Matrix Product State evaluator using Qiskit little-endian bitstrings ('b_{n-1}...b_0')."""

    def __init__(self, num_qubits: int, *, max_bond_dim: int = 256, svd_cutoff: float = 1e-13) -> None:
        np = _np()
        if num_qubits < 1:
            raise ValueError("num_qubits must be >= 1")
        self.num_qubits = num_qubits
        self.max_bond_dim = max_bond_dim
        self.svd_cutoff = svd_cutoff
        self.tensors: list[np.ndarray] = []
        for _ in range(num_qubits):
            t = np.zeros((1, 2, 1), dtype=np.complex128)
            t[0, 0, 0] = 1.0 + 0.0j
            self.tensors.append(t)
        self.center: int = 0
        self.truncation_error_l2: float = 0.0
        self.peak_bond_dim: int = 1

    @classmethod
    def from_operations(
        cls,
        num_qubits: int,
        ops: Sequence[HeavyHexOp],
        *,
        max_bond_dim: int = 256,
        svd_cutoff: float = 1e-13,
    ) -> HeavyHexMPS:
        mps = cls(num_qubits, max_bond_dim=max_bond_dim, svd_cutoff=svd_cutoff)
        for op in ops:
            mps.apply_op(op)
        return mps

    def move_center(self, target: int) -> None:
        np = _np()
        if not (0 <= target < self.num_qubits):
            raise IndexError(f"target site {target} out of range [0, {self.num_qubits})")
        while self.center < target:
            c = self.center
            a_c = self.tensors[c]
            l_dim, _, r_dim = a_c.shape
            q_mat, r_mat = np.linalg.qr(a_c.reshape(2 * l_dim, r_dim), mode="reduced")
            new_b = q_mat.shape[1]
            self.tensors[c] = q_mat.reshape(l_dim, 2, new_b)
            self.tensors[c + 1] = np.tensordot(r_mat, self.tensors[c + 1], axes=([1], [0]))
            self.peak_bond_dim = max(self.peak_bond_dim, new_b)
            self.center += 1
        while self.center > target:
            c = self.center
            a_c = self.tensors[c]
            l_dim, _, r_dim = a_c.shape
            q_t, r_t = np.linalg.qr(a_c.reshape(l_dim, 2 * r_dim).conj().T, mode="reduced")
            new_b = q_t.shape[1]
            self.tensors[c] = q_t.conj().T.reshape(new_b, 2, r_dim)
            self.tensors[c - 1] = np.tensordot(self.tensors[c - 1], r_t.conj().T, axes=([2], [0]))
            self.peak_bond_dim = max(self.peak_bond_dim, new_b)
            self.center -= 1

    def apply_op(self, op: HeavyHexOp) -> None:
        np = _np()
        if len(op.qubits) == 1:
            q = op.qubits[0]
            u_mat = _single_qubit_matrix(op)
            self.tensors[q] = np.einsum("ab,lbr->lar", u_mat, self.tensors[q])
            return
        if op.name == "cz" and len(op.qubits) == 2:
            self.apply_cz(op.qubits[0], op.qubits[1])
            return
        raise ValueError(f"Unsupported MPS operation: {op!r}")

    def _truncate_singular_values(self, s_vals: np.ndarray) -> tuple[int, np.ndarray]:
        np = _np()
        keep = int(np.count_nonzero(s_vals > self.svd_cutoff))
        rank = max(1, min(keep, self.max_bond_dim))
        if rank < len(s_vals):
            disc_sq = float(np.sum(s_vals[rank:] ** 2))
            if disc_sq > 0.0:
                self.truncation_error_l2 += math.sqrt(disc_sq)
        kept_norm = math.sqrt(max(float(np.sum(s_vals[:rank] ** 2)), 1e-300))
        return rank, s_vals[:rank] / kept_norm

    def apply_cz(self, u: int, v: int) -> None:
        np = _np()
        if u == v:
            raise ValueError("CZ requires two distinct qubits")
        i, j = (u, v) if u < v else (v, u)
        if j == i + 1:
            self.move_center(i)
            t_i, t_j = self.tensors[i], self.tensors[j]
            l_dim, r_dim = t_i.shape[0], t_j.shape[2]
            theta = np.tensordot(t_i, t_j, axes=([2], [0]))
            theta[:, 1, 1, :] *= -1.0
            u_mat, s_vals, vh_mat = np.linalg.svd(theta.reshape(2 * l_dim, 2 * r_dim), full_matrices=False)
            rank, s_kept = self._truncate_singular_values(s_vals)
            self.tensors[i] = u_mat[:, :rank].reshape(l_dim, 2, rank)
            self.tensors[j] = (s_kept[:, None] * vh_mat[:rank, :]).reshape(rank, 2, r_dim)
            self.center = j
            self.peak_bond_dim = max(self.peak_bond_dim, rank)
            return

        self.move_center(i)
        a_i = self.tensors[i]
        li, _, ri = a_i.shape
        b_i = np.zeros((li, 2, 2 * ri), dtype=np.complex128)
        b_i[:, 0, :ri] = a_i[:, 0, :]
        b_i[:, 1, ri:] = a_i[:, 1, :]
        self.tensors[i] = b_i
        for k in range(i + 1, j):
            a_k = self.tensors[k]
            lk, _, rk = a_k.shape
            b_k = np.zeros((2 * lk, 2, 2 * rk), dtype=np.complex128)
            b_k[:lk, :, :rk] = a_k
            b_k[lk:, :, rk:] = a_k
            self.tensors[k] = b_k
        a_j = self.tensors[j]
        lj, _, rj = a_j.shape
        b_j = np.zeros((2 * lj, 2, rj), dtype=np.complex128)
        b_j[:lj, :, :] = a_j
        b_j[lj:, 0, :] = a_j[:, 0, :]
        b_j[lj:, 1, :] = -a_j[:, 1, :]
        self.tensors[j] = b_j
        for k in range(i, j):
            ak = self.tensors[k]
            lk, _, rk = ak.shape
            q_mat, r_mat = np.linalg.qr(ak.reshape(2 * lk, rk), mode="reduced")
            nb = q_mat.shape[1]
            self.tensors[k] = q_mat.reshape(lk, 2, nb)
            self.tensors[k + 1] = np.tensordot(r_mat, self.tensors[k + 1], axes=([1], [0]))
        self.center = j
        for k in range(j, i, -1):
            ak = self.tensors[k]
            lk, _, rk = ak.shape
            u_mat, s_vals, vh_mat = np.linalg.svd(ak.reshape(lk, 2 * rk), full_matrices=False)
            rank, s_kept = self._truncate_singular_values(s_vals)
            self.tensors[k] = vh_mat[:rank, :].reshape(rank, 2, rk)
            us = u_mat[:, :rank] * s_kept[None, :]
            self.tensors[k - 1] = np.tensordot(self.tensors[k - 1], us, axes=([2], [0]))
            self.center = k - 1
            self.peak_bond_dim = max(self.peak_bond_dim, rank)

    def evaluate_probabilities(self, bitstrings: Sequence[str]) -> dict[str, float]:
        np = _np()
        unique_bs = list(dict.fromkeys(bitstrings))
        if not unique_bs:
            return {}
        n = self.num_qubits
        b_len = len(unique_bs)
        ascii_mat = np.frombuffer("".join(unique_bs).encode("ascii"), dtype=np.uint8).reshape(b_len, n)
        vecs = np.ones((b_len, 1), dtype=np.complex128)
        for q in range(n):
            is_one = ascii_mat[:, n - 1 - q] == 49
            t_q = self.tensors[q]
            next_v = np.empty((b_len, t_q.shape[2]), dtype=np.complex128)
            if np.any(~is_one):
                next_v[~is_one] = vecs[~is_one] @ t_q[:, 0, :]
            if np.any(is_one):
                next_v[is_one] = vecs[is_one] @ t_q[:, 1, :]
            vecs = next_v
        probs = np.real(vecs[:, 0] * vecs[:, 0].conj())
        return {b_str: float(max(0.0, p_val)) for b_str, p_val in zip(unique_bs, probs)}


class JobCardDenialError(PermissionError):
    """Fail-closed denial raised BEFORE any cloud SDK or provider network call."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(f"DENIED [{reason_code}]: {message}")
        self.reason_code = reason_code


@dataclass(frozen=True)
class HorusJobCard:
    card_id: str
    approved: bool
    approval_nonce: str
    expires_at_utc: str
    provider: str
    device: str
    num_qubits: int
    shots_per_circuit: int
    max_circuits: int
    max_cost_usd: float
    action_digest_sha256: str


def compute_job_card_action_digest(
    *,
    provider: str,
    device: str,
    num_qubits: int,
    shots_per_circuit: int,
    circuit_hashes: Sequence[str],
) -> str:
    return jcs_sha256({
        "circuit_count": len(circuit_hashes),
        "circuit_ir_sha256s": list(circuit_hashes),
        "device": device,
        "num_qubits": num_qubits,
        "provider": provider,
        "shots_per_circuit": shots_per_circuit,
    })


def estimate_bluequbit_batch(
    *,
    device: str,
    num_qubits: int,
    shots_per_circuit: int,
    circuit_count: int,
    rate_table_usd: Mapping[str, float] = DEFAULT_METERED_RATE_TABLE_USD,
) -> dict[str, Any]:
    dev = device.strip().lower()
    if dev in UNSUPPORTED_PAULI_DEVICES:
        raise JobCardDenialError(
            "ANOM-UNSUPPORTED-MEASUREMENT-MODE",
            f"Device '{device}' returns PAULI_EXPECTATION without integer bitstring counts.",
        )
    if dev in BLOCKED_QPU_DEVICES:
        raise JobCardDenialError(
            "OFFLINE_PREREG_QPU_BLOCKED",
            f"Physical QPU target '{device}' is blocked under offline calibration manifest (max_qpu_minutes=0.0).",
        )
    if dev not in FREE_BITSTRING_DEVICES and dev not in METERED_BITSTRING_DEVICES:
        raise JobCardDenialError("UNKNOWN_BACKEND", f"Unrecognized BlueQubit device '{device}'.")
    if dev == "cpu" and num_qubits > 34:
        raise JobCardDenialError("QUBIT_CEILING_EXCEEDED", f"bluequbit.cpu dense ceiling is 34Q, got {num_qubits}Q.")
    if dev == "gpu" and num_qubits > 36:
        raise JobCardDenialError("QUBIT_CEILING_EXCEEDED", f"bluequbit.gpu dense ceiling is 36Q, got {num_qubits}Q.")
    if shots_per_circuit <= 0 or circuit_count <= 0 or num_qubits <= 0:
        raise JobCardDenialError("INVALID_BATCH_PARAMS", "num_qubits, shots_per_circuit, and circuit_count must be positive.")

    is_metered = dev in METERED_BITSTRING_DEVICES
    base_per_circ = float(rate_table_usd.get(dev, 0.25 if is_metered else 0.0))
    scale = (1.5 ** max(0, num_qubits - 32)) * max(1.0, shots_per_circuit / 10000.0) if is_metered else 0.0
    per_circuit_usd = round(base_per_circ * scale, 6) if is_metered else 0.0
    total_usd = round(per_circuit_usd * circuit_count, 6)
    return {
        "billing_tier": "METERED_JOB_CARD_REQUIRED" if is_metered else "FREE_TIER",
        "circuit_count": circuit_count,
        "device": dev,
        "estimated_per_circuit_usd": per_circuit_usd,
        "estimated_total_usd": total_usd,
        "evidence_class": "SIMULATED",
        "hardware": False,
        "measurement_mode": "BITSTRING_COUNTS",
        "num_qubits": num_qubits,
        "provider": "bluequbit",
        "requires_job_card": is_metered,
        "shots_per_circuit": shots_per_circuit,
    }


def _parse_iso_utc(ts: str) -> datetime:
    cleaned = ts.strip()
    if not cleaned:
        raise ValueError("Empty timestamp")
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class HorusJobCardGate:
    """Single-use RFC 8785 action-bound authorization gate for metered cloud runs."""

    def __init__(self, nonce_ledger_path: Path | None = None) -> None:
        self._consumed_nonces: set[str] = set()
        self._nonce_ledger_path = nonce_ledger_path
        if nonce_ledger_path and nonce_ledger_path.is_file():
            for line in nonce_ledger_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    if rec.get("approval_nonce"):
                        self._consumed_nonces.add(str(rec["approval_nonce"]))

    def _consume_nonce(self, job_card: HorusJobCard, expected_digest: str, now: datetime) -> None:
        if self._nonce_ledger_path is None:
            if job_card.approval_nonce in self._consumed_nonces:
                raise JobCardDenialError("JOB_CARD_NONCE_REPLAY", f"Nonce '{job_card.approval_nonce}' was already consumed.")
            self._consumed_nonces.add(job_card.approval_nonce)
            return

        self._nonce_ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self._nonce_ledger_path.open("a+b") as fh:
            if _fcntl is not None:
                _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX)
            try:
                fh.seek(0)
                for line in fh.read().decode("utf-8", errors="replace").splitlines():
                    if line.strip():
                        rec = json.loads(line)
                        if rec.get("approval_nonce"):
                            self._consumed_nonces.add(str(rec["approval_nonce"]))
                if job_card.approval_nonce in self._consumed_nonces:
                    raise JobCardDenialError(
                        "JOB_CARD_NONCE_REPLAY",
                        f"Nonce '{job_card.approval_nonce}' was already consumed.",
                    )
                self._consumed_nonces.add(job_card.approval_nonce)
                entry = {
                    "card_id": job_card.card_id,
                    "approval_nonce": job_card.approval_nonce,
                    "action_digest_sha256": expected_digest,
                    "consumed_at_utc": now.isoformat(),
                }
                fh.seek(0, os.SEEK_END)
                fh.write((json.dumps(entry, sort_keys=True) + "\n").encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            finally:
                if _fcntl is not None:
                    _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)

    def authorize_batch(
        self,
        *,
        device: str,
        num_qubits: int,
        shots_per_circuit: int,
        circuit_hashes: Sequence[str],
        job_card: HorusJobCard | None = None,
        now_utc: datetime | None = None,
    ) -> dict[str, Any]:
        est = estimate_bluequbit_batch(
            device=device,
            num_qubits=num_qubits,
            shots_per_circuit=shots_per_circuit,
            circuit_count=len(circuit_hashes),
        )
        if not est["requires_job_card"]:
            return {**est, "authorization": "FREE_TIER_NO_SPEND"}

        if job_card is None:
            raise JobCardDenialError("JOB_CARD_REQUIRED", f"Metered device '{device}' requires a signed HorusJobCard.")
        if not job_card.approved or not job_card.card_id or not job_card.approval_nonce:
            raise JobCardDenialError("JOB_CARD_UNAPPROVED", "HorusJobCard is not approved or lacks nonce/card_id.")
        if job_card.approval_nonce in self._consumed_nonces:
            raise JobCardDenialError("JOB_CARD_NONCE_REPLAY", f"Nonce '{job_card.approval_nonce}' was already consumed.")
        now = now_utc or datetime.now(timezone.utc)
        try:
            exp = _parse_iso_utc(job_card.expires_at_utc)
        except ValueError as exc:
            raise JobCardDenialError("JOB_CARD_INVALID_EXPIRY", str(exc)) from exc
        if now >= exp:
            raise JobCardDenialError("JOB_CARD_EXPIRED", f"HorusJobCard expired at {job_card.expires_at_utc}.")
        if job_card.provider.strip().lower() != "bluequbit" or job_card.device.strip().lower() != est["device"]:
            raise JobCardDenialError("JOB_CARD_TARGET_MISMATCH", "Provider or device substitution refused.")
        if (
            job_card.num_qubits != num_qubits
            or job_card.shots_per_circuit != shots_per_circuit
            or len(circuit_hashes) > job_card.max_circuits
        ):
            raise JobCardDenialError("JOB_CARD_SHAPE_MISMATCH", "Qubit, shot, or circuit-count substitution refused.")
        expected_digest = compute_job_card_action_digest(
            provider="bluequbit",
            device=est["device"],
            num_qubits=num_qubits,
            shots_per_circuit=shots_per_circuit,
            circuit_hashes=circuit_hashes,
        )
        if job_card.action_digest_sha256 != expected_digest:
            raise JobCardDenialError("JOB_CARD_DIGEST_MISMATCH", "Circuit IR action digest does not match card.")
        if job_card.max_cost_usd < 0 or est["estimated_total_usd"] > job_card.max_cost_usd:
            raise JobCardDenialError(
                "JOB_CARD_BUDGET_EXCEEDED",
                f"Estimated ${est['estimated_total_usd']:.4f} exceeds card ceiling ${job_card.max_cost_usd:.4f}.",
            )

        self._consume_nonce(job_card, expected_digest, now)
        return {**est, "authorization": "JOB_CARD_CONSUMED", "card_id": job_card.card_id}
