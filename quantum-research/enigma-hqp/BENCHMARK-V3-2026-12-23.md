# Enigma HQP: generator v3 and a two-regime out-of-sample benchmark

Date: 2026-12-23. Node Beta (WSL2, 24 vCPU, 9.7 GiB RAM, CPU only, no Docker).
Every run here is `CLASSICAL_SIMULATOR`. This follows
[`BENCHMARK-2026-12-23.md`](BENCHMARK-2026-12-23.md), which benchmarked generator v2.

**Question.** Generator v2 could not tell the two solvers apart: both were exact on every
circuit, because v2's core peaked at its own input string and its masking stayed below the
real residual level. Does a v3 circuit (trained entangled core, exact junction masking,
residuals at and above the level the real d4 samples show) separate the candidate
(`Enigma_Peak_Solver`: `reduce.py` rewriting plus `mps.py` readout) from the published
level-4 solver (`hqp4-v7`)?

PENDING_SUMMARY

## 1. What was built

| Requested | Built | Notes |
|---|---|---|
| 4 clusters of 13 qubits, 24 CZ per cluster (96) | yes | two edge-disjoint random spanning trees per cluster (12 + 12 CZ) |
| layer 1 frozen at θ in [0.8, 2.3]; layer 2 trained on an independent graph, 0.85–0.88 per cluster | **no: layer 1 trained inside [0.8, 2.3]** | a frozen layer 1 cannot be undone by an independent layer 2 of the same size: measured 0.09–0.19 per cluster. Trained in the band: PENDING_CLUSTER_RANGE. Kept as `--core-l1 frozen`. |
| PyTorch/SciPy optimiser | numpy adjoint gradients + L-BFGS | the generator's Python has numpy only; the hqp4 environment belongs to the solver under test, so the generator does not use it |
| Hamming(peak without CZs, target) ≥ 15 | enforced (`--min-collapse`, 15 at n = 52) | PENDING_COLLAPSE_RANGE |
| G1 = U_outer · U_inner (~220 global, ~70 intra-cluster CZ; inner on τ_A(C_k) for block A, C_k for block B) | yes | outer CZ split between the blocks with ±12% asymmetry |
| G3 = Π_τ U_inner† Δ_mask U_outer† Π_τ, non-diagonal intra-cluster mask at the junction | yes | one rotation per cluster per block, random xy axis, on a wire with a near-maximal light cone through U_inner |
| exact labels at any residual | yes | the block equals Π_τ (U_inner† Δ U_inner), a product over clusters |
| exact check at n = 20, 3 seeds | 6 cases (seeds 1–3, angles 0.02–1.2 rad) | Hamming 0 on all six; p1 and p2 agree to within 2.1e-15 |

Also fixed: couples now sit evenly on both halves of each block. In v2, 93–100% of them were
in the G3 halves, which marked those halves.

Construction, calibration and validation details:
[`generator/README.md`](generator/README.md); acceptance on one Regime A circuit:
[`generator/ACCEPTANCE.md`](generator/ACCEPTANCE.md).

## 2. Protocol

- **Solvers.**
  - The candidate: a scratch copy of `Enigma_Peak_Solver.zip` (the archive itself is
    untouched), run the way its Dockerfile starts it (`python -B -E`, one BLAS thread,
    Python 3.12, numpy 2.5.4), difficulty 4.
  - `hqp4-v7`: `qbittensor-labs/hqp-solutions@dc9676d`, `solutions/level-4`, rebuilt
    natively from its Dockerfile pins, up to 24 threads.
- **Isolation.** Each solver ran on a copy of the QASM alone in an empty directory, with no
  label or tag file nearby, network-free (`unshare -rn`), with a scrubbed environment.
- **Cap.** 1,800 s per run (hqp4-v7's own watchdog emits at 1,700 s). The validator allows
  14,400 s.
- **Residual calibration** (`bench/calib_residual.py`). Per block, the masking angle is
  searched so that hqp4-v7's own `mkred_multi.py`, run at the planted centre and τ with its
  default window (1,200), reports an excision model error in target/√2 to target·√2. The
  search runs on the seed's calibration-only circuit (same blocks, untrained core), then the
  trained circuit is measured again. The two can differ, because the window reaches into the
  core. In the solver's own run the errors differ again, because its census picks its own
  centres.
- **Regimes.**
  - A (level-4 realistic): seeds 301–305, target 7.07e-5 (band 5e-5 to 1e-4). The real d4
    samples' round-0 errors were 5.6e-5 and 9.0e-5.
  - B (stress): seeds 311–313 at targets 2e-4, 1e-3 and 5e-3; then seed 311 at fixed
    angles of 0.6 rad (past hqp4-v7's 0.1 acceptance bar), and seed 311 with a 160-CZ core
    (16 extra layer-2 CZs per cluster) at the Regime A target.
- **Scoring** (`bench/score.py`). Hamming distance of each answer from the planted label,
  wall time, and what each solver reports: CZs left after the candidate's rewriting and its
  readout mode; hqp4-v7's excision rounds, model errors and readout.

## 3. Regime A: level-4 realistic

Five circuits, seeds 301–305, each with an exact label: top-1 0.203–0.253, top1/top2
12.6–27.8. Without its CZs, each circuit peaks 16–25 bits from the label.

| Seed | Mask angle A / B (rad) | Error at planted centre A / B | Candidate: time, Hamming, CZ left | hqp4-v7: time, Hamming | hqp4-v7: errors it applied | hqp4-v7: CZ it read = core + leaked + its own |
|---|---|---|---|---|---|---|
| 301 | 0.127 / 0.095 | 5.6e-5 / 4.1e-5 | 0.43 s, 0, 96 | 630 s, 0 | 2.9e-6, 5.5e-5 | 98 = 96 + 0 + 2 |
| 302 | 0.136 / 0.127 | 9.9e-5 / 3.9e-5 | 0.34 s, 0, 96 | 1,401 s, 0 | 4.8e-5, 6.9e-6 | 98 = 96 + 0 + 2 |
| 303 | 0.322 / 0.202 | 7.2e-5 / 4.4e-5 | 0.51 s, 0, 124 | 1,002 s, 0 | 3.4e-5, 1.3e-3 | 102 = 96 + 0 + 6 |
| 304 | 0.166 / 0.109 | 1.3e-4 / 3.0e-5 | 0.44 s, 0, 96 | 685 s, 0 | 6.2e-5, 6.4e-4 | 128 = 96 + 20 + 12 |
| 305 | 0.133 / 0.276 | 3.9e-5 / 6.3e-5 | 0.46 s, 0, 96 | out of time at 1,581 s: placeholder, 25 | 3.8e-5, 1.6e-5 | 116 = 96 + 18 + 2 |

- **The candidate was exact on all five, in under 0.6 s.**
  - Each time, its rewritten circuit split into four 13-qubit components, which it read by
    exact statevector.
  - It left 96 CZ, the core's count, on four seeds.
  - On seed 303 the trial it selected left 124. Block A's masks there (0.322 rad) are
    sin(ε/2) = 0.160 from a monomial gate, above the 0.145 threshold of its first rounding
    pass, so that pass most likely kept them. Which gates it kept is not recorded. Its
    second pass (thresholds up to 0.32) left 96 and gave the same answer.
- **hqp4-v7 was exact on four, in 630–1,401 s.** Most of that is its MPS stage (p9solve,
  539–1,325 s).
- **On seed 305 it ran out of time.**
  - Both excisions succeeded, with errors of 3.8e-5 and 1.6e-5. But round 0 was a
    whole-circuit excision, which left 18 block-B CZ in place: 9 of U_inner and their 9
    mirror twins, all inside clusters. It did the same on 304 (10 + 10) and finished.
  - p9solve was still running on the 116 CZ when the solver stopped waiting, at 1,580 s
    (120 s before its 1,700 s watchdog).
  - It then printed its placeholder, all zeros, which is 25 bits from the label.
  - Rerun with the validator's 14,400 s: PENDING_305_RERUN
- **Calibration.**
  - At the planted centres, 4 of the 10 blocks landed in the 5e-5 to 1e-4 band. All ten
    are within 3.0e-5 to 1.3e-4.
  - hqp4-v7 chose its own centres (census and net candidates), where its errors ranged
    from 2.9e-6 to 1.3e-3.

So at the realistic level, v3 separates the two on time, not on accuracy. The candidate
answers in under a second. hqp4-v7 needs 10–23 minutes, and on one circuit more than our
cap allowed.

## 4. Regime B: stress sweep

PENDING_REGIME_B

## 5. Why exact junction masking cannot separate them

`U_outer† U_outer` cancels exactly at each block's centre. The candidate's pair cancellation
removes it with no error, however deep the mask sits behind it. What it then meets is
`U_inner† M U_inner`, where the innermost fused gate on the masked wire is M itself. A
rotation by ε is sin(ε/2) from the nearest monomial gate. From there, either outcome is a
readout it can do exactly:

- **It rounds M away.** Its first rounding pass uses thresholds of 0.058, then 0.145, which
  covers masks up to 0.29 rad. The rest of `U_inner† U_inner` then cancels exactly. What is
  left is the 96 core CZ: four disconnected 13-qubit components, which its readout
  (`components`, limit 19 qubits) simulates exactly. This is what happened on four of the
  five Regime A seeds.
- **It keeps M**, with the inner CZ around it (seed 303: 124 CZ left). Those gates are still
  inside one cluster, so the components are no larger than before, and the readout is still
  exact.

Only rounding is approximate. It also rounds other near-monomial gates: it reports a summed
local loss of 0.105 on seed 301. So what it reads is close to, but not exactly, the circuit
with the rounded masks deleted. On seed 301:
- its surrogate weight is 0.2053;
- the masks-deleted circuit gives the label 0.2096;
- the exact top-1 is 0.2132.

**A bound says when deleting is safe.** Per cluster, deleting the masks moves the state by
at most

    delta = sum over the cluster's masking sites of ||rot - I|| = sum of 2 sin(|eps|/4)

and the argmax cannot change while `sqrt(2) * delta < sqrt(top1) - sqrt(top2)`. This is the
same triangle-inequality step as v2's certificate. Here it is a weakness: when it holds, a
solver that deletes the masks is guaranteed the right answer.

PENDING_BOUND

**Why this is structural.**
- For exact labels, the residual must be cluster-local, and so is everything the candidate
  keeps. Keeping a mask is therefore exact.
- Deleting is safe within the bound. The generator requires each cluster's top-1 to be at
  least 0.5 and its top1/top2 ratio at least 10, which puts the margin at 0.342 or more
  (0.42–0.48 measured).
- With equal angles on both blocks, the bound then holds up to 4 arcsin(margin/4): 0.34 rad
  at the minimum margin, 0.42–0.48 rad on these circuits.
- The first pass deletes masks only up to 0.29 rad. Both blocks at that angle give
  Δ = 0.29, inside even the minimum margin. **Every mask the first pass deletes is a
  certified deletion.**
- But the second pass always runs, because the candidate stops only when two trials agree.
  It goes to thresholds of 0.32 (masks up to 0.65 rad); passes 3 and 4 go to 0.34 and 0.35
  (0.69 and 0.72 rad). Past the bound, these passes delete masks it does not cover.
- If they then disagree with the first pass, the answer is picked by score and votes among
  the trials, and the first pass's exact reading can lose.

hqp4-v7's acceptance does not stop at the bound either. On the five blocks whose calibration
scan reached 0.6 rad, its measurement at the planted centre:
- first failed at 0.28 rad on seed 305's block A, which it accepted again at 0.6;
- first failed at 0.51 on two blocks (seeds 301 B and 304 A);
- did not fail at all on two blocks (seeds 302 A and 303 B).

So some residuals are both accepted by hqp4-v7 and outside the bound. There, the candidate
is at risk only if deleting the masks actually changes the label, which the bound limits
from above but does not predict. At n = 20, masks of 1.2 rad on both blocks left both labels
unchanged (the n = 20 rows above). PENDING_BX

## 6. What would separate them (not built)

1. **Push the candidate off its exact readout.** `components` gives up when any connected
   component of the rewritten circuit has more than 19 qubits, and the whole circuit then
   goes to its MPS (bond caps 16 to 96, natural or reversed wire order). One cluster of 20 or
   more qubits is enough. Exact labels then need that cluster's 2^20+ statevector for
   training and labelling, 128 times the size of a 13-qubit one, so training would have to
   be cut back. Not tried.
   Whether the candidate's MPS then fails, and whether hqp4-v7's (bond 512) still
   succeeds, is the open question.
2. **A core entangled across the whole register**, with labels certified instead of exact.
   This is presumably closer to the real circuits. But a certificate bounds the residual
   from above, as in v2, which is exactly what keeps it harmless to a solver that deletes it.
3. **Not worth building: training the core against mask deletion.** By the bound in
   section 5, deletion can change a cluster's peak only when delta reaches the margin. At
   the required peak ratios, that means residuals past hqp4-v7's own acceptance bar.

## 7. Limits of this evidence

- **One generator, generated circuits.** Its gaps (generator README) are structural here:
  - the core and the residual are cluster-local, so labels can be exact;
  - top-1 is about 0.2–0.25 rather than 0.5–0.6;
  - there are two mirror blocks.

  The validator's hidden circuits may differ in any of these.
- **Small sample.** PENDING_SAMPLE_COUNT circuits; counts only, no statistics.
- **Calibration is approximate.**
  - The angle is set against the error at the planted centre, on a calibration circuit
    whose core is untrained.
  - The trained circuit and hqp4-v7's own census centres give different values. All three
    are reported.
  - On some blocks the error jumps over the target band.
- **Not the validator's conditions.**
  - The cap was 1,800 s against the validator's 14,400 s. A run that hit it might finish
    there.
  - CPU only, one host, one job at a time, no Docker. Both solvers ran natively with their
    pinned dependencies.
- **Execution class** `CLASSICAL_SIMULATOR` throughout. Nothing here is a hardware result.

## 8. Files and reproduction

| Path | What it is |
|---|---|
| `generator/hqp_gen.py` | Generator v3 (schema `horus.hqp.generated_circuit.v3`) |
| `generator/verify_generated.py` | Exact whole-circuit check for n ≤ ~24, now also comparing p1 and p2 |
| `generator/trace_provenance.py` | Follows every planted gate through hqp4-v7's stages |
| `generator/calib_concentration.py` | Core concentration, band-trained against frozen layer 1 |
| `generator/README.md`, `generator/ACCEPTANCE.md` | Design, deviation, validation, calibration, acceptance |
| `bench/calib_residual.py` | Per-block masking-angle search against hqp4-v7's `mkred_multi.py` |
| `bench/run_v3_case.sh` | One case end to end: calibrate, generate, measure, run both solvers, score |
| `bench/results/v3/` | Rows, calibration and measurement records, traces, circuit and tool hashes (its README lists them) |

Every circuit regenerates from its seed and angles:
`python3 -I generator/hqp_gen.py --n 52 --seed <s> --mask-eps <eps_A> <eps_B> [--extra-core-cz 16] --out <path>`,
with the angles from `bench/results/v3/rows.jsonl`. PENDING_REGEN

The two archives under `quantum-research/` (`Enigma_Peak_Solver.zip`, `Enigma_Private_QA.zip`)
were not modified; their SHA-256 still begin `7475c4f1` and `31ee98d0`. No sample circuit,
sample answer or contest submission is stored here, and nothing was pushed or submitted.
