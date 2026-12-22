# HORUS Engineering Takeover v2 — Phase B P0 Gate Report

**Date (UTC):** `2026-12-21`
**Active Branch (all 3 repos):** `horus/takeover-2026-12-21`
**Private Evidence Root (`$EV`):** `/home/osiris/.horus/evidence/p0-wsl-20261221T162618Z-f68b7885`
**Execution Tier for Simulator Checks:** `IDEAL SIM` (`hardware = false`; no QPU or paid cloud executions)

---

## 1. Continuity & Integrity Gate (Re-Verified From Inputs)

| Artifact | Verification Command / Check | Result |
|---|---|---|
| `AGILE/Backlog/OSIRIS-HORUS-P0-2026-12-21.zip` | SHA-256 check | `52a6498520714bd8f3caf0816e14ad526bc57261a6942fb0f2eb06c4cb3725e7` — **MATCH** (`973` entries, `0` unsafe paths) |
| `SHA256SUMS` (extracted bundle) | `sha256sum --quiet -c SHA256SUMS` | **PASS** (`972/972`) |
| `p0/tools/check_release.py` | Clean exit check | Exit `0` (`HOLD production promotion...`) |
| `research_library/prospective/manifest.json` (JCS) | RFC 8785 SHA-256 | `8e4dd097ba9d365585c7df0ef209c42c5c588e2ed55d43e37eb42c5744f4cc7b` (**EXACT MATCH**) |
| Frozen `ideal_results.json` | SHA-256 unchanged | `72f1b80fe49a2e7c7aadf36328f89190bed5b5f67d21e2a24f195ee0abbb3b8b` (**UNMODIFIED**) |

---

## 2. P0-1 through P0-6 Gate Results (WSL2 Verification)

| Gate | Requirement Summary | Authoritative Check & Evidence | WSL Outcome | Notes |
|---|---|---|---|---|
| **P0-1** | Fail-closed malformed histogram ingestion & restart verification (`>=9` bad cases + seeded Bell) | `$EV/extract/p0/tools/restart.py` (`$EV/logs/restart_wsl.json`), `tests/test_research_integrity.py`, `tests/test_research_integrity_ha06.py` | **PASS** | `15/15` restart records verified (`9+` malformed JSON/width/bool/float/duplicate/negative cases fail-closed before completion; seeded Bell `00=90, 11=110`). |
| **P0-2** | Replay identity provenance (source bytes, compiler pin, local delta, IR, QASM, mapping, schedule, seed, shots, simulator) | `$EV/logs/probe_parameterized.json`, `tests/test_research_integrity.py`, `tests/test_parameterized_audit_probes.py` | **PASS** | Untouched Cloud `audit/horus/probe.py` exited `1` on WSL (`ValueError: pin` on revision lock); parameterized `scripts/audit_probes/probe_parameterized.py` exited `0`, `contradictions: []`, `reproduced: true`, `00=90, 11=110`. |
| **P0-3** | Installed `/home/osiris/.local/bin/horus` PTY telemetry (`Unknown` vs `0.0MiB`) & WIP preservation | `$EV/extract/p0/tools/terminal.py` (`$EV/logs/pty_installed_wsl.json`), `$EV/logs/installed_horus_cli.log` | **PASS** | `2` PTYs via `/home/osiris/.local/bin/horus` (`#!/home/osiris/.venvs/osiris/bin/python`), VRAM `{}: Unknown`, `{0}: 0.0MiB`, `{None}: Unknown`, `{1048576}: 1.0MiB`; `horus --help`, `horus engines list` verified from `/tmp`. |
| **P0-4** | Isolated venv verification (`scripts/test_isolated.py`) with pinned Node `v24.22.3` | `scripts/test_isolated.py` in `$EV/isolated_venv` (`$EV/logs/test_isolated_external_venv.log`) | **BLOCKED** | Host WSL has `node v22.24.0`, whereas `scripts/test_isolated.py` fail-closes (`Refusing unpinned Node executable`) on any Node binary other than pinned `v24.22.3` (SHA-256 `acbe4b8d...`). Untouched strict check preserved (R2). |
| **P0-5** | Durable mission/assignment binding (idempotent retransmit; `409 REQUEST_CONFLICT` on payload/kind drift) | `$EV/logs/runtime_probe_parameterized.json`, `tests/test_s5_*` | **PASS** | Untouched `audit/horus/runtime_probe.py` exited `1` (`wrong revision`); `scripts/audit_probes/runtime_probe_parameterized.py` exited `0` (`spawn_calls=1`, `changed_kind=409 REQUEST_CONFLICT`, `changed_text=409 REQUEST_CONFLICT`). |
| **P0-6** | Scheduler W3 traversal budgets & W5 fencing (2-process stale-worker race) + independent review | `$EV/extract/p0/tools/review_workers.py` x2 (`$EV/logs/review_workers_{1,2}.json`) | **PASS** | `15/15` checks passed in two independent runs with identical serialized results (`r1 == r2: True`). |

---

## 3. 116-Circuit Inventory & Cross-Stack Verification (`IDEAL SIM`)

All `116` prospective circuits (`P4: 82` angular echo, `P5: 9` staggered XY4x2, `P6: 25` GHZ-18) were verified in `$EV/wsl_tools/verify_116_circuits.py`, `$EV/logs/oracle_116_wsl.json`, `$EV/logs/clifford_vs_analytic_116.json`, and `$EV/logs/kernel_116_wsl.json`:

1. **Distinctness & Source/IR/QASM Equivalence**:
   - `116` distinct logical circuit IDs, `116` distinct `.dna` SHA-256 digests, `348/348` `.dna/.ir.json/.qasm` byte-identical to `dnalang.compile` re-compilation.
   - All qubit counts, `bit[c]` widths, measurement maps, and rotation parameters verified preserved.
2. **Backend Separation & Exact Analytic Comparison (`<= 1e-12` / `<= 1e-9`)**:
   - **Clifford subset (`18` circuits)** verified **exclusively via stabilizer simulation** (`qiskit.quantum_info.StabilizerState`): max TVD vs analytic reference `1.7763568394002516e-15` (all `<= 1e-9`).
   - **Non-Clifford subset (`98` circuits)** verified via `Statevector` and `AerSimulator(method="matrix_product_state")`: max TVD vs analytic reference `2.8865798640254094e-15`; max `Statevector` vs `Aer MPS` TVD `2.4980018054066022e-15`.
   - **Live `dnalang-core` prospective oracle**: `max_tvd = 2.8865798640254094e-15`, `max_abs_infidelity = 2.4424906541753444e-15`, `0` structural diffs vs frozen `verification.json`.
   - **Quantum Agent Lab TypeScript kernel (`kernel_wrap.mjs`)**: `116` cases checked (`91` simulated `<= 12` qubits, `25` GHZ-18 deferred cleanly as beyond browser limit), `maxTVD = 1.887379141862766e-15`, `maxAbsInfidelity = 4.440892098500626e-16`.
3. **HORUS Shot-Based Sampling & Replay Agreement (`shots = 64`, `seed = 420`)**:
   - `116` initial Aer runs + `116` fresh-subprocess replays = `232` distinct RFC 8785 receipts validated (`replay_stdout: "replayed 116"`).
   - `0` support violations across all `116` circuits (`p_exact == 0` never observed).
   - Exact equivalence (`TVD <= 1e-12` at statevector/stabilizer level) vs **statistical agreement**: `max_64shot_tvd = 0.999755859375` occurs because `64` shots on a `2^{17} = 131,072`-outcome uniform GHZ-18 X-basis state can touch at most `64` bins; multinomial standardized residual stays bounded at `max_standardized_residual = 1.5000000000000018` (`< 3.0`, Poisson/multinomial null consistent).
4. **tau Timing Schedule Regression (`tau_parameterized.py`)**:
   - `1,719` catalog cases verified (`exact_qasm = 1719`, `exact_schedule_matches = 1719`, `whitespace_mutants_rejected = 1719`, `max_tvd = 6.661338147750939e-16 <= 1e-12`; `20` JSONL lines differ from Cloud's `tau_cases.jsonl` by `5.55e-17` float rounding in `tv`).

---

## 4. Phase B.4 & B.5 Defect Fixes & Repository Test Suites

### Fixed / Reconciled Defects
1. **CI `no-numpy` failure in `qpu_qualification.py`**: Added `src/horus/research/_pure_linalg.py` + lazy `_np()` fallback in `src/horus/research/qpu_qualification.py`; verified with `tests/test_qpu_qualification_no_numpy.py` (blocks `numpy` in `sys.modules` + fresh subprocess).
2. **Four archived out-of-range probabilities (`ideal_results.json` indices `[79, 80, 81, 82]`)**: Kept frozen `ideal_results.json` byte-for-byte untouched; added `src/horus/research/probability_domain.py`, quarantined derivative `ideal_results.v2.json` (`receipt_sha256: e3f28573122efe3e0e2d444495b88a32fc2b83497332f5af6866928850c0fdef`), and `tests/test_archived_probability_domain.py`.
3. **Probe parameterization (preserving untouched Cloud probes)**: Added `scripts/audit_probes/{probe_parameterized.py,runtime_probe_parameterized.py,tau_parameterized.py,tau_export_parameterized.mjs}` and `tests/test_parameterized_audit_probes.py`.
4. **HA-06 mock adapter & P0 receipt alignment**: Updated `setUp`/`adapter` in `tests/test_research_integrity_ha06.py` without removing or weakening any assertion (tests both P0 fail-closed `ExperimentError` on tampered receipts and pre-P0 legacy unverified fallback).
5. **Standalone HORUS Vercel failure diagnosis (no redeploy)**: `horus` and `horus-5vdg` under `osirisdnalang-3344s-projects` fail at build with `Error: [PYTHON_ENTRYPOINT_NOT_FOUND]` because HORUS is a loopback Python CLI/daemon, not a Vercel WSGI/ASGI app (`www.quantumagentlab.com` is the sole supported web app).

### Test Suite Totals Observed in This Session

| Repo / Scope | Command | Result | Status Note |
|---|---|---|---|
| `horus` (full suite) | `.venv/bin/python -m pytest -q -p no:cacheprovider --ignore=tests/test_s3_browser_desktop.py` | **Exit `0` (`1,221` outcomes: `1,220` `.`, `1` `s`, `0` failed)** | `test_pty_e2e.py` skipped (`HORUS_TEST_LIVE_OLLAMA` unset). Re-run without double `-q` at Phase I for explicit summary banner. |
| `horus` (`AGILE/plan.py`) | `python3 -I AGILE/plan.py check` + unittest | **PASS (`18` tests, `1.642s`)** | Graph acyclic & card checks pass (`$EV/logs/agile_ci.log`). |
| `dnalang-core` (clean P0 worktree) | Disposable clean checkout (`65a5e5a` + `dnalang-core.patch`): `pytest` + `ruff` | **791 passed in `27.61s`**; `ruff` **0 errors** | Matches Cloud P0 `791` count (`$EV/logs/dnalang_p0_clean_suite.log`). Worktree removed after check. |
| `dnalang-core` (live WIP checkout) | Live tree preserving 6 modified + 409 untracked WIP files | `test_prospective_library.py`: **124/124 passed** (`2.20s`); WIP tests: **48 passed, 3 skipped** (`1.52s`); full `tests/`: **51 failed, 950 passed** (`61.52s`) | All `51` failures arise strictly from `examples/np01_*.dna` & `np02_*.dna` (Dialect E docs in preserved user WIP) matched by `Path("examples").glob("*.dna")`. |
| `quantum-ide` (P0 suite) | `import-prospective --check`, `next typegen`, `tsc --noEmit`, `eslint`, `next build`, `node scripts/run-tests.mjs` | **Exit `0` (`621/621` passed, `0` fail, `0` skip)** | `$EV/logs/qide_p0_suite.log`. |

---

## 5. Phase B Gate Verdict

- **Production Promotion Verdict:** **BLOCKED** — `scripts/test_isolated.py` fails on host `node v22.24.0` vs pinned `v24.22.3`; `horus` standalone Vercel projects lack a Python WSGI/ASGI entrypoint; live `dnalang-core` WIP carries untracked `examples/np0*.dna` failing Dialect-A globs; external promotion requires explicit operator approval (R5).
- **Autonomous Local Engineering (Phases C–I on `horus/takeover-2026-12-21`):** **GO** — Core runtime, 116-circuit compiler/sim/receipt integrity, 1,719-case timing regressions, Quantum Agent Lab (`621/621`), and HORUS full suite (`1,220` passed, `0` failed) are verified locally on WSL2.
