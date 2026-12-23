#!/usr/bin/env python3
"""Labelled generator for difficulty-4-equivalent Hardening Quantum Proof circuits.

Produces u/cz OpenQASM 2 circuits built the way the published level-4 solver says
real ones are built, but with every label kept: the peak bitstring, each mirror
block's centre and its involution tau, and where the inserted CZ couples sit.

Construction
------------
Total circuit, in time order:

    [mirror block A] [peaked core] [mirror block B]      then CZ couples inserted

**Peaked core.** A shallow u/cz circuit whose single-qubit angles are drawn
concentrated near zero, so amplitude stays near one basis state. With few CZs the
interaction graph splits into small connected components, the state factorises
over them, and the exact output distribution is computed component by component.
The peak is therefore *measured, not planted*: the label is the true argmax, and
the top1/top2 ratio is exact.

**Mirror block.** For a fixed-point-free involution tau we want the block to
equal the wire permutation Pi_tau. Writing the block in time order as
``G1 = U``, ``G2 = SWAP network for tau``, ``G3``, the operator is G3 . G2 . G1,
so choosing ``G3 = Pi_tau U^dag Pi_tau`` gives

    Pi_tau U^dag Pi_tau . Pi_tau . U  =  Pi_tau U^dag U  =  Pi_tau

exactly. In gates, G3 is U reversed and daggered with every wire w relabelled to
tau(w) -- the "relabelled mirror" of ``pauli.py``. The SWAP network uses
SWAP = CX CX CX = three CZs on one wire pair with Hadamards between, which is
exactly the signature the published geometric detector hunts for.

**Detuning.** G3's angles are then perturbed by a small random delta, so the
block is Pi_tau times a residual D rather than Pi_tau exactly. This is what makes
gate-level and Clifford-frame matching fail on real circuits (see
``../refuted-clifford-frame-detector/``), so a generator without it would be
easier than the real thing in precisely the way that matters.

**CZ couples.** Pairs of CZs on one wire pair that would cancel, separated by
detuned single-qubit gates so the cancellation is inexact.

Because |0...0> is fixed by any permutation, block A contributes nothing to the
output and block B permutes the core's peak. The recorded answer is therefore
tau_B applied to the core peak -- the same remapping the real solver does through
its ``Pinv`` chain.

Usage:
    python3 hqp_gen.py --n 52 --seed 1 --out circuits/gen_n52_s1
    python3 hqp_gen.py --n 20 --seed 1 --out /tmp/small --exact-check
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np

# A gate is ("u", (q,), (theta, phi, lam)) or ("cz", (a, b), None).
Gate = tuple

H_PARAMS = (math.pi / 2, 0.0, math.pi)


# --------------------------------------------------------------------------
# gate helpers
# --------------------------------------------------------------------------

def u_matrix(theta: float, phi: float, lam: float) -> np.ndarray:
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return np.array([[c, -np.exp(1j * lam) * s],
                     [np.exp(1j * phi) * s, np.exp(1j * (phi + lam)) * c]], dtype=complex)


def dagger(gate: Gate) -> Gate:
    """Inverse of a single gate. U(t, p, l)^dag = U(-t, -l, -p); cz is self-inverse."""
    kind, wires, params = gate
    if kind == "cz":
        return gate
    theta, phi, lam = params
    return ("u", wires, (-theta, -lam, -phi))


def relabel(gate: Gate, tau: dict[int, int]) -> Gate:
    kind, wires, params = gate
    return (kind, tuple(tau[w] for w in wires), params)


def detune(gate: Gate, rng: np.random.Generator, eps: float) -> Gate:
    """Perturb a single-qubit gate's angles so an exact match cannot be found."""
    kind, wires, params = gate
    if kind == "cz" or eps <= 0:
        return gate
    return ("u", wires, tuple(float(p + rng.normal(0.0, eps)) for p in params))


def swap_network(tau: dict[int, int]) -> list[Gate]:
    """Gates implementing the wire permutation Pi_tau for an involution tau.

    Each transposition becomes SWAP = CX(a,b) CX(b,a) CX(a,b), expanded with
    CX(a,b) = H(b) CZ(a,b) H(b): three CZs on the pair (a, b).
    """
    gates: list[Gate] = []
    for a, b in sorted({tuple(sorted((w, t))) for w, t in tau.items() if w != t}):
        for ctrl, targ in ((a, b), (b, a), (a, b)):
            gates.append(("u", (targ,), H_PARAMS))
            gates.append(("cz", (ctrl, targ), None))
            gates.append(("u", (targ,), H_PARAMS))
    return gates


def random_involution(n: int, rng: np.random.Generator) -> dict[int, int]:
    """A random fixed-point-free involution on n wires (n even)."""
    if n % 2:
        raise ValueError("a fixed-point-free involution needs an even wire count")
    order = list(rng.permutation(n))
    tau: dict[int, int] = {}
    for i in range(0, n, 2):
        a, b = int(order[i]), int(order[i + 1])
        tau[a], tau[b] = b, a
    return tau


# --------------------------------------------------------------------------
# the peaked core
# --------------------------------------------------------------------------

def partition(n: int, max_cluster: int, rng: np.random.Generator) -> list[list[int]]:
    """Split the wires into clusters of at most max_cluster, in random order."""
    order = [int(x) for x in rng.permutation(n)]
    k = math.ceil(n / max_cluster)
    size = math.ceil(n / k)
    return [sorted(order[i:i + size]) for i in range(0, n, size)]


def build_core(n: int, n_cz: int, rng: np.random.Generator,
               concentration: float = 0.45,
               clusters: list[list[int]] | None = None) -> list[Gate]:
    """A shallow u/cz circuit whose amplitude concentrates on one basis state.

    Angles are drawn narrow (|N(0, concentration)| for theta) so each qubit stays
    near |0> or is tilted only slightly, which is what makes the output peaked.

    When ``clusters`` is given, every CZ stays inside one cluster. That keeps the
    output state a product over clusters, which is what lets ``exact_peak``
    compute the true peak at n = 52 instead of needing 2**52 amplitudes. It is a
    real limitation of this generator: the core is less entangling across the full
    register than a trained production core, so a cluster must be kept wide enough
    (<= 24 qubits is simulable) for the readout stage to be non-trivial.
    """
    gates: list[Gate] = []

    def tilt(q: int) -> Gate:
        return ("u", (q,), (abs(float(rng.normal(0, concentration))),
                            float(rng.uniform(-math.pi, math.pi)),
                            float(rng.uniform(-math.pi, math.pi))))

    for q in range(n):
        gates.append(tilt(q))
    for _ in range(n_cz):
        pool = [int(x) for x in rng.choice(clusters[int(rng.integers(len(clusters)))], size=2,
                                           replace=False)] if clusters else \
               [int(x) for x in rng.choice(n, size=2, replace=False)]
        a, b = pool
        gates.append(("cz", (a, b), None))
        for q in (a, b):
            gates.append(tilt(q))
    return gates


def _components(n: int, gates: list[Gate]) -> list[list[int]]:
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for kind, wires, _ in gates:
        if kind == "cz":
            ra, rb = find(wires[0]), find(wires[1])
            if ra != rb:
                parent[ra] = rb
    groups: dict[int, list[int]] = {}
    for q in range(n):
        groups.setdefault(find(q), []).append(q)
    return [sorted(v) for v in groups.values()]


def exact_peak(n: int, gates: list[Gate]) -> tuple[str, float, float]:
    """Exact (peak bitstring, top1 probability, top1/top2 ratio) of a factorising circuit.

    Valid only when no CZ crosses a component boundary, which holds for the core.
    Bit order is qubit 0 leftmost, matching the challenge's ``answer_q0_left``.
    """
    bits = ["0"] * n
    top1_total, ratios = 1.0, []
    for comp in _components(n, gates):
        idx = {q: i for i, q in enumerate(comp)}
        k = len(comp)
        state = np.zeros(2 ** k, dtype=complex)
        state[0] = 1.0
        for kind, wires, params in gates:
            if wires[0] not in idx:
                continue
            state = state.reshape([2] * k)
            if kind == "u":
                state = np.tensordot(u_matrix(*params), state, axes=([1], [idx[wires[0]]]))
                state = np.moveaxis(state, 0, idx[wires[0]])
            else:
                phase = np.ones((2, 2), dtype=complex)
                phase[1, 1] = -1.0
                state = np.moveaxis(state, [idx[wires[0]], idx[wires[1]]], [0, 1])
                state = state * phase.reshape(2, 2, *([1] * (k - 2)))
                state = np.moveaxis(state, [0, 1], [idx[wires[0]], idx[wires[1]]])
            state = state.reshape(-1)
        probs = np.abs(state) ** 2
        order = np.argsort(probs)[::-1]
        best, second = int(order[0]), int(order[1]) if len(order) > 1 else int(order[0])
        top1_total *= float(probs[best])
        if probs[second] > 0:
            ratios.append(float(probs[best] / probs[second]))
        for i, q in enumerate(comp):
            bits[q] = str((best >> (k - 1 - i)) & 1)
    return "".join(bits), top1_total, (min(ratios) if ratios else float("inf"))


# --------------------------------------------------------------------------
# obfuscation
# --------------------------------------------------------------------------

def mirror_block(n: int, n_cz: int, tau: dict[int, int], rng: np.random.Generator,
                 detune_eps: float) -> list[Gate]:
    """Gates for one block equal to Pi_tau times a small residual."""
    inner = build_core(n, n_cz, rng, concentration=1.4)      # a generic random U
    forward = list(inner)
    back = [detune(relabel(dagger(g), tau), rng, detune_eps) for g in reversed(inner)]
    return forward + swap_network(tau) + back


def insert_couples(gates: list[Gate], n: int, n_couples: int,
                   rng: np.random.Generator, detune_eps: float) -> tuple[list[Gate], list[int]]:
    """Insert cancellable CZ pairs with detuned gates between them.

    Each couple is cz(a,b) ... cz(a,b) with a few perturbed single-qubit gates in
    between, so it is near-identity but not exactly so.
    """
    out = list(gates)
    positions: list[int] = []
    for _ in range(n_couples):
        at = int(rng.integers(0, len(out)))
        a, b = (int(x) for x in rng.choice(n, size=2, replace=False))
        filler = [("u", (int(rng.choice((a, b))),),
                   tuple(float(rng.normal(0, detune_eps)) for _ in range(3)))
                  for _ in range(int(rng.integers(1, 4)))]
        couple = [("cz", (a, b), None), *filler, ("cz", (a, b), None)]
        out[at:at] = couple
        positions.append(at)
    return out, positions


# --------------------------------------------------------------------------
# assembly
# --------------------------------------------------------------------------

def to_qasm(n: int, gates: list[Gate]) -> str:
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', f"qreg q[{n}];"]
    for kind, wires, params in gates:
        if kind == "u":
            lines.append(f"u({params[0]:.17g},{params[1]:.17g},{params[2]:.17g}) q[{wires[0]}];")
        else:
            lines.append(f"cz q[{wires[0]}],q[{wires[1]}];")
    return "\n".join(lines) + "\n"


def generate(n: int = 52, seed: int = 0, core_cz: int = 97, block_cz: int = 289,
             n_couples: int = 213, detune_eps: float = 3e-3,
             max_cluster: int = 18, concentration: float = 0.12) -> tuple[str, dict]:
    rng = np.random.default_rng(seed)

    clusters = partition(n, max_cluster, rng)
    # Narrow tilts hold the peak wherever the core starts, so without this layer
    # every circuit would answer all-zeros: a solver could cheat, and the tau_B
    # remapping would be untested because permuting |0...0> changes nothing.
    # Block A fixes |0...0>, so the core starts from |mask>.
    mask = [int(b) for b in rng.integers(0, 2, size=n)]
    x_layer: list[Gate] = [("u", (q,), (math.pi, 0.0, math.pi))
                           for q in range(n) if mask[q]]
    core = x_layer + build_core(n, core_cz, rng, concentration=concentration,
                                clusters=clusters)
    core_peak, core_p1, core_ratio = exact_peak(n, core)

    tau_a, tau_b = random_involution(n, rng), random_involution(n, rng)
    block_a = mirror_block(n, block_cz, tau_a, rng, detune_eps)
    block_b = mirror_block(n, block_cz, tau_b, rng, detune_eps)

    # Pi_A fixes |0...0>; the core peaks at core_peak; Pi_B then permutes it.
    answer = ["0"] * n
    for w in range(n):
        answer[tau_b[w]] = core_peak[w]
    answer_str = "".join(answer)

    body = block_a + core + block_b
    centre_a = len(block_a) // 2
    centre_b = len(block_a) + len(core) + len(block_b) // 2
    spans = {"block_a": [0, len(block_a) - 1],
             "block_b": [len(block_a) + len(core), len(body) - 1]}

    gates, couple_positions = insert_couples(body, n, n_couples, rng, detune_eps)

    # Detuning perturbs the state by roughly the L2 sum of the angle shifts; the
    # peak survives while that stays well under the top1/top2 gap.
    detuned_gates = sum(1 for g in block_a + block_b if g[0] == "u") // 2 + 3 * n_couples
    perturbation = float(math.sqrt(detuned_gates) * detune_eps)

    labels = {
        "schema": "horus.hqp.generated_circuit.v1",
        "n_qubits": n,
        "seed": seed,
        "answer_q0_left": answer_str,
        "core_peak_q0_left": core_peak,
        "core_x_mask": "".join(str(b) for b in mask),
        "core_top1_probability": core_p1,
        "core_top1_top2_ratio": core_ratio,
        "core_clusters": clusters,
        "max_cluster": max_cluster,
        "detune_eps": detune_eps,
        "concentration": concentration,
        "estimated_state_perturbation": perturbation,
        "mirror_blocks": [
            {"name": "block_a", "centre_pre_couples": centre_a,
             "span_pre_couples": spans["block_a"],
             "tau": {str(k): v for k, v in sorted(tau_a.items())}},
            {"name": "block_b", "centre_pre_couples": centre_b,
             "span_pre_couples": spans["block_b"],
             "tau": {str(k): v for k, v in sorted(tau_b.items())}},
        ],
        "couple_positions_pre_insert": couple_positions,
        "counts": {"total_gates": len(gates),
                   "u": sum(1 for g in gates if g[0] == "u"),
                   "cz": sum(1 for g in gates if g[0] == "cz"),
                   "core_cz": core_cz, "block_cz_each": block_cz,
                   "couples": n_couples},
        "note": ("Centres and spans index the gate list BEFORE couple insertion. "
                 "Couples shift later indices; couple_positions_pre_insert records "
                 "each insertion point in the list as it stood at that step."),
    }
    return to_qasm(n, gates), labels


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=52)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--core-cz", type=int, default=97)
    ap.add_argument("--block-cz", type=int, default=289)
    ap.add_argument("--couples", type=int, default=213)
    ap.add_argument("--detune-eps", type=float, default=3e-3)
    ap.add_argument("--concentration", type=float, default=0.12,
                    help="width of the core tilt angles; smaller gives a sharper peak")
    ap.add_argument("--max-cluster", type=int, default=18,
                    help="widest core cluster; caps entanglement so the peak stays exactly computable")
    ap.add_argument("--out", required=True, help="output path prefix (.qasm and _meta.json)")
    ap.add_argument("--exact-check", action="store_true",
                    help="simulate the whole circuit exactly and confirm the label (small n only)")
    args = ap.parse_args()

    qasm, labels = generate(args.n, args.seed, args.core_cz, args.block_cz,
                            args.couples, args.detune_eps, args.max_cluster,
                            args.concentration)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".qasm").write_text(qasm)

    if args.exact_check:
        if args.n > 24:
            raise SystemExit("--exact-check needs n <= 24")
        from verify_generated import exact_argmax  # noqa: PLC0415
        got, ratio = exact_argmax(args.n, qasm)
        labels["exact_check"] = {"argmax_q0_left": got, "ratio": ratio,
                                 "matches_label": got == labels["answer_q0_left"]}
        print(f"exact check: label {labels['answer_q0_left']} vs argmax {got} "
              f"-> {'MATCH' if got == labels['answer_q0_left'] else 'MISMATCH'} (ratio {ratio:.3f})")

    out.with_name(out.name + "_meta.json").write_text(json.dumps(labels, indent=2))
    c = labels["counts"]
    print(f"wrote {out.with_suffix('.qasm')}  n={args.n} gates={c['total_gates']} "
          f"(u {c['u']}, cz {c['cz']})")
    print(f"answer={labels['answer_q0_left']}")
    print(f"core top1={labels['core_top1_probability']:.4g} "
          f"ratio={labels['core_top1_top2_ratio']:.3g} "
          f"perturbation~{labels['estimated_state_perturbation']:.4g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
