# Acceptance: published level-4 solver on generated circuits (v3)

**Solver.** `hqp-solutions` @ `dc9676d`, `solutions/level-4`, build `hqp4-v7`,
CPU only. It was rebuilt natively from its Dockerfile pins (torch 2.14.0+cpu,
numpy 2.2.6, qiskit 1.4.5, quimb 1.11.2), because there is no Docker on this
host.

**Run conditions.**
- Network-free (`unshare -rn`), with a clean environment, on a copy of the QASM
  alone in its own directory (no label file next to it).
- Each run was capped at 1,800 s: the watchdog emits at 1,700 s and no new
  attempt starts after 1,500 s. The validator itself uses 13,500 s and
  13,200 s inside a 14,400 s wall.
- Node Beta (WSL2), 24 vCPU, 2026-12-23. Execution class
  `CLASSICAL_SIMULATOR`.

**Instance.** Seed 301 of the Regime A set (`../BENCHMARK-V3-2026-12-23.md`):
`hqp_gen.py --n 52 --seed 301 --mask-eps 0.126959 0.0951483`, 5,140 gates,
1,838 CZ (96 core). Exact label; top-1 probability 0.2132, top1/top2 23.1,
cluster top-1 0.642–0.734. Deleting every CZ misses the label by 19 bits.
The masking angles were set by `../bench/calib_residual.py`: at the planted
centres the solver's excision model error is 5.61e-5 (block A) and 4.13e-5
(block B; the error jumps over the 5e-5 to 1e-4 band there, see the README).

## Verdict

| Solver | Answer | Wall | What it read out |
|---|---|---|---|
| `hqp4-v7` | exact (Hamming 0) | 630.3 s | 98 CZ by MPS (`p9solve`, 539 s): the 96 core CZ plus 2 its own corrections added |
| candidate (`Enigma_Peak_Solver`, for comparison) | exact (Hamming 0) | 0.43 s | 96 CZ left (the core) after its rewriting, read as four exact 13-qubit components; surrogate weight 0.2053 |

The published solver recovers the planted peak of a v3 circuit with residuals at the real
d4 level, so the generator passes acceptance. hqp4-v7's logged top1/top2 (15.7, from 1,000
samples) is within 32% of the exact ratio (23.1).

## Stages

| Stage | Kind | Centre | Window | CZ after | Model error |
|---|---|---|---|---|---|
| undo + fold | — | — | — | 1,412 | — |
| round 0 | census | 3,540 (block B) | 1,200 | 718 | 2.90e-6 |
| round 1 | census | 1,050 (block A) | 1,200 | 98 | 5.49e-5 |
| p9solve | — | — | — | read 98 CZ in 539 s | ratio 15.71 (exact 23.1) |

Total 627.7 s inside the solver (630.3 s wall). Round 0 had six candidates
(census 3,540 and 1,050, net 1,018 and 3,456, and their whole-circuit
variants), all excised, with errors 2.3e-6 to 5.5e-5. The solver applies the
lowest, so its applied errors (2.9e-6, 5.5e-5) differ from the planted-centre
calibration (4.1e-5, 5.6e-5).

## Provenance (`trace_provenance.py`)

| Stage | CZ by role |
|---|---|
| input | BLOCK_A 544, BLOCK_B 616, CORE 96, COUPLE 426, SWAP_A 78, SWAP_B 78 (1,838) |
| after undo + fold | BLOCK_A 544, BLOCK_B 616, CORE 96, SWAP_A 78, SWAP_B 78 (1,412): all 213 couples removed |
| round 0 excised | BLOCK_B 616, SWAP_B 78, plus 52 correction gates; 309 mirror-twin pairs, all inside the cut |
| round 1 excised | BLOCK_A 544, SWAP_A 78, plus 63 correction gates; 273 mirror-twin pairs, all inside the cut |
| handed to readout | CORE 96, NEW 2 (98) |

Every mirror and SWAP CZ was removed, none leaked, and no core CZ was lost. The two
"NEW" CZs come from the solver's own measured-D corrections. The trace itself took 0.3 s.

## Against v2

| | v2 (seed 101) | v3 (seed 301) |
|---|---|---|
| CZ handed to readout | 101 (97 core + 4 leaked mirror CZ) | 98 (96 core + 2 from its corrections; none leaked) |
| Applied excision errors | 3.4e-8, 1.6e-7 | 2.9e-6, 5.5e-5 |
| Real d4 (s15 / s16) | 5.6e-5, 7.0e-6 / 9.0e-5, 5.7e-6 | |
| p9solve time | 77 s | 539 s |
| Whole solve | 150 s | 628 s |
| Core peak equals its own input string | yes | no |

The readout is about seven times slower, because the core is now entangled
inside each cluster and the clusters are interleaved along the wire order.
