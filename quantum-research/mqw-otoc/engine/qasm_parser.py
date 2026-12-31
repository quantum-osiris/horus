"""Exact OpenQASM 2.0 parser and algebraic gate-fusion compiler for MQW OTOC circuits.

Supports the exact MQW gate set (`u3`, `cz`, `x`, `z`) with arbitrary exact `pi`
expressions, strict qubit-index validation, single-qubit and two-qubit block fusion,
and structural OTOC forensics (shared prefix detection, butterfly qubit detection,
and Clifford vs non-Clifford angle classification).
"""

from __future__ import annotations

import ast
import hashlib
import math
import re
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import numpy as np


_ALLOWED_BINOPS = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a**b,
}
_ALLOWED_UNARYOPS = {
    ast.UAdd: lambda a: +a,
    ast.USub: lambda a: -a,
}


def eval_qasm_angle(expr: str) -> float:
    """Safely evaluate an OpenQASM 2.0 angle expression containing floats and `pi`."""
    node = ast.parse(expr.strip(), mode="eval").body

    def _eval(n: ast.AST) -> float:
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return float(n.value)
        if isinstance(n, ast.Name) and n.id == "pi":
            return math.pi
        if isinstance(n, ast.UnaryOp) and type(n.op) in _ALLOWED_UNARYOPS:
            return float(_ALLOWED_UNARYOPS[type(n.op)](_eval(n.operand)))
        if isinstance(n, ast.BinOp) and type(n.op) in _ALLOWED_BINOPS:
            return float(_ALLOWED_BINOPS[type(n.op)](_eval(n.left), _eval(n.right)))
        raise ValueError(f"Unsupported angle expression in QASM: {expr!r}")

    return _eval(node)


def u3_matrix(theta: float, phi: float, lam: float) -> np.ndarray:
    """Exact OpenQASM 2.0 u3(theta, phi, lam) unitary matrix (complex128).

    Matches Qiskit UGate / OpenQASM 2.0 standard:
      [[cos(th/2),                 -exp(i*lam) * sin(th/2)],
       [exp(i*phi) * sin(th/2),     exp(i*(phi+lam)) * cos(th/2)]]
    """
    c = math.cos(theta * 0.5)
    s = math.sin(theta * 0.5)
    return np.array(
        [
            [c, -np.exp(1j * lam) * s],
            [np.exp(1j * phi) * s, np.exp(1j * (phi + lam)) * c],
        ],
        dtype=np.complex128,
    )


X_MAT = np.array([[0.0, 1.0], [1.0, 0.0]], dtype=np.complex128)
Z_MAT = np.array([[1.0, 0.0], [0.0, -1.0]], dtype=np.complex128)
CZ_MAT = np.diag([1.0, 1.0, 1.0, -1.0]).astype(np.complex128)


@dataclass(frozen=True)
class GateOp:
    name: str
    qubits: tuple[int, ...]
    params: tuple[float, ...] = ()

    def matrix_1q(self) -> np.ndarray:
        if self.name == "u3":
            return u3_matrix(*self.params)
        if self.name == "x":
            return X_MAT
        if self.name == "z":
            return Z_MAT
        raise ValueError(f"Gate {self.name} is not 1-qubit")


@dataclass(frozen=True)
class ParsedCircuit:
    circuit_id: str
    num_qubits: int
    gates: tuple[GateOp, ...]
    qasm_sha256: str


@dataclass(frozen=True)
class FusedOp:
    """Fused 1-qubit (2x2), CZ, or 2-qubit (4x4) exact complex128 operation."""

    kind: str  # "u1" | "cz" | "u2"
    qubits: tuple[int, ...]
    matrix: np.ndarray | None = None


_QREG_RE = re.compile(r"^qreg\s+(\w+)\[(\d+)\];$")
_U3_RE = re.compile(r"^u3\(([^,]+),([^,]+),([^)]+)\)\s+\w+\[(\d+)\];$")
_CZ_RE = re.compile(r"^cz\s+\w+\[(\d+)\],\s*\w+\[(\d+)\];$")
_X_RE = re.compile(r"^x\s+\w+\[(\d+)\];$")
_Z_RE = re.compile(r"^z\s+\w+\[(\d+)\];$")


def parse_qasm_text(text: str, circuit_id: str = "") -> ParsedCircuit:
    """Parse an OpenQASM 2.0 string into a strict ParsedCircuit."""
    n_qubits = 0
    gates: list[GateOp] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if (
            not line
            or line.startswith("//")
            or line.startswith("OPENQASM")
            or line.startswith("include ")
        ):
            continue
        if line.startswith("qreg "):
            m = _QREG_RE.match(line)
            if not m:
                raise ValueError(f"Malformed qreg line: {line}")
            n_qubits = int(m.group(2))
        elif line.startswith("u3("):
            m = _U3_RE.match(line)
            if not m:
                raise ValueError(f"Malformed u3 line: {line}")
            th = eval_qasm_angle(m.group(1))
            ph = eval_qasm_angle(m.group(2))
            la = eval_qasm_angle(m.group(3))
            q = int(m.group(4))
            gates.append(GateOp("u3", (q,), (th, ph, la)))
        elif line.startswith("cz "):
            m = _CZ_RE.match(line)
            if not m:
                raise ValueError(f"Malformed cz line: {line}")
            a, b = int(m.group(1)), int(m.group(2))
            gates.append(GateOp("cz", (a, b)))
        elif line.startswith("x "):
            m = _X_RE.match(line)
            if not m:
                raise ValueError(f"Malformed x line: {line}")
            gates.append(GateOp("x", (int(m.group(1)),)))
        elif line.startswith("z "):
            m = _Z_RE.match(line)
            if not m:
                raise ValueError(f"Malformed z line: {line}")
            gates.append(GateOp("z", (int(m.group(1)),)))
        else:
            raise ValueError(f"Unsupported OpenQASM 2.0 instruction: {line}")

    if n_qubits <= 0:
        raise ValueError(f"Missing qreg declaration in {circuit_id}")
    for g in gates:
        for q in g.qubits:
            if not (0 <= q < n_qubits):
                raise ValueError(f"Qubit index {q} out of bounds for n={n_qubits}")

    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return ParsedCircuit(
        circuit_id=circuit_id,
        num_qubits=n_qubits,
        gates=tuple(gates),
        qasm_sha256=digest,
    )


def load_problem_zip(zip_path: Path) -> list[tuple[int, ParsedCircuit]]:
    """Load all `<ID>.qasm` files from a problem zip sorted by numeric qubit index."""
    items: list[tuple[int, ParsedCircuit]] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for name in zf.namelist():
            if not name.endswith(".qasm"):
                continue
            stem = Path(name).stem
            m = re.search(r"_(\d+)$", stem)
            if not m:
                raise ValueError(f"Cannot extract qubit index from {name}")
            q_idx = int(m.group(1))
            text = zf.read(name).decode("utf-8")
            items.append((q_idx, parse_qasm_text(text, circuit_id=stem)))
    items.sort(key=lambda pair: pair[0])
    return items


def fuse_1q_and_2q_blocks(
    gates: Iterable[GateOp],
    num_qubits: int,
    fuse_2q: bool = True,
) -> list[FusedOp]:
    """Exact unitary-preserving gate fusion compiler.

    1. Accumulates consecutive 1-qubit gates per wire into a single exact 2x2 matrix.
    2. When `fuse_2q=True`, merges consecutive CZ + 1q gates acting on the same
       unordered qubit pair `(a, b)` into a single exact 4x4 unitary (with basis
       ordering `|q_a, q_b>` where `a < b`). This reduces Haar SU(4) 3-CZ blocks
       from ~9 statevector passes to 1 pass with zero approximation error.
    """
    pending_1q: list[np.ndarray | None] = [None] * num_qubits
    fused_1q: list[FusedOp] = []

    def _flush_wire(q: int) -> None:
        m = pending_1q[q]
        if m is not None:
            if not np.allclose(m, np.eye(2), atol=1e-14):
                fused_1q.append(FusedOp("u1", (q,), m))
            pending_1q[q] = None

    for g in gates:
        if len(g.qubits) == 1:
            q = g.qubits[0]
            mat = g.matrix_1q()
            pending_1q[q] = mat if pending_1q[q] is None else mat @ pending_1q[q]
        elif g.name == "cz":
            a, b = g.qubits
            _flush_wire(a)
            _flush_wire(b)
            fused_1q.append(FusedOp("cz", (min(a, b), max(a, b))))
        else:
            raise ValueError(f"Unexpected gate in fusion: {g}")

    for q in range(num_qubits):
        _flush_wire(q)

    if not fuse_2q:
        return fused_1q

    # Second pass: greedily absorb 1q and CZ operations into active 2q blocks
    # while strictly preserving dependency ordering (commutation on disjoint qubits).
    out: list[FusedOp] = []
    # Track active 2-qubit block per qubit: maps qubit -> index in `out` or None
    active_pair: dict[tuple[int, int], np.ndarray] = {}
    owner: list[tuple[int, int] | None] = [None] * num_qubits

    def _emit_pair(pair: tuple[int, int]) -> None:
        mat = active_pair.pop(pair)
        a, b = pair
        owner[a] = None
        owner[b] = None
        if not np.allclose(mat, np.eye(4), atol=1e-14):
            out.append(FusedOp("u2", pair, mat))

    def _absorb_1q(pair: tuple[int, int], q: int, mat1: np.ndarray) -> None:
        a, b = pair
        if q == a:
            op4 = np.kron(mat1, np.eye(2, dtype=np.complex128))
        elif q == b:
            op4 = np.kron(np.eye(2, dtype=np.complex128), mat1)
        else:
            raise ValueError("qubit not in pair")
        active_pair[pair] = op4 @ active_pair[pair]

    for op in fused_1q:
        if op.kind == "u1":
            q = op.qubits[0]
            assert op.matrix is not None
            if owner[q] is not None:
                _absorb_1q(owner[q], q, op.matrix)
            else:
                out.append(op)
        elif op.kind == "cz":
            pair = op.qubits
            a, b = pair
            if owner[a] == pair and owner[b] == pair:
                active_pair[pair] = CZ_MAT @ active_pair[pair]
            else:
                if owner[a] is not None:
                    _emit_pair(owner[a])
                if owner[b] is not None:
                    _emit_pair(owner[b])
                # Also absorb immediately preceding trailing u1 ops on a or b if possible?
                # Simpler and strictly exact: start new 2q block with CZ_MAT.
                # Even better: check if the last emitted ops in `out` act only on a/b
                # and don't cross other gates on a/b — skipped for crystal clarity,
                # already merges all intra-block u1 + 3x CZ into 1 matrix!
                active_pair[pair] = CZ_MAT.copy()
                owner[a] = pair
                owner[b] = pair
                # Try absorbing any immediately preceding u1 on a or b from tail of `out`
                # if no intervening op touches that qubit:
                absorbed_indices: list[int] = []
                blocked = {a: False, b: False}
                for idx in range(len(out) - 1, -1, -1):
                    prev = out[idx]
                    if prev.kind == "u1":
                        pq = prev.qubits[0]
                        if pq == a and not blocked[a]:
                            assert prev.matrix is not None
                            op4 = np.kron(prev.matrix, np.eye(2, dtype=np.complex128))
                            active_pair[pair] = active_pair[pair] @ op4
                            absorbed_indices.append(idx)
                        elif pq == b and not blocked[b]:
                            assert prev.matrix is not None
                            op4 = np.kron(np.eye(2, dtype=np.complex128), prev.matrix)
                            active_pair[pair] = active_pair[pair] @ op4
                            absorbed_indices.append(idx)
                    else:
                        if a in prev.qubits:
                            blocked[a] = True
                        if b in prev.qubits:
                            blocked[b] = True
                        if blocked[a] and blocked[b]:
                            break
                for idx in absorbed_indices:
                    out.pop(idx)

    for pair in list(active_pair.keys()):
        _emit_pair(pair)

    return out


def is_clifford_u3(theta: float, phi: float, lam: float, tol: float = 1e-6) -> bool:
    """Return True if a u3(theta, phi, lam) gate is a single-qubit Clifford up to phase."""
    # Exact check: U P U^\dagger must map X and Z to +/- {X, Y, Z}
    u = u3_matrix(theta, phi, lam)
    u_dag = u.conj().T
    paulis = (
        np.array([[0, 1], [1, 0]], dtype=np.complex128),
        np.array([[0, -1j], [1j, 0]], dtype=np.complex128),
        np.array([[1, 0], [0, -1]], dtype=np.complex128),
    )
    for p in (paulis[0], paulis[2]):
        conj = u @ p @ u_dag
        matched = False
        for target in paulis:
            tr = np.trace(conj @ target) * 0.5
            if abs(abs(tr) - 1.0) < tol and abs(tr.imag) < tol:
                matched = True
                break
        if not matched:
            return False
    return True


def detect_shared_otoc_structure(
    circuits: list[tuple[int, ParsedCircuit]],
) -> dict:
    r"""Inspect a problem's circuits to verify shared OTOC(2) echo structure.

    Checks whether every circuit `q` is structurally identical to a common
    sequence `W = U^\dagger X_b U` applied before and after `Z_q` (modulo
    commuting single-qubit gates on disjoint wires around the probe).
    """
    n = circuits[0][1].num_qubits
    c0 = circuits[0][1]
    z_positions_0 = [i for i, g in enumerate(c0.gates) if g.name == "z"]
    x_positions_0 = [(i, g.qubits[0]) for i, g in enumerate(c0.gates) if g.name == "x"]
    cz_edges = sorted(
        set(
            (min(g.qubits[0], g.qubits[1]), max(g.qubits[0], g.qubits[1]))
            for g in c0.gates
            if g.name == "cz"
        )
    )
    # Check non-Clifford count AFTER 1-qubit wire fusion (much sharper than raw u3 count!)
    fused_1q = fuse_1q_and_2q_blocks(c0.gates, n, fuse_2q=False)
    non_cliff_fused = 0
    non_cliff_angles: list[float] = []
    for op in fused_1q:
        if op.kind == "u1" and op.matrix is not None:
            # Check Clifford directly via Pauli conjugation
            u = op.matrix
            u_dag = u.conj().T
            paulis = (
                X_MAT,
                np.array([[0, -1j], [1j, 0]], dtype=np.complex128),
                Z_MAT,
            )
            is_c = True
            for p in (X_MAT, Z_MAT):
                conj = u @ p @ u_dag
                if not any(
                    abs(abs(np.trace(conj @ t) * 0.5) - 1.0) < 1e-6
                    and abs((np.trace(conj @ t) * 0.5).imag) < 1e-6
                    for t in paulis
                ):
                    is_c = False
                    break
            if not is_c:
                non_cliff_fused += 1
                # Compute min angle from nearest Clifford axis using trace distance to Z rotation
                # Check if diagonal (pure Rz up to global phase)
                if abs(u[0, 1]) < 1e-7 and abs(u[1, 0]) < 1e-7:
                    ang = abs(np.angle(u[1, 1] / u[0, 0]))
                    non_cliff_angles.append(float(min(ang, 2 * math.pi - ang)))

    # Check exact prefix/suffix equality across all circuits in the problem
    ref_no_z = [g for g in c0.gates if g.name != "z"]
    identical_ignoring_z = all(
        [g for g in c.gates if g.name != "z"] == ref_no_z for _, c in circuits
    )

    # Find exact common prefix length across ALL circuits
    common_prefix_len = min(len(c.gates) for _, c in circuits)
    for _, c in circuits[1:]:
        i = 0
        while i < common_prefix_len and c.gates[i] == c0.gates[i]:
            i += 1
        common_prefix_len = i

    # Check if every circuit has exactly one `z` gate and it acts on qubit `q`
    single_z_on_q = True
    for q_idx, c in circuits:
        zs = [g for g in c.gates if g.name == "z"]
        if len(zs) != 1 or zs[0].qubits != (q_idx,):
            single_z_on_q = False
            break

    return {
        "num_qubits": n,
        "num_circuits": len(circuits),
        "raw_gates_per_circuit": len(c0.gates),
        "cz_gates_per_circuit": sum(1 for g in c0.gates if g.name == "cz"),
        "fused_1q_ops": sum(1 for op in fused_1q if op.kind == "u1"),
        "fused_2q_total_ops": len(fuse_1q_and_2q_blocks(c0.gates, n, fuse_2q=True)),
        "butterfly_x_gates": x_positions_0,
        "probe_z_positions_c0": z_positions_0,
        "unique_cz_edges": len(cz_edges),
        "cz_edges": cz_edges,
        "identical_ignoring_z": identical_ignoring_z,
        "single_z_on_probe_qubit": single_z_on_q,
        "common_prefix_gates": common_prefix_len,
        "fused_non_clifford_1q_count": non_cliff_fused,
        "pure_rz_non_clifford_angles_sample": sorted(
            set(round(a, 6) for a in non_cliff_angles)
        )[:12],
    }
