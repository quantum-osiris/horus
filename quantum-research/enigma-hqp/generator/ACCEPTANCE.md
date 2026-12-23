# Acceptance: published level-4 solver on generated circuits (v2)

**Solver.** `hqp-solutions` @ `dc9676d`, `solutions/level-4`, build `hqp4-v7`,
CPU only. It was rebuilt natively from its Dockerfile pins (torch 2.14.0+cpu,
numpy 2.2.6, qiskit 1.4.5, quimb 1.11.2), because there is no Docker on this
host.

**Run conditions.**
- Network-free (`unshare -rn`), with a clean environment.
- Each run was capped at 1,800 s: the watchdog emits at 1,700 s and no new
  attempt starts after 1,500 s. The validator itself uses 13,500 s and
  13,200 s inside a 14,400 s wall.
- Node Beta (WSL2), 24 vCPU, 2026-12-23. Execution class
  `CLASSICAL_SIMULATOR`.

**Instances.** Seed 101, n = 52, 5,131 gates, 1,835 CZ, the same circuit
structure in both profiles:
- *default* `hqp_gen.py --n 52 --seed 101`: label certified (η 0.385 < bound
  0.482), mask angles 0.518 rad on block A and 0.222 on block B;
- *band* `--mask-sites 2 --mask-eps 0.5 --allow-uncertified`: **label not
  certified** (η 1.014).

The ideal top1/top2 is 34.8 and the ideal top-1 probability 0.673.

## Verdict

| Criterion (task) | default (certified) | band (uncertified) | Real d4 (s15 / s16) |
|---|---|---|---|
| Planted peak recovered exactly | **yes**, Hamming 0 | **yes**, Hamming 0 | — |
| Wall time < 5 min | **150.3 s** | **150.2 s** | 150.1 s / 270.2 s |
| CZ handed to readout ~95–100 | **101** (97 core + 4 leaked) | **101** (97 + 4) | 99 / 95 |
| Applied excision model error 1e-5 to 1e-4 | **no:** 3.4e-8, 1.6e-7 | **no:** 2.9e-6, 1.3e-6 | 5.6e-5, 7.0e-6 / 9.0e-5, 5.7e-6 |
| Round-0 selection non-trivial | yes: 6 candidates, all excised, 475–672 CZ, errors 2e-8 to 4e-5 | yes: same 6, errors 3e-7 to 2e-4 | 1 of 6 succeeded (s16, round 0) |

Three of the four numeric targets are met in both profiles. **The
residual-level target is not met.** The band profile brings the applied errors
to within one order of magnitude of the real round-1 values, but only by giving
up the label certificate. See the README's Calibration section for why the
solver's own truncation makes the residual level steep in the masking strength.

## Stages (default profile; the band profile is identical apart from the errors)

| Stage | Kind | Centre | Window | CZ after | Model error (default / band) |
|---|---|---|---|---|---|
| undo + fold | — | — | — | 1,409 | — |
| round 0 | census | 3,460 (block B) | 1,200 | 737 | 3.41e-8 / 2.88e-6 |
| round 1 | midpoint | 901 (block A) | 1,200 | 101 | 1.57e-7 / 1.26e-6 |
| p9solve | — | — | — | read 101 CZ | ratio 27.9 / 30.6 (ideal 34.8) |

The round-0 candidates were 3 census (1,005, 1,485, 3,460), 2 net (797, 3,415)
and 1 net-whole (797). The 1,485 census hit is spurious: it excised 475 CZ with
8 residual gates at 3.6e-5 (default) or 1.9e-4 (band), and in round 1 it was
rejected as a trivial cut. In round 1 the net candidate (797) would have taken
582 CZ and the census candidate (1,005) 632. The midpoint between them (901)
took all 636 CZ of block A and was applied.

## Provenance (`trace_provenance.py`, default profile)

```
input            : 5131 gates, 1835 CZ  [BLOCK_A 558, BLOCK_B 598, CORE 97, COUPLE 426, SWAP_A 78, SWAP_B 78]
after undo+fold  : 4705 gates, 1409 CZ  [BLOCK_A 558, BLOCK_B 598, CORE 97, SWAP_A 78, SWAP_B 78]
   undo removed  : 426 CZ in 213 pairs  [COUPLE 426]
   undo snapped  : 426 u gates to monomial  [COUPLE 426]
round 0 excision : census centre 3460 window 1200  model_err 3.41e-08
   excised       : 672 CZ  [BLOCK_B 594, SWAP_B 78]   corrections added: 52 gates
   mirror twins  : 298 pairs found, 297 inside the cut, 1 left outside
   angle evidence: all {0: 1, 1: 6, 2: 77, 3: 128, 4: 86}  left-outside {0: 1}
round 1 excision : midpoint centre 901 window 1200  model_err 1.57e-07
   excised       : 636 CZ  [BLOCK_A 558, SWAP_A 78]   corrections added: 52 gates
   mirror twins  : 280 pairs found, 280 inside the cut, 0 left outside
handed to readout: 101 CZ = 97 core + 4 leaked  [BLOCK_B 4, CORE 97]
```

Against v1 (same seed, same solver):

| | v1 | v2 |
|---|---|---|
| Host CZs removed by undo | 16 (CORE 13, BLOCK 3) | **0** |
| Host u gates snapped by undo | 29 (CORE 27, BLOCK 2) | **0** |
| Mirror twin pairs left outside the cuts | 33 + 43 | **1 + 0** |
| Twin evidence | Binomial(4, 0.26) | mostly 2–4 |
| Mirror CZs leaked to readout | 155 | **4** |
| CZ handed to readout | 239 (stalled in p9solve) | **101** (p9solve 77 s) |

## Correction to v1's record

v1's acceptance note said "the excision removes `U` and its relabelled mirror
but not the SWAP network itself". **That was wrong.** The v1 trace shows both
SWAP networks fully excised: 78 CZ in round 0 and 78 in round 1. The 155 leaked
CZs (66 from block A, 89 from block B) were the mirror blocks' outer shells: 33
and 43 twin pairs were left outside the two cuts. The leak was caused by
detuned twins starving the envelope of ≥3-evidence anchors, not by the SWAP
networks. Defect 1's explanation ("the block is still exactly `Pi_tau` times
something") was also incomplete. The solver's rsum2 truncation strips any
residual below its cutoff, which is why detuning gave 1e-14.

## What remains

- **Residual level** (above). Across six certified circuits (seed 101 and the
  five benchmark seeds), the 12 applied excision errors run from 8e-15 to
  8.5e-6. Only one (seed 204, round 1) falls in the real round-1 range, and
  none reaches the real round-0 range.
- **The core is easier than production.** It is cluster-factorised, its top-1
  probability is 0.5–0.7, and its peak equals its own input string (the X-prep
  string relabelled through the blocks; 13 of 13 seeds). The
  published solver still simulates the core in `p9solve`, but a solver that
  snaps small rotations can skip that step (README, gap 3).
- **One seed per profile here.** The five-seed out-of-sample comparison is in
  [`../BENCHMARK-2026-12-23.md`](../BENCHMARK-2026-12-23.md).
