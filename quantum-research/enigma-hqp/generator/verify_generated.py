#!/usr/bin/env python3
"""Exact whole-circuit check for generated HQP circuits (small n only).

Simulates the emitted QASM as a full statevector and compares it with the label
file. Schema v3 labels are exact: the argmax must equal the label and the top-1
and top-2 probabilities must agree with the recorded ones to machine precision.
Schema v1 and v2 labels are predictions about the full circuit (v2 certified by a
bound), so for them the check is the argmax and the ratio.

Used as the small-n rung of the validation ladder: confirm the construction is
sound at n <= 24, then trust it at n = 52 where only the challenge solver can
read the peak.

Usage:
    python3 verify_generated.py <circuit.qasm> <circuit_meta.json>
"""
from __future__ import annotations

import ast
import json
import math
import operator
import re
import sys
from pathlib import Path

import numpy as np

_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv, ast.Pow: operator.pow}
_RE_QREG = re.compile(r"^\s*qreg\s+\w+\[(\d+)\]", re.MULTILINE)
_RE_U = re.compile(r"^\s*u\(([^)]*)\)\s+\w+\[(\d+)\]\s*;")
_RE_CZ = re.compile(r"^\s*cz\s+\w+\[(\d+)\]\s*,\s*\w+\[(\d+)\]\s*;")


def _angle(text: str) -> float:
    def walk(node):
        if isinstance(node, ast.Expression):
            return walk(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in ("pi", "PI"):
            return math.pi
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            v = walk(node.operand)
            return v if isinstance(node.op, ast.UAdd) else -v
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            return _BINOPS[type(node.op)](walk(node.left), walk(node.right))
        raise ValueError(f"unsupported angle expression: {text!r}")
    return walk(ast.parse(text.strip(), mode="eval"))


def u_matrix(theta: float, phi: float, lam: float) -> np.ndarray:
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return np.array([[c, -np.exp(1j * lam) * s],
                     [np.exp(1j * phi) * s, np.exp(1j * (phi + lam)) * c]], dtype=complex)


def exact_probabilities(n: int, qasm_text: str) -> np.ndarray:
    """Full statevector simulation -> output probabilities (index bit n-1-q is qubit q)."""
    state = np.zeros(2 ** n, dtype=complex)
    state[0] = 1.0
    cz_phase = np.ones((2, 2), dtype=complex)
    cz_phase[1, 1] = -1.0

    for line in qasm_text.splitlines():
        if (m := _RE_U.match(line)):
            q = int(m.group(2))
            mat = u_matrix(*(_angle(x) for x in m.group(1).split(",")))
            state = state.reshape([2] * n)
            state = np.moveaxis(np.tensordot(mat, state, axes=([1], [q])), 0, q)
            state = state.reshape(-1)
        elif (m := _RE_CZ.match(line)):
            a, b = int(m.group(1)), int(m.group(2))
            state = state.reshape([2] * n)
            state = np.moveaxis(state, [a, b], [0, 1])
            state = state * cz_phase.reshape(2, 2, *([1] * (n - 2)))
            state = np.moveaxis(state, [0, 1], [a, b])
            state = state.reshape(-1)

    return np.abs(state) ** 2


def exact_top2(n: int, qasm_text: str) -> tuple[str, float, float]:
    """(argmax bitstring with qubit 0 leftmost, top-1 probability, top-2 probability)."""
    probs = exact_probabilities(n, qasm_text)
    order = np.argsort(probs)[::-1]
    return format(int(order[0]), f"0{n}b"), float(probs[order[0]]), float(probs[order[1]])


def exact_argmax(n: int, qasm_text: str) -> tuple[str, float]:
    """(argmax bitstring with qubit 0 leftmost, top1/top2)."""
    got, p1, p2 = exact_top2(n, qasm_text)
    return got, (p1 / p2 if p2 > 0 else float("inf"))


def main() -> int:
    qasm_path, meta_path = Path(sys.argv[1]), Path(sys.argv[2])
    meta = json.loads(meta_path.read_text())
    n = meta["n_qubits"]
    text = qasm_path.read_text()
    m = _RE_QREG.search(text)
    assert m and int(m.group(1)) == n, "qreg size disagrees with the label file"
    if n > 24:
        print(f"n={n} is too large for exact simulation (2^{n} amplitudes)")
        return 2

    got, p1, p2 = exact_top2(n, text)
    ratio = p1 / p2 if p2 > 0 else float("inf")
    want = meta["answer_q0_left"]
    ok = got == want
    print(f"circuit            : {qasm_path.name}  (n={n}, {meta['counts']['total_gates']} gates)")
    print(f"label              : {want}")
    print(f"exact argmax       : {got}")
    print(f"hamming            : {sum(a != b for a, b in zip(got, want))}")
    if meta.get("schema", "").endswith(".v3"):    # schema v3: exact labels
        w1, w2 = meta["exact_top1_probability"], meta["exact_top2_probability"]
        d1, d2 = abs(p1 - w1), abs(p2 - w2)
        print(f"top-1 probability  : {p1!r}  (label {w1!r}, |diff| {d1:.3e}, rel {d1 / w1:.3e})")
        print(f"top-2 probability  : {p2!r}  (label {w2!r}, |diff| {d2:.3e}, rel {d2 / w2:.3e})")
        print(f"top1/top2          : {ratio:.6f}   (label {meta['exact_top1_top2_ratio']:.6f})")
        tol = 1e-9
        ok = ok and d1 <= tol * max(1.0, w1) and d2 <= tol * max(1.0, w2)
        print(f"agreement          : |dp1|, |dp2| <= {tol:g} -> {'yes' if ok else 'NO'}")
    elif "ideal_top1_top2_ratio" in meta:          # schema v2
        cert = meta["certificate"]
        print(f"full-circuit ratio : {ratio:.4f}   (ideal-circuit label ratio "
              f"{meta['ideal_top1_top2_ratio']:.4f})")
        rel = "<" if cert["certified"] else ">="
        print(f"certificate        : eta {cert['eta']:.4g} {rel} bound {cert['bound']:.4g} -> "
              f"{'certified' if cert['certified'] else 'NOT certified'}")
    else:                                         # schema v1
        print(f"full-circuit ratio : {ratio:.4f}   (core-only label ratio "
              f"{meta['core_top1_top2_ratio']:.4f})")
        print(f"perturbation est.  : {meta['estimated_state_perturbation']:.4g}")
    print("VERDICT: " + ("LABEL CORRECT" if ok else "LABEL WRONG"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
