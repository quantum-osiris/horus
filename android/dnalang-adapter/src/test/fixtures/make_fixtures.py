# SPDX-License-Identifier: Apache-2.0
"""Write the reference values that the Kotlin dna::}{::lang tests compare against.

    python make_fixtures.py DNALANG_CORE QUANTUM_IDE

Nothing here runs Kotlin. Expected values come from
  - dnalang-core at 65a5e5a: compiler output, error messages, LCIDs, its frozen golden files, and the 141 exact
    distributions of its research library;
  - quantum-ide lib/quantum/prospective-data.json: the 116 prospective circuits with their published digests;
  - the code below: matrix products and Kraus sums in numpy, and the closed-form kernel. It shares no code with the
    Kotlin simulators;
  - HORUS's Python simulator (src/horus/research/local_sim.py): the counts for one seed.
Needs numpy and rfc8785. Where rfc8785 is not installed, HORUS's own RFC 8785 writer stands in, and the golden LCIDs
(made with rfc8785 0.1.4) are what checks it.
"""
import cmath
import hashlib
import json
import math
import random
import sys
from pathlib import Path

import numpy as np

CORE, IDE = Path(sys.argv[1]), Path(sys.argv[2])
HORUS = Path(__file__).resolve().parents[5]
OUT = Path(__file__).resolve().parents[1] / "resources" / "dnalang"
sys.path[:0] = [str(HORUS / "src"), str(CORE)]

from horus.engine.bridge_receipts import jcs_dumps  # noqa: E402

try:
    import rfc8785
except ImportError:
    import types

    rfc8785 = types.ModuleType("rfc8785")
    rfc8785.dumps = jcs_dumps
    sys.modules["rfc8785"] = rfc8785

from dnalang import check, lower, parse  # noqa: E402
from dnalang.lcid import project_logical_organism  # noqa: E402
from horus.research import evidence, local_sim  # noqa: E402

PIN = "65a5e5a007220a8487790ec35a6f55fa21a47919"


def sha(x):
    return hashlib.sha256(x if isinstance(x, bytes) else x.encode()).hexdigest()


def write(name, value):
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).replace('},{"', '},\n{"')
    (OUT / name).write_text(text + "\n", encoding="utf-8")
    print(name, len(text))


# --- compiler -------------------------------------------------------------------------------------------------
def compiled(source):
    org = parse(source)
    d = check(org)
    assert d.ok(), d.errors
    c = lower(org)
    return c, {"dna": source, "warnings": d.warnings, "ir": c.sha256(), "qasm": sha(c.to_qasm3()), "depth": c.depth(),
               "lcid": sha(rfc8785.dumps(project_logical_organism(org)))}


def counts_digest(c, shots, seed):
    _, width, ops = evidence.read_operations(c.to_qasm3())
    return evidence.digest(local_sim.run(ops, width, shots, seed))


def library():
    rows = []
    for ref in json.loads((CORE / "research_library/evidence/ideal_results.json").read_text()):
        c, row = compiled((CORE / "research_library" / ref["path"]).read_text())
        # The library keys outcomes by qubit; records and QASM key them by classical bit.
        wires = {op.cbit: op.qubits[0] for op in c.ops if op.name == "measure"}
        dist = {}
        for key, p in ref["distribution"].items():
            q = key[::-1]
            dist["".join(q[wires[b]] for b in reversed(range(c.n_cbits)))] = float(f"{p:.13g}")
        assert len(dist) == len(ref["distribution"])
        rows.append({**row, "id": ref["path"], "probabilities": dist, "counts": counts_digest(c, 1000, 7)})
    return rows


def prospective():
    data = json.loads((IDE / "lib/quantum/prospective-data.json").read_text())
    assert data["compilerRevision"] == PIN and len(data["cases"]) == 116
    # Published digests, not recomputed ones: they were made elsewhere with the real rfc8785.
    return [{"id": c["id"], "dna": c["dna"], "ir": c["irSha256"], "lcid": c["lcid"], "qasm": sha(c["qasm"]), "depth": c["depth"],
             "source": c["sourceSha256"]} for c in data["cases"]]


DIAGNOSED = [
    "", "organism", "organism T {", "organism T { gene g() on q { h q }", "organism T { genome { g() @ [0]; } }",
    "lang dna 0.4;\norganism T { gene g() on q { h q; } genome { g() @ [0]; } }",
    "lang dna 0.5;\norganism T { gene g() on q { flip q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { toffoli q, q, q; } genome { g() @ [0]; } }",
    "organism T {\n  gene g() on q {\n    helix r;\n  }\n  genome { g() @ [0]; }\n}",
    "organism T { gene g() on a, b { bond a, a; } genome { g() @ [0, 1]; } }",
    "organism T { gene g() on a, b { bond a, b; } genome { g() @ [0, 0]; } }",
    "organism T { gene g() on a, b { bond a, b; } genome { g() @ [0]; } }",
    "organism T { gene g(x: angle) on q { rz(x) q; } genome { g() @ [0]; } }",
    "organism T { gene g(x: angle) on q { rz(x) q; } genome { g(1us) @ [0]; } }",
    "organism T { gene g(x: angle) on q { rz(y) q; } genome { g(1) @ [0]; } }",
    "organism T { gene g(x: duration) on q { wait(x) q; } genome { g(3) @ [0]; } }",
    "organism T { gene g() on q { wait(1) q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { wait(1us - 2us) q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { rz(1/0) q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { rz(1us) q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { rz q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { h(1) q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { rz(sin(1)) q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { echo(Z) q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { echo(X) q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { h q; } gene g() on q { x q; } genome { g() @ [0]; } }",
    "organism T { gene g() on q, q { h q; } genome { g() @ [0, 1]; } }",
    "organism T { gene g(a: angle, a: angle) on q { rz(a) q; } genome { g(1, 2) @ [0]; } }",
    "organism T { gene g(a: colour) on q { h q; } genome { g(1) @ [0]; } }",
    "organism T { gene g() on q { cleave q -> 3; } genome { g() @ [0]; } }",
    "organism T { gene g() on q { h q; } genome { g() @ [-1]; } }",
    "organism T { gene g() on q { h q; } genome { g() @ [0.5]; } }",
    "organism T { gene g() on q { h q; } }",
    "organism T { gene g() on q { h q; } genome { } }",
    "organism T { gene g() on q { h q; } genome { g() @ [0]; } } trailing",
    "organism T { gene g() on q { h q; } genome { g() @ [0]; } # hash\n}",
    "organism BellPhiPlus {\n  qubits 2\n  helix q0;\n  bond q0, q1;\n  cleave q0 -> c0;\n}",
]


def diagnostics():
    rows = []
    for source in DIAGNOSED:
        try:
            d = check(parse(source))
            rows.append({"dna": source, "errors": d.errors, "warnings": d.warnings})
        except Exception as e:  # noqa: BLE001 - the parser's own error classes
            assert type(e).__name__ in ("LexError", "ParseError"), (source, e)
            rows.append({"dna": source, "errors": [str(e)], "warnings": []})
    return rows


def golden():
    fixtures = CORE / "tests/fixtures"
    lcids = json.loads((fixtures / "lcid_golden.json").read_text())["lcids"]
    cases = json.loads((fixtures / "pcid_v1_golden.json").read_text())["cases"]
    sources = {name: (CORE / "examples" / name).read_text() for name in lcids}
    return {"sources": sources, "lcids": lcids, "pcid": cases}


# --- simulators -----------------------------------------------------------------------------------------------
I2, X = np.eye(2), np.array([[0, 1], [1, 0]], complex)
Y, Z = np.array([[0, -1j], [1j, 0]]), np.diag([1, -1]).astype(complex)
SWAP = np.eye(4)[[0, 2, 1, 3]].astype(complex)
CX = np.zeros((4, 4), complex)
for _i in range(4):  # local bit 0 is the control
    CX[_i ^ 2 if _i & 1 else _i, _i] = 1


def matrix(g, a):
    axes = {"rx": X, "ry": Y, "rz": Z}
    if g in axes:
        return math.cos(a / 2) * I2 - 1j * math.sin(a / 2) * axes[g]
    return {"x": X, "y": Y, "z": Z, "h": (X + Z) / math.sqrt(2), "s": np.diag([1, 1j]), "cx": CX, "swap": SWAP,
            "t": np.diag([1, cmath.exp(0.25j * math.pi)]), "sx": 0.5 * ((1 + 1j) * I2 + (1 - 1j) * X),
            "cz": np.diag([1, 1, 1, -1]).astype(complex),
            "rzz": np.diag([cmath.exp((-0.5j if i in (0, 3) else 0.5j) * (a or 0)) for i in range(4)])}[g]


def full(m, wires, n):
    out = np.zeros((2**n, 2**n), complex)
    for i in range(2**n):
        v = sum(((i >> q) & 1) << k for k, q in enumerate(wires))
        rest = i & ~sum(1 << q for q in wires)
        for o in range(2 ** len(wires)):
            out[rest | sum(((o >> k) & 1) << q for k, q in enumerate(wires)), i] += m[o, v]
    return out


def distribution(gates, n, width, p1=0.0, p2=0.0, flip=0.0):
    """Sum over measurement histories of unnormalised density matrices."""
    start = np.zeros((2**n, 2**n), complex)
    start[0, 0] = 1
    branches = {"0" * width: start}
    for g, wires, a, c in gates:
        if g == "barrier":
            continue
        if g == "measure":
            nxt = {}
            for bits, rho in branches.items():
                for v in (0, 1):
                    proj = np.diag([1.0 if (i >> wires[0]) & 1 == v else 0.0 for i in range(2**n)])
                    kept = proj @ rho @ proj
                    for read, p in ((v, 1 - flip), (1 - v, flip)):
                        if p > 0 and kept.trace().real > 1e-15:
                            key = bits[: width - 1 - c] + str(read) + bits[width - c:]
                            nxt[key] = nxt.get(key, 0) + p * kept
            branches = nxt
            continue
        u = full(matrix(g, a), wires, n)
        paulis = [I2, X, Y, Z]
        errors = [full(p, wires, n) for p in paulis[1:]] if len(wires) == 1 else [
            full(np.kron(paulis[j], paulis[i]), wires, n) for i in range(4) for j in range(4) if i or j]
        p = p1 if len(wires) == 1 else p2
        for bits, rho in branches.items():
            rho = u @ rho @ u.conj().T
            branches[bits] = rho if p == 0 else (1 - p) * rho + p / len(errors) * sum(e @ rho @ e.conj().T for e in errors)
    return {k: float(f"{r.trace().real:.13g}") for k, r in sorted(branches.items()) if r.trace().real > 1e-14}


def random_circuit(r, clifford, terminal):
    n, gates, width, done = r.randint(2, 4), [], 0, set()
    for _ in range(r.randint(6, 22)):
        q = r.randrange(n)
        w = r.random()
        if terminal and q in done:
            continue
        if w < 0.1 and width < 4 and not terminal:
            gates.append(("measure", [q], None, width))
            width += 1
        elif w < 0.45:
            gates.append((r.choice(["h", "x", "y", "z", "s", "sx"] + ([] if clifford else ["t"])), [q], None, None))
        elif w < 0.65:
            gates.append((r.choice(["rx", "ry", "rz"]), [q], r.randrange(-5, 6) * (math.pi / 2) if clifford else r.uniform(-7, 7), None))
        elif w < 0.69:
            gates.append(("barrier", [q], None, None))
        else:
            other = r.choice([x for x in range(n) if x != q])
            g = r.choice(["cx", "cz", "swap", "rzz"])
            angle = (r.randrange(-3, 4) * (math.pi / 2) if clifford else r.uniform(-4, 4)) if g == "rzz" else None
            gates.append((g, [q, other], angle, None))
    for q in range(n):
        gates.append(("measure", [q], None, width))
        width += 1
    lines = ["OPENQASM 3.0;", 'include "stdgates.inc";', f"qubit[{n}] q;", f"bit[{width}] c;"]
    for g, wires, a, c in gates:
        qs = ", ".join(f"q[{q}]" for q in wires)
        lines.append(f"c[{c}] = measure {qs};" if g == "measure" else f"{g}{'' if a is None else f'({a!r})'} {qs};")
    return n, gates, width, "\n".join(lines) + "\n"


def random_runs():
    r, rows = random.Random(20261227), []
    for k in range(80):
        n, gates, width, qasm = random_circuit(r, k % 2 == 0, False)
        seed = r.randrange(2**53)
        _, _, ops = evidence.read_operations(qasm)
        rows.append({"qasm": qasm, "clifford": k % 2 == 0, "seed": str(seed), "probabilities": distribution(gates, n, width),
                     "counts": evidence.digest(local_sim.run(ops, width, 500, seed))})
    return rows


def noisy_runs():
    r, rows = random.Random(116), []
    for _ in range(30):
        n, gates, width, qasm = random_circuit(r, False, True)
        noise = [r.choice(["0", "0.01", "0.3", "0.75"]), r.choice(["0.02", "0.5", "0.9375"]), r.choice(["0", "0.03", "0.5"])]
        rows.append({"qasm": qasm, "noise": noise, "probabilities": distribution(gates, n, width, *map(float, noise))})
    return rows


def kernels():
    """|<phi(y)|phi(x)>|^2 from the phase polynomial, without building a circuit, checked against dnalang-core's own."""
    from dnalang.qkernel.feature_maps import feature_map
    from dnalang.qkernel.kernels import fidelity_kernel
    from dnalang.qkernel.statevector import simulate

    def state(v, reps):
        n = len(v)
        had = np.ones((1, 1))
        for _ in range(n):
            had = np.kron(had, np.array([[1, 1], [1, -1]]) / math.sqrt(2))
        phase = []
        for i in range(2**n):
            b = [(i >> q) & 1 for q in range(n)]
            t = sum(2 * v[q] * b[q] for q in range(n))
            t += sum(2 * (math.pi - v[p]) * (math.pi - v[q]) * (b[p] ^ b[q]) for p, q in zip(range(n), range(1, n)))
            phase.append(cmath.exp(1j * t))
        psi = np.zeros(2**n, complex)
        psi[0] = 1
        for _ in range(reps):
            psi = np.array(phase) * (had @ psi)
        return psi

    r, rows = random.Random(5), []
    for n in (1, 2, 2, 3, 4):
        for reps in (1, 2):
            x = [round(r.uniform(-3, 3), 3) for _ in range(n)]
            y = [round(r.uniform(-3, 3), 3) for _ in range(n)]
            k = float(abs(np.vdot(state(y, reps), state(x, reps))) ** 2)
            t = feature_map("zz", n, reps)
            assert abs(k - fidelity_kernel(simulate(t, np.array([y])), simulate(t, np.array([x])))[0, 0]) < 1e-12
            rows.append({"x": x, "y": y, "reps": reps, "kernel": k})
    return rows


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    write("library.json", library())
    write("prospective.json", prospective())
    write("diagnostics.json", diagnostics())
    write("golden.json", golden())
    write("random_runs.json", random_runs())
    write("noisy_runs.json", noisy_runs())
    write("kernels.json", kernels())
