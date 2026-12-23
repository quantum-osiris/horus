# Labelled d4-equivalent HQP circuit generator

Generates Hardening Quantum Proof circuits built the way the published level-4
solver says real ones are built, keeping every label: the peak bitstring, each
mirror block's centre and involution `tau`, and the inserted CZ couple sites.

Why it exists: the only labelled circuits in public are nine samples in the
`enigma` repo, two of them at difficulty 4. That is far too few to build or
validate a candidate ranker — and those nine are held out as a test set anyway
(see "Held-out policy"). This produces as many labelled instances as needed, and
lets obfuscation strength be dialled past level 4 to find where the published
frontier breaks.

## Construction

Time order: `[mirror block A] [peaked core] [mirror block B]`, then CZ couples
inserted at random positions.

**Peaked core.** Shallow u/cz circuit with narrow tilt angles, preceded by a
random X layer that places the peak on a non-trivial bitstring. CZs are confined
to clusters, so the output factorises and the exact peak and top1/top2 ratio are
*computed, not assumed*.

**Mirror block.** For an involution `tau`, writing the block in time order as
`G1 = U`, `G2 = SWAP network`, `G3`, the operator is `G3 . G2 . G1`. Choosing
`G3 = Pi_tau U^dag Pi_tau` gives

    Pi_tau U^dag Pi_tau . Pi_tau . U  =  Pi_tau U^dag U  =  Pi_tau

exactly. In gates, `G3` is `U` reversed, daggered, and relabelled through `tau` —
the "relabelled mirror". SWAP is expanded as three CZs on one wire pair with
Hadamards between, the signature the published geometric detector hunts for.

**Detuning.** `G3`'s angles are perturbed by `N(0, detune_eps)`, so the block is
`Pi_tau` times a residual rather than `Pi_tau` exactly. Without this the circuit
would be far easier than the real thing in precisely the way that matters: see
[`../refuted-clifford-frame-detector/`](../refuted-clifford-frame-detector/),
where exact-match detection is refuted on real circuits because each half is
re-synthesised with detuned angles.

Since `|0...0>` is fixed by any permutation, block A contributes nothing to the
output and block B permutes the core's peak. The recorded answer is `tau_B`
applied to the core peak — the same remapping the real solver performs through
its `Pinv` chain.

## Validation

**Rung 1 — exact, n = 20.** Simulate the whole circuit (all 2^20 amplitudes) and
compare the argmax to the label. The label is derived from the core alone, so
this tests whether the obfuscation really is near-identity.

| Seed | Gates | Label vs exact argmax | Full-circuit ratio | Core-only ratio |
|---|---|---|---|---|
| 1 | 2,054 | match, Hamming 0 | 27.33 | 27.52 |
| 2 | 2,062 | match, Hamming 0 | 36.31 | 36.65 |
| 3 | 2,053 | match, Hamming 0 | 17.14 | 17.32 |

Ratios track to within 1%, confirming the residual is small.

**Rung 2 — n = 52, published level-4 solver.** Statistics against the real
difficulty-4 samples:

| | Gates | u | cz | Peak ratio |
|---|---|---|---|---|
| Generated (seed 101) | 5,348 | 3,513 | 1,835 | 19.3 |
| Real `d4_s15` | 5,487 | 3,651 | 1,836 | 18.3 |
| Real `d4_s16` | 5,488 | 3,650 | 1,836 | 22.7 |

Acceptance result: **PARTIAL** — both mirror blocks were found and excised on the
first attempt, but the remainder was too large for the readout stage. See
[`ACCEPTANCE.md`](ACCEPTANCE.md).

## Calibration

`--concentration` sets the core tilt width and so the peak sharpness. Measured on
the n=52 core, three seeds each:

| concentration | 0.06 | 0.08 | **0.10** | 0.12 | 0.16 | 0.22 |
|---|---|---|---|---|---|---|
| top1/top2 ratio | 43–57 | 24–32 | **15–20** | 10–14 | 5.7–7.9 | 2.8–3.8 |
| top1 probability | 0.79–0.82 | 0.66–0.70 | **0.52–0.57** | 0.40–0.45 | 0.19–0.24 | 0.045–0.067 |

0.10 is the default: it reproduces the real samples' ratio range.

## Known fidelity gaps

Stated plainly, because a generator that flatters itself is worse than none.

1. **The core is cluster-factorised** (`--max-cluster`, default 18). Exact labels
   require it — a core entangling all 52 wires would need 2^52 amplitudes to
   label. A production core is presumably trained across the full register, so
   ours is less entangling. Keep clusters wide (<= 24, the simulable limit) so
   readout stays non-trivial.
2. **top1 probability is high** (~0.54 at the default). Matching the real ratio
   forces this, because ratio and top1 are linked in a product state. Real
   circuits are likely to spread more probability over the non-peak states, so
   our readout stage is easier than production.
3. **The core is random, not trained.** Narrow random tilts, not an optimised
   peaked circuit.
4. **Two mirror blocks**, matching the two excision rounds observed on both real
   d4 samples. Real circuits may nest more or fewer.
5. **Couple filler is minimal** — one to three perturbed single-qubit gates
   between the paired CZs.
6. **The mirror factorisation is structurally exact** (found by the rung-2 run).
   Excision residuals land at machine precision, 1e-14, against 1e-04 to 1e-06 on
   real circuits: detuning the angles changes what the residual is, not whether
   the solver's `Pi_tau . D` model fits. **Fix this before fitting any ranker** —
   see [`ACCEPTANCE.md`](ACCEPTANCE.md).
7. **Too much survives excision**: the SWAP networks (78 CZ per block) plus the
   core leave 239 CZ, where real circuits reduce to under 100.

Gaps 1–3 affect the *core*. Gaps 6–7 affect the obfuscation, which is the part a
ranker would actually be trained on, so they are the blocking ones.

## Held-out policy

The nine labelled circuits in
`enigma/workbench/challenges/hardening_quantum_proof/sample_circuits/` (d0–d4)
are a **held-out test set**. Nothing is trained, tuned or threshold-fitted on
them. They are used only to report how a ranker orders candidates. All
development uses generated instances.

Note: the `hqp-solutions` repo ships only solver code — no circuits. The labelled
circuits live in the `enigma` repo.

## Usage

```bash
# default 52-qubit instance
python3 -I hqp_gen.py --n 52 --seed 101 --out out/gen_n52_s101

# small instance plus exact whole-circuit check
python3 -I hqp_gen.py --n 20 --seed 1 --core-cz 37 --block-cz 111 \
    --couples 82 --max-cluster 10 --out out/n20_s1
python3 -I verify_generated.py out/n20_s1.qasm out/n20_s1_meta.json
```

Writes `<out>.qasm` and `<out>_meta.json` (schema
`horus.hqp.generated_circuit.v1`). Requires only numpy.
