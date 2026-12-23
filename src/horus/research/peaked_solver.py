# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Local-first OpenQASM & DNA-Lang peaked-circuit solver (IDEAL SIM, $0.00 spend)."""

from __future__ import annotations

import hashlib
import math
import time
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from qiskit import QuantumCircuit, qasm2, qasm3
from qiskit.quantum_info import Operator, StabilizerState, Statevector
from qiskit_aer import AerSimulator

from horus.research.contracts import ExecutionTier

_CLIFFORD_OPS = frozenset({
    "id", "i", "x", "y", "z", "h", "s", "sdg", "sx", "sxdg",
    "cx", "cy", "cz", "swap", "iswap", "ecr", "dcx", "barrier", "delay",
})
_NON_UNITARY_IGNORED = frozenset({"measure", "barrier", "delay"})


class PeakedSolverError(ValueError):
    """Raised when a circuit cannot be parsed or safely analyzed."""


@dataclass(frozen=True)
class PeakedSolution:
    """Result of local peaked-circuit analysis, strictly tagged IDEAL SIM."""

    tier: ExecutionTier
    hardware: bool
    method: str
    n_qubits: int
    gate_count: int
    two_qubit_gate_count: int
    peak_bitstring: str
    peak_probability: float
    second_probability: float
    peak_margin: float
    entropy_bits: float | None
    circuit_sha256: str
    top_candidates: list[dict[str, Any]]
    elapsed_s: float
    cloud_needed: bool
    cloud_reason: str


def load_qasm_circuit(qasm_text: str) -> QuantumCircuit:
    """Parse OpenQASM 3.0 or 2.0 circuit text into a Qiskit QuantumCircuit."""
    text = (qasm_text or "").strip()
    if not text:
        raise PeakedSolverError("empty OpenQASM source")
    head = text.lstrip()
    try:
        if head.startswith("OPENQASM 3"):
            return qasm3.loads(text)
        return qasm2.loads(text)
    except Exception as exc:
        # Fallback between versions in case header omits minor formatting
        try:
            return qasm3.loads(text) if not head.startswith("OPENQASM 3") else qasm2.loads(text)
        except Exception:
            raise PeakedSolverError(f"failed to parse OpenQASM circuit: {exc}") from exc


def dna_file_to_qasm(dna_path: Path) -> str:
    """Compile a .dna file to OpenQASM 3.0 via dnalang or HORUS toolchain."""
    path = Path(dna_path).resolve()
    if not path.is_file():
        raise PeakedSolverError(f"DNA-Lang file does not exist: {path}")
    try:
        from dnalang import lower, parser, sema

        org = parser.parse(path.read_text(encoding="utf-8"))
        rep = sema.check(org)
        if not rep.ok():
            raise PeakedSolverError(f"DNA-Lang semantic failure in {path.name}")
        circ = lower(org)
        circ.validate()
        return circ.to_qasm3()
    except ImportError:
        from horus.research.toolchain import discover, run_dnalang

        tc = discover()
        if not tc.available:
            raise PeakedSolverError(f"DNA-Lang compiler unavailable: {tc.reason}")
        rc, out, err, _ = run_dnalang(tc, "qasm", path)
        if rc != 0:
            raise PeakedSolverError(f"dnalang compile failed ({rc}): {err.strip()}")
        return out


def _strip_measurements(qc: QuantumCircuit) -> QuantumCircuit:
    stripped = QuantumCircuit(qc.num_qubits, name=qc.name or "peaked")
    for inst in qc.data:
        op_name = inst.operation.name.lower()
        if op_name in _NON_UNITARY_IGNORED:
            continue
        qargs = [stripped.qubits[qc.find_bit(q).index] for q in inst.qubits]
        stripped.append(inst.operation, qargs, [])
    return stripped


def _count_ops(qc: QuantumCircuit) -> tuple[int, int, bool]:
    total = 0
    two_q = 0
    all_clifford = True
    for inst in qc.data:
        name = inst.operation.name.lower()
        if name in _NON_UNITARY_IGNORED:
            continue
        total += 1
        if inst.operation.num_qubits >= 2:
            two_q += 1
        if inst.operation.num_qubits > 2 or name not in _CLIFFORD_OPS:
            all_clifford = False
    return total, two_q, all_clifford


def _shannon_entropy(probs: list[float]) -> float:
    h = 0.0
    for p in probs:
        if p > 0.0:
            h -= p * math.log2(p)
    return max(0.0, h)


def _solve_product_lightcone(unitary_qc: QuantumCircuit) -> tuple[str, float, float, float, list[dict[str, Any]]]:
    """Exact O(n + |G|) solver when no multi-qubit entangling gates appear."""
    n = unitary_qc.num_qubits
    states = [np.array([1.0 + 0.0j, 0.0 + 0.0j], dtype=np.complex128) for _ in range(n)]
    for inst in unitary_qc.data:
        if inst.operation.num_qubits != 1:
            raise PeakedSolverError("product solver encountered multi-qubit gate")
        q_idx = unitary_qc.find_bit(inst.qubits[0]).index
        mat = Operator(inst.operation).data
        states[q_idx] = mat @ states[q_idx]

    # Qiskit bitstring convention is q_{n-1}...q_0 (index 0 on the right)
    per_qubit_probs: list[tuple[float, float]] = []
    chosen_bits: list[str] = ["0"] * n
    p_peak = 1.0
    for q_idx in range(n):
        p0 = float(abs(states[q_idx][0]) ** 2)
        p1 = float(abs(states[q_idx][1]) ** 2)
        norm = p0 + p1
        if norm > 0:
            p0 /= norm
            p1 /= norm
        if p1 > p0:
            chosen_bits[n - 1 - q_idx] = "1"
            per_qubit_probs.append((p1, p0))
            p_peak *= p1
        else:
            chosen_bits[n - 1 - q_idx] = "0"
            per_qubit_probs.append((p0, p1))
            p_peak *= p0

    peak_str = "".join(chosen_bits)
    # Second-best probability flips the qubit with the smallest loss factor (alt/best)
    best_alt_prob = 0.0
    best_alt_idx = -1
    for q_idx, (p_best, p_other) in enumerate(per_qubit_probs):
        if p_best > 0.0:
            cand_prob = (p_peak / p_best) * p_other
            if cand_prob > best_alt_prob:
                best_alt_prob = cand_prob
                best_alt_idx = q_idx

    entropy = sum(_shannon_entropy([p0, p1]) for p0, p1 in per_qubit_probs)
    top = [{"bitstring": peak_str, "probability": float(p_peak)}]
    if best_alt_idx >= 0 and best_alt_prob > 0.0:
        alt_bits = list(chosen_bits)
        pos = n - 1 - best_alt_idx
        alt_bits[pos] = "0" if alt_bits[pos] == "1" else "1"
        top.append({"bitstring": "".join(alt_bits), "probability": float(best_alt_prob)})
    return peak_str, float(p_peak), float(best_alt_prob), float(entropy), top


def solve_peaked_qasm(
    qasm_text: str,
    *,
    exact_max_qubits: int = 18,
    mps_shots: int = 2048,
    mps_bond_dim: int = 128,
    seed: int = 420,
) -> PeakedSolution:
    """Solve or sample a peaked circuit locally using structure-aware exact/MPS dispatch."""
    t0 = time.monotonic()
    qc = load_qasm_circuit(qasm_text)
    if qc.num_qubits <= 0:
        raise PeakedSolverError("circuit has zero qubits")
    circuit_sha = hashlib.sha256(qasm_text.encode("utf-8")).hexdigest()
    unitary_qc = _strip_measurements(qc)
    gate_count, two_q, all_clifford = _count_ops(unitary_qc)
    n = unitary_qc.num_qubits

    if two_q == 0:
        peak_bs, p1, p2, ent, top = _solve_product_lightcone(unitary_qc)
        return PeakedSolution(
            tier=ExecutionTier.IDEAL_SIM,
            hardware=False,
            method="product_lightcone",
            n_qubits=n,
            gate_count=gate_count,
            two_qubit_gate_count=two_q,
            peak_bitstring=peak_bs,
            peak_probability=p1,
            second_probability=p2,
            peak_margin=max(0.0, p1 - p2),
            entropy_bits=ent,
            circuit_sha256=circuit_sha,
            top_candidates=top,
            elapsed_s=round(time.monotonic() - t0, 6),
            cloud_needed=False,
            cloud_reason="Exact O(n) single-qubit tensor product factorization completed locally.",
        )

    if all_clifford:
        st = StabilizerState(unitary_qc)
        st.seed(seed)
        if n <= 14:
            probs = {k: float(v) for k, v in st.probabilities_dict().items() if float(v) > 0.0}
            ranked = sorted(probs.items(), key=lambda kv: (-kv[1], kv[0]))[:8]
            ent = _shannon_entropy(list(probs.values()))
        else:
            samples = st.sample_counts(mps_shots)
            total = sum(samples.values()) or 1
            ranked = sorted(
                ((k, float(v / total)) for k, v in samples.items()),
                key=lambda kv: (-kv[1], kv[0]),
            )[:8]
            ent = _shannon_entropy([v / total for v in samples.values()])
        p1 = float(ranked[0][1]) if ranked else 0.0
        p2 = float(ranked[1][1]) if len(ranked) > 1 else 0.0
        peak_bs = ranked[0][0] if ranked else ("0" * n)
        top = [{"bitstring": k, "probability": float(v)} for k, v in ranked]
        return PeakedSolution(
            tier=ExecutionTier.IDEAL_SIM,
            hardware=False,
            method="clifford_stabilizer",
            n_qubits=n,
            gate_count=gate_count,
            two_qubit_gate_count=two_q,
            peak_bitstring=peak_bs,
            peak_probability=p1,
            second_probability=p2,
            peak_margin=max(0.0, p1 - p2),
            entropy_bits=float(ent),
            circuit_sha256=circuit_sha,
            top_candidates=top,
            elapsed_s=round(time.monotonic() - t0, 6),
            cloud_needed=False,
            cloud_reason="Exact polynomial stabilizer simulation (Gottesman-Knill) completed locally.",
        )

    if n <= exact_max_qubits:
        sv = Statevector.from_instruction(unitary_qc)
        probs_arr = np.abs(sv.data) ** 2
        nz = np.nonzero(probs_arr > 1e-15)[0]
        ent = _shannon_entropy([float(probs_arr[i]) for i in nz])
        k = min(8, len(probs_arr))
        top_idx = np.argpartition(probs_arr, -k)[-k:]
        top_idx = top_idx[np.argsort(-probs_arr[top_idx])]
        ranked = [(format(int(idx), f"0{n}b"), float(probs_arr[idx])) for idx in top_idx]
        p1 = ranked[0][1] if ranked else 0.0
        p2 = ranked[1][1] if len(ranked) > 1 else 0.0
        return PeakedSolution(
            tier=ExecutionTier.IDEAL_SIM,
            hardware=False,
            method="statevector_exact",
            n_qubits=n,
            gate_count=gate_count,
            two_qubit_gate_count=two_q,
            peak_bitstring=ranked[0][0],
            peak_probability=p1,
            second_probability=p2,
            peak_margin=max(0.0, p1 - p2),
            entropy_bits=float(ent),
            circuit_sha256=circuit_sha,
            top_candidates=[{"bitstring": bs, "probability": pr} for bs, pr in ranked],
            elapsed_s=round(time.monotonic() - t0, 6),
            cloud_needed=False,
            cloud_reason=f"Exact full statevector (n={n} <= {exact_max_qubits}) resolved peak locally.",
        )

    # Heuristic local MPS fallback for larger non-Clifford circuits
    measured = unitary_qc.copy()
    measured.measure_all()
    sim = AerSimulator(
        method="matrix_product_state",
        matrix_product_state_max_bond_dimension=mps_bond_dim,
    )
    counts: dict[str, int] = sim.run(measured, shots=mps_shots, seed_simulator=seed).result().get_counts()
    total = sum(counts.values()) or 1
    ranked = sorted(((k.replace(" ", ""), v / total) for k, v in counts.items()), key=lambda kv: (-kv[1], kv[0]))[:8]
    p1 = float(ranked[0][1]) if ranked else 0.0
    p2 = float(ranked[1][1]) if len(ranked) > 1 else 0.0
    clear_peak = p1 >= max(0.05, 2.0 * p2)
    return PeakedSolution(
        tier=ExecutionTier.IDEAL_SIM,
        hardware=False,
        method="mps_aer",
        n_qubits=n,
        gate_count=gate_count,
        two_qubit_gate_count=two_q,
        peak_bitstring=ranked[0][0] if ranked else ("0" * n),
        peak_probability=p1,
        second_probability=p2,
        peak_margin=max(0.0, p1 - p2),
        entropy_bits=_shannon_entropy([v / total for v in counts.values()]),
        circuit_sha256=circuit_sha,
        top_candidates=[{"bitstring": bs, "probability": float(pr)} for bs, pr in ranked],
        elapsed_s=round(time.monotonic() - t0, 6),
        cloud_needed=not clear_peak,
        cloud_reason=(
            "Local Aer MPS recovered clear dominant bitstring without cloud spend."
            if clear_peak
            else f"n={n} non-Clifford peaked amplitude fragmented under bond={mps_bond_dim}; cloud/higher-bond candidate."
        ),
    )


def generate_peaked_qasm(
    n_qubits: int,
    target_bitstring: str,
    *,
    kind: str = "entangled_shallow",
    peak_rotation_rad: float = 0.0,
) -> str:
    """Generate a deterministic OpenQASM 3.0 peaked circuit with known target bitstring."""
    if len(target_bitstring) != n_qubits or set(target_bitstring) - {"0", "1"}:
        raise PeakedSolverError("target_bitstring must be a binary string of length n_qubits")
    lines = [
        "OPENQASM 3.0;",
        'include "stdgates.inc";',
        f"qubit[{n_qubits}] q;",
        f"bit[{n_qubits}] c;",
    ]
    if kind == "product":
        for q in range(n_qubits):
            bit = target_bitstring[n_qubits - 1 - q]
            if bit == "1":
                lines.append(f"x q[{q}];")
            if abs(peak_rotation_rad) > 0.0:
                lines.append(f"rx({peak_rotation_rad:.12g}) q[{q}];")
    elif kind == "clifford":
        # Scramble into a random-looking stabilizer tableau, then uncompute to target basis state.
        for q in range(n_qubits):
            lines.append(f"h q[{q}];")
        for q in range(n_qubits - 1):
            lines.append(f"cx q[{q}], q[{q + 1}];")
        for q in range(n_qubits - 2, -1, -1):
            lines.append(f"cx q[{q}], q[{q + 1}];")
        for q in range(n_qubits):
            lines.append(f"h q[{q}];")
            if target_bitstring[n_qubits - 1 - q] == "1":
                lines.append(f"x q[{q}];")
    elif kind == "entangled_shallow":
        # Non-Clifford entangling mirror circuit: U followed by U^\dagger + small detune rx(peak_rotation_rad)
        angle = 0.785398163397
        phase = 0.314159265359
        for q in range(n_qubits):
            lines.append(f"rx({angle:.12g}) q[{q}];")
        for q in range(0, n_qubits - 1, 2):
            lines.append(f"cx q[{q}], q[{q + 1}];")
        for q in range(n_qubits):
            lines.append(f"rz({phase:.12g}) q[{q}];")
        for q in range(n_qubits):
            lines.append(f"rz({-phase:.12g}) q[{q}];")
        for q in range(0, n_qubits - 1, 2):
            lines.append(f"cx q[{q}], q[{q + 1}];")
        for q in range(n_qubits):
            lines.append(f"rx({-angle + peak_rotation_rad:.12g}) q[{q}];")
            if target_bitstring[n_qubits - 1 - q] == "1":
                lines.append(f"x q[{q}];")
    else:
        raise PeakedSolverError(f"unknown peaked circuit kind: {kind!r}")

    for q in range(n_qubits):
        lines.append(f"c[{q}] = measure q[{q}];")
    return "\n".join(lines) + "\n"
