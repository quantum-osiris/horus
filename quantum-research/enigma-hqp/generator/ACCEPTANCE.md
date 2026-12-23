# Acceptance: published level-4 solver on a generated circuit

Instance: `--n 52 --seed 101 --concentration 0.10` (defaults otherwise).
Solver: `hqp-solutions` @ `dc9676d`, `solutions/level-4`, build `hqp4-v7`, CPU
only, rebuilt natively from its Dockerfile pins (torch 2.14.0+cpu, numpy 2.2.6,
qiskit 1.4.5, quimb 1.11.2). Validator deadlines kept (watchdog 13,500 s).
Run started 2026-12-23T09:46:58Z on Node Beta, 24 vCPU.

## Verdict: PARTIAL — obfuscation stripped, readout stalls

**De-obfuscation: passed, and then some.** The solver located both mirror blocks
on the first attempt and excised them:

| Round | Kind | Centre | CZ removed | CZ left | Model error |
|---|---|---|---|---|---|
| 0 | `net` | 1,045 | 590 | 805 | **1.34e-14** |
| 1 | `net-whole` | 1,743 | 566 | 239 | **9.03e-15** |

All four round-0 candidates verified (centres 1,045 and 3,593, both window
sizes). Compare the real samples, where only one candidate in six verified on
`d4_s16` and the applied errors were 5.6e-05 / 9.0e-05 at round 0 and
7.0e-06 / 5.7e-06 at round 1.

**Readout: stalled.** Round 2 found no further candidates at 239 CZ, above the
solver's own stop target of 150, so `p9solve` was handed a remainder 2.4x larger
than the real cases (95-99 CZ, read in 87-110 s). It was still running after
25 minutes and will run to the watchdog unless stopped.

## What this says about the generator

Two defects, both now the top of the fix list:

1. **The mirror factorisation is structurally exact.** Residuals land at machine
   precision (1e-14/1e-15) rather than the 1e-04/1e-06 of real circuits.
   Perturbing `G3`'s angles changes *what* the residual `D` is but not *whether*
   the solver's `Pi_tau . D` model fits, because the block is still exactly
   `Pi_tau` times something. Real circuits carry genuine model mismatch. A ranker
   trained here would see a verification signal far cleaner than production, and
   would learn a threshold that is useless on real inputs. **This is the gap that
   matters most.**

2. **Too much survives excision.** The SWAP networks (78 CZ per block) and the
   core (97 CZ) leave 239 CZ. Real circuits reduce to under 100. The excision
   removes `U` and its relabelled mirror but not the SWAP network itself, so the
   generated remainder is inflated by ~156 CZ of pure obfuscation.

Fixes to try, in order: make the mirror only approximately factorisable (perturb
the *structure*, not just the angles — e.g. insert a few gates inside `G3` that
have no partner in `U`); fold the SWAP network into the mirror so excision takes
it too; cut `core_cz` so the remainder matches the real 95-99.

## Honest reading

Rung 1 (exact labels at n = 20) passed cleanly: the labels are correct and the
obfuscation is near-identity. Rung 2 shows the generated circuits are
*structurally* right but *numerically* too clean, and the remainder too large.
They are not yet a substitute for real difficulty-4 instances, and no ranker
should be fitted on them until defect 1 is fixed.
