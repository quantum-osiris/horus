# HORUS Engineering Takeover v2 — Master Progress Ledger

**Active Branch (all 3 repos):** `horus/takeover-2026-12-21` (main untouched across all repos)
**Private Evidence Root (`$EV`):** `/home/osiris/.horus/evidence/p0-wsl-20261221T162618Z-f68b7885`
**Paid External Spend (Session Total):** **`$0.00`**

---

## A. Baseline
- **Host & Runtimes ([00_baseline.md](00_baseline.md)):** WSL2 `Ubuntu-D` (`Linux 6.18.58.1-microsoft-standard-WSL2`, Python `3.14.4` in `horus/.venv` and `/home/osiris/.venvs/osiris`, `node v22.24.0`, `bwrap`, `ollama 0.40.21`).
- **Pre-Takeover Preservation (R3):** Snapshotted dirty/untracked WIP across all 3 repos onto `backup/pre-takeover-2026-12-21` + `$EV/backups/` archives (`horus` @ `71f1916` / backup `3cfbdbb`; `dnalang-core` @ `f9cf3ba` / backup `d9475a9`; `quantum-ide` @ `5f34bdb` / backup `72d255b` + git stash). Switched all 3 to `horus/takeover-2026-12-21` and reconciled all P0 patches cleanly.
- **Installed Launcher:** `/home/osiris/.local/bin/horus -> /home/osiris/src/quantum-osiris/horus/.venv/bin/horus` (`horus 0.1.0`), verified via `horus --help`, `horus engines list`, and PTY probe (`$EV/logs/installed_horus_cli.log`, `$EV/logs/pty_installed_wsl.json`).

## B. P0 Results (`[01_p0_gate.md](01_p0_gate.md)`)
- **Continuity Inputs:** `OSIRIS-HORUS-P0-2026-12-21.zip` SHA-256 `52a6498520714bd8f3caf0816e14ad526bc57261a6942fb0f2eb06c4cb3725e7` matched (`972/972` `SHA256SUMS` passed).
- **Criteria P0-1..P0-6:** `P0-1` (**PASS**, `15/15` restart fixtures), `P0-2` (**PASS**, parameterized `probe_parameterized.py` `contradictions: []`, `00=90, 11=110`), `P0-3` (**PASS**, installed PTY `Unknown`/`0.0MiB`), `P0-4` (**BLOCKED**, host `node v22.24.0` vs strict pinned `v24.22.3` SHA-256 `acbe4b8d...` in `scripts/test_isolated.py`), `P0-5` (**PASS**, `409 REQUEST_CONFLICT`, `spawn_calls=1`), `P0-6` (**PASS**, `review_workers.py` `15/15` x2 identical).
- **116-Circuit Verification (`IDEAL SIM`):** `116` distinct IDs/digests (`P4: 82`, `P5: 9`, `P6: 25`), `348/348` byte-identical files, `18` Clifford via `StabilizerState` (`max_tvd=1.776e-15`), `98` non-Clifford via `Statevector` + `Aer MPS` (`max_tvd=2.887e-15`, `max_sv_vs_mps_tvd=2.498e-15`), TS kernel `91` `<=12q` (`maxTVD=1.887e-15`), `232` HORUS shot+replay RFC 8785 receipts (`0` support violations; `max_64shot_tvd=0.999756`, `max_standardized_residual=1.500`), `1,719` tau schedule checks (`max_tvd=6.661e-16`).

## C. Changes, Defect Fixes & Final Regression Counts
- **Phase B.5 Defects:**
  - `src/horus/research/_pure_linalg.py` + `qpu_qualification.py` lazy `_np()` fallback (`tests/test_qpu_qualification_no_numpy.py`: fixes CI `no-numpy` failure).
  - `src/horus/research/probability_domain.py` + `ideal_results.v2.json` (`tests/test_archived_probability_domain.py`: quarantines indices `[79, 80, 81, 82]` while leaving frozen `ideal_results.json` untouched at SHA-256 `72f1b80f...`).
  - `scripts/audit_probes/{probe,runtime_probe,tau}_parameterized.py` + `tau_export_parameterized.mjs` + `cn01_recompute.py` (`tests/test_parameterized_audit_probes.py`), preserving untouched Cloud probes.
  - Reconciled `tests/test_research_integrity_ha06.py` without weakening assertions against P0 receipt/IR checks.
  - Diagnosed standalone `horus`/`horus-5vdg` Vercel failures (`[PYTHON_ENTRYPOINT_NOT_FOUND]`): no WSGI/ASGI app in HORUS CLI repo; no redeploy performed.
- **Phase C Bounded Controller (`[loop_log.jsonl](loop_log.jsonl)`):**
  - `src/horus/quality/bounded_loop.py` + `tests/test_bounded_improvement_controller.py` (`5/5` passed).
  - Executed 2 hash-chained kept iterations on `src/horus/engine/tools.py`: (1) `DEFECT-TOOLBOX-RESOLVE-OSERROR` (`0 -> 3`, `tests/test_toolbox_missing_path_error.py`), (2) `DEFECT-TOOLBOX-READ-TOCTOU-OSERROR` (`0 -> 2`, `tests/test_toolbox_read_oserror.py`), with frozen tests passing.
- **Final Regression Sweep Observed After Final Code Edits:**
  - **`horus`**: `.venv/bin/python -m pytest -p no:cacheprovider -o addopts="" -q --ignore=tests/test_s3_browser_desktop.py` -> **`1290 passed, 1 skipped, 4 warnings, 28 subtests passed in 604.51s`** (`test_pty_e2e.py` skipped without `HORUS_TEST_LIVE_OLLAMA=1`; `$EV/logs/horus_final_suite.log`).
  - **`dnalang-core`**: clean P0 worktree `65a5e5a + patch` -> **`791 passed in 27.61s`**, `ruff` 0 errors (`$EV/logs/dnalang_p0_clean_suite.log`); live WIP checkout `test_prospective_library.py` + WIP tests -> **`172 passed, 3 skipped in 2.73s`** (`$EV/logs/dnalang_final_targeted.log`; full suite hits 51 failures strictly due to user's 42 untracked `examples/np0*.dna` Dialect-E docs in preserved WIP).
  - **`quantum-ide`**: `node scripts/run-tests.mjs` -> **`625 passed, 0 failed, 0 skipped`**, `tsc --noEmit` -> **`0` errors**, `eslint` -> **`0` errors**, `next build` -> **PASS** (`$EV/logs/qide_final_tests.log`, `qide_phase_g_build.log`).
  - **Secret Scan & Diff Check:** `0` leaks across `31` scanned files (`28` `.env.local` values checked); `git diff --check` clean on all takeover files.

## D. Integrations & Draft Partnership Packet
- **Shared Contracts:** `src/horus/research/contracts.py` (`ExecutionTier`, `ExperimentManifest`, hash-chained `BudgetLedger`, `Ed25519`+RFC 8785 `SignedReceipt` + `verify-receipt` CLI, `ProvenanceArchive`; `3/3` tests).
- **BlueQubit (`[02_bluequbit.md](02_bluequbit.md)`):** SDK `0.20.0b1` (avoiding `BlueQubitEstimatorV1` Qiskit 2.6 `AttributeError`); `osiris.dnalang@gmail.com` balance `4488` cents (`$44.88` remaining; `per-run <= $11.22`, `70% <= $31.41`, `reserve >= $13.47`), `devin@quantumosiris.com` `$0.00`. Implemented `peaked_solver.py` (`5/5`) and `bluequbit_adapter.py` (`dry_run=True`, `5/5`).
- **Neon (`[03_neon.md](03_neon.md)`):** Independently audited all 7 template claims (`neon-branch-receipt-template`: `nbr verify` OK, `13 passed, 3 skipped` without `PG_BIN`); verified `GET /users/me` shows `plan: free` while `/users/me/organizations` (`org-divine-queen-98881623`, 6 projects) is `plan: launch`. Implemented `001_horus_experiments.sql` + `neon_branch_receipt.py` (`12/12` passing incl. 9-stage failure injection & 0 orphans).
- **Quantum Agent Lab (`[04_quantum_agent_lab.md](04_quantum_agent_lab.md)`):** Added `/reproducibility`, `lib/bluequbit/staging-contract.ts`, `lib/quantum/peaked-circuit.ts`, `components/research/reproducibility-workbench.tsx`, `tests/phase-g-reproducibility-bluequbit-peaked.test.mjs`, and verified HTTP `200` on ephemeral `127.0.0.1:3199` (terminated cleanly; `:3000` untouched; no Vercel deploy).
- **Partnership Drafts (Unpublished):** `[partnership/bluequbit_one_pager.md](partnership/bluequbit_one_pager.md)`, `[partnership/bluequbit_technical_note.md](partnership/bluequbit_technical_note.md)`, `[partnership/neon_one_pager.md](partnership/neon_one_pager.md)`, `[partnership/reproduction_bundle.json](partnership/reproduction_bundle.json)`.

## E. Research (`[05_research_portfolio.md](05_research_portfolio.md)`)
- **Pre-Hashed Preregistrations:** `[prereg/prereg_lock.json](prereg/prereg_lock.json)` (`3555bca28040cad9...`), `$0.00` spend.
- **Study H1 (`IDEAL SIM`):** `30/30` peaked recovered (`product` `12q..40q`, `clifford` `12q..32q`, `entangled_shallow` `8q..14q` + `16q..20q` MPS; Wilson CI `[0.886487, 1.0]`) & `30/30` negative controls rejected (`Holm p = 9.313e-10`). Signed receipt `0edab390...` verified via CLI.
- **Study H2 (`IDEAL SIM`):** `116/116` prospective circuits within `TVD <= 1e-12` (`max = 2.887e-15`; Wilson CI `[0.967945, 1.0]`) & `24/24` perturbations rejected (`Holm p = 1.192e-07`). Signed receipt `b946d544...` verified via CLI.
- **Study H3 (`CLOUD SIM`):** Deferred (`$0.00` spent).
- **Marrakesh CN01 Re-Audit (`ARCHIVED COUNTS`):** `cn01_recompute.py` reproduced all `244` PUBs / `499,712` shots (`0.962451..0.767041` / `0.965894..0.815015` / `0.960332..0.722754`), matching `cn01_results.json` identically; prior `51.843°` resonance, `10^6` Zeno, and CHSH hardware claims remain classified `REFUTED-BY-OWN-DATA` / `CONTRADICTED`.

## F. Promotion Decision
- **Local `horus/takeover-2026-12-21` Engineering Readiness:** **GO** for operator review of diffs, branches, and draft artifacts.
- **Production / Main / Paid External Execution:** **BLOCKED** — `scripts/test_isolated.py` fails on host `node v22.24.0` vs pinned `v24.22.3`; `dnalang-core` live checkout carries 42 untracked `examples/np0*.dna` Dialect-E WIP files; standalone HORUS Vercel projects have no ASGI/WSGI entrypoint; main merges, pushes, Vercel deploys, paid BlueQubit/Neon executions, and hackathon/vendor communications all require explicit operator approval (R5).

**PROMOTION NOT PERFORMED**

## G. Single Highest-Value Next Task
Review and approve `horus/takeover-2026-12-21` changes across `horus`, `dnalang-core`, and `quantum-ide` (and decide disposition of `dnalang-core`'s untracked `examples/np0*.dna` WIP files + whether to supply pinned `node v24.22.3` for `scripts/test_isolated.py`) before any branch merge, preview deployment, or paid cloud benchmark.
