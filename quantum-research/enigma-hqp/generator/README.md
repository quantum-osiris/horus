# Labelled d4-equivalent HQP circuit generator (v2)

This generates Hardening Quantum Proof circuits built the way the published
level-4 solver says real ones are built. Every label is kept: the peak
bitstring, each mirror block's centre and involution `tau`, every inserted CZ
couple, and a provenance tag for every gate.

**Why it exists.** The only labelled circuits in public are nine samples in the
`enigma` repo, two of them at difficulty 4. That is far too few to build or
validate a solver or ranker, and those nine are held out as a test set anyway
(see "Held-out policy"). This generator produces as many labelled instances as
needed.

## What v2 fixes, and how we know

`trace_provenance.py` follows every planted gate through the published solver's
stages. Running it on v1 (seed 101) showed three defects, and the diagnosis in
v1's README was wrong:

| v1 defect (measured) | Cause | v2 change |
|---|---|---|
| 155 mirror CZs (BLOCK_A 66, BLOCK_B 89, the blocks' outer shells) reached the readout, with 239 CZ left instead of ~97. **The SWAP networks were fully excised**; v1's README claim that they survive was wrong. | G3 angles were detuned by N(0, 3e-3). The solver's `theta_twin` needs twins within 1e-3, so only 26% of neighbours matched: twin-pair evidence was Binomial(4, 0.26), and the envelope's ≥3-evidence anchors ran out at the block edges. | G3 is the exact relabelled dagger, so twins keep \|θ\| exactly (or π−θ through an X frame). Block θ is drawn in [0.9, π−0.9]. |
| Undo removed 16 host CZs (13 core) and snapped 29 host gates (27 core); 9 of the 220 "couples" it undid were host gate pairs. | Undo cancels a same-pair CZ couple when every gate between is within 0.5 rad of a monomial. Core tilts (\|N(0, 0.10)\|) are, core CZ pairs could repeat inside a cluster, and couples could land on host pairs. | Each core wire pair is used at most once, so undo finds no same-pair couple in the core. Couples go only on pairs no host CZ uses, inside gaps that touch no other gate on those wires. |
| Excision model error was 1e-14, against 1e-4 to 1e-6 on real circuits. | Both blocks were exactly `Pi_tau` times something the solver's truncation removes completely. | Masking sites are deep inside G3 (below). |

## Construction

Time order: `[X prep] [mirror block A] [peaked core] [mirror block B]`. After
that come fusion of 1q runs, X frames, Rz gauge sweeps, CZ couples and masking.

- **Peaked core.** Narrow random tilts (`--concentration`, default 0.09) and
  CZs confined to clusters of at most 18 wires. The output is a product over
  clusters, so the peak and the top-two probabilities are computed exactly,
  cluster by cluster.
- **Mirror block.** In time order the block is `U`, a SWAP network for `tau`,
  then `G3 = U^dag` relabelled through `tau`. That makes the block exactly
  `Pi_tau`. `U` has one u per CZ gap with θ in [0.9, π−0.9]. Blocks A and B get
  `block_cz·(1±x)` CZs each, with x ~ U(−0.12, 0.12), so they are asymmetric.
- **SWAP network.** CX(a,b) CX(b,a) CX(a,b) per transposition, as CZs with
  Hadamards. That gives three same-pair CZs, which is what the solver's net
  finder looks for. 20% of the gadgets are floated into U's tail or G3's head,
  and they only move past gates on other wires.
- **Exact rewrites.** Consecutive 1q gates are fused into one u3. Pauli-X frames
  are pushed through CZs (θ → π−θ, Z on partners) and a random Rz is swept
  across every CZ gap. These are the twin forms the solver accepts.
- **CZ couples.** Each is `cz(a,b) F_a F_b cz(a,b)` with exact monomial fillers
  (θ ∈ {0, π}). The couple's residual product operator is compensated exactly in
  the next host gate on each wire, and only the fillers' θ is then detuned
  (σ = 1e-4). The solver's undo snaps θ back to kπ, which restores the ideal
  circuit exactly.
- **Masking.** Non-diagonal rotations on G3 gates deep in the block (U-ordinal
  zone 0.7–0.9). A rotation M there leaves `W^dag M W` in the block operator,
  where W is U's part outside it. By default the angles are set automatically
  from the certificate budget, 70% of it to block A.

## Label certificate

η is the summed operator-norm change of every lossy element (couple fillers,
masking sites), each up to a global phase. The output state moves by at most
η. With p1 and p2 the exact top-two probabilities of the ideal circuit, the
argmax is provably unchanged if η < (√p1 − √p2)/√2. The generator refuses
output that fails this unless given `--allow-uncertified`, and records
`certificate` and `label_status` in the meta file.

## Validation

**Rung 1: exact, n = 20.** All 2^20 amplitudes are simulated by
`verify_generated.py`. Settings: `--block-cz 45 --core-cz 25 --couples 24
--max-cluster 10`; at n = 20 the default 289-CZ blocks use up nearly every
wire pair, leaving none free for couples.

| Seed | Profile | Hamming | Full-circuit ratio | Ideal ratio | Certificate (η vs bound) |
|---|---|---|---|---|---|
| 1 | default | 0 | 52.68 | 53.51 | certified (0.463 < 0.579) |
| 2 | default | 0 | 30.22 | 30.16 | certified (0.427 < 0.534) |
| 3 | default | 0 | 45.45 | 56.53 | certified (0.467 < 0.584) |
| 1, 2 | lossy dials at 0 | 0 | 29.9951, 16.9198 | identical | exactness test of every rewrite |
| 1–6 | band (2 × 0.5 rad, uncertified) | 0 on 6/6 | ratios fell to 0.5–1.05× the ideal | | η ≈ 1.0 vs bound 0.50–0.58 |

The "lossy dials at 0" rows run with `--couple-sigma 0 --mask-sites 0`: fusion,
X frames, gauge sweeps, couple compensation and stagger reproduce the ideal
ratio to every printed digit.

**Rung 2: n = 52, published level-4 solver.** See [`ACCEPTANCE.md`](ACCEPTANCE.md).
On the default seed-101 instance the solver recovered the planted peak exactly in
150 s. Undo removed exactly the 426 couple CZs, both blocks were excised, and
`p9solve` read 101 CZ: 97 core and 4 leaked.
Five fresh seeds (201–205) went the same way: exact peak on all five, 97–123
CZ to readout, 175–325 s each; see
[`../BENCHMARK-2026-12-23.md`](../BENCHMARK-2026-12-23.md).

## Calibration

**Core concentration** (n = 52, X prep included, seeds 101–108 and 201–205):

| concentration | 0.09 | 0.10 | 0.11 | 0.12 |
|---|---|---|---|---|
| top1/top2, median (range) | **18.0** (8.5–34.8) | 14.7 (6.7–28.2) | 12.2 (5.4–23.3) | 10.4 (4.5–19.5) |
| top1 probability | 0.48–0.67 | 0.40–0.61 | 0.33–0.55 | 0.27–0.49 |
| certificate bound, median | 0.406 | 0.366 | 0.328 | 0.291 |
| peak equals the core's input string | 13/13 | 13/13 | 13/13 | 13/13 |

The real d4 samples have ratios of 18.3 and 22.7, so the default is 0.09.
Reproduce with `python3 -I calib_concentration.py`, which replays the
generator's core draws exactly.

**Masking vs the solver's model error.** The solver's own `measure_D` was run
(through `mkred_multi`'s settings) at the planted centre and `tau`, without
couples. Generated circuits only, seeds 101–103.

| Masking | η vs bound | Block model error | Peak MPO bond |
|---|---|---|---|
| none | 0 | 7e-15 | 4 |
| edge zone (0–0.1), one site, 0.1–0.5 rad | 0.05–0.25 | 5e-15 … 7e-15: the solver's residual fit cancels it with one two-qubit gate (2 CZ) | 4 |
| **default** (auto, zone 0.7–0.9) | 0.32–0.39 vs 0.40–0.48 | 1.9e-14 … 4.4e-6 (median ~1e-10) | 7–47 |
| band: 2 × 0.4 rad per block | 0.80 (uncertified) | 3.6e-7 … 8.8e-5 | 18–39 |
| band: 2 × 0.5 rad per block | 1.00 (uncertified) | 6.2e-7 … 1.8e-4 (median ~4e-6) | 29–53 |
| real d4 (solver logs) | — | 5.6e-5, 9.0e-5 (round 0); 7.0e-6, 5.7e-6 (round 1) | "24–64" (solver docstring) |

The "none" and "edge" rows are block A of seed 101. The default and band rows
cover blocks A and B of seeds 101–103 (6 blocks).

Why it behaves this way:
- **Edge residuals stay local.** The solver cancels them with a fitted
  two-qubit correction.
- **Small deep residuals are stripped.** The solver's rsum2 truncation (6e-4 per
  SVD) removes them, which is v1's 1e-14.
- **Only strong deep residuals leave debris.** What survives is a slight
  non-unitarity in the per-wire factors that `d_decode` fits, and it lands in
  the model error.

That error is steep in the angle. **Reaching the real 1e-5 to 1e-4 band
needs η ≈ 0.8–1.0, about twice what the rigorous certificate allows**, so the
default stays certified (1e-14 to 4e-6). The band profile is available with
`--mask-sites 2 --mask-eps 0.5 --allow-uncertified`. Its labels held in 6/6
exact n = 20 checks, but that is evidence, not proof.

## Provenance tracing

`hqp_gen.py` writes `<out>_tags.json` alongside the QASM: one tag per gate,
such as `BLOCK_A:U:40`, `BLOCK_A:Ud:40`, `SWAP_B:cz:3-17`, `COUPLE:cz:5`,
`CORE:cz:12`, with fused gates joined by `+`. After a solver run:

```bash
python -I trace_provenance.py --qasm out/gen.qasm --tags out/gen_tags.json \
    --work <solver work dir>/a1_v3 --winner-src <hqp-solutions>/solutions/level-4/hqp4/winner
```

It reports, by role, what undo removed and snapped, what each excision round
took, the twin-evidence histogram, and what was handed to the readout. It
imports the solver's `excise` module at run time and copies no AGPL code.

## Known fidelity gaps

1. **The core is cluster-factorised** (≤ 18 wires) so labels stay exact. A
   production core is presumably entangled across the full register.
2. **top1 probability is high** (0.48–0.67). Matching the real ratio forces
   this in a product state, so our readout stage is easier than production.
3. **The core is random, not trained, and its peak is its own input string.**
   Its tilts are small (|N(0, 0.09)|), so the planted peak equals the X-prep
   string relabelled through the blocks. This held for 13 of 13 seeds at every
   concentration from 0.09 to 0.12. A solver that snaps every small rotation to
   a monomial and tracks the permutation gets the answer without simulating the
   core at all. The benchmark shows one that does.
4. **Two mirror blocks**, matching the two excision rounds seen on both real d4
   samples.
5. **Masking is below the real residual band at the certified default** (see
   Calibration). The band profile matches it, but without a proof of the label.
6. **Fewer u gates than real** (3,296 vs 3,650/3,651 at 1,835/1,836 CZ),
   because v2 fuses every 1q run. Each couple leaves a CZ–CZ gap with no u
   between, a pattern the real circuits' ~2 u per CZ suggests they avoid.
7. **Couple fillers stay behind after undo** as snapped monomials next to a host
   CZ. That costs twin evidence on that side, which is realistic if real
   couples do the same. This is not measured.

## Leakage ledger

Only coarse aggregates of the real d4 samples were used:
- n = 52, the CZ count (1,836), gate and u counts (5,487/5,488 and 3,651/3,650)
  and peak ratios (18.3, 22.7);
- from our own earlier solver runs on them: CZ after undo (1,410/1,402), after
  round 0 (773/783), the final remainder (99/95), the four model errors above,
  and solve times (150/270 s).

The "bond 24–64" figure is the solver's own docstring, not data. No gate,
angle, wire order or peak of any sample was used.

## Held-out policy

The nine labelled circuits in
`enigma/workbench/challenges/hardening_quantum_proof/sample_circuits/` (d0–d4)
are a **held-out test set**. Nothing is trained, tuned or threshold-fitted on
them. All calibration above used generated instances only.

## Usage

```bash
# default 52-qubit instance (certified label)
python3 -I hqp_gen.py --n 52 --seed 101 --out out/gen_n52_s101

# residual band profile (label NOT certified)
python3 -I hqp_gen.py --n 52 --seed 101 --mask-sites 2 --mask-eps 0.5 \
    --allow-uncertified --out out/band_n52_s101

# small instance plus exact whole-circuit check
python3 -I hqp_gen.py --n 20 --seed 1 --block-cz 45 --core-cz 25 --couples 24 \
    --max-cluster 10 --out out/n20_s1
python3 -I verify_generated.py out/n20_s1.qasm out/n20_s1_meta.json
```

Writes `<out>.qasm`, `<out>_meta.json` (schema `horus.hqp.generated_circuit.v2`,
with `peaked_state` in q0-left order) and `<out>_tags.json`. Requires only
numpy.
