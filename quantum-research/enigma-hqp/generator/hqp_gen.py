#!/usr/bin/env python3
"""Labelled generator for difficulty-4-equivalent Hardening Quantum Proof circuits (v2).

Produces u/cz OpenQASM 2 circuits built the way the published level-4 solver
(qbittensor-labs/hqp-solutions, solutions/level-4) documents real ones, with every
label kept: the peak bitstring, each mirror block's centre, its involution tau,
which gates are inserted couples, and a provenance tag for every gate.

Construction, in time order
---------------------------

    [X prep] [mirror block A] [peaked core] [mirror block B]
    then: fuse 1q runs, X frames, Rz gauge sweeps, CZ couples, masking

**Peaked core.** Small single-qubit tilts (|N(0, concentration)|) keep amplitude
near one basis state. Every core CZ stays inside one cluster of at most
``max_cluster`` wires, so the output state is a product over clusters and the
exact peak, top-1 and top-2 probabilities are computed cluster by cluster: the
label is measured, not planted. Each core wire pair carries at most one CZ, so
the solver's couple-undo stage cannot mistake two core CZs for an inserted pair
(v1 lost 13 core CZs and 27 snapped core gates that way).

**X prep.** A random X layer on the input, so block A maps |mask> to
|tau_A(mask)> and both blocks' relabellings are exercised by the answer.

**Mirror block.** For a fixed-point-free involution tau, the block in time order
is ``U``, a SWAP network for tau, then ``G3 = U^dag`` with every wire relabelled
by tau, so the block equals the wire permutation Pi_tau exactly. U's
single-qubit angles keep theta inside [theta_min, pi - theta_min]: real host
gates sit more than 0.5 rad from k*pi (the solver's own d3_s2 finding: an empty
displacement band in (0.10, 0.50)), and that is what keeps the undo stage off
host CZ pairs. Twins keep |theta| exactly, as the solver's ``theta_twin``
requires (tolerance 1e-3); v1 detuned every G3 angle by N(0, 3e-3), which passed
that test only 26 % of the time per gate and left 155 mirror CZs unexcised.

**SWAP network.** SWAP = CX(a,b) CX(b,a) CX(a,b), three CZs per pair with
Hadamards. A fraction ``stagger`` of the gadgets is floated into U's tail or
G3's head. A float only crosses gates on other wires, so it is exact.

**Gauge.** After fusing consecutive single-qubit gates into one u3 (real
circuits carry about one u per CZ-to-CZ gap), exact rewrites scramble what a
gate-level matcher could use: an Rz sweep across every CZ gap (phi and lambda
change, theta does not) and Pauli-X frames pushed through CZs (theta becomes
pi - theta, Z on the partner), the two twin forms ``theta_twin`` accepts.

**CZ couples.** ``cz(a,b) F_a F_b cz(a,b)`` on a pair no host CZ uses, inside a
gap where no other gate touches a or b. The fillers are exact monomials
(theta in {0, pi}, random phi/lambda), and the couple's residual operator is
compensated exactly in the next host gate on each wire. Only the fillers' theta
is then detuned by N(0, couple_sigma). The solver's undo snaps theta back to
k*pi, which restores the ideal circuit exactly.

**Masking.** ``mask_sites`` non-diagonal rotations (random axis in the
xy-plane) on G3 u gates inside ``mask_zone``. A rotation M after the G3 twin of
U's CZ k leaves the residual W^dag M W in the block operator (W = U's part
before CZ k): a non-factorizable term that the solver's measure_D sees.
Calibrated against the published solver (hqp4 mkred / measure_D, planted
centre and tau, generated circuits only): sites near the block edge stay local
and the solver cancels them with a fitted two-qubit correction (model error
~1e-15); deep sites (zone 0.7-0.9) spread, the solver's rsum2 truncation
(cutoff 6e-4) strips them, and the debris lands in the model error. That error
is steep in the angle: about 1e-10..4e-6 per block at the certified default,
and 6e-7..2e-4 with two sites of 0.5 rad per block (uncertified). By default
the angles are set automatically from the certificate budget below
(``mask_fill`` of the bound, ``mask_share`` of it for block A).

**Label certificate.** Let eta be the summed operator-norm change (up to a global
phase per gate) of every lossy element (couple fillers, masking sites). Then the
output state moves by at most eta, so with p1, p2 the exact top-two probabilities
of the ideal circuit the argmax is provably unchanged when
eta < (sqrt(p1) - sqrt(p2)) / sqrt(2): the peak and any rival share one error
vector, and |e_peak| + |e_y| <= sqrt(2) eta. The generator refuses uncertified
output unless ``--allow-uncertified``.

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

SCHEMA = "horus.hqp.generated_circuit.v2"
H_PARAMS = (math.pi / 2, 0.0, math.pi)
X_PARAMS = (math.pi, 0.0, math.pi)
X_MAT = np.array([[0, 1], [1, 0]], dtype=complex)
Z_MAT = np.diag([1.0, -1.0]).astype(complex)
CZ4 = np.diag([1.0, 1.0, 1.0, -1.0]).astype(complex)

# A gate is a list [kind, wires, params, tag]:
#   ["u", (q,), (theta, phi, lam), tag]   or   ["cz", (a, b), None, tag]
# The tag is the gate's provenance ("CORE:cz:12", "BLOCK_A:U:40", "BLOCK_A:Ud:40",
# "SWAP_A:cz:3-17", "COUPLE:cz:5", ...); fused gates join tags with "+".
# trace_provenance.py reads the text before the first ":".


# --------------------------------------------------------------------------
# single-qubit algebra
# --------------------------------------------------------------------------

def _wrap(x: float) -> float:
    return float((x + math.pi) % (2.0 * math.pi) - math.pi)


def u_matrix(theta: float, phi: float, lam: float) -> np.ndarray:
    c, s = math.cos(theta / 2), math.sin(theta / 2)
    return np.array([[c, -np.exp(1j * lam) * s],
                     [np.exp(1j * phi) * s, np.exp(1j * (phi + lam)) * c]], dtype=complex)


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

    The per-gate term of the label certificate. A global phase on one gate changes no
    output probability, so it is optimised away: with e^{ia}, e^{ib} the eigenvalues of
    m2^dag m1, the distance is 2 |sin((a - b) / 4)|.
    """
    ev = np.linalg.eigvals(m2.conj().T @ m1)
    d = float(np.angle(ev[0] / ev[1]))
    return 2.0 * abs(math.sin(d / 4.0))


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
# the peaked core
# --------------------------------------------------------------------------

def partition(n: int, max_cluster: int, rng: np.random.Generator) -> list[list[int]]:
    """Split the wires into clusters of at most max_cluster, in random order."""
    order = [int(x) for x in rng.permutation(n)]
    k = math.ceil(n / max_cluster)
    size = math.ceil(n / k)
    return [sorted(order[i:i + size]) for i in range(0, n, size)]


def build_core(n: int, n_cz: int, rng: np.random.Generator, concentration: float,
               clusters: list[list[int]]) -> list:
    """Shallow cluster-confined u/cz circuit with narrow tilts; each CZ pair used once."""
    def tilt(q: int) -> list:
        return ugate(q, (abs(float(rng.normal(0, concentration))),
                         float(rng.uniform(-math.pi, math.pi)),
                         float(rng.uniform(-math.pi, math.pi))), "CORE:u")

    gates = [tilt(q) for q in range(n)]
    used: set[tuple[int, int]] = set()
    for k in range(n_cz):
        for _ in range(100000):
            cl = clusters[int(rng.integers(len(clusters)))]
            a, b = (int(x) for x in rng.choice(cl, size=2, replace=False))
            if (min(a, b), max(a, b)) not in used:
                break
        else:
            raise RuntimeError("core: no unused CZ pair left in the clusters")
        used.add((min(a, b), max(a, b)))
        gates.append(czgate(a, b, f"CORE:cz:{k}"))
        gates.append(tilt(a))
        gates.append(tilt(b))
    return gates


def _components(n: int, gates: list) -> list[list[int]]:
    parent = list(range(n))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for g in gates:
        if g[0] == "cz":
            ra, rb = find(g[1][0]), find(g[1][1])
            if ra != rb:
                parent[ra] = rb
    groups: dict[int, list[int]] = {}
    for q in range(n):
        groups.setdefault(find(q), []).append(q)
    return [sorted(v) for v in groups.values()]


def exact_peak(n: int, gates: list) -> tuple[str, float, float, float]:
    """Exact (peak, top-1 probability, top-2 probability, top1/top2) of a factorising circuit.

    Valid only when no CZ crosses a component boundary. Bit order: qubit 0 leftmost.
    """
    bits = ["0"] * n
    p1, worst = 1.0, 0.0
    for comp in _components(n, gates):
        idx = {q: i for i, q in enumerate(comp)}
        k = len(comp)
        state = np.zeros(2 ** k, dtype=complex)
        state[0] = 1.0
        for g in gates:
            if g[1][0] not in idx:
                continue
            state = state.reshape([2] * k)
            if g[0] == "u":
                state = np.tensordot(u_matrix(*g[2]), state, axes=([1], [idx[g[1][0]]]))
                state = np.moveaxis(state, 0, idx[g[1][0]])
            else:
                ia, ib = idx[g[1][0]], idx[g[1][1]]
                sl = [slice(None)] * k
                sl[ia], sl[ib] = 1, 1
                state[tuple(sl)] *= -1.0
            state = state.reshape(-1)
        probs = np.abs(state) ** 2
        order = np.argsort(probs)[::-1]
        best = int(order[0])
        second = float(probs[order[1]]) if len(order) > 1 else 0.0
        p1 *= float(probs[best])
        worst = max(worst, second / float(probs[best]))
        for i, q in enumerate(comp):
            bits[q] = str((best >> (k - 1 - i)) & 1)
    p2 = p1 * worst
    return "".join(bits), p1, p2, (p1 / p2 if p2 > 0 else float("inf"))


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


def mirror_block(n: int, n_cz: int, tau: dict[int, int], rng: np.random.Generator,
                 letter: str, theta_min: float) -> tuple[list, list[list], list]:
    """(U, SWAP gadgets, G3) with G3 = U^dag relabelled by tau: the block is Pi_tau."""
    def angles() -> tuple[float, float, float]:
        return (float(rng.uniform(theta_min, math.pi - theta_min)),
                float(rng.uniform(-math.pi, math.pi)), float(rng.uniform(-math.pi, math.pi)))

    name = f"BLOCK_{letter}"
    u_part = [ugate(q, angles(), f"{name}:U:u") for q in range(n)]
    for k in range(n_cz):
        a, b = (int(x) for x in rng.choice(n, size=2, replace=False))
        u_part.append(czgate(a, b, f"{name}:U:{k}"))
        u_part.append(ugate(a, angles(), f"{name}:U:u"))
        u_part.append(ugate(b, angles(), f"{name}:U:u"))
    g3 = []
    for kind, wires, params, tag in reversed(u_part):
        tag2 = tag.replace(":U:", ":Ud:")
        if kind == "cz":
            g3.append(czgate(tau[wires[0]], tau[wires[1]], tag2))
        else:
            t, p, l = params
            g3.append(ugate(tau[wires[0]], (-t, -l, -p), tag2))
    return u_part, swap_gadgets(tau, letter), g3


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
# lossy obfuscation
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
    """Insert exactly-compensated CZ couples whose only error is the fillers' theta detune."""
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
                if na is None or nb is None or gates[na][0] != "u" or gates[nb][0] != "u":
                    continue
                if any(x is not None and "COUPLE" in gates[x][3] for x in (pa, pb, na, nb)):
                    continue
                lo = max(-1 if pa is None else pa, -1 if pb is None else pb) + 1
                hi = min(na, nb)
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
        gates[na][2] = u3_from_matrix(u_matrix(*gates[na][2]) @ ra.conj().T)
        gates[na][3] += "+COMP"
        gates[nb][2] = u3_from_matrix(u_matrix(*gates[nb][2]) @ rb.conj().T)
        gates[nb][3] += "+COMP"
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
                        "theta_detune": deltas, "operator_deviation": dev})
    return records


def mask_perturb(gates: list, n: int, rng: np.random.Generator, letter: str, n_cz: int,
                 sites: int, eps: float, zone: tuple[float, float]) -> list[dict]:
    """Small non-diagonal rotations on u gates that follow chosen G3 CZs.

    ``zone`` = (lo, hi) as fractions of the block's U CZ ordinals: 0 is the block's outer
    edge, 1 its centre. A rotation after the G3 twin of U's CZ k leaves the residual
    W^dag M W in the block operator, where W is U's part before CZ k: the deeper the
    site (larger k), the wider that residual spreads.
    """
    if sites <= 0 or eps <= 0:
        return []
    w = wire_lists(gates, n)
    at = {(i, q): k for q in range(n) for k, i in enumerate(w[q])}
    lo, hi = zone[0] * n_cz, zone[1] * n_cz
    cands = []
    for i, g in enumerate(gates):
        if g[0] != "cz" or not g[3].startswith(f"BLOCK_{letter}:Ud:"):
            continue
        if not lo <= int(g[3].split(":")[2].split("+")[0]) <= hi:
            continue
        for q in g[1]:
            k = at[(i, q)]
            if k + 1 < len(w[q]) and gates[w[q][k + 1]][0] == "u":
                cands.append(w[q][k + 1])
    cands = sorted(set(cands))
    if len(cands) < sites:
        raise RuntimeError("not enough G3 gates in the masking zone")
    picked = [cands[int(x)] for x in rng.choice(len(cands), size=sites, replace=False)]
    recs = []
    for i in picked:
        beta = float(rng.uniform(0, 2 * math.pi))
        axis = math.cos(beta) * X_MAT + math.sin(beta) * np.array([[0, -1j], [1j, 0]])
        rot = math.cos(eps / 2) * np.eye(2) - 1j * math.sin(eps / 2) * axis
        old = u_matrix(*gates[i][2])
        new = old @ rot
        gates[i][2] = u3_from_matrix(new)
        gates[i][3] += "+MASK"
        recs.append({"block": letter, "operator_deviation": op_dist(u_matrix(*gates[i][2]), old),
                     "eps": eps, "tag": gates[i][3]})
    return recs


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


def generate(n: int = 52, seed: int = 0, core_cz: int = 97, block_cz: int = 289,
             block_asym: float = 0.12, n_couples: int = 213, couple_sigma: float = 1e-4,
             theta_min: float = 0.9, concentration: float = 0.09, max_cluster: int = 18,
             stagger: float = 0.2, x_frame: float = 0.1, mask_sites: int = 1,
             mask_eps: float | None = None, mask_zone: tuple[float, float] = (0.7, 0.9),
             mask_share: float = 0.7, mask_fill: float = 0.8,
             allow_uncertified: bool = False) -> tuple[str, dict, list[str]]:
    rng = np.random.default_rng(seed)
    clusters = partition(n, max_cluster, rng)
    mask = [int(x) for x in rng.integers(0, 2, size=n)]
    tau_a, tau_b = random_involution(n, rng), random_involution(n, rng)

    # Pi_A maps |mask> to |tau_A(mask)>: the core starts there.
    core_in = [0] * n
    for wq in range(n):
        core_in[tau_a[wq]] = mask[wq]
    core = build_core(n, core_cz, rng, concentration, clusters)
    ideal_core = [ugate(q, X_PARAMS, "X") for q in range(n) if core_in[q]] + core
    peak, p1, p2, ratio = exact_peak(n, ideal_core)
    answer = ["0"] * n
    for wq in range(n):
        answer[tau_b[wq]] = peak[wq]
    answer_str = "".join(answer)

    cz_a = int(round(block_cz * (1.0 + float(rng.uniform(-block_asym, block_asym)))))
    cz_b = 2 * block_cz - cz_a
    blocks, moves = [], {}
    for letter, ncz, tau in (("A", cz_a, tau_a), ("B", cz_b, tau_b)):
        u_part, gads, g3 = mirror_block(n, ncz, tau, rng, letter, theta_min)
        seq, mv = stagger_swaps(u_part, gads, g3, rng, stagger)
        blocks.append(seq)
        moves[letter] = mv

    prep = [ugate(q, X_PARAMS, "PREP:X") for q in range(n) if mask[q]]
    gates = fuse(prep + blocks[0] + core + blocks[1])
    n_x = x_frames(gates, n, rng, x_frame, lambda g: g[3].startswith("BLOCK_"))
    gauge_sweep(gates, n, rng)
    couples = insert_couples(gates, n, n_couples, rng, couple_sigma)
    bound = (math.sqrt(p1) - math.sqrt(p2)) / math.sqrt(2.0)
    eta_couples = sum(c["operator_deviation"] for c in couples)
    if mask_eps is None:                     # auto: spend mask_fill of what the certificate leaves
        budget = max(0.0, mask_fill * bound - eta_couples)
        per = {"A": mask_share * budget, "B": (1.0 - mask_share) * budget}
        eps_of = {k: (4.0 * math.asin(min(1.0, v / max(1, mask_sites) / 2.0)) if mask_sites else 0.0)
                  for k, v in per.items()}
    else:
        eps_of = {"A": mask_eps, "B": mask_eps}
    masks = (mask_perturb(gates, n, rng, "A", cz_a, mask_sites, eps_of["A"], mask_zone)
             + mask_perturb(gates, n, rng, "B", cz_b, mask_sites, eps_of["B"], mask_zone))

    eta = eta_couples + sum(m["operator_deviation"] for m in masks)
    margin = bound - eta
    if margin <= 0 and not allow_uncertified:
        raise SystemExit(f"label not certified: eta {eta:.4g} >= (sqrt(p1)-sqrt(p2))/sqrt(2) "
                         f"{bound:.4g}; lower couple_sigma or mask_eps")

    tags = [g[3] for g in gates]
    roles_cz: dict[str, int] = {}
    for g in gates:
        if g[0] == "cz":
            roles_cz[role(g[3])] = roles_cz.get(role(g[3]), 0) + 1
    block_meta = []
    for letter, tau, ncz in (("A", tau_a, cz_a), ("B", tau_b, cz_b)):
        sw = [i for i, g in enumerate(gates) if g[0] == "cz" and g[3].startswith(f"SWAP_{letter}:")]
        mine = [i for i, g in enumerate(gates) if g[3].startswith(f"BLOCK_{letter}:")
                or g[3].startswith(f"SWAP_{letter}:")]
        block_meta.append({
            "name": f"block_{letter.lower()}", "u_cz": ncz,
            "centre": (sw[0] + sw[-1]) // 2, "swap_cz_span": [sw[0], sw[-1]],
            "span": [mine[0], mine[-1]],
            "tau": [tau[w] for w in range(n)],
            "staggered_gadgets": moves[letter]})

    labels = {
        "schema": SCHEMA,
        "n_qubits": n,
        "seed": seed,
        "answer_q0_left": answer_str,
        "peaked_state": answer_str,
        "peaked_state_bit_order": "q0_left",
        "core_peak_q0_left": peak,
        "prep_x_mask": "".join(str(b) for b in mask),
        "core_input_mask": "".join(str(b) for b in core_in),
        "ideal_top1_probability": p1,
        "ideal_top2_probability": p2,
        "ideal_top1_top2_ratio": ratio,
        "certificate": {"eta": eta, "eta_couples": eta_couples, "eta_masks": eta - eta_couples,
                        "bound": bound, "margin": margin, "certified": margin > 0,
                        "rule": "argmax unchanged if eta < (sqrt(p1)-sqrt(p2))/sqrt(2)"},
        "label_status": ("certified" if margin > 0 else
                         "UNCERTIFIED: eta exceeds the certificate bound; the label is the ideal "
                         "circuit's argmax and is not proven for the emitted circuit"),
        "core_clusters": clusters,
        "params": {"core_cz": core_cz, "block_cz": block_cz, "block_asym": block_asym,
                   "n_couples": n_couples, "couple_sigma": couple_sigma, "theta_min": theta_min,
                   "concentration": concentration, "max_cluster": max_cluster,
                   "stagger": stagger, "x_frame": x_frame, "mask_sites": mask_sites,
                   "mask_eps": mask_eps if mask_eps is not None else "auto",
                   "mask_eps_used": eps_of, "mask_zone": list(mask_zone),
                   "mask_share": mask_share, "mask_fill": mask_fill},
        "mirror_blocks": block_meta,
        "x_frames_pushed": n_x,
        "couples": couples,
        "masking_sites": masks,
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
    ap.add_argument("--core-cz", type=int, default=97)
    ap.add_argument("--block-cz", type=int, default=289, help="mean CZ count of each block's U")
    ap.add_argument("--block-asym", type=float, default=0.12,
                    help="block A's U gets block_cz*(1+x), x ~ U(-a, a); block B the rest")
    ap.add_argument("--couples", type=int, default=213)
    ap.add_argument("--couple-sigma", type=float, default=1e-4, help="theta detune of couple fillers")
    ap.add_argument("--theta-min", type=float, default=0.9, help="block gates keep theta in [m, pi-m]")
    ap.add_argument("--concentration", type=float, default=0.09,
                    help="core tilt width; 0.09 gives a median top1/top2 of 18 (real d4: 18.3, 22.7)")
    ap.add_argument("--max-cluster", type=int, default=18)
    ap.add_argument("--stagger", type=float, default=0.2, help="fraction of SWAP gadgets floated")
    ap.add_argument("--x-frame", type=float, default=0.1, help="probability of an X frame per block CZ gap")
    ap.add_argument("--mask-sites", type=int, default=1, help="masking rotations per block")
    ap.add_argument("--mask-eps", type=float, default=None,
                    help="masking rotation angle (rad) for every site; default: auto, from the "
                         "certificate budget (see --mask-fill, --mask-share)")
    ap.add_argument("--mask-zone", type=float, nargs=2, default=(0.7, 0.9), metavar=("LO", "HI"),
                    help="U-ordinal fractions for masking sites: 0 = block edge, 1 = centre")
    ap.add_argument("--mask-share", type=float, default=0.7, help="auto: share of the mask budget for block A")
    ap.add_argument("--mask-fill", type=float, default=0.8,
                    help="auto: fraction of the certificate bound that couples plus masks may use")
    ap.add_argument("--allow-uncertified", action="store_true")
    ap.add_argument("--out", required=True, help="output path prefix (.qasm, _meta.json, _tags.json)")
    ap.add_argument("--exact-check", action="store_true",
                    help="simulate the whole circuit exactly and confirm the label (n <= 24)")
    args = ap.parse_args()

    qasm, labels, tags = generate(args.n, args.seed, args.core_cz, args.block_cz, args.block_asym,
                                  args.couples, args.couple_sigma, args.theta_min,
                                  args.concentration, args.max_cluster, args.stagger,
                                  args.x_frame, args.mask_sites, args.mask_eps,
                                  tuple(args.mask_zone), args.mask_share, args.mask_fill,
                                  args.allow_uncertified)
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
    out.with_name(out.name + "_tags.json").write_text(
        json.dumps({"schema": "horus.hqp.provenance_tags.v2", "tags": tags}))
    c, cert = labels["counts"], labels["certificate"]
    print(f"wrote {out.with_suffix('.qasm')}  n={args.n} gates={c['total_gates']} "
          f"(u {c['u']}, cz {c['cz']})  cz by role {c['cz_by_role']}")
    print(f"answer={labels['answer_q0_left']}")
    print(f"ideal top1={labels['ideal_top1_probability']:.4g} top1/top2="
          f"{labels['ideal_top1_top2_ratio']:.3g}  eta={cert['eta']:.4g} "
          f"bound={cert['bound']:.4g} certified={cert['certified']}  "
          f"mask eps A/B={labels['params']['mask_eps_used']['A']:.3f}/"
          f"{labels['params']['mask_eps_used']['B']:.3f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
