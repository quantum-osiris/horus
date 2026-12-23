#!/usr/bin/env python3
"""Labelled generator for Hardening Quantum Proof circuits, v3: trained cluster core and
exact junction masking.

Produces u/cz OpenQASM 2 circuits built the way the published level-4 solver
(qbittensor-labs/hqp-solutions, solutions/level-4) documents real ones, with every
label kept: the peak bitstring, each mirror block's centre, its involution tau,
which gates are inserted couples, and a provenance tag for every gate.

Construction, in time order
---------------------------

    [X prep] [mirror block A] [trained core] [mirror block B]
    then: fuse 1q runs, X frames, Rz gauge sweeps, CZ couples

The wires are split into ``n_clusters`` equal clusters C_k (4 x 13 at n = 52).

**Mirror block.** For a fixed-point-free involution tau, the block's first half is
``G1 = U_outer U_inner``: in time order, a u layer and ``inner_cz`` CZs that each stay
inside one cluster's wires (tau(C_k) for block A, C_k for block B), then ``outer_cz``
CZs on random wire pairs (all-to-all). A SWAP network for tau follows, then the second
half, with every wire relabelled by tau::

    G3 = U_outer^dag, then the masking sites M, then U_inner^dag

U_outer^dag U_outer cancels exactly, so the block equals Pi_tau (U_inner^dag M U_inner):
a product over clusters. M is ``mask_sites`` non-diagonal rotations (angle ``mask_eps``,
random axis in the xy-plane) per cluster, placed at the junction between the global and
the cluster part, so the residual sits behind ``outer_cz`` global CZs on the centre
side. It fuses into a neighbouring u gate, so no gate marks it.

**Trained core.** Per cluster, two CZ layers on edge-disjoint random spanning trees
G1_k and G2_k (12 CZs each for 13 wires), each CZ followed by a u gate on both wires,
and a u layer in front of each layer. Each layer-1 theta stays inside ``core_theta``
(default [0.8, 2.3], large and far from 0 and pi). All angles are then trained (numpy
adjoint gradients, L-BFGS) so that the cluster's whole effective circuit, from its
input bits through block A's residual, the core and block B's residual, puts as much
probability as it can on a random target string.

``--core-l1 frozen`` freezes the layer-1 angles at random values in the band and
trains layer 2 only. Measured on 13-qubit clusters with independent graphs, that
reaches a target probability of only 0.09-0.19 (top1/top2 about 2.5-4), while the
default band-trained layer 1 reaches 0.65-0.75; see the README.

**Labels are exact.** With ``couple_sigma = 0`` (the default) every other rewrite is
exact, so the emitted circuit's output distribution is the product of the clusters'
13-qubit distributions, computed by exact simulation including both residuals. The
label is exact at any ``mask_eps``. With ``couple_sigma > 0`` the label is exact for the
undetuned circuit and is certified for the emitted one by the v2 bound
(eta < (sqrt(p1) - sqrt(p2)) / sqrt(2)).

**Checks.** The generator refuses a circuit unless:

- the zero-CZ collapse (every core and residual CZ deleted, mirrors cancelled) misses
  the label by at least ``min_collapse`` bits (default 15 at n = 52);
- every cluster's top probability is at least ``min_cluster_p``, and the overall top1/top2
  ratio is at least ``min_ratio``;
- no two CZs on one wire pair have only near-monomial gates between them (the solver's
  couple undo would take them), except the inserted couples.

It also records, without enforcing it, how far the argmax moves when the masking rotations
of block A, block B or both are replaced by the identity (``mask_free_hamming``): the
answer of a solver that rounds them away and reads the rest exactly. ``mask_free_certified``
says whether a bound proves it cannot move: per cluster, the masks move the state by at
most delta = sum of ||rot - I|| over its sites, and the argmax is safe while
sqrt(2) delta < sqrt(top1) - sqrt(top2).

**SWAP network, gauge, X frames, couples.** As in v2: SWAP = CX CX CX with Hadamards,
a fraction ``stagger`` of gadgets floated (exact); after fusion an Rz sweep across every
CZ gap and Pauli-X frames through block CZs (exact); ``n_couples`` CZ couples with exact
monomial fillers, compensated exactly in the adjacent host u gate on each wire (the previous
or the next one, so couples do not mark the G3 halves).

**Random streams.** Structure (clusters, mask, tau, graphs, blocks, masking sites),
training, and obfuscation draw from three independent streams of the seed, so changing
``mask_eps`` changes only the core's trained angles and the masking rotations; the
block structure, couples and gauge stay the same. ``--calibration-only`` skips the
training, for calibrating ``mask_eps`` against the solver's measure_D.

Usage:
    python3 hqp_gen.py --n 52 --seed 301 --mask-eps 0.3 --out circuits/gen_n52_s301
    python3 hqp_gen.py --n 20 --clusters 2 --inner-cz 20 --outer-cz 40 --couples 24 \\
        --seed 1 --out /tmp/small --exact-check
"""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

import numpy as np

SCHEMA = "horus.hqp.generated_circuit.v3"
H_PARAMS = (math.pi / 2, 0.0, math.pi)
X_PARAMS = (math.pi, 0.0, math.pi)
X_MAT = np.array([[0, 1], [1, 0]], dtype=complex)
Y_MAT = np.array([[0, -1j], [1j, 0]], dtype=complex)
Z_MAT = np.diag([1.0, -1.0]).astype(complex)
CZ4 = np.diag([1.0, 1.0, 1.0, -1.0]).astype(complex)
MONOMIAL_TOL = 0.6     # rad; the solver's undo ladder is 0.50 / 0.30 / 0.10

# A gate is a list [kind, wires, params, tag]:
#   ["u", (q,), (theta, phi, lam), tag]   or   ["cz", (a, b), None, tag]
# The tag is the gate's provenance ("CORE:cz:12", "BLOCK_A:Ui:3", "BLOCK_A:Uod:40",
# "MASK_A:u:0", "SWAP_A:cz:3-17", "COUPLE:cz:5", ...); fused gates join tags with "+".
# trace_provenance.py reads the text before the first ":".
# A register op (one cluster, wires renumbered 0..m-1) is ("u", i, params), ("cz", i, j)
# or ("t", i, row): a trainable u whose angles are row ``row`` of the parameter array.


# --------------------------------------------------------------------------
# single-qubit algebra
# --------------------------------------------------------------------------

def _wrap(x: float) -> float:
    return float((x + math.pi) % (2.0 * math.pi) - math.pi)


def u_matrix(theta: float, phi: float, lam: float) -> np.ndarray:
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return np.array([[c, -np.exp(1j * lam) * s],
                     [np.exp(1j * phi) * s, np.exp(1j * (phi + lam)) * c]], dtype=complex)


def _u_derivs(theta: float, phi: float, lam: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """d u_matrix / d theta, d phi, d lambda."""
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    ep, el, epl = np.exp(1j * phi), np.exp(1j * lam), np.exp(1j * (phi + lam))
    return (np.array([[-s / 2, -el * c / 2], [ep * c / 2, -epl * s / 2]], dtype=complex),
            np.array([[0, 0], [1j * ep * s, 1j * epl * c]], dtype=complex),
            np.array([[0, -1j * el * s], [0, 1j * epl * c]], dtype=complex))


def u3_from_matrix(m: np.ndarray) -> tuple[float, float, float]:
    """(theta, phi, lam) whose u_matrix equals the unitary m up to a global phase."""
    a, b = abs(m[0, 0]), abs(m[1, 0])
    theta = 2.0 * math.atan2(b, a)
    if b < 1e-13:
        g = float(np.angle(m[0, 0]))
        phi, lam = 0.0, float(np.angle(m[1, 1])) - g
    elif a < 1e-13:
        g = float(np.angle(m[1, 0]))
        phi, lam = 0.0, float(np.angle(-m[0, 1])) - g
    else:
        g = float(np.angle(m[0, 0]))
        phi, lam = float(np.angle(m[1, 0])) - g, float(np.angle(-m[0, 1])) - g
    out = (float(theta), _wrap(phi), _wrap(lam))
    r = u_matrix(*out)
    ov = np.vdot(r.reshape(-1), m.reshape(-1))
    if abs(ov) < 1e-12 or np.abs(r * (ov / abs(ov)) - m).max() > 1e-9:
        raise ArithmeticError("u3 decomposition failed")
    return out


def op_dist(m1: np.ndarray, m2: np.ndarray) -> float:
    """min over phi of ||m1 - e^{i phi} m2|| (spectral norm) for 2x2 unitaries.

    The per-gate term of the couple certificate (only used when couple_sigma > 0). A
    global phase on one gate changes no output probability, so it is optimised away:
    with e^{ia}, e^{ib} the eigenvalues of m2^dag m1, the distance is 2 |sin((a - b) / 4)|.
    """
    ev = np.linalg.eigvals(m2.conj().T @ m1)
    d = float(np.angle(ev[0] / ev[1]))
    return 2.0 * abs(math.sin(d / 4.0))


def monomial_distance(m: np.ndarray) -> float:
    """Angle (rad) from the 2x2 unitary m to the nearest diagonal or anti-diagonal one."""
    th = 2.0 * math.atan2(abs(m[1, 0]), abs(m[0, 0]))
    return min(th, math.pi - th)


def ugate(q: int, params, tag: str) -> list:
    return ["u", (int(q),), tuple(float(x) for x in params), tag]


def czgate(a: int, b: int, tag: str) -> list:
    return ["cz", (int(a), int(b)), None, tag]


def wire_lists(gates: list, n: int) -> list[list[int]]:
    w = [[] for _ in range(n)]
    for i, g in enumerate(gates):
        for q in g[1]:
            w[q].append(i)
    return w


def role(tag: str) -> str:
    return tag.split(":", 1)[0]


# --------------------------------------------------------------------------
# cluster registers: exact simulation and training
# --------------------------------------------------------------------------

def _apply_u(state: np.ndarray, mat: np.ndarray, i: int) -> np.ndarray:
    return np.moveaxis(np.tensordot(mat, state, axes=([1], [i])), 0, i)


def _apply_cz(state: np.ndarray, i: int, j: int) -> np.ndarray:
    out = state.copy()
    sl = [slice(None)] * state.ndim
    sl[i], sl[j] = 1, 1
    out[tuple(sl)] *= -1.0
    return out


def _basis(m: int, bits) -> np.ndarray:
    st = np.zeros([2] * m, dtype=complex)
    st[tuple(int(b) for b in bits)] = 1.0
    return st


def run_ops(ops: list, state: np.ndarray, params: np.ndarray | None = None) -> np.ndarray:
    for op in ops:
        if op[0] == "cz":
            state = _apply_cz(state, op[1], op[2])
        else:
            p = op[2] if op[0] == "u" else params[op[2]]
            state = _apply_u(state, u_matrix(*p), op[1])
    return state


def inverse_ops(ops: list) -> list:
    """Inverse of a fixed register circuit: reversed, each u replaced by its adjoint."""
    out = []
    for op in reversed(ops):
        if op[0] == "cz":
            out.append(op)
        elif op[0] == "u":
            t, p, l = op[2]
            out.append(("u", op[1], (-t, -l, -p)))
        else:
            raise ValueError("inverse_ops takes fixed gates only")
    return out


def _amp_grad(ops: list, params: np.ndarray, psi0: np.ndarray, mu: np.ndarray):
    """a = <mu| C(params) |psi0> and d|a|^2 / d params (adjoint method)."""
    m = psi0.ndim
    st, saved = psi0, []
    for op in ops:
        if op[0] == "cz":
            st = _apply_cz(st, op[1], op[2])
        elif op[0] == "u":
            st = _apply_u(st, u_matrix(*op[2]), op[1])
        else:
            saved.append(st)
            st = _apply_u(st, u_matrix(*params[op[2]]), op[1])
    a = complex(np.vdot(mu, st))
    lam, grad, rest = mu, np.zeros_like(params), list(range(1, m))
    for op in reversed(ops):
        if op[0] == "cz":
            lam = _apply_cz(lam, op[1], op[2])
        elif op[0] == "u":
            lam = _apply_u(lam, u_matrix(*op[2]).conj().T, op[1])
        else:
            i, r = op[1], op[2]
            psi = saved.pop()
            red = np.tensordot(np.moveaxis(lam.conj(), i, 0), np.moveaxis(psi, i, 0), axes=(rest, rest))
            for c, dm in enumerate(_u_derivs(*params[r])):
                grad[r, c] = 2.0 * (a.conjugate() * np.sum(dm * red)).real
            lam = _apply_u(lam, u_matrix(*params[r]).conj().T, i)
    return a, grad


def _lbfgs(fun, x0: np.ndarray, iters: int, mem: int = 12, ftol: float = 1e-12) -> tuple[np.ndarray, float]:
    """Minimise fun (returning value, gradient) with L-BFGS and Armijo backtracking."""
    x = x0.copy()
    f, g = fun(x)
    hs, hy = [], []
    for _ in range(iters):
        q, hist = g.copy(), []
        for s, y in zip(reversed(hs), reversed(hy)):
            rho = 1.0 / float(y @ s)
            a = rho * float(s @ q)
            hist.append((rho, a))
            q -= a * y
        if hs:
            q *= float(hs[-1] @ hy[-1]) / float(hy[-1] @ hy[-1])
        for (s, y), (rho, a) in zip(zip(hs, hy), reversed(hist)):
            q += (a - rho * float(y @ q)) * s
        d = -q
        gd = float(g @ d)
        if gd >= 0:
            d, hs, hy = -g, [], []
            gd = float(g @ d)
        t = 1.0
        while True:
            xn = x + t * d
            fn, gn = fun(xn)
            if fn <= f + 1e-4 * t * gd:
                break
            t *= 0.5
            if t < 1e-10:
                return x, f
        s, y = xn - x, gn - g
        if float(y @ s) > 1e-12:
            hs.append(s)
            hy.append(y)
            if len(hs) > mem:
                hs.pop(0)
                hy.pop(0)
        done = abs(f - fn) < ftol
        x, f, g = xn, fn, gn
        if done:
            break
    return x, f


def core_skeleton(m: int, g1: list, g2: list, extra: list, rng: np.random.Generator, mode: str,
                  band: tuple[float, float]) -> tuple[list, int, list[int]]:
    """Register ops of one cluster's core, its trainable row count and band-limited rows."""
    ops: list = []
    band_rows: list[int] = []
    rows = 0

    def trainable(i: int, in_band: bool) -> None:
        nonlocal rows
        ops.append(("t", i, rows))
        if in_band:
            band_rows.append(rows)
        rows += 1

    def layer1_u(i: int) -> None:
        if mode == "frozen":
            ops.append(("u", i, (float(rng.uniform(*band)), float(rng.uniform(-math.pi, math.pi)),
                                 float(rng.uniform(-math.pi, math.pi)))))
        else:
            trainable(i, True)

    for i in range(m):
        layer1_u(i)
    for a, b in [g1[int(x)] for x in rng.permutation(len(g1))]:
        ops.append(("cz", a, b))
        layer1_u(a)
        layer1_u(b)
    for i in range(m):
        trainable(i, False)
    layer2 = list(g2) + list(extra)
    for a, b in [layer2[int(x)] for x in rng.permutation(len(layer2))]:
        ops.append(("cz", a, b))
        trainable(a, False)
        trainable(b, False)
    return ops, rows, band_rows


def train_core(ops: list, rows: int, band_rows: list[int], psi0: np.ndarray, mu: np.ndarray,
               rng: np.random.Generator, band: tuple[float, float], restarts: int,
               iters: int) -> tuple[np.ndarray, float]:
    """Angles maximising |<mu| core |psi0>|^2; band rows keep theta in band (theta = c + h sin z)."""
    mid, half = (band[0] + band[1]) / 2.0, (band[1] - band[0]) / 2.0
    br = np.array(band_rows, dtype=int)

    def params_of(z: np.ndarray) -> np.ndarray:
        p = z.reshape(-1, 3).copy()
        if len(br):
            p[br, 0] = mid + half * np.sin(p[br, 0])
        return p

    def fun(z: np.ndarray):
        a, g = _amp_grad(ops, params_of(z), psi0, mu)
        prob = max(abs(a) ** 2, 1e-300)
        if len(br):
            g[br, 0] *= half * np.cos(z.reshape(-1, 3)[br, 0])
        return -math.log(prob), -g.reshape(-1) / prob

    best_z, best_f = None, math.inf
    for _ in range(max(1, restarts)):
        z0 = rng.uniform(-math.pi, math.pi, size=3 * rows)
        if iters <= 0:
            z, f = z0, fun(z0)[0]
        else:
            z, f = _lbfgs(fun, z0, iters)
        if f < best_f:
            best_z, best_f = z, f
    return params_of(best_z), math.exp(-best_f)


def random_tree(nodes: list[int], rng: np.random.Generator, avoid: set) -> list[tuple[int, int]]:
    """A random spanning tree on ``nodes`` (random attachment order) sharing no edge with avoid."""
    for _ in range(10000):
        order = [nodes[int(i)] for i in rng.permutation(len(nodes))]
        edges = []
        for i in range(1, len(order)):
            a, b = order[i], order[int(rng.integers(i))]
            edges.append((min(a, b), max(a, b)))
        if not set(edges) & avoid:
            return edges
    raise RuntimeError("no spanning tree avoids the given edges")


def equal_clusters(n: int, k: int, rng: np.random.Generator) -> list[list[int]]:
    if n % k:
        raise ValueError(f"{n} wires do not split into {k} equal clusters")
    order = [int(x) for x in rng.permutation(n)]
    size = n // k
    return [sorted(order[i:i + size]) for i in range(0, n, size)]


# --------------------------------------------------------------------------
# mirror blocks
# --------------------------------------------------------------------------

def random_involution(n: int, rng: np.random.Generator) -> dict[int, int]:
    """A random fixed-point-free involution on n wires (n even)."""
    if n % 2:
        raise ValueError("a fixed-point-free involution needs an even wire count")
    order = [int(x) for x in rng.permutation(n)]
    tau: dict[int, int] = {}
    for i in range(0, n, 2):
        tau[order[i]], tau[order[i + 1]] = order[i + 1], order[i]
    return tau


def swap_gadgets(tau: dict[int, int], letter: str) -> list[list]:
    """One 9-gate gadget per transposition: SWAP = CX(a,b) CX(b,a) CX(a,b), CX = H CZ H."""
    out = []
    for a, b in sorted({tuple(sorted((w, t))) for w, t in tau.items() if w != t}):
        gad = []
        for ctrl, targ in ((a, b), (b, a), (a, b)):
            gad.append(ugate(targ, H_PARAMS, f"SWAP_{letter}:u:{a}-{b}"))
            gad.append(czgate(ctrl, targ, f"SWAP_{letter}:cz:{a}-{b}"))
            gad.append(ugate(targ, H_PARAMS, f"SWAP_{letter}:u:{a}-{b}"))
        out.append(gad)
    return out


def _rotation(eps: float, beta: float) -> np.ndarray:
    axis = math.cos(beta) * X_MAT + math.sin(beta) * Y_MAT
    return math.cos(eps / 2) * np.eye(2, dtype=complex) - 1j * math.sin(eps / 2) * axis


def mirror_block(n: int, sets: list[list[int]], inner_cz: int, outer_cz: int, tau: dict[int, int],
                 rng: np.random.Generator, letter: str, theta_min: float, avoid: set,
                 mask_sites: int, eps: float) -> dict:
    """U = [u layer, inner CZs, outer CZs]; G3 = U_outer^dag, masks, U_inner^dag (relabelled).

    ``sets`` are the clusters in this block's U frame. Returns the pieces, the inner part
    (u layer + inner CZs) for the exact label, and the masking records.
    """
    def angles() -> tuple[float, float, float]:
        return (float(rng.uniform(theta_min, math.pi - theta_min)),
                float(rng.uniform(-math.pi, math.pi)), float(rng.uniform(-math.pi, math.pi)))

    name = f"BLOCK_{letter}"
    u0 = [ugate(q, angles(), f"{name}:U:u") for q in range(n)]
    last: dict[int, int] = {}            # wire -> ordinal of the last CZ drawn on it
    drawn = 0

    def draw(pool) -> tuple[int, int]:
        """A wire pair off ``avoid`` that does not repeat the pair of the last CZ on both wires
        (two CZs on one pair with only u gates between them are a couple to the solver)."""
        nonlocal drawn
        for _ in range(100000):
            a, b = (int(x) for x in rng.choice(pool, size=2, replace=False))
            if (min(a, b), max(a, b)) in avoid:
                continue
            if last.get(a) is not None and last.get(a) == last.get(b):
                continue
            last[a] = last[b] = drawn
            drawn += 1
            return a, b
        raise RuntimeError("no wire pair satisfies the block's pair constraints")

    per = [inner_cz // len(sets)] * len(sets)
    for i in rng.permutation(len(sets))[: inner_cz % len(sets)]:
        per[int(i)] += 1
    slots = [k for k, c in enumerate(per) for _ in range(c)]
    slots = [slots[int(i)] for i in rng.permutation(len(slots))]
    inner, by_cluster = [], [[] for _ in sets]
    for ordinal, k in enumerate(slots):
        a, b = draw(sets[k])
        inner += [czgate(a, b, f"{name}:Ui:{ordinal}"), ugate(a, angles(), f"{name}:Ui:u"),
                  ugate(b, angles(), f"{name}:Ui:u")]
        by_cluster[k].append((a, b))
    snapshot = (dict(last), drawn)
    for _ in range(1000):
        last.clear()
        last.update(snapshot[0])
        drawn = snapshot[1]
        outer = []
        for ordinal in range(outer_cz):
            a, b = draw(n)
            outer += [czgate(a, b, f"{name}:Uo:{ordinal}"), ugate(a, angles(), f"{name}:Uo:u"),
                      ugate(b, angles(), f"{name}:Uo:u")]
        # a last CZ on a SWAP pair (w, tau w) would sit next to the gadget's CZs on that pair
        if not any(last.get(w) is not None and last.get(w) == last.get(tau[w]) for w in range(n)):
            break
    else:
        raise RuntimeError("no outer layer avoids ending on a SWAP pair")

    masks, records = [], []
    for k, cl in enumerate(sets):
        cone = {}
        for w in cl:                         # backward light cone of w through the inner CZs
            reach = {w}
            for a, b in reversed(by_cluster[k]):
                if a in reach or b in reach:
                    reach |= {a, b}
            cone[w] = len(reach)
        top = max(cone.values())
        pool = [w for w in cl if cone[w] >= 0.75 * top]
        for w in [pool[int(i)] for i in rng.choice(len(pool), size=min(mask_sites, len(pool)), replace=False)]:
            beta = float(rng.uniform(0.0, 2.0 * math.pi))
            rot = _rotation(eps, beta)
            masks.append((w, rot))
            records.append({"block": letter, "cluster": k, "wire_u_frame": int(w), "wire_g3_frame": int(tau[w]),
                            "eps": float(eps), "axis_beta": beta, "light_cone": int(cone[w]),
                            "cluster_size": len(cl)})

    def mirrored(items: list) -> list:
        out = []
        for kind, wires, params, tag in reversed(items):
            tag2 = tag.replace(":Ui:", ":Uid:").replace(":Uo:", ":Uod:").replace(":U:", ":Ud:")
            if kind == "cz":
                out.append(czgate(tau[wires[0]], tau[wires[1]], tag2))
            else:
                t, p, l = params
                out.append(ugate(tau[wires[0]], (-t, -l, -p), tag2))
        return out

    mask_gates = [ugate(tau[w], u3_from_matrix(rot), f"MASK_{letter}:u:{i}") for i, (w, rot) in enumerate(masks)]
    g3 = mirrored(outer) + mask_gates + mirrored(u0 + inner)
    return {"u_part": u0 + inner + outer, "gadgets": swap_gadgets(tau, letter), "g3": g3,
            "inner_part": u0 + inner, "masks": masks, "mask_records": records,
            "inner_cz": inner_cz, "outer_cz": outer_cz}


def stagger_swaps(u_part: list, gadgets: list[list], g3: list, rng: np.random.Generator,
                  frac: float) -> tuple[list, list[dict]]:
    """Float a fraction of the SWAP gadgets into U's tail or G3's head.

    A gadget only moves past gates on other wires and never splits another gadget,
    so the operator is unchanged.
    """
    seq = list(u_part) + [g for gad in gadgets for g in gad] + list(g3)
    owner = {id(g): gi for gi, gad in enumerate(gadgets) for g in gad}
    k = int(round(frac * len(gadgets)))
    chosen = [int(x) for x in rng.choice(len(gadgets), size=k, replace=False)] if k else []
    moves = []
    for gi in chosen:
        ids = {id(g) for g in gadgets[gi]}
        wires = {q for g in gadgets[gi] for q in g[1]}
        pos = [i for i, g in enumerate(seq) if id(g) in ids]
        s, e = pos[0], pos[-1]
        if e - s + 1 != len(gadgets[gi]):
            raise RuntimeError("gadget is not contiguous")
        early = bool(rng.random() < 0.5)
        if early:
            lo = max((i for i in range(s) if wires & set(seq[i][1])), default=-1) + 1
            slots = list(range(lo, s + 1))
        else:
            hi = min((i for i in range(e + 1, len(seq)) if wires & set(seq[i][1])), default=len(seq))
            slots = list(range(e + 1, hi + 1))

        def splits(t: int) -> bool:
            if t <= 0 or t >= len(seq):
                return False
            a, b = owner.get(id(seq[t - 1])), owner.get(id(seq[t]))
            return a is not None and a == b and a != gi

        slots = [t for t in slots if not splits(t)]
        t = int(slots[int(rng.integers(len(slots)))])
        block = seq[s:e + 1]
        del seq[s:e + 1]
        if not early:
            t -= len(block)
        seq[t:t] = block
        moves.append({"pair": sorted(wires), "direction": "into_U" if early else "into_G3",
                      "shift_gates": int(t - s)})
    return seq, moves


# --------------------------------------------------------------------------
# exact rewrites
# --------------------------------------------------------------------------

def fuse(gates: list) -> list:
    """Merge every run of consecutive single-qubit gates on a wire into one u3."""
    out: list = []
    open_u: dict[int, int] = {}
    for g in gates:
        if g[0] == "u":
            q = g[1][0]
            j = open_u.get(q)
            if j is None:
                open_u[q] = len(out)
                out.append(list(g))
            else:
                prev = out[j]
                prev[2] = u3_from_matrix(u_matrix(*g[2]) @ u_matrix(*prev[2]))
                prev[3] = prev[3] + "+" + g[3]
        else:
            for q in g[1]:
                open_u.pop(q, None)
            out.append(list(g))
    keep = []
    for g in out:
        if g[0] == "u":
            m = u_matrix(*g[2])
            if abs(m[1, 0]) < 1e-12 and abs(m[1, 1] / m[0, 0] - 1.0) < 1e-12:
                continue                         # an exact identity left by fusion
        keep.append(g)
    return keep


def x_frames(gates: list, n: int, rng: np.random.Generator, prob: float, ok) -> int:
    """Push Pauli-X frames through CZ gaps: theta -> pi - theta on two gates, Z on partners."""
    w = wire_lists(gates, n)
    at = {(i, q): k for q in range(n) for k, i in enumerate(w[q])}
    done = 0
    for q in range(n):
        us = [i for i in w[q] if gates[i][0] == "u"]
        for i, j in zip(us, us[1:]):
            if rng.random() >= prob or not (ok(gates[i]) and ok(gates[j])):
                continue
            partners = []
            for kk in range(at[(i, q)] + 1, at[(j, q)]):
                ci = w[q][kk]
                c = gates[ci][1][1] if gates[ci][1][0] == q else gates[ci][1][0]
                nxt = next((w[c][m] for m in range(at[(ci, c)] + 1, len(w[c]))
                            if gates[w[c][m]][0] == "u"), None)
                if nxt is None:
                    partners = None
                    break
                partners.append(nxt)
            if partners is None:
                continue
            gates[i][2] = u3_from_matrix(X_MAT @ u_matrix(*gates[i][2]))
            gates[j][2] = u3_from_matrix(u_matrix(*gates[j][2]) @ X_MAT)
            for nxt in partners:
                gates[nxt][2] = u3_from_matrix(u_matrix(*gates[nxt][2]) @ Z_MAT)
            done += 1
    return done


def gauge_sweep(gates: list, n: int, rng: np.random.Generator) -> None:
    """Move a random Rz across every CZ gap on every wire (phi of one u, lambda of the next)."""
    w = wire_lists(gates, n)
    for q in range(n):
        us = [i for i in w[q] if gates[i][0] == "u"]
        for i, j in zip(us, us[1:]):
            alpha = float(rng.uniform(-math.pi, math.pi))
            t, p, l = gates[i][2]
            gates[i][2] = (t, _wrap(p + alpha), l)
            t, p, l = gates[j][2]
            gates[j][2] = (t, p, _wrap(l - alpha))


# --------------------------------------------------------------------------
# couples
# --------------------------------------------------------------------------

def _factor_two_qubit(r: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """R = Ra (x) Rb for a product 4x4 unitary, each factor unitary."""
    t = r.reshape(2, 2, 2, 2).transpose(0, 2, 1, 3).reshape(4, 4)
    uu, s, vh = np.linalg.svd(t)
    if s[1] > 1e-9 * s[0]:
        raise ArithmeticError("couple residual is not a product operator")
    ra = (uu[:, 0] * math.sqrt(s[0])).reshape(2, 2)
    rb = (vh[0, :] * math.sqrt(s[0])).reshape(2, 2)
    ra /= math.sqrt(abs(np.linalg.det(ra)))
    rb /= math.sqrt(abs(np.linalg.det(rb)))
    if np.abs(np.kron(ra, rb) - r).max() > 1e-9 * 4:
        ov = np.vdot(np.kron(ra, rb).reshape(-1), r.reshape(-1))
        if np.abs(np.kron(ra, rb) * (ov / abs(ov)) - r).max() > 1e-9:
            raise ArithmeticError("couple residual factorisation failed")
    return ra, rb


def _scan(gates: list, start: int, step: int, q: int):
    i = start
    while 0 <= i < len(gates):
        if q in gates[i][1]:
            return i
        i += step
    return None


def insert_couples(gates: list, n: int, n_couples: int, rng: np.random.Generator,
                   sigma: float) -> list[dict]:
    """Insert exactly-compensated CZ couples whose only error is the fillers' theta detune.

    A couple's residual is a product operator Ra (x) Rb. On each wire it is absorbed into the
    adjacent host u gate, the next one or the previous one (picked at random when both are u
    gates). Requiring the next gate on both wires, as v2 did, put 93% of the couples inside
    the mirror blocks' G3 halves, where every CZ is preceded by its u gates.
    """
    host = {tuple(sorted(g[1])) for g in gates if g[0] == "cz"}
    free = [(a, b) for a in range(n) for b in range(a + 1, n) if (a, b) not in host]
    if len(free) < n_couples:
        raise RuntimeError("not enough unused wire pairs for the couples")
    order = [int(x) for x in rng.permutation(len(free))]
    records, nxt = [], 0
    for j in range(n_couples):
        while True:                              # a pair with no usable gap is skipped
            if nxt >= len(order):
                raise RuntimeError("no insertion gap found for the couples")
            a, b = free[order[nxt]]
            nxt += 1
            if rng.random() < 0.5:
                a, b = b, a
            for _ in range(20000):
                i0 = int(rng.integers(1, len(gates)))
                pa, pb = _scan(gates, i0 - 1, -1, a), _scan(gates, i0 - 1, -1, b)
                na, nb = _scan(gates, i0, +1, a), _scan(gates, i0, +1, b)
                if any(x is not None and "COUPLE" in gates[x][3] for x in (pa, pb, na, nb)):
                    continue
                comp = []
                for prev_g, next_g in ((pa, na), (pb, nb)):
                    opts = [(x, side) for x, side in ((prev_g, "prev"), (next_g, "next"))
                            if x is not None and gates[x][0] == "u"]
                    if not opts:
                        break
                    comp.append(opts[int(rng.integers(len(opts)))])
                if len(comp) < 2:
                    continue
                lo = max(-1 if pa is None else pa, -1 if pb is None else pb) + 1
                hi = min(len(gates) if na is None else na, len(gates) if nb is None else nb)
                break
            else:
                continue
            break
        exact_a = (math.pi * int(rng.integers(0, 2)), float(rng.uniform(-math.pi, math.pi)),
                   float(rng.uniform(-math.pi, math.pi)))
        exact_b = (math.pi * int(rng.integers(0, 2)), float(rng.uniform(-math.pi, math.pi)),
                   float(rng.uniform(-math.pi, math.pi)))
        r = CZ4 @ np.kron(u_matrix(*exact_a), u_matrix(*exact_b)) @ CZ4
        ra, rb = _factor_two_qubit(r)
        for (x, side), rr in zip(comp, (ra, rb)):    # undo Ra on wire a, Rb on wire b
            mx = u_matrix(*gates[x][2])
            gates[x][2] = u3_from_matrix(mx @ rr.conj().T if side == "next" else rr.conj().T @ mx)
            gates[x][3] += "+COMP"
        dev, deltas, fillers = 0.0, [], []
        for q, ex in ((a, exact_a), (b, exact_b)):
            d = float(np.clip(rng.normal(0.0, sigma), -4 * sigma, 4 * sigma)) if sigma > 0 else 0.0
            act = (ex[0] + d, ex[1], ex[2])
            dev += op_dist(u_matrix(*act), u_matrix(*ex))
            deltas.append(d)
            fillers.append(ugate(q, act, f"COUPLE:u:{j}"))
        if rng.random() < 0.5:
            fillers.reverse()
        slots = sorted(int(x) for x in rng.integers(lo, hi + 1, size=4))
        seq = [czgate(a, b, f"COUPLE:cz:{j}"), fillers[0], fillers[1], czgate(a, b, f"COUPLE:cz:{j}")]
        for k in reversed(range(4)):              # last first, so equal slots keep the order
            gates[slots[k]:slots[k]] = [seq[k]]
        records.append({"pair": [a, b], "filler_theta_exact": [exact_a[0], exact_b[0]],
                        "theta_detune": deltas, "operator_deviation": dev,
                        "compensated_into": [side for _, side in comp]})
    return records


def host_couples(gates: list, n: int, tol: float = MONOMIAL_TOL) -> list[dict]:
    """CZ pairs on one wire pair, with only near-monomial gates between them, that are not
    inserted couples: the solver's undo would cancel them and change the circuit."""
    w = wire_lists(gates, n)
    pos = {(i, q): k for q in range(n) for k, i in enumerate(w[q])}
    found = []
    for i, g in enumerate(gates):
        if g[0] != "cz" or "COUPLE" in g[3]:
            continue
        a, b = g[1]
        na = next((w[a][k] for k in range(pos[(i, a)] + 1, len(w[a])) if gates[w[a][k]][0] == "cz"), None)
        nb = next((w[b][k] for k in range(pos[(i, b)] + 1, len(w[b])) if gates[w[b][k]][0] == "cz"), None)
        if na is None or na != nb or set(gates[na][1]) != {a, b} or "COUPLE" in gates[na][3]:
            continue
        dist = []
        for q in (a, b):
            m = np.eye(2, dtype=complex)
            for k in range(pos[(i, q)] + 1, pos[(na, q)]):
                m = u_matrix(*gates[w[q][k]][2]) @ m
            dist.append(monomial_distance(m))
        if max(dist) < tol:
            found.append({"first": i, "second": na, "pair": [a, b], "blocker_distance": dist,
                          "tags": [g[3], gates[na][3]]})
    return found


# --------------------------------------------------------------------------
# assembly
# --------------------------------------------------------------------------

def to_qasm(n: int, gates: list) -> str:
    lines = ["OPENQASM 2.0;", 'include "qelib1.inc";', f"qreg q[{n}];"]
    for kind, wires, params, _ in gates:
        if kind == "u":
            lines.append(f"u({params[0]:.17g},{params[1]:.17g},{params[2]:.17g}) q[{wires[0]}];")
        else:
            lines.append(f"cz q[{wires[0]}],q[{wires[1]}];")
    return "\n".join(lines) + "\n"


def _reg_ops(gates: list, idx: dict[int, int]) -> list:
    """The gates on one cluster's wires, renumbered; a gate crossing the cluster is an error."""
    out = []
    for kind, wires, params, _ in gates:
        inside = [w in idx for w in wires]
        if all(inside):
            out.append(("cz", idx[wires[0]], idx[wires[1]]) if kind == "cz" else ("u", idx[wires[0]], params))
        elif any(inside):
            raise RuntimeError("an inner gate crosses a cluster boundary")
    return out


def _interleave(lists: list[list], rng: np.random.Generator) -> list:
    """Random merge that keeps each list's order (the lists act on disjoint wires)."""
    heads, out = [0] * len(lists), []
    left = sum(len(x) for x in lists)
    while left:
        weights = np.array([len(x) - h for x, h in zip(lists, heads)], dtype=float)
        k = int(rng.choice(len(lists), p=weights / weights.sum()))
        out.append(lists[k][heads[k]])
        heads[k] += 1
        left -= 1
    return out


def generate(n: int = 52, seed: int = 0, n_clusters: int = 4, inner_cz: int = 70, outer_cz: int = 220,
             block_asym: float = 0.12, n_couples: int = 213, couple_sigma: float = 0.0,
             theta_min: float = 0.9, core_l1: str = "band", core_theta: tuple[float, float] = (0.8, 2.3),
             extra_core_cz: int = 0, restarts: int = 3, train_iters: int = 500, attempts: int = 4,
             stagger: float = 0.2, x_frame: float = 0.1, mask_sites: int = 1,
             mask_eps: tuple[float, float] = (0.12, 0.12), min_cluster_p: float = 0.5,
             min_ratio: float = 10.0, min_collapse: int | None = None,
             calibration_only: bool = False) -> tuple[str, dict, list[str]]:
    rs = np.random.default_rng([seed, 0])        # structure
    rt = np.random.default_rng([seed, 1])        # training
    ro = np.random.default_rng([seed, 2])        # obfuscation
    if min_collapse is None:
        min_collapse = int(round(15 * n / 52))
    clusters = equal_clusters(n, n_clusters, rs)
    m = n // n_clusters
    mask = [int(x) for x in rs.integers(0, 2, size=n)]
    tau_a, tau_b = random_involution(n, rs), random_involution(n, rs)

    # core graphs, in register indices (position in the sorted cluster)
    graphs = []
    for _ in clusters:
        g1 = random_tree(list(range(m)), rs, set())
        g2 = random_tree(list(range(m)), rs, set(g1))
        used = set(g1) | set(g2)
        free = [(a, b) for a in range(m) for b in range(a + 1, m) if (a, b) not in used]
        if extra_core_cz > len(free):
            raise ValueError("extra_core_cz exceeds the free pairs of a cluster")
        extra = [free[int(i)] for i in rs.choice(len(free), size=extra_core_cz, replace=False)] if extra_core_cz else []
        graphs.append((g1, g2, extra))
    core_pairs = {(min(cl[a], cl[b]), max(cl[a], cl[b]))
                  for cl, gr in zip(clusters, graphs) for e in gr for a, b in e}

    # mirror blocks: A's inner sets are tau_A(C_k) (they land on C_k), B's are C_k
    cz_out_a = int(round(outer_cz * (1.0 + float(rs.uniform(-block_asym, block_asym)))))
    cz_out_b = 2 * outer_cz - cz_out_a
    sets_a = [sorted(tau_a[c] for c in cl) for cl in clusters]
    avoid_a = {(min(tau_a[a], tau_a[b]), max(tau_a[a], tau_a[b])) for a, b in core_pairs}
    blk_a = mirror_block(n, sets_a, inner_cz, cz_out_a, tau_a, rs, "A", theta_min, avoid_a,
                         mask_sites, mask_eps[0])
    blk_b = mirror_block(n, [list(cl) for cl in clusters], inner_cz, cz_out_b, tau_b, rs, "B",
                         theta_min, core_pairs, mask_sites, mask_eps[1])
    skeletons = [core_skeleton(m, g1, g2, extra, rs, core_l1, core_theta) for g1, g2, extra in graphs]

    # per-cluster effective circuits: input bits -> R_A -> core -> R_B
    eff = []
    for k, cl in enumerate(clusters):
        idx_a = {tau_a[c]: i for i, c in enumerate(cl)}
        idx_b = {c: i for i, c in enumerate(cl)}
        inner_a = _reg_ops(blk_a["inner_part"], idx_a)
        inner_b = _reg_ops(blk_b["inner_part"], idx_b)
        mask_a = [("u", idx_a[w], u3_from_matrix(rot)) for w, rot in blk_a["masks"] if w in idx_a]
        mask_b = [("u", idx_b[w], u3_from_matrix(rot)) for w, rot in blk_b["masks"] if w in idx_b]
        r_a = inner_a + mask_a + inverse_ops(inner_a)
        r_b = inner_b + mask_b + inverse_ops(inner_b)
        bits_in = [mask[tau_a[c]] for c in cl]
        # ||R - I|| <= sum over this cluster's masking sites of ||rot - I|| (= 2 sin(eps/4) each)
        delta = sum(float(np.linalg.norm(rot - np.eye(2), 2)) for blk, idx in ((blk_a, idx_a), (blk_b, idx_b))
                    for w, rot in blk["masks"] if w in idx)
        eff.append({"r_a": r_a, "r_b": r_b, "psi0": run_ops(r_a, _basis(m, bits_in)), "bits_in": bits_in,
                    "delta": delta})

    # train, then measure exactly; retry with new targets and starts if a check fails
    tried = []
    for attempt in range(1, attempts + 1):
        clusters_out, params_all = [], []
        for k, (cl, (ops, rows, band_rows)) in enumerate(zip(clusters, skeletons)):
            e = eff[k]
            target = [int(x) for x in rt.integers(0, 2, size=m)]
            mu = run_ops(inverse_ops(e["r_b"]), _basis(m, target))
            params, p_train = train_core(ops, rows, band_rows, e["psi0"], mu, rt, core_theta, restarts,
                                         0 if calibration_only else train_iters)
            probs = np.abs(run_ops(e["r_b"], run_ops(ops, e["psi0"], params))).reshape(-1) ** 2
            order = np.argsort(probs)[::-1]
            best = int(order[0])
            peak_bits = [(best >> (m - 1 - i)) & 1 for i in range(m)]
            collapse = []
            for i, b in enumerate(e["bits_in"]):
                v = np.array([1.0, 0.0], dtype=complex) if not b else np.array([0.0, 1.0], dtype=complex)
                for op in e["r_a"] + ops + e["r_b"]:
                    if op[0] != "cz" and op[1] == i:
                        v = u_matrix(*(op[2] if op[0] == "u" else params[op[2]])) @ v
                collapse.append(int(abs(v[1]) > abs(v[0])))
            # recorded, not enforced: what a solver gets if it rounds a block's masking rotations
            # to the identity, so that residual cancels exactly (U_inner^dag U_inner = I)
            mask_free = {}
            for key, start, tail in (("A", _basis(m, e["bits_in"]), e["r_b"]), ("B", e["psi0"], []),
                                     ("AB", _basis(m, e["bits_in"]), [])):
                pr = np.abs(run_ops(tail, run_ops(ops, start, params))).reshape(-1) ** 2
                top = int(np.argmax(pr))
                mask_free[key] = {"hamming": int(sum(((top >> (m - 1 - i)) & 1) != peak_bits[i]
                                                     for i in range(m))),
                                  "label_probability": float(pr[best])}
            # deleting the masks moves the state by at most delta, so the argmax cannot change while
            # sqrt(2) * delta < sqrt(top1) - sqrt(top2)
            margin = float((np.sqrt(probs[best]) - np.sqrt(probs[order[1]])) / np.sqrt(2.0))
            mask_free["bound"] = {"delta": e["delta"], "margin": margin, "certified": e["delta"] < margin}
            clusters_out.append({"wires": cl, "top1": float(probs[best]), "top2": float(probs[order[1]]),
                                 "ratio": float(probs[best] / probs[order[1]]),
                                 "trained_target_probability": float(p_train),
                                 "target_is_peak": peak_bits == target, "peak_bits": peak_bits,
                                 "collapse_hamming": int(sum(x != y for x, y in zip(collapse, peak_bits))),
                                 "mask_free": mask_free})
            params_all.append(params)
        p1 = float(np.prod([c["top1"] for c in clusters_out]))
        worst = max(c["top2"] / c["top1"] for c in clusters_out)
        ratio = 1.0 / worst
        collapse_total = sum(c["collapse_hamming"] for c in clusters_out)
        ok = (calibration_only or (min(c["top1"] for c in clusters_out) >= min_cluster_p
                                   and ratio >= min_ratio and collapse_total >= min_collapse))
        tried.append({"attempt": attempt, "min_cluster_top1": min(c["top1"] for c in clusters_out),
                      "ratio": ratio, "collapse_hamming": collapse_total})
        if ok:
            break
    else:
        raise SystemExit(f"no attempt passed the core checks (min cluster top1 >= {min_cluster_p}, "
                         f"ratio >= {min_ratio}, collapse >= {min_collapse}): {tried}")

    answer = ["0"] * n
    for k, cl in enumerate(clusters):
        for i, c in enumerate(cl):
            answer[tau_b[c]] = str(clusters_out[k]["peak_bits"][i])
    answer_str = "".join(answer)
    p2 = p1 * worst

    # core gates on real wires, clusters interleaved
    per_cluster = []
    for k, (cl, (ops, _, _)) in enumerate(zip(clusters, skeletons)):
        gl = []
        for op in ops:
            if op[0] == "cz":
                gl.append(czgate(cl[op[1]], cl[op[2]], "CORE:cz"))
            else:
                gl.append(ugate(cl[op[1]], op[2] if op[0] == "u" else params_all[k][op[2]], "CORE:u"))
        per_cluster.append(gl)
    core = _interleave(per_cluster, ro)
    ncz = 0
    for g in core:
        if g[0] == "cz":
            g[3] = f"CORE:cz:{ncz}"
            ncz += 1

    blocks, moves = [], {}
    for letter, blk in (("A", blk_a), ("B", blk_b)):
        seq, mv = stagger_swaps(blk["u_part"], blk["gadgets"], blk["g3"], ro, stagger)
        blocks.append(seq)
        moves[letter] = mv
    prep = [ugate(q, X_PARAMS, "PREP:X") for q in range(n) if mask[q]]
    gates = fuse(prep + blocks[0] + core + blocks[1])
    n_x = x_frames(gates, n, ro, x_frame, lambda g: g[3].startswith("BLOCK_"))
    gauge_sweep(gates, n, ro)
    artefacts = host_couples(gates, n)           # what the solver sees once it undoes our couples
    couples = insert_couples(gates, n, n_couples, ro, couple_sigma)
    artefacts += host_couples(gates, n)
    if artefacts:
        raise SystemExit(f"{len(artefacts)} host CZ pair(s) with near-monomial blockers: {artefacts[:3]}")
    # literal zero-CZ collapse of the emitted circuit: drop every CZ, keep every u gate
    wire_m = [np.eye(2, dtype=complex) for _ in range(n)]
    for g in gates:
        if g[0] == "u":
            wire_m[g[1][0]] = u_matrix(*g[2]) @ wire_m[g[1][0]]
    literal = "".join(str(int(abs(wm[1, 0]) > abs(wm[0, 0]))) for wm in wire_m)
    literal_hamming = sum(x != y for x, y in zip(literal, answer_str))

    bound = (math.sqrt(p1) - math.sqrt(p2)) / math.sqrt(2.0)
    eta = sum(c["operator_deviation"] for c in couples)
    if couple_sigma > 0 and eta >= bound and not calibration_only:
        raise SystemExit(f"couple detune not certified: eta {eta:.4g} >= {bound:.4g}")
    if calibration_only:
        status = "CALIBRATION ONLY: core not trained; use for measure_D calibration, not as a benchmark"
    elif couple_sigma > 0:
        status = "exact for the undetuned circuit; certified for the emitted one (couple detune)"
    else:
        status = "exact"

    tags = [g[3] for g in gates]
    roles_cz: dict[str, int] = {}
    for g in gates:
        if g[0] == "cz":
            roles_cz[role(g[3])] = roles_cz.get(role(g[3]), 0) + 1
    block_meta = []
    for letter, tau, blk in (("A", tau_a, blk_a), ("B", tau_b, blk_b)):
        sw = [i for i, g in enumerate(gates) if g[0] == "cz" and g[3].startswith(f"SWAP_{letter}:")]
        mine = [i for i, g in enumerate(gates) if g[3].startswith(f"BLOCK_{letter}:")
                or g[3].startswith(f"SWAP_{letter}:") or g[3].startswith(f"MASK_{letter}:")]
        block_meta.append({
            "name": f"block_{letter.lower()}", "u_cz": blk["inner_cz"] + blk["outer_cz"],
            "inner_cz": blk["inner_cz"], "outer_cz": blk["outer_cz"],
            "centre": (sw[0] + sw[-1]) // 2, "swap_cz_span": [sw[0], sw[-1]],
            "span": [mine[0], mine[-1]], "tau": [tau[w] for w in range(n)],
            "staggered_gadgets": moves[letter], "masking_sites": blk["mask_records"]})

    cluster_meta = [{k2: v for k2, v in c.items() if k2 != "peak_bits"} | {
        "g1": [[cl[a], cl[b]] for a, b in gr[0]], "g2": [[cl[a], cl[b]] for a, b in gr[1]],
        "extra": [[cl[a], cl[b]] for a, b in gr[2]]}
        for c, cl, gr in zip(clusters_out, clusters, graphs)]
    labels = {
        "schema": SCHEMA,
        "n_qubits": n,
        "seed": seed,
        "answer_q0_left": answer_str,
        "peaked_state": answer_str,
        "peaked_state_bit_order": "q0_left",
        "label_status": status,
        "exact_top1_probability": p1,
        "exact_top2_probability": p2,
        "exact_top1_top2_ratio": 1.0 / worst,
        "zero_cz_collapse_hamming": sum(c["collapse_hamming"] for c in clusters_out),
        "zero_cz_collapse_definition": ("every CZ of the core and of both residuals deleted, every u "
                                        "gate kept, mirrors assumed already removed exactly; each "
                                        "wire's more likely bit"),
        "zero_cz_full_circuit_hamming": literal_hamming,
        "mask_free_hamming": {key: sum(c["mask_free"][key]["hamming"] for c in clusters_out)
                              for key in ("A", "B", "AB")},
        "mask_free_label_probability": {key: float(np.prod([c["mask_free"][key]["label_probability"]
                                                            for c in clusters_out]))
                                        for key in ("A", "B", "AB")},
        "mask_free_certified": all(c["mask_free"]["bound"]["certified"] for c in clusters_out),
        "mask_free_definition": ("recorded, not enforced: the masking rotations of block A, block B or "
                                 "both replaced by the identity, so that residual cancels exactly; the "
                                 "Hamming distance of that circuit's argmax from the label, and the "
                                 "probability it gives the label. 'certified' per cluster: the sum "
                                 "of ||rot - I|| over its masking sites is below (sqrt(top1) - "
                                 "sqrt(top2)) / sqrt(2), so deleting the masks cannot change the label"),
        "prep_x_mask": "".join(str(b) for b in mask),
        "clusters": cluster_meta,
        "core": {"mode": core_l1, "theta_band": list(core_theta), "cz": ncz,
                 "cz_per_cluster": ncz // n_clusters, "attempts": tried},
        "certificate": ({"eta_couples": eta, "bound": bound, "certified": eta < bound}
                        if couple_sigma > 0 else None),
        "params": {"n_clusters": n_clusters, "inner_cz": inner_cz, "outer_cz": outer_cz,
                   "block_asym": block_asym, "n_couples": n_couples, "couple_sigma": couple_sigma,
                   "theta_min": theta_min, "core_l1": core_l1, "core_theta": list(core_theta),
                   "extra_core_cz": extra_core_cz, "restarts": restarts, "train_iters": train_iters,
                   "stagger": stagger, "x_frame": x_frame, "mask_sites": mask_sites,
                   "mask_eps": list(mask_eps), "min_cluster_p": min_cluster_p, "min_ratio": min_ratio,
                   "min_collapse": min_collapse, "calibration_only": calibration_only},
        "mirror_blocks": block_meta,
        "x_frames_pushed": n_x,
        "couples": couples,
        "counts": {"total_gates": len(gates),
                   "u": sum(1 for g in gates if g[0] == "u"),
                   "cz": sum(1 for g in gates if g[0] == "cz"),
                   "cz_by_role": dict(sorted(roles_cz.items()))},
        "note": "All indices refer to the final gate list (the QASM gate lines in order).",
    }
    return to_qasm(n, gates), labels, tags


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--n", type=int, default=52)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--clusters", type=int, default=4, help="equal core clusters (4 x 13 at n = 52)")
    ap.add_argument("--inner-cz", type=int, default=70, help="cluster-confined CZs in each block's U")
    ap.add_argument("--outer-cz", type=int, default=220, help="mean all-to-all CZs in each block's U")
    ap.add_argument("--block-asym", type=float, default=0.12,
                    help="block A's outer part gets outer_cz*(1+x), x ~ U(-a, a); block B the rest")
    ap.add_argument("--couples", type=int, default=213)
    ap.add_argument("--couple-sigma", type=float, default=0.0,
                    help="theta detune of couple fillers; > 0 makes the label certified, not exact")
    ap.add_argument("--theta-min", type=float, default=0.9, help="block gates keep theta in [m, pi-m]")
    ap.add_argument("--core-l1", choices=("band", "frozen"), default="band",
                    help="layer-1 angles trained inside --core-theta (default) or frozen at random values")
    ap.add_argument("--core-theta", type=float, nargs=2, default=(0.8, 2.3), metavar=("LO", "HI"))
    ap.add_argument("--extra-core-cz", type=int, default=0, help="extra layer-2 CZs per cluster")
    ap.add_argument("--restarts", type=int, default=3, help="training restarts per cluster")
    ap.add_argument("--train-iters", type=int, default=500, help="L-BFGS iterations per restart")
    ap.add_argument("--attempts", type=int, default=4, help="training attempts before giving up")
    ap.add_argument("--stagger", type=float, default=0.2, help="fraction of SWAP gadgets floated")
    ap.add_argument("--x-frame", type=float, default=0.1, help="probability of an X frame per block CZ gap")
    ap.add_argument("--mask-sites", type=int, default=1, help="junction masking sites per cluster and block")
    ap.add_argument("--mask-eps", type=float, nargs="+", default=[0.12], metavar="EPS",
                    help="masking rotation (rad): one value for both blocks, or A then B")
    ap.add_argument("--min-cluster-p", type=float, default=0.5)
    ap.add_argument("--min-ratio", type=float, default=10.0)
    ap.add_argument("--min-collapse", type=int, default=None,
                    help="minimum Hamming distance of the zero-CZ collapse (default round(15 n / 52))")
    ap.add_argument("--calibration-only", action="store_true",
                    help="skip training (same blocks, couples and gauge as the trained circuit)")
    ap.add_argument("--out", required=True, help="output path prefix (.qasm, _meta.json, _tags.json)")
    ap.add_argument("--exact-check", action="store_true",
                    help="simulate the whole circuit exactly and compare label, p1 and p2 (n <= 24)")
    args = ap.parse_args()
    eps = tuple(args.mask_eps) if len(args.mask_eps) == 2 else (args.mask_eps[0], args.mask_eps[0])

    qasm, labels, tags = generate(
        n=args.n, seed=args.seed, n_clusters=args.clusters, inner_cz=args.inner_cz,
        outer_cz=args.outer_cz, block_asym=args.block_asym, n_couples=args.couples,
        couple_sigma=args.couple_sigma, theta_min=args.theta_min, core_l1=args.core_l1,
        core_theta=tuple(args.core_theta), extra_core_cz=args.extra_core_cz, restarts=args.restarts,
        train_iters=args.train_iters, attempts=args.attempts, stagger=args.stagger,
        x_frame=args.x_frame, mask_sites=args.mask_sites, mask_eps=eps,
        min_cluster_p=args.min_cluster_p, min_ratio=args.min_ratio, min_collapse=args.min_collapse,
        calibration_only=args.calibration_only)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.with_name(out.name + ".qasm").write_text(qasm)
    if args.exact_check:
        if args.n > 24:
            raise SystemExit("--exact-check needs n <= 24")
        import sys  # noqa: PLC0415
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from verify_generated import exact_top2  # noqa: PLC0415
        got, q1, q2 = exact_top2(args.n, qasm)
        labels["exact_check"] = {"argmax_q0_left": got, "top1": q1, "top2": q2,
                                 "matches_label": got == labels["answer_q0_left"],
                                 "top1_abs_diff": abs(q1 - labels["exact_top1_probability"]),
                                 "top2_abs_diff": abs(q2 - labels["exact_top2_probability"])}
        print(f"exact check: argmax {'MATCHES' if got == labels['answer_q0_left'] else 'DIFFERS FROM'} the label; "
              f"|dp1| {labels['exact_check']['top1_abs_diff']:.2e} |dp2| {labels['exact_check']['top2_abs_diff']:.2e}")
    out.with_name(out.name + "_meta.json").write_text(json.dumps(labels, indent=2))
    out.with_name(out.name + "_tags.json").write_text(
        json.dumps({"schema": "horus.hqp.provenance_tags.v3", "tags": tags}))
    c = labels["counts"]
    print(f"wrote {out.with_name(out.name + '.qasm')}  n={args.n} gates={c['total_gates']} "
          f"(u {c['u']}, cz {c['cz']})  cz by role {c['cz_by_role']}")
    print(f"label {labels['label_status']}: top1={labels['exact_top1_probability']:.4g} "
          f"top1/top2={labels['exact_top1_top2_ratio']:.3g}  zero-CZ collapse misses by "
          f"{labels['zero_cz_collapse_hamming']} bits, dropping both masks by "
          f"{labels['mask_free_hamming']['AB']}  cluster top1 "
          f"{[round(x['top1'], 3) for x in labels['clusters']]}  mask eps A/B {eps[0]:.4g}/{eps[1]:.4g}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
