# Enigma HQP: generator v3 and a two-regime out-of-sample benchmark

Runs: 2026-12-23 and 2026-12-24 (UTC). Node Beta (WSL2, 24 vCPU, 9.7 GiB RAM, CPU only,
no Docker). Every run here is `CLASSICAL_SIMULATOR`. This follows
[`BENCHMARK-2026-12-23.md`](BENCHMARK-2026-12-23.md), which benchmarked generator v2.

**Question.** Generator v2 could not tell the two solvers apart: both were exact on every
circuit, because v2's core peaked at its own input string and its masking stayed below the
real residual level. Does a v3 circuit (trained entangled core, exact junction masking,
residuals at and above the level the real d4 samples show) separate the candidate
(`Enigma_Peak_Solver`: `reduce.py` rewriting plus `mps.py` readout) from the published
level-4 solver (`hqp4-v7`)?

**Answer: on time, not on accuracy.**
- **The candidate was exact on all 16 benchmark circuits** (5 realistic, 11 stress), in under
  1 s each. Each time, its rewriting left four disconnected 13-qubit components, which it
  read exactly.
- **hqp4-v7 was exact on every circuit it finished**: 11 of 16 in the original runs, in
  630–1,430 s.
  - On the other 5 it ran out of our 1,800 s cap and sent its all-zeros placeholder: seed
    305 in Regime A, and four of seed 311's five circuits in Regime B.
  - Only one of those, with masks at 0.6 rad, is a failure of its excision. On the other
    four it was still in its MPS stage when it stopped waiting.
  - Two of the four MPS-stage timeouts were rerun with the validator's 14,400 s cap, each as
    the only benchmark job. Seed 305 came out exact in 1,225 s and seed 311's 2e-4 circuit
    in 1,101 s, both inside our cap. Both times the MPS stage ran about three times faster
    than in the first run, on the same input.
  - Counting those reruns, hqp4-v7 solved 13 of the 16 cases. Seed 311's other three
    timeouts (1e-3, the 160-CZ core and 0.6 rad) were not rerun and remain unresolved.
- **Why no more than that:** whatever the candidate keeps of the masking is cluster-local,
  so it still reads it exactly. Deleting the masks moved no label on any circuit, up to 0.6
  rad at n = 52 and 1.2 rad at n = 20 (section 5). Section 6 lists what might separate them.

## 1. What was built

| Requested | Built | Notes |
|---|---|---|
| 4 clusters of 13 qubits, 24 CZ per cluster (96) | yes | two edge-disjoint random spanning trees per cluster (12 + 12 CZ) |
| layer 1 frozen at θ in [0.8, 2.3]; layer 2 trained on an independent graph, 0.85–0.88 per cluster | **no: layer 1 trained inside [0.8, 2.3]** | a frozen layer 1 cannot be undone by an independent layer 2 of the same size: measured 0.09–0.19 per cluster. Trained in the band: 0.62–0.78 per cluster on the 16 benchmark circuits (0.64–0.74 without the 0.6 rad and 160-CZ ones). Kept as `--core-l1 frozen`. |
| PyTorch/SciPy optimiser | numpy adjoint gradients + L-BFGS | the generator's Python has numpy only; the hqp4 environment belongs to the solver under test, so the generator does not use it |
| Hamming(peak without CZs, target) ≥ 15 | enforced (`--min-collapse`, 15 at n = 52) | 16–26 bits on the 16 benchmark circuits |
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
- **Cap.** 1,800 s per run. hqp4-v7's own watchdog emits at 1,700 s, and it stops waiting
  for a running attempt at 1,580 s. The validator allows 14,400 s; seed 305 and seed 311's
  2e-4 circuit were rerun with that cap (sections 3 and 4).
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
    angles of 0.6 rad (outside the masking bound of section 5), and seed 311 with a 160-CZ
    core (16 extra layer-2 CZs per cluster) at the Regime A target.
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
| 305 | 0.133 / 0.276 | 3.9e-5 / 6.3e-5 | 0.46 s, 0, 96 | out of time at 1,581 s: placeholder, 25. Rerun with 14,400 s: 1,225 s, 0 | 3.8e-5, 1.6e-5 | 116 = 96 + 18 + 2 |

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
  - **Rerun with the validator's 14,400 s cap, as the only benchmark job: exact, in 1,225 s.**
    - It made the same two cuts with the same errors and handed the same 116 CZ to p9solve,
      which finished in 1,146 s.
    - That MPS stage ran about three times faster than in the first run: 9 of 108 gates
      after 214 s, against 681 s.
    - The host's load as WSL reports it was no lower during the rerun (load average median
      34, CPU pressure 45%), so the cause of the first run's slowdown is not established.
      Contention those figures cannot see, such as load outside WSL, is a possible
      explanation, not a proven one.
    - Either way, this timeout came from the running conditions, not from the circuit: the
      same input finishes inside our 1,800 s cap.
- **Calibration.**
  - At the planted centres, 4 of the 10 blocks landed in the 5e-5 to 1e-4 band. All ten
    are within 3.0e-5 to 1.3e-4.
  - hqp4-v7 chose its own centres (census and net candidates), where its errors ranged
    from 2.9e-6 to 1.3e-3.

So at the realistic level, v3 separates the two on time, not on accuracy. The candidate
answers in under a second. hqp4-v7 needs 10–23 minutes. On one circuit its first run did not
fit in our cap; a rerun did, in 20 minutes.

## 4. Regime B: stress sweep

Eleven circuits, each with an exact label:
- the sweep: seeds 311–313 at targets 2e-4, 1e-3 and 5e-3;
- seed 311 with both blocks' masks fixed at 0.6 rad;
- seed 311 with a 160-CZ core, at the Regime A target.

Top-1 0.155–0.301, top1/top2 12.9–28.0. Without its CZs, each circuit peaks 16–26 bits from
the label.

| Seed | Setting | Mask angle A / B (rad) | Error at planted centre A / B | Candidate: time, Hamming, CZ left | hqp4-v7: time, Hamming | hqp4-v7: errors it applied | hqp4-v7: CZ it read = core + leaked + its own |
|---|---|---|---|---|---|---|---|
| 311 | 2e-4 | 0.276 / 0.216 | 2.0e-4 / 1.4e-4 | 0.43 s, 0, 96 | out of time at 1,581 s: placeholder, 25. Rerun with 14,400 s: 1,101 s, 0 | 8.0e-6, 1.4e-3 | 102 = 96 + 0 + 6 |
| 312 | 2e-4 | 0.179 / 0.093 | 2.9e-4 / 1.6e-4 | 0.36 s, 0, 96 | 820 s, 0 | 5.4e-8, 1.1e-4 | 111 (no trace) |
| 313 | 2e-4 | 0.148 / 0.109 | 1.4e-4 / 2.3e-4 | 0.37 s, 0, 96 | 1,085 s, 0 | 9.4e-5, 3.0e-4 | 168 = 96 + 42 + 30 |
| 311 | 1e-3 | 0.402 / 0.276 | 6.6e-4 / 7.3e-4 | 0.81 s, 0, 192 | out of time at 1,581 s: placeholder, 25 | 1.0e-3, 3.0e-3 | 102 = 96 + 0 + 6 |
| 312 | 1e-3 | 0.236 / 0.276 | 8.9e-4 / 9.3e-4 | 0.31 s, 0, 96 | 1,430 s, 0 | 8.6e-3, 1.8e-3 | 149 (no trace) |
| 313 | 1e-3 | 0.202 / 0.349 | 1.2e-3 / 6.3e-4 | 0.33 s, 0, 136 | 1,300 s, 0 | 5.9e-3, 2.8e-4 | 188 = 96 + 42 + 50 |
| 311 | 5e-3 | 0.385 / 0.454 | 4.9e-3 / 2.2e-2 | 0.63 s, 0, 248 | 935 s, 0 | 5.9e-4, 1.5e-2 | 144 (no trace) |
| 312 | 5e-3 | 0.276 / 0.322 | 4.2e-3 / 5.1e-3 | 0.39 s, 0, 108 | 980 s, 0 | 2.4e-3, 3.9e-3, 3.9e-3 | 157 (no trace) |
| 313 | 5e-3 | 0.377 / 0.422 | 6.6e-3 / 1.0e-2 | 0.40 s, 0, 204 | 980 s, 0 | 1.3e-3, 2.0e-2 | 160 = 96 + 16 + 48 |
| 311 | masks fixed at 0.6 rad | 0.600 / 0.600 | 4.7e-2 / 3.5e-2 | 0.33 s, 0, 254 | out of time at 1,580 s: placeholder, 25 | 5.3e-3; every cut on block B failed | 720 = 96 + 612 + 12 |
| 311 | 160-CZ core | 0.137 / 0.148 | 5.7e-5 / 8.8e-5 | 0.38 s, 0, 160 | out of time at 1,581 s: placeholder, 27 | 1.1e-4, 5.8e-5 | 210 = 160 + 50 + 0 |

"No trace": `trace_provenance.py` replays hqp4-v7's cuts and stops when its replay differs
from the circuit the solver wrote. That happened on four circuits, so they have no
breakdown. Their totals are counted from the solver's own reduced circuit. On the twelve
traced circuits (Regime A included), the two counts agree.

- **The candidate was exact on all eleven, in 0.31–0.81 s.** Each time it read four
  13-qubit components exactly.
  - The trial it selected kept more CZ as the masks grew: 96 on the small ones, up to 248
    at 5e-3 and 254 at 0.6 rad.
  - Its second trial deleted every mask (96 CZ left; 93 at 0.6 rad) and gave the same
    answer. Its two trials agreed on every circuit.
  - Deleting the masks moved no label, including on the two circuits outside the bound
    (section 5).
- **hqp4-v7 was exact on the seven it finished, in 820–1,430 s.** It accepted errors of up
  to 2.0e-2 on those and still answered exactly.
- **It ran out of time on four, all on seed 311, and sent its placeholder each time.**
  - **2e-4 and 1e-3:** both excisions succeeded and left the core plus 6 of its own CZ
    (102). Its MPS stage then stalled: 2 of 99 gates done after 244–307 s, and no further
    progress line before the solver stopped waiting at 1,580 s. On seed 303, the same
    make-up (core plus 6 of its own) finished in 1,002 s.
  - **2e-4, rerun with the validator's 14,400 s cap as the only benchmark job: exact, in
    1,100.5 s.**
    - It made the same two cuts with the same errors and handed the same 102 CZ to p9solve,
      which finished in 1,021 s (top1/top2 17.88).
    - Its MPS stage reached 2 of 99 gates after 99 s, against 307 s in the first run: about
      three times faster, as with seed 305.
    - The host's load as WSL reports it was again no lower: load average median 34 (29 over
      Regime B), CPU pressure 32%, swap full. Most of that is hqp4-v7's own MPS stage. No
      samples exist for the first run itself, which ended two minutes before sampling
      began.
    - So this timeout, too, came from the running conditions, not from the circuit.
  - **5e-3:** its census cut on block B failed, so it applied a net-centre cut (error
    1.5e-2) and handed over 144 CZ. That MPS stage finished in 776 s. So its time follows
    the circuit its cuts leave, not the residual's size.
  - **0.6 rad:** at the planted centres its measurement accepted both blocks, with model
    errors of 4.7e-2 and 3.5e-2, below its 0.1 bar (`MKRED_MAX_ERR`). In its own run,
    block A came out (error 5.3e-3), but all three cuts it tried on block B failed. Its
    MPS stage got block B whole: 720 CZ, 612 of them from block B and its SWAP network. By
    its last progress line (1,067 s) it had applied 40 of 662 gates. This is the only
    circuit where its excision itself broke.
  - **160-CZ core:** both excisions succeeded (1.1e-4, 5.8e-5). Its MPS stage had applied
    55 of 199 gates at 1,382 s.
- **Calibration.** At the planted centres, 12 of the 18 sweep blocks landed in their band
  (target/√2 to target·√2). All 18 are within 1.4e-4 to 2.2e-2.

So Regime B found no breaking point for the candidate. hqp4-v7 ran out of our cap on four of
the eleven, all on seed 311, with no trend in the residual. Three are MPS-stage timeouts.
One of them, at 2e-4, came out exact when rerun with the validator's cap, in 1,101 s; as
with seed 305 (section 3), that timeout came from the running conditions rather than the
circuit. The other two (1e-3 and the 160-CZ core) were not rerun. The fourth, at 0.6 rad,
is an excision failure.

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
- **It keeps M**, with the inner CZ around it (seed 303: 124 CZ left; up to 254 in
  Regime B). Those gates are still inside one cluster, so the components are no larger than
  before, and the readout is still exact.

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

Here Δ is summed over both blocks (one masking site per cluster in each), and the margin
is (√top1 − √top2)/√2 at the tightest cluster. "Masks deleted" means block A's, block B's
or both blocks' masking rotations replaced by the identity. The Hamming distance is that
circuit's argmax against the label.

| Circuits | Δ | Margin | Certified | Masks deleted: Hamming, A / B / both |
|---|---|---|---|---|
| Regime A, seeds 301–305 | 0.111–0.262 | 0.417–0.483 | 5 of 5 | 0 / 0 / 0 on all |
| Sweep at 2e-4 and 1e-3 (6 circuits) | 0.128–0.339 | 0.432–0.474 | 6 of 6 | 0 / 0 / 0 on all |
| Sweep at 5e-3 (3 circuits) | 0.299–0.419 | 0.413–0.469 | 2 of 3 | 0 / 0 / 0 on all |
| Seed 311, masks at 0.6 rad | 0.598 | 0.426 | no | 0 / 0 / 0 |
| Seed 311, 160-CZ core | 0.143 | 0.477 | yes | 0 / 0 / 0 |
| n = 20, masks 0.02–0.3 rad (4 circuits) | 0.020–0.300 | 0.426–0.514 | 4 of 4 | 0 / 0 / 0 on all |
| n = 20, masks 1.2 rad (2 circuits) | 1.182 | 0.447–0.460 | no | 0 / 0 / 0 on both |

The uncertified 5e-3 circuit is seed 311's: Δ 0.419 against a margin of 0.413. Where the
masks are large, deleting them raises the label's probability: at 0.6 rad, 0.207 against
the exact 0.155.

**Why this is structural.**
- For exact labels, the residual must be cluster-local, and so is everything the candidate
  keeps. Keeping a mask is therefore exact.
- Deleting is safe within the bound. The generator requires each cluster's top-1 to be at
  least 0.5 and its top1/top2 ratio at least 10, which puts the margin at 0.342 or more
  (0.41–0.48 measured at n = 52).
- With equal angles on both blocks, the bound then holds up to 4 arcsin(margin/4): 0.34 rad
  at the minimum margin, 0.41–0.48 rad on these circuits.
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
unchanged (the n = 20 rows above). At n = 52, so did the two circuits outside the bound
(0.6 rad on both blocks, and seed 311 at 5e-3), and the candidate was exact on both
(section 4). No circuit here reached a residual at which deleting the masks changes a label.
If that point exists on these circuits, it lies above 0.6 rad at n = 52 and above 1.2 rad at
n = 20. hqp4-v7's excision had already failed on block B at 0.6 rad.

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
3. **Probably not worth building: training the core against mask deletion.** By the bound
   in section 5, deletion can change a cluster's peak only when Δ reaches the margin. Here
   that means masks of about 0.41–0.48 rad or more on both blocks. On seed 311 at 0.6 rad,
   hqp4-v7's measurement at the planted centres still accepted both blocks (errors 4.7e-2
   and 3.5e-2, below its 0.1 bar), but in its own run its excision failed on block B. So
   such a circuit would more likely defeat both solvers than separate them. One circuit is
   the only evidence for this.

## 7. Limits of this evidence

- **One generator, generated circuits.** Its gaps (generator README) are structural here:
  - the core and the residual are cluster-local, so labels can be exact;
  - top-1 is about 0.2–0.25 rather than 0.5–0.6;
  - there are two mirror blocks.

  The validator's hidden circuits may differ in any of these.
- **Small sample.** 16 benchmark circuits at n = 52 from 8 seeds, plus 6 at n = 20 for the
  exact check. Counts only, no statistics.
- **Calibration is approximate.**
  - The angle is set against the error at the planted centre, on a calibration circuit
    whose core is untrained.
  - The trained circuit and hqp4-v7's own census centres give different values. All three
    are reported.
  - On some blocks the error jumps over the target band.
- **Not the validator's conditions.**
  - The cap was 1,800 s against the validator's 14,400 s. Seed 305 and seed 311's 2e-4
    circuit, rerun with 14,400 s, finished in 1,225 s and 1,101 s. Seed 311's other three
    timeouts were not rerun, so whether they would finish is open.
  - The host was shared. During Regime B, the 1-minute load average had a median of 29 on
    24 vCPUs (maximum 40), and some task was waiting for CPU 23% of the time (median;
    maximum 49%). Swap stayed full. Part of that load is hqp4-v7's own MPS stage (about 22
    threads); the rest is other work on the host. `bench/results/v3/host_load.log` has the
    minute-by-minute record, and `host_load_B_2e-4_s311_cap14400.log` covers seed 311's
    rerun.
  - hqp4-v7's speed was not stable. The reruns of seed 305 and of seed 311 at 2e-4 ran the
    same MPS input about three times faster than their first runs, while WSL's load figures
    were no lower. So those figures do
    not capture what slowed it, and its times and timeouts here are not a fixed measure of
    its speed on this hardware.
  - CPU only, one host, one benchmark job at a time, no Docker. Both solvers ran natively
    with their pinned dependencies.
- **Traces.** On four Regime B circuits, `trace_provenance.py` could not reproduce
  hqp4-v7's cuts, so their CZ totals have no breakdown by role.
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
| `bench/collect_v3_rows.py` | Collects the case directories into `bench/results/v3/rows.jsonl` |
| `bench/results/v3/` | Rows, calibration and measurement records, traces, scores, circuit and tool hashes, host load (its README lists them) |

Every circuit regenerates from its seed and angles:
`python3 -I generator/hqp_gen.py --n 52 --seed <s> --mask-eps <eps_A> <eps_B> [--extra-core-cz 16] --out <path>`,
with the angles from `bench/results/v3/rows.jsonl`. All 16 benchmark circuits were
regenerated this way with the generator as committed, and each QASM and tag file came out
byte-identical to what the solvers were given (`bench/results/v3/regen_check.json`). Seeds
301 and 302 were first generated by an earlier revision of the generator; its output for
them is the same.

**Correction to a script comment.** The header of `bench/run_v3_case.sh` says its fixed-angle
mode (`EPS="a b"` with the target `fixed`) is "for angles past the solver's 0.1 acceptance
bar, where no target can be met". That is wrong. The only fixed-angle case, 0.6 rad, gave
model errors of 4.7e-2 and 3.5e-2 at the planted centres, below the bar (section 4). The
mode is just a fixed angle without calibration. The script is left as it ran, because
`bench/results/v3/tool_hashes.txt` records its hash.

**Provenance.** At 21:40 UTC, during Regime B, another session switched the shared checkout
these scripts ran from to an older `main` that lacked this folder, and fast-forwarded it
within the same second. Git therefore removed this folder's 33 tracked files and wrote them
again, while seed 311's 1e-3 circuit was being generated. The rewritten files are
byte-identical (the folder is the same in the branch commit and in the `main` it was
fast-forwarded to), no log shows a missing file, and that circuit regenerates byte for byte.

The two archives (`Enigma_Peak_Solver.zip`, `Enigma_Private_QA.zip`; not tracked in git) were
not modified; their SHA-256 still begin `7475c4f1` and `31ee98d0`. No sample circuit,
sample answer or contest submission is stored here, and nothing was submitted.
