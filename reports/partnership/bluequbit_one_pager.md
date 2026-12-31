# [DRAFT — DO NOT SEND OR PUBLISH] BlueQubit Technical Compatibility & Evaluation Brief

**Prepared by:** Agile Defense Systems LLC / HORUS Engineering  
**Status:** Internal draft only — no external contact or submission authorized. Does not claim official partnership, vendor endorsement, or quantum advantage.  
**Session Spend:** `$0.00` (`bluequbit 0.20.0b1` inspected locally + mocked unit verification; `$44.88` promotional balance on `osiris.dnalang@gmail.com` preserved untouched).

---

## 1. Engineering Problem Solved
Quantum optimization and peaked-circuit workflows frequently send circuits to remote GPU backends before checking whether classical structure solves the circuit locally, or without hard cryptographic manifests, cost ceilings, and retry/failure reconciliation.

HORUS separates:
1. **Local-First Structure Solver (`horus/src/horus/research/peaked_solver.py`, `IDEAL SIM`)** — dispatches zero-2Q circuits to an $O(n)$ tensor-product solver (`product_lightcone`), Clifford circuits to polynomial `StabilizerState`, `<= 18q` general circuits to exact `Statevector`, and larger sparse circuits to `AerSimulator(MPS)`.
2. **Dry-Run-Default BlueQubit Adapter (`horus/src/horus/integrations/bluequbit_adapter.py`)** — validates OpenQASM/device limits against `bluequbit 0.20.0b1` metadata before network egress, blocks broker-alias hardware ambiguity (`"quantum"` rejected without explicit authorization), and enforces hash-chained `BudgetLedger` caps (`<= 25%` per run, `<= 70%` pool, `>= 30%` reserve).

## 2. Verified Measurements (`IDEAL SIM`, Mocked SDK Units)
- **Study H1 Peaked Benchmark (`$EV/portfolio_archives/H1/receipt.json`):** `30/30` positive peaked targets recovered (`12q..40q` product `mean p = 0.95628`, `12q..32q` Clifford `mean p = 1.0`, `8q..14q` exact `mean p = 0.972065`, `16q..20q` MPS `mean p = 0.958496`; Wilson 95% CI `[0.886487, 1.0]`) and `30/30` uniform/random negative controls rejected (`Holm p = 9.313e-10`).
- **Compiler Reproducibility (`116` prospective `dna::}{::lang` circuits):** `116/116` exact agreement vs analytic/stabilizer/statevector references (`max_tvd = 2.887e-15`; `24/24` perturbed controls rejected).
- **Adapter Safety Suite:** `10` new solver/adapter unit tests (`test_peaked_solver.py`, `test_bluequbit_adapter.py`) + `4` TypeScript staging tests (`phase-g-reproducibility-bluequbit-peaked.test.mjs`) pass with `0` live spend.

## 3. Honest Limitations & SDK Compatibility Note
- No live remote BlueQubit cloud/GPU job was executed during this takeover verification (`$0.00` spent); cloud polling and retries were verified under mocks only.
- **SDK Note (`0.20.0b1` on Qiskit `2.6.3`):** Accessing `bluequbit.BlueQubitEstimatorV1` raises `AttributeError` on Qiskit 2.x because `BaseEstimator` was removed upstream. Avoid wildcard module introspection over legacy V1 estimator symbols.
- **Leaderboard Note:** Existing Peaked Portal screenshot reflects Rank `6` (`2570/2570`) prior to this session; this toolkit performs zero automated hackathon submissions.

## 4. What Technical Collaboration Could Evaluate Next
Controlled benchmark (subject to explicit approval and `< $11.22` cap) comparing BlueQubit `mps.gpu` and `pauli-path.gpu` against local CPU MPS on genuinely entangled `>28q` non-Clifford circuits where local `bond=128` heuristic fidelity degrades.
