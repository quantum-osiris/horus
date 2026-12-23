# Labelled d4-equivalent HQP circuit generator (v3)

This generates Hardening Quantum Proof circuits built the way the published
level-4 solver says real ones are built. Every label is kept: the peak
bitstring, each mirror block's centre and involution `tau`, every inserted CZ
couple, every masking site, and a provenance tag for every gate.

**Why it exists.** The only labelled circuits in public are nine samples in the
`enigma` repo, two of them at difficulty 4. That is far too few to build or
validate a solver or ranker, and those nine are held out as a test set anyway
(see "Held-out policy"). This generator produces as many labelled instances as
needed.

v2 (commit `e0eac8c`) is superseded; its circuits and tools regenerate from that
commit. v2's `--concentration`, `--block-cz`, `--core-cz`, `--max-cluster` and
`--allow-uncertified` flags are gone.

## What v3 changes, and why

| v2 property (measured) | Consequence | v3 change |
|---|---|---|
| The core was narrow random tilts, so its peak was its own input string (13 of 13 seeds). | A solver that snaps small rotations and tracks the permutation gets the answer without simulating anything. The candidate in `../BENCHMARK-2026-12-23.md` did that, reducing every circuit to 0 CZ. | **Trained entangled core**: 4 clusters of 13 wires, 24 CZ each (96), on two edge-disjoint random spanning trees, with large non-Clifford angles, trained to focus each cluster on a random target. Deleting every CZ misses the label by ≥ 15 of 52 bits, a check the generator enforces. |
| Labels were certified by a triangle-inequality bound, η < (√p1 − √p2)/√2. | The bound capped the masking strength, so the solver's excision model error stayed at 1e-14 to 8.5e-6, below the real 1e-5 to 1e-4. | **Exact junction masking**: the residual is cluster-local by construction, so labels are exact at any masking strength (see "Labels are exact"). |
| 93–100% of couple CZs sat in the G3 halves (seeds 201–203: 1, 0, 0 couple CZs in the U halves against 164–214 in each G3 half). | Couple density marks which side of each block is G3. | A couple's residual is absorbed into the previous *or* the next host u gate on each wire, so couples spread evenly (seed 401: 80 / 75 in block A, 83 / 92 in block B). |

## Construction

Time order: `[X prep] [mirror block A] [trained core] [mirror block B]`, then
fusion of 1q runs, X frames, Rz gauge sweeps and CZ couples. The 52 wires are
split into 4 random clusters `C_k` of 13.

**Mirror block.** For a fixed-point-free involution `tau`, the block's first half
is `G1 = U_outer · U_inner`: a u layer, then `--inner-cz` (70) CZs that each stay
inside one cluster's wires, then `--outer-cz` (220 on average, ±12% between the
blocks) CZs on random wire pairs. Block A's inner CZs use the wires `tau_A(C_k)`,
block B's use `C_k`. A SWAP network for `tau` follows (CX·CX·CX per transposition,
as CZs with Hadamards; 20% of the gadgets floated into the neighbouring halves),
then the second half, every gate relabelled through `tau`:

```
G3 = U_outer^dag, then the masking sites M, then U_inner^dag
```

`U_outer^dag U_outer` cancels exactly, so the whole block equals

```
Pi_tau · (U_inner^dag M U_inner)
```

which is a product over clusters. `M` is one rotation per cluster per block
(`--mask-sites`), angle `--mask-eps` about a random axis in the xy-plane, on a
wire whose backward light cone through `U_inner` is near the cluster's largest.
It sits 220 global CZs from the block's centre and fuses into a neighbouring u,
so no gate marks it. Every CZ draw avoids repeating the pair of the last CZ on
both wires, avoids the core's pairs, and no outer layer ends on a SWAP pair, so
the solver's couple undo finds no host pair to cancel. The generator re-checks
this on the finished circuit, before and after inserting couples, and refuses
the circuit if it fails.

**Trained core.** Per cluster, two CZ layers on edge-disjoint random spanning
trees `G1_k` and `G2_k` (12 CZ each), a u gate after every CZ on both wires, and
a u layer in front of each layer. Layer-1 θ are kept in `--core-theta` (default
[0.8, 2.3]) through θ = 1.55 + 0.75·sin z. All angles are trained (numpy adjoint
gradients, L-BFGS, 3 restarts) to maximise the probability of a random target
string for the cluster's *whole effective circuit*: its input bits, block A's
residual, the core and block B's residual. `--extra-core-cz` adds layer-2 CZs on
unused pairs, for example 16 per cluster for a 160-CZ core.

**Exact rewrites.** Fusion of consecutive 1q gates, Pauli-X frames pushed through
block CZs (θ → π−θ, Z on partners) and a random Rz across every CZ gap.

**CZ couples.** `cz(a,b) F_a F_b cz(a,b)` on wire pairs no host CZ uses, with
exact monomial fillers (θ ∈ {0, π}), compensated exactly in the adjacent host u
gate on each wire. `--couple-sigma` (default 0) detunes the fillers' θ; with
σ > 0 the label is exact for the undetuned circuit and certified for the
emitted one by the v2 bound.

## Labels are exact

With `--couple-sigma 0` every rewrite is exact, so the emitted circuit's output
distribution is the product of the clusters' 13-qubit distributions. Each is
computed by exact simulation of that cluster's effective circuit, residuals
included. Hence the label (the argmax), p1 and p2 (the top two probabilities of
the 52-qubit distribution) are exact at any `--mask-eps`.

The generator refuses a circuit unless:
- every cluster's top-1 probability is at least 0.5 (`--min-cluster-p`);
- the 52-qubit top1/top2 ratio is at least 10 (`--min-ratio`);
- the zero-CZ collapse misses the label by at least 15 bits
  (`--min-collapse`, scaled as 15·n/52). It deletes every CZ of the core and of
  both residuals, keeps every u gate, assumes the mirrors already removed exactly,
  and takes each wire's more likely bit. The meta file also records the literal
  collapse of the emitted circuit (every CZ deleted);
- no host CZ pair has only near-monomial gates (within 0.6 rad) between them.

It retries with new targets and starting points up to `--attempts` (4) times.

## Deviation from the requested core: layer 1 is trained, not frozen

The request was a frozen layer 1 with large angles and a trained layer 2 on an
independent graph, focusing 0.85–0.88 per cluster. **That design cannot reach
it.** A frozen entangling layer on `G1` cannot be undone by a trained layer on an
independent `G2` with the same CZ count, because `G2` cannot remove entanglement
across cuts where it has fewer edges than `G1`. Measured on 13-qubit clusters
(12 + 12 CZ, random input and target):

| Layer-1 angles | Best target probability | top1/top2 |
|---|---|---|
| frozen, layer 2 trained (spec-literal, trees) | 0.09–0.15 | 2.5–4 |
| frozen θ, layer-1 φ and λ trained | 0.15–0.19 | 2.9–3.8 |
| frozen, layer 2 on `G1`'s own edges (control) | 0.36–0.52 | — |
| **trained inside [0.8, 2.3] (v3 default)** | **0.65–0.75** | 13–29 |

The generator therefore trains layer 1 inside the band (`--core-l1 band`) and
keeps the spec-literal design as `--core-l1 frozen`. With 4 clusters near 0.7,
the 52-qubit top-1 probability is about 0.2–0.25 (the request implied 0.5–0.6),
and the top1/top2 ratio, set by the weakest cluster, lands in the requested
10–25. `calib_concentration.py` measures both modes with the generator itself
(n = 52, seeds 401–403, mask angle 0.3 rad, 3 circuits per mode):

| Layer 1 | Cluster top-1, median (range) | Cluster top1/top2, median (range) | 52-qubit top-1 | 52-qubit top1/top2 | Zero-CZ collapse (bits) |
|---|---|---|---|---|---|
| band (default) | 0.693 (0.628–0.727) | 26.8 (14.3–41.0) | 0.204–0.240 | 14.3–27.0 | 17–18 |
| frozen | 0.105 (0.063–0.213) | 3.8 (1.5–8.3) | 7.6e-5 to 2.4e-4 | 1.5–4.2 | 21–26 |

The target is each cluster's argmax in both modes. With layer 1 frozen, though, the
52-qubit peak is about 1e-4, and the masking bound is not certified on any of the
three circuits. Deleting the masks still left their labels unchanged.

## Validation

**Rung 1: exact, n = 20.** `verify_generated.py` simulates all 2^20 amplitudes of
the emitted QASM in a separate process. Settings: `--n 20 --clusters 2
--inner-cz 20 --outer-cz 40 --couples 24` (1,124 gates, 384 CZ); at n = 20 larger
blocks use up the wire pairs the couples need.

| Seed | mask eps (rad) | Hamming | p1 (exact) | top1/top2 | \|Δp1\| | \|Δp2\| | zero-CZ collapse (core / literal) |
|---|---|---|---|---|---|---|---|
| 1 | 0.3 | 0 | 0.5416 | 13.90 | 4.4e-16 | 0 | 8 / 9 |
| 2 | 0.3 | 0 | 0.6105 | 35.88 | 2.0e-15 | 3.8e-17 | 9 / 7 |
| 3 | 0.3 | 0 | 0.5551 | 22.70 | 7.8e-16 | 7.6e-17 | 6 / 14 |
| 1 | 0.02 | 0 | 0.5281 | 11.22 | 2.1e-15 | 1.4e-17 | 8 / 11 |
| 1 | 1.2 | 0 | 0.3085 | 40.59 | 8.3e-16 | 4.3e-17 | 9 / 11 |
| 2 | 1.2 | 0 | 0.4549 | 47.67 | 1.8e-15 | 5.2e-18 | 8 / 10 |

Every argmax equals the label, and p1 and p2 agree with the generator's values
to within 2.1e-15, at masking angles from 0.02 to 1.2 rad. The `--core-l1
frozen` path was checked the same way (seed 1: Hamming 0, \|Δp1\| 3.5e-17).

**Rung 2: n = 52, published level-4 solver.** See
[`ACCEPTANCE.md`](ACCEPTANCE.md) and [`../BENCHMARK-2026-12-23.md`](../BENCHMARK-2026-12-23.md).

## Calibration: masking angle against the solver's excision error

The residual level is set per block. `../bench/calib_residual.py` generates the
seed's calibration-only circuit (`--calibration-only`: the same blocks, masking
sites, couples and gauge; only the core is untrained), runs the solver's own
`mkred_multi.py` at the planted centre and `tau` with its default module window
(1,200), and reads the model error it reports. The response is steep and it
jumps, presumably because the solver's SVD truncation keeps or drops whole singular
values. Seed 301, block B:

| mask eps (rad) | model error | | mask eps (rad) | model error |
|---|---|---|---|---|
| 0.050–0.080 | 4e-15 to 1.6e-13 (stripped) | | 0.1017 | 1.44e-3 |
| 0.0913 | 2.13e-5 | | 0.1040 | 7.16e-4 |
| 0.0931 | 3.52e-5 | | 0.2023 | 3.94e-3 |
| 0.0933 | 2.25e-5 | | 0.3224 | 1.68e-2 |
| 0.0952 | 4.13e-5 | | 0.4398 | 0.0991 (bar 0.1) |
| 0.0961 | 2.19e-4 | | 0.5137 | 0.205, did not decode |

The 5e-5 to 1e-4 band falls inside the jump between 0.0952 and 0.0961 rad, so that
block was set at the nearest value found (4.13e-5). The angle is therefore searched
per block (a 17-point log grid from 0.05 to 0.6 rad, then refinement inside the
crossings) rather than set once. Each probe has a 900 s budget (the solver's own
runs allow 1,200 s per excision). Probes near the target band take seconds; larger
angles can take minutes (366 s on seed 303 at 0.6 rad, which was still excised).

The calibration circuit has an untrained core, and the excision window reaches into
the core, so the trained circuit is measured again at the same centres
(`../bench/run_v3_case.sh` step 3). The two values matched on seed 301 and differed
by up to a factor of two on others (see the benchmark report).

## Provenance tracing

`hqp_gen.py` writes `<out>_tags.json` alongside the QASM: one tag per gate, such
as `BLOCK_A:Ui:3` (inner CZ), `BLOCK_A:Uod:40` (mirrored outer CZ),
`MASK_B:u:2`, `SWAP_B:cz:3-17`, `COUPLE:cz:5`, `CORE:cz:12`, with fused gates
joined by `+`. After a solver run:

```bash
python -I trace_provenance.py --qasm out/gen.qasm --tags out/gen_tags.json \
    --work <solver work dir>/a1_v3 --winner-src <hqp-solutions>/solutions/level-4/hqp4/winner
```

It reports, by role, what undo removed and snapped, what each excision round
took, the twin-evidence histogram, and what was handed to the readout. It
imports the solver's `excise` module at run time and copies no AGPL code.

## Known fidelity gaps

1. **The core is cluster-factorised** (4 × 13 wires) so labels stay exact. A
   production core is presumably entangled across the full register.
2. **The residual is cluster-local too.** That is what makes the label exact, but
   it also means a solver that strips the mirrors and reads each 13-wire
   component exactly gets the exact answer whatever the residual. At the levels
   the published solver accepts, a bound shows that even deleting the masks
   cannot change the label (`mask_free_certified` in the meta file; see
   `../BENCHMARK-V3-2026-12-23.md`, section 5).
3. **top-1 probability is about 0.2–0.25**, against 0.5–0.6 for the requested
   0.85–0.88 per cluster (see the deviation above).
4. **Two mirror blocks**, matching the two excision rounds seen on both real d4
   samples.
5. **Fewer u gates than real** (3,302 vs 3,650/3,651 at 1,838 vs 1,836 CZ),
   because every 1q run is fused.
6. **The excision error jumps with the angle**, so some blocks cannot be put in a
   given band; the calibration then takes the nearest value it found.
7. **The mask is deep in gate count only.** `U_outer^dag U_outer` cancels exactly
   at the centre, so a solver that cancels gate pairs outwards from the SWAP
   network reaches the mask with no error at all.

## Leakage ledger

Only coarse aggregates of the real d4 samples were used:
- n = 52, the CZ count (1,836), gate and u counts (5,487/5,488 and 3,651/3,650)
  and peak ratios (18.3, 22.7);
- from our own earlier solver runs on them: CZ after undo (1,410/1,402), after
  round 0 (773/783), the final remainder (99/95), the four model errors
  (5.6e-5, 9.0e-5 in round 0; 7.0e-6, 5.7e-6 in round 1), and solve times
  (150/270 s).

No gate, angle, wire order or peak of any sample was used.

## Held-out policy

The nine labelled circuits in
`enigma/workbench/challenges/hardening_quantum_proof/sample_circuits/` (d0–d4)
are a **held-out test set**. Nothing is trained, tuned or threshold-fitted on
them. All calibration above used generated instances only.

## Usage

```bash
# 52-qubit instance (exact label); set the angles per block with ../bench/calib_residual.py
python3 -I hqp_gen.py --n 52 --seed 301 --mask-eps 0.127 0.097 --out out/gen_n52_s301

# the spec-literal core (frozen layer 1); fails the default checks, so relax them
python3 -I hqp_gen.py --n 52 --seed 401 --core-l1 frozen --min-cluster-p 0 --min-ratio 0 \
    --min-collapse 0 --attempts 1 --out out/frozen_n52_s401

# small instance plus exact whole-circuit check
python3 -I hqp_gen.py --n 20 --clusters 2 --inner-cz 20 --outer-cz 40 --couples 24 \
    --seed 1 --mask-eps 0.3 --out out/n20_s1 --exact-check
python3 -I verify_generated.py out/n20_s1.qasm out/n20_s1_meta.json
```

Writes `<out>.qasm`, `<out>_meta.json` (schema `horus.hqp.generated_circuit.v3`,
with `peaked_state` in q0-left order) and `<out>_tags.json`. Requires only numpy.
An n = 52 circuit takes about 75 s, almost all of it training.
