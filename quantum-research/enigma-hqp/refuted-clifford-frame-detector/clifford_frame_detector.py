#!/usr/bin/env python3
"""Clifford-frame mirror detector for Hardening Quantum Proof circuits.

An independent detector for the hidden mirror block ``U . Pi_tau . U^dag``, using
the algebra of the single-qubit gates instead of CZ geometry.

Why this works
--------------
Inside a mirror block the second half is the dagger of the first, so every
single-qubit gate has a partner that is its inverse, up to a global phase and up
to the Pauli byproducts that Z-folding pushes around. For a gate
``U(theta, phi, lam)`` the quantity ``|cos(theta/2)| = |A[0,0]|`` is invariant
under all three of those: global phase, dagger (complex conjugation), and
conjugation by any Pauli (X and Z swap or sign the entries without changing the
magnitudes). So it is a byproduct-proof fingerprint of a gate's partner.

Random circuits give every gate a distinct fingerprint, so a fingerprint
collision between two positions is evidence of a mirror pair, not coincidence.
Each matched pair (p, p') votes for a block centre (p + p') / 2 and for the wire
map tau: wire(p) -> wire(p'). The true block shows up as a sharp spike in the
centre histogram; tau is then read off the votes at that centre.

This shares no signal with the published SWAP-network detector, which searches
for wire pairs carrying three CZs inside a bounded span. A circuit that hides its
SWAP decomposition still cannot hide that its gates come in inverse pairs.

Usage:
    python3 -I clifford_frame_detector.py <circuit.qasm> [--top N] [--json out.json]
"""
from __future__ import annotations

import argparse
import ast
import json
import math
import operator
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv, ast.Pow: operator.pow}
_RE_QREG = re.compile(r"^\s*qreg\s+\w+\[(\d+)\]")
_RE_U = re.compile(r"^\s*u\(([^)]*)\)\s+\w+\[(\d+)\]\s*;")
_RE_CZ = re.compile(r"^\s*cz\s+\w+\[(\d+)\]\s*,\s*\w+\[(\d+)\]\s*;")

# Fingerprints are quantised to this many decimals before bucketing. Tight
# enough that unrelated random angles never collide, loose enough to survive the
# float round-trip through QASM text.
FINGERPRINT_DECIMALS = 9
# |tr(A @ B)| == 2 exactly when B is A^dag up to a global phase.
DAGGER_TOL = 1e-6


def _angle(text: str) -> float:
    """Evaluate a QASM angle expression without executing the file."""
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
    """The OpenQASM / Qiskit U(theta, phi, lambda) gate as a 2x2 matrix."""
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return np.array([
        [c, -np.exp(1j * lam) * s],
        [np.exp(1j * phi) * s, np.exp(1j * (phi + lam)) * c],
    ], dtype=complex)


def parse_qasm(path: Path):
    """-> (n_qubits, [(kind, wires, params), ...]) for the u/cz subset."""
    n, gates = None, []
    for line in path.read_text(encoding="utf-8").splitlines():
        if (m := _RE_QREG.match(line)):
            n = int(m.group(1))
            continue
        if (m := _RE_U.match(line)):
            params = tuple(_angle(x) for x in m.group(1).split(","))
            gates.append(("u", (int(m.group(2)),), params))
            continue
        if (m := _RE_CZ.match(line)):
            gates.append(("cz", (int(m.group(1)), int(m.group(2))), None))
    if n is None:
        raise ValueError(f"no qreg declaration in {path}")
    return n, gates


def fingerprint(params) -> float:
    """Byproduct-proof fingerprint of a single-qubit gate: |cos(theta/2)|."""
    return round(abs(math.cos(params[0] / 2)), FINGERPRINT_DECIMALS)


def is_dagger_pair(a: np.ndarray, b: np.ndarray) -> bool:
    """True when b == a^dag up to a global phase (phase-invariant test)."""
    return abs(abs(np.trace(a @ b)) - 2.0) < DAGGER_TOL


def detect(n: int, gates, centre_bin: int = 1, min_votes: int = 8):
    """Find mirror-block centres by fingerprint pairing.

    Returns a list of candidate dicts, best first.
    """
    buckets: dict[float, list[int]] = defaultdict(list)
    for i, (kind, _w, params) in enumerate(gates):
        if kind == "u":
            buckets[fingerprint(params)].append(i)

    mats: dict[int, np.ndarray] = {}

    def mat(i: int) -> np.ndarray:
        if i not in mats:
            mats[i] = u_matrix(*gates[i][2])
        return mats[i]

    # Every fingerprint collision is a candidate mirror pair.
    centre_votes: Counter[int] = Counter()
    centre_pairs: dict[int, list[tuple[int, int]]] = defaultdict(list)
    collisions = 0
    for fp, idx in buckets.items():
        if len(idx) < 2:
            continue
        for a_i in range(len(idx)):
            for b_i in range(a_i + 1, len(idx)):
                p, q = idx[a_i], idx[b_i]
                collisions += 1
                centre = ((p + q) // 2 // centre_bin) * centre_bin
                centre_votes[centre] += 1
                centre_pairs[centre].append((p, q))

    results = []
    for centre, votes in centre_votes.most_common(40):
        if votes < min_votes:
            continue
        pairs = centre_pairs[centre]
        strict = [(p, q) for p, q in pairs if is_dagger_pair(mat(p), mat(q))]

        # tau votes: wire(p) -> wire(q), counted symmetrically.
        wire_votes: dict[int, Counter[int]] = defaultdict(Counter)
        for p, q in pairs:
            wp, wq = gates[p][1][0], gates[q][1][0]
            wire_votes[wp][wq] += 1
            wire_votes[wq][wp] += 1

        tau: dict[int, int] = {}
        for w, counts in wire_votes.items():
            tau[w] = counts.most_common(1)[0][0]

        mutual = {w: t for w, t in tau.items() if tau.get(t) == w}
        fixed_points = sorted(w for w, t in mutual.items() if w == t)
        involution = sorted(w for w, t in mutual.items() if w != t)
        span = (min(min(p, q) for p, q in pairs), max(max(p, q) for p, q in pairs))

        results.append({
            "centre": centre,
            "pairs": votes,
            "strict_dagger_pairs": len(strict),
            "span": span,
            "wires_seen": len(wire_votes),
            "tau_mutual_wires": len(mutual),
            "tau_involution_wires": len(involution),
            "tau_fixed_points": len(fixed_points),
            "cover": round(len(involution) / n, 4),
            "fixed_point_free_involution": bool(involution) and not fixed_points
            and len(involution) == len(mutual),
            "tau": {str(w): t for w, t in sorted(mutual.items())},
        })

    results.sort(key=lambda r: (-r["pairs"], r["centre"]))
    return results, {"u_gates": sum(1 for g in gates if g[0] == "u"),
                     "cz_gates": sum(1 for g in gates if g[0] == "cz"),
                     "total_gates": len(gates),
                     "fingerprint_collisions": collisions,
                     "distinct_fingerprints": len(buckets)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("qasm")
    ap.add_argument("--top", type=int, default=5)
    ap.add_argument("--centre-bin", type=int, default=1)
    ap.add_argument("--json")
    args = ap.parse_args()

    n, gates = parse_qasm(Path(args.qasm))
    results, stats = detect(n, gates, centre_bin=args.centre_bin)

    print(f"circuit         : {Path(args.qasm).name}")
    print(f"qubits          : {n}")
    print(f"gates           : {stats['total_gates']} "
          f"({stats['u_gates']} u, {stats['cz_gates']} cz)")
    print(f"fingerprints    : {stats['distinct_fingerprints']} distinct, "
          f"{stats['fingerprint_collisions']} collisions")
    print()
    for r in results[:args.top]:
        print(f"centre {r['centre']:>5}  pairs {r['pairs']:>4}  "
              f"strict-dagger {r['strict_dagger_pairs']:>4}  "
              f"span {r['span'][0]}-{r['span'][1]}  "
              f"tau: {r['tau_involution_wires']}/{n} wires "
              f"(cover {r['cover']}, fixed pts {r['tau_fixed_points']}), "
              f"fpf-involution {r['fixed_point_free_involution']}")
    if args.json:
        Path(args.json).write_text(json.dumps(
            {"qasm": args.qasm, "n": n, "stats": stats, "candidates": results}, indent=2))
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
