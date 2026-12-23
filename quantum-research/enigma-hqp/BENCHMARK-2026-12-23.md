# Enigma HQP: peak-solver audit, generator v2 and out-of-sample benchmark

Date: 2026-12-23. Node Beta (WSL2, 24 vCPU, 9.7 GiB RAM, CPU only, no Docker).
Every run here is `CLASSICAL_SIMULATOR`.

> **Note (later the same day).** Generator v3 supersedes v2; see
> [`BENCHMARK-V3-2026-12-23.md`](BENCHMARK-V3-2026-12-23.md). Every v2 command in
> this report, and `bench/results/circuits.sha256`, refers to the generator at
> commit `e0eac8c` (`git show e0eac8c:quantum-research/enigma-hqp/generator/hqp_gen.py`).
> One more v2 property was measured afterwards: 93–100% of each block's couple
> CZs sat in its G3 half (seeds 201–203), which v3 fixes.

- Nothing was pushed or submitted.
- Neither ZIP archive was modified; their SHA-256 values were re-checked after
  all runs.
- The nine public sample circuits stayed held out. They appear only in the
  candidate's in-sample check (sections 1 and 3), and nothing was tuned on them.

## Summary

- **Audit: no copying found in `Enigma_Peak_Solver.zip`.**
  - It imports only numpy and the standard library, and makes no network or
    subprocess calls. Its licence notices are complete.
  - No file matches the published AGPL solutions or our own repos.
  - It overlaps conceptually with published work, which matters under the
    contest's IP rules (§5.1, §5.3).
  - Its 9/9 on the public samples is in-sample: its parameters were tuned on
    them.
- **Generator v2 fixes the three defects measured in v1.** Those were twin
  starvation, undo artifacts and 1e-14 residuals. On a generated n = 52 circuit,
  the published level-4 solver now:
  - strips both mirror blocks and hands 101 CZ to its readout (97 core + 4
    leaked; v1 handed 239);
  - recovers the planted peak exactly, in 150 s.
- **The residual target (1e-5 to 1e-4) is only partly met.**
  - Certified circuits give applied excision errors of 8e-15 to 8.5e-6 (six
    circuits, 12 excisions; one reaches the real round-1 range).
  - The uncertified "band" profile gives about 1e-6 in a full solve (up to
    1.8e-4 for single blocks).
  - The label certificate and the residual level pull against each other.
- **Out-of-sample head-to-head, 5 fresh n = 52 circuits.**
  - Both solvers found the planted peak on all five (Hamming 0).
  - The candidate took 0.19–0.31 s per circuit; the published level-4 solver
    (hqp4-v7) took 175–325 s.
  - The candidate gets there by reducing each circuit to a product state. That
    works because the generated core's peak is its own input string, so this
    set cannot separate the two solvers on accuracy (section 3).

## 1. IP and licence audit of `Enigma_Peak_Solver.zip`

Archive: `quantum-research/Enigma_Peak_Solver.zip`, 42,751 bytes,
SHA-256 `7475c4f1d0ce9fe36bc9f0118caa9827279365a9e7c40fa3efffd24b2a9a7b11`.
It was audited from an extracted scratch copy; the archive itself was not
modified and its hash was re-checked afterwards. The companion
`Enigma_Private_QA.zip` (SHA-256 `31ee98d0…610f`) was also left unmodified.

**Contents (8 files).** `Dockerfile`, `NOTICE.txt` (2,201 lines),
`calibrate.py` (development only), `circuit.py`, `hardening_quantum_proof.py`
(262 lines, entry point, `WALL_SECONDS = 14000`), `mps.py`, `reduce.py`,
`requirements.txt` (a single hash-pinned `numpy==2.5.4`).

**What the code does.** It applies lossy local rewriting of near-monomial gates
(`squash`), recognises SWAP triples and turns them into wire exchanges, and does
local folds and pair cancellation. It then reads the result out exactly, per
component of at most 19 qubits, or with an MPS beam otherwise. The final answer
is a vote across four `PROFILES` whose parameters were tuned by hand on the nine
public sample circuits. `NOTICE.txt` says so itself ("in-sample").

**Behaviour.**
- All Python was read.
- Imports are the standard library and numpy only.
- There is no network access, `subprocess`, `eval`/`exec`, `pickle` or
  environment reading.
- It reads only its challenge input (from its arguments, or
  `/challenge_input/challenge_input.json` in container mode) and the QASM file
  that input names. `calibrate.py` reads circuit files, but only during
  development; the solver never imports it.
- Nothing reads `NOTICE.txt`.
- The `Dockerfile` uses `python:3.12-slim-bookworm`, a hash-pinned install and a
  non-root `miner` user (uid 10001).

**Provenance.**
- Every Python file was compared against `qbittensor-labs/hqp-solutions`
  @ `dc9676d` (173 .py files, AGPL-3.0), `qbittensor-labs/enigma` @ `874f21e`
  (203, MIT), `horus` (376), `dnalang-core` (99) and `peaked-portal` (39).
- No file matches exactly. Shared lines are generic, and the longest shared run
  is 2 lines.
- `NOTICE.txt` covers the solver's own header, the Enigma MIT notice and the
  CPython, NumPy, OpenBLAS, LAPACK, GCC runtime, libquadmath, Apache-2.0, BSD-3
  and CC0 texts.
- There are no binary blobs. "AGPL" appears only inside GPL-3 §13.

**Conceptual overlap to flag (not copying).** Decoy-pair and SWAP removal,
mirror location and MPO/MPS readout are also the techniques of the published
AGPL solutions and of the local peaked-portal work. Under Enigma rules §5.1
(submitting assigns IP to qBitTensor Labs) and §5.3 (winners are published under
AGPL), anything submitted should be checked for originality against those
sources.

**Not verified.**
- The Docker build was not run: there is no Docker on this host.
- `Enigma_Private_QA/recheck.sh` was read but not run. Without Docker it exits
  3; with Docker it would fetch `enigma@874f21e` from GitHub and pip-install.
- The pasted claim "9/9" was reproduced natively (below), not in the container.

**In-sample check (reproduced natively).** All 9 public samples were run
network-free (`unshare -rn`) with the archive's pinned numpy, in a clean
environment. All 9 were graded REPRODUCED (Hamming 0) by an independent
decoder, in 0.09–2.00 s each. This is **in-sample**: the four profiles were
tuned on exactly these circuits, so it says nothing about generalisation.
Section 3 is the out-of-sample test.

## 2. Generator v2 (what changed, what it achieves)

Details are in [`generator/README.md`](generator/README.md) and
[`generator/ACCEPTANCE.md`](generator/ACCEPTANCE.md). The fixes followed what
`generator/trace_provenance.py` measured on v1, combined with the published
solver's own excision and fit code:

- **a) Mirror twins.** G3 is now the exact relabelled dagger, with block θ kept
  in [0.9, π−0.9] and only exact gauge rewrites applied (Rz sweeps, X frames).
  The solver's ≥3-evidence envelope now absorbs the full outer shells. 1 twin
  pair was left outside the cuts, against 33 + 43 in v1. 4 mirror CZs leaked to
  the readout, against 155.
- **b) Core artifacts.** Core wire pairs are unique, and couples sit only on
  pairs no host CZ uses, compensated exactly. Undo now removes exactly the 426
  couple CZs and snaps exactly the 426 fillers, touching 0 host gates. v1
  removed 16 host CZs and snapped 29 host gates.
- **c) Residuals and asymmetry.** Deep masking sites, asymmetric block sizes
  (±12%) and a 20% SWAP-gadget stagger. Round 0 now has six competing
  candidates with different cuts (475–672 CZ) and errors (2e-8 to 2e-4).
  Labels carry a rigorous certificate, η < (√p1 − √p2)/√2.
- **Validation.**
  - n = 20, exact statevector: 3/3 seeds Hamming 0 at the default settings.
  - With every lossy dial at 0, the full-circuit ratio equals the ideal to
    every printed digit, which tests the exact rewrites.
  - The uncertified band profile gave Hamming 0 on 6/6 seeds.
  - n = 52, published solver: planted peak exact in 150 s, both profiles.

**Not met: the residual level.** The solver's rsum2 truncation strips
any deep residual below its cutoff, and edge residuals are fitted away. Model
error comes only from the debris of strong deep residuals, and it is steep in
the masking angle. In full solves on seed 101 the applied errors were:

| Profile | η vs certificate bound | Round 0 | Round 1 |
|---|---|---|---|
| default (certified) | 0.385 < 0.482 | 3.4e-8 | 1.6e-7 |
| band, 2 × 0.5 rad (uncertified) | 1.014 > 0.482 | 2.9e-6 | 1.3e-6 |
| real d4_s15 / d4_s16 | — | 5.6e-5 / 9.0e-5 | 7.0e-6 / 5.7e-6 |

## 3. Out-of-sample head-to-head: 5 fresh generated circuits

**Setup.**
- **Circuits.** `generator/hqp_gen.py --n 52 --seed 201…205` with the
  certified defaults, generated after the generator was final. Neither solver,
  nor any tuning step, had seen them. Each has 5,131 gates and 1,835 CZ, and
  every label is certified (η 0.26–0.35 against bounds 0.32–0.44).
- **Candidate.** The extracted ZIP, run the way its Dockerfile runs it
  (`python -B -E`, numpy 2.5.4, one BLAS thread), network-free.
- **hqp4-v7.** Run as in [`generator/ACCEPTANCE.md`](generator/ACCEPTANCE.md):
  a native rebuild of its Docker pins, network-free, with its own watchdog.
- **Same conditions for both.** A 1,800 s cap per run, one job at a time on one
  host.
- **Grading.** `bench/score.py` compares each answer with the planted peak in
  both bit orders. Both solvers' answers matched as emitted, in forward order.

**Results.**

| Seed | Ideal top-1 prob. | Ideal top1/top2 | Candidate wall | Candidate Hamming | Candidate surrogate weight | hqp4-v7 wall | hqp4-v7 Hamming | hqp4-v7 logged top1/top2 |
|---|---|---|---|---|---|---|---|---|
| 201 | 0.624 | 13.1 | 0.31 s | 0 | 0.916 | 195.2 s | 0 | 11.62 |
| 202 | 0.584 | 18.0 | 0.19 s | 0 | 0.877 | 325.2 s | 0 | 19.73 |
| 203 | 0.575 | 15.8 | 0.30 s | 0 | 0.917 | 210.2 s | 0 | 17.76 |
| 204 | 0.628 | 22.0 | 0.25 s | 0 | 0.888 | 195.2 s | 0 | 30.81 |
| 205 | 0.478 | 8.5 | 0.26 s | 0 | 0.872 | 175.2 s | 0 | 8.3 |

| Seed | Candidate: CZ left after rewriting | readout | local loss sum | agreeing / distinct | hqp4-v7: applied excision errors (round 0, round 1) | CZ to readout (core + leaked) | attempts |
|---|---|---|---|---|---|---|---|
| 201 | 0 | components | 0.620 | 2 / 1 | 3.8e-07, 1.8e-08 | 97 (97 + 0) | 1 |
| 202 | 0 | components | 0.531 | 2 / 1 | 3.2e-08, 6.6e-09 | 123 (97 + 26) | 1 |
| 203 | 0 | components | 0.654 | 2 / 1 | 2.3e-12, 2.4e-10 | 99 (97 + 2) | 1 |
| 204 | 0 | components | 0.699 | 2 / 1 | 1.3e-07, 8.5e-06 | 107 (97 + 10) | 1 |
| 205 | 0 | components | 0.755 | 2 / 1 | 5.6e-10, 7.7e-15 | 101 (97 + 4) | 1 |

- candidate: 5/5 exact; wall median 0.26 s (range 0.19–0.31 s)
- hqp4-v7: 5/5 exact; wall median 195.2 s (range 175.2–325.2 s)

- **Candidate weight.** The candidate's "surrogate weight" is the peak
  probability of its own reduced circuit. Its code says "Surrogate weights are
  not certificates".
- **hqp4-v7 ratio.** The top1/top2 that hqp4-v7 logs is from its readout of the
  remaining circuit.
- **Ideal values.** Exact, from the generator.

**Checks.**
- **Isolated re-runs.** The candidate was re-run on each circuit sitting alone
  in an otherwise empty folder, with no meta or tag file anywhere near it. All
  five answers were identical.
- **Acceptance circuits.** On the two seed-101 circuits (default, and the
  uncertified band profile) the candidate was also exact, in 0.22 s and
  0.24 s; hqp4-v7 took 150.3 s and 150.2 s.

**Reading it.**
- **Accuracy.** Both solvers recovered the planted peak exactly on all five
  circuits.
- **Speed.** The candidate answered in 0.19–0.31 s per circuit (median 0.26 s),
  and hqp4-v7 in 175–325 s (median 195 s), roughly 750 times longer. hqp4-v7's
  slowest run (seed 202) handed 123 CZ to its readout, because 26 mirror CZs
  leaked past its cuts.
- **How the candidate gets there.** Its rewriting (SWAP-triple recognition,
  folds, pair cancellation and lossy snapping of near-monomial gates; see
  section 1) left **0 CZ** on all five circuits. A circuit with no CZ is a
  product state, so its answer is the qubit-by-qubit argmax of a product-state
  approximation. That is the right answer here because the generated core is
  near-classical: its peak equals its own input string (generator gap 3). Its
  surrogate weight (0.87–0.92) overstates the true top-1 probability
  (0.48–0.63).
- **How hqp4-v7 gets there.** It verifies every excision against its own model
  (applied errors 8e-15 to 8.5e-6 here, against its 0.1 bar) and then simulates
  the 97–123 CZ that remain. Its logged ratio came within −11% to +40% of the
  ideal one.
- **In-sample context (not part of the benchmark).** In the earlier 9/9 run on
  the two real level-4 samples, the candidate's rewriting left 10 and 4 CZ
  (surrogate weights 0.50 and 0.25), where hqp4-v7 read out 99 and 95. Real
  level-4 circuits also collapse almost completely under its rewriting; the
  generated ones collapse a little further. The generator was not changed in
  response to this.

**What this shows, and what it does not.**
- **It shows** the candidate is not just memorising the nine public samples. On
  unseen circuits built the way the published solver describes, it finds the
  planted peak, in well under a second.
- **It does not show** that the candidate holds up where its lossy rewriting
  would change the answer: residuals strong enough to survive its snapping, a
  core whose peak is not its own input string, or whatever the validator's
  hidden circuits look like. **This generated set cannot tell the two solvers
  apart on accuracy.** A generator whose core peak differs from its input
  string (v3) is the next test that could.

## 4. Limits of this evidence

- **Generated circuits, one generator.** Its known gaps (generator README) all
  favour shortcuts:
  - mirror twins are exact;
  - the certified masking sits below the real residual level;
  - the core's peak is its own input string.

  The validator's hidden circuits may differ in any of these ways.
- **Small sample.** Five circuits; counts only, no statistics.
- **Not the validator's conditions.**
  - Each run was capped at 1,800 s; the validator allows 14,400 s.
  - CPU only, on one host, one job at a time.
  - The published solver used up to 24 threads. The candidate ran with one BLAS
    thread, as its Dockerfile sets.
  - Neither Docker image was built: there is no Docker here. Both solvers ran
    natively with their pinned dependencies.
- **Labels.** All five benchmark labels are certified (η < bound). The band
  profile's labels are not; there, the evidence is the exact n = 20 checks and
  agreement between solvers.
- **Execution class** `CLASSICAL_SIMULATOR` throughout. Nothing here is a
  hardware result.

## 5. Files and reproduction

| Path | What it is |
|---|---|
| `generator/hqp_gen.py` | Generator v2 (schema `horus.hqp.generated_circuit.v2`) |
| `generator/verify_generated.py` | Exact whole-circuit check, n ≤ ~24 |
| `generator/trace_provenance.py` | Follows every planted gate through the published solver's stages |
| `generator/calib_concentration.py` | Core-concentration table |
| `generator/README.md`, `generator/ACCEPTANCE.md` | Generator design, calibration, acceptance |
| `bench/` | Run scripts, scorer, `measure_D` probe, and `results/` (scores, traces, circuit hashes) |
| `refuted-clifford-frame-detector/README.md` | Now carries a dated correction to its stated cause |

Every circuit here regenerates byte-for-byte from its seed:
`python3 -I generator/hqp_gen.py --n 52 --seed <s> --out <path>`. The band
circuit adds `--mask-sites 2 --mask-eps 0.5 --allow-uncertified`. All seven
were regenerated from the committed generator and matched
`bench/results/circuits.sha256` (numpy 2.3.5, Python 3.14.4).

No sample circuit, sample answer or contest submission is stored here.
Nothing was pushed or submitted.
