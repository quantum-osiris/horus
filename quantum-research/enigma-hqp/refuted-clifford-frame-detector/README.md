# Clifford-frame mirror detector — REFUTED (2026-12-23)

**Status: REFUTED by measurement.** Kept as a negative result, so nobody spends
another day on it. The code runs and is correct; the *signal it looks for is not
present* in Enigma Hardening Quantum Proof circuits.

## The idea

A difficulty-4 HQP circuit hides mirror blocks `U . Pi_tau . U^dag`. If the
second half of a block really were the dagger of the first, every single-qubit
gate would have an inverse partner, so:

1. **Gate level** — fingerprint each gate by `|cos(theta/2)| = |A[0,0]|`. That
   quantity is invariant under global phase, under daggering (complex
   conjugation), and under conjugation by any Pauli, so Z-byproduct folding
   cannot hide a partner. Pair colliding fingerprints, histogram the implied
   block centre `(p + p') / 2`, read `tau` off the wire votes.
2. **Clifford-frame level** — same test on the Pauli-rotation list from
   `pauli.py`. A rotation `exp(-i theta P / 2)` is canonical, so re-synthesis
   into u/cz cannot move its angle. A dagger forces a sign-opposite twin.

The appeal was independence: the published level-4 detector finds mirrors from
CZ *geometry* (wire pairs carrying three CZs within a bounded span), and it
already misses on one of the two published d4 samples. An algebraic detector
would have been a second, uncorrelated instrument.

## The measurements that killed it

Input: `circuit_uf.qasm` from both published d4 samples — the post-undo+fold
circuit, i.e. exactly what the real detector indexes into.

**Gate level — fingerprint bucket sizes (s15, 3,651 u-gates):**

| Bucket size | 1 | 2 | 3 | 5 | 47 | 60 | 597 |
|---|---|---|---|---|---|---|---|
| Fingerprints | **2,909** | 12 | 3 | 1 | 1 | 1 | 1 |

2,909 gates have a unique fingerprint. A gate-wise mirror would put most gates
in a bucket of size 2; sixteen are. The three fat buckets are only the
degenerate angles theta = 0 (597 gates), pi (60) and pi/2 (47), and they
generate 180,757 of the 180,788 collisions. s16 is the same: 2,901 unique of
3,650, 200,346 collisions.

**Clifford-frame level — the test that should have survived re-synthesis:**

| Circuit | Rotations | With any angle partner | Unambiguous pairs | Sign-opposite |
|---|---|---|---|---|
| s15 | 8,085 | 44 (**0.5%**) | 8 | 4 of 8 |
| s16 | 8,049 | 71 (**0.9%**) | 9 | 5 of 9 |

8,041 of 8,085 rotation angles are unique. The centre histogram is flat at 3-4
votes per 50-gate bin: noise. A mirror would have shown a spike.

## Why it fails

Each half of a mirror block is **re-synthesised independently with perturbed
angles**. The challenge README calls the inserted couples' gates "slightly
detuned"; the level-4 solver's README describes a block as "a wire permutation
`Pi_tau` times a small residual `D`". The operator identity holds only
*approximately*, so there is no term-by-term correspondence to match.

The published solver's own numbers are the proof: the excisions it applied
measured residual errors of 5.6e-05 / 9.0e-05 (round 0) and 7.0e-06 / 5.7e-06
(round 1) on s15 / s16. Non-zero by construction.

This also explains the design of the published detector. Independent
re-synthesis is free to change every angle, but it cannot change which wires a
block couples. **CZ geometry is the only re-synthesis-invariant signal**, which
is why the winning solver uses it and not algebra.

## Warning: it emits confident false positives

On s16 the top centre was 2,825 (50% wire cover) and centre 2,823 reported a
*fixed-point-free involution* at 58% cover. The candidate that actually worked
in the real solve was the `midpoint` at centre **2,149**. So the detector will
hand you a well-formed `tau` assembled from noise. Any successor must gate on
the published detector's own acceptance bar — fixed-point-free involution
covering >= 90% of wires — which neither sample ever reached here (best 58%).

## Addendum (2026-12-23, later): the stated cause was overstated

The measurements above stand, and so does the refutation of *this detector*.
The explanation under "Why it fails" was wrong in one important way. It was
written before reading the published solver's excision code, and that code
shows a theta-level twin signal does exist in real circuits:

- `winner/excise.py` pairs mirror CZs by wire geometry (an LCS over partner
  labels), then confirms each pair with `theta_twin`. Twins must have equal
  |theta| *or* pi − |theta|, within 1e-3. Rz sweeps change only phi and lambda,
  and a Pauli-X frame pushed through CZs turns theta into pi − theta.
- The envelope cut starts from pairs with at least 3 of their 4 neighbouring u
  gates theta-twinned. That works on the real samples, so most real twins match
  within 1e-3.

So the halves are not independently re-synthesised. They are exact gauge
rewrites of each other plus small residuals. The real residual errors
(5.6e-05 … 5.7e-06) come from those small non-factorizable residuals, not from
a missing correspondence.

Why this detector missed the signal anyway (reasoned from the code, not
re-measured; the samples are held out):
1. the fingerprint `|cos(theta/2)|` does not equal its own pi − theta twin
   (`|sin(theta/2)|`), so every X-framed twin was missed;
2. the collision tolerance (1e-9) was far tighter than the solver's 1e-3;
3. a fingerprint collision alone, without the CZ-geometry pairing, drowns in the
   degenerate-angle buckets (theta = 0, pi/2, pi).

The generator in [`../generator/`](../generator/) now builds exactly this
structure, and `trace_provenance.py` measures the twin evidence directly.

## What this redirects effort toward

Candidate *generation* is cheap; candidate *verification* is the bottleneck. On
s16's round 0, five wrong candidates consumed 102 of the round's 134 seconds
before the sixth succeeded. The lever is a cheap pre-filter that **ranks**
`(centre, tau)` candidates so `measure_D` is spent on the right one first.

That cannot be built on this data: 2 circuits, 12 candidate evaluations, 1
success. It needs a labelled generator producing d4-equivalent circuits with
known centre and known `tau`.

## Files

| File | What it is |
|---|---|
| `clifford_frame_detector.py` | Gate-level fingerprint detector (`--json` writes candidates) |
| `rotation_pair_probe.py` | Clifford-frame angle-pairing probe; imports `pauli.py` by absolute path |
| `cfd_s15.json`, `cfd_s16.json` | Detector output on both published d4 samples |
| `rotation_pair_probe_output.txt` | Probe transcript producing the 0.5% / 0.9% figures |

`rotation_pair_probe.py` hard-codes `/home/osiris/OSIRIS/peaked-portal` for
`pauli.py` (not in any repo; local-only research code).

## Provenance

- Circuits: `workbench/challenges/hardening_quantum_proof/sample_circuits/` in
  `github.com/qbittensor-labs/enigma` @ `874f21e` (MIT).
- Level-4 solver and its README: `solutions/level-4/` in
  `github.com/qbittensor-labs/hqp-solutions` @ `dc9676d` (AGPL-3.0).
- `pauli.py`: local research code, `~/OSIRIS/peaked-portal/`, 2026-12-10.
- Run on Node Beta (WSL2), 24 vCPU, 9.9 GB RAM, Python 3.14.4 / qiskit 2.6.3.

No circuit answers are recorded in this directory.
