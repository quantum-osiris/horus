```yaml
campaign: HORUS Release Consolidation and Production Engineering Qualification (ACT-01..ACT-09)
branch: sprint/post-h7-s4-s5
reconciled_main: 8ae8235df5c948f858fbe15c099073a844aabece
merge_commit: d52ed7081abdcf0ef92c0180a0b674e30918b254
pr1_state: MERGED (HORUS CI 3/3 success across Python 3.12, 3.13, 3.14)
untouched_worktrees:
  horus: 8ae8235df5c948f858fbe15c099073a844aabece
  horus-engine: eba2f701d9cdcb02f9be8f08656659d8afdd7c50
  horus-s1: 6726b02a1810783c0ca8327ede4674729ef94bb9
  horus-post-h7: f27e5a0ec5a788204ba237b4aed22689fcab0963
  horus-rc: 879854c8158d19b31c3aeba3da427fbf829462b0
verification:
  pytest_command: "PYTHONPATH=/home/osiris/src/quantum-osiris/horus-s4-s5/src /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pytest -p no:cacheprovider -v --tb=short /home/osiris/src/quantum-osiris/horus-s4-s5/tests"
  pytest_result: "132 passed, 2 warnings in 69.22s (0:01:09)"
  secret_scan: "113 non-test files scanned (src/, docs/, .github/, pyproject.toml, README.md), suspicious_names=0, token_hits=0"
  clean_editable_install: "PASSED in /tmp/horus_act06_venv under env -u PYTHONPATH (horus 0.1.0, self status installed_artifact_mismatch=false)"
```

# Project HORUS — S0–S5 & EQD Release Consolidation Report (`ACT-01`–`ACT-09`)

**Organization:** Agile Defense Systems LLC  
**Lead Architect:** Devin Phillip Davis  
**Target Repository:** `quantum-osiris/horus` (`sprint/post-h7-s4-s5` -> PR against `main`)  

---

## 1. ACT-01 — Release Integration & Ancestry Verification

| Worktree | Branch | Verified Commit SHA | Dirty Files | Status |
|---|---|---|---:|---|
| `/home/osiris/src/quantum-osiris/horus` | `main` | `8ae8235df5c948f858fbe15c099073a844aabece` | 0 | FF-updated to merged PR `#1` |
| `/home/osiris/src/quantum-osiris/horus-s4-s5` | `sprint/post-h7-s4-s5` | `d52ed7081abdcf0ef92c0180a0b674e30918b254` (merge of `affbb6f7` + `8ae8235d`) + consolidation commit | Clean on commit | Active PR `#2` release branch |
| `/home/osiris/src/quantum-osiris/horus-engine` | `engine/ve3-intelligence-engine` | `eba2f701d9cdcb02f9be8f08656659d8afdd7c50` | 0 | Untouched |
| `/home/osiris/src/quantum-osiris/horus-s1` | `sprint/s1-engine-containment` | `6726b02a1810783c0ca8327ede4674729ef94bb9` | 0 | Untouched |
| `/home/osiris/src/quantum-osiris/horus-post-h7` | `sprint/post-h7-s0-s3` | `f27e5a0ec5a788204ba237b4aed22689fcab0963` | 0 | Untouched |
| `/home/osiris/src/quantum-osiris/horus-rc` | `release/post-h7-s0-s3-rc` | `879854c8158d19b31c3aeba3da427fbf829462b0` | 0 | Untouched PR `#1` head |

- **PR `#1` Verification:** `https://github.com/quantum-osiris/horus/pull/1` (`release/post-h7-s0-s3-rc` @ `879854c8158d19b31c3aeba3da427fbf829462b0`) is `MERGED` into `main` at `8ae8235df5c948f858fbe15c099073a844aabece`; `HORUS CI` passed `3/3` (`test (3.12)` `1m45s`, `test (3.13)` `1m7s`, `test (3.14)` `1m34s`).
- **Non-Destructive Reconciliation:** Merged `origin/main` cleanly into `sprint/post-h7-s4-s5` (`affbb6f7de09f2dfa186857213ff02729a5697a1`) with zero conflicts at `d52ed7081abdcf0ef92c0180a0b674e30918b254`. All historical H6–H7 and S4–S5 artifacts under `~/.horus/baselines/post-h7/raw/` remain preserved untouched.

---

## 2. ACT-02 & ACT-03 — Production Acceptance Invariants (`EQD-D01`–`EQD-D05`) & Dispatcher Strengthening

1. **Service-Boundary Verifier Enforcement (`src/horus/workforce/service.py`):**
   - Changed `evaluate_assignment(...)` default to `require_verifier_receipt: bool = True`. Production capability classes (`live_inference`, `deterministic_verification`) now reject missing receipts directly at the service boundary rather than relying on CLI flags, while explicit `fixture_driven` / `unverified` test evaluations remain isolated and never promote to `thoth_professional_experience`.
   - Closed `EQD-D02`: rejected malformed or non-list `required_new_tests_json`, rejected empty `source_diff_sha256`, and added `expected_task_id`, `expected_workspace`, and `expected_required_tests` receipt binding checks.
2. **Dataset Export Quarantine (`src/horus/datasets/exporter.py`):**
   - Closed `EQD-D03`: `_collect_sft_rl_candidates` downgrades any `workforce_evaluations` row without a verified passing `vrcpt_*` receipt (`_verified_receipt_passes`) to `unverified`, preventing legacy rows carrying only `artifact_digest` from entering `sft_rl` exports.
3. **Default OS Sandbox Execution (`engine/loop.py`, `quality/verifier.py`, `quality/service.py`, `projects/service.py`):**
   - Closed `EQD-D04`: defaulted `use_os_sandbox: bool = True` across `run_loop`, `run_deterministic_quality_checks`, `run_eqd_pipeline`, and `tick_scheduler`, and propagated `sandbox_mode` (`bwrap_isolated` when available) into `LoopStats` and scheduler/pipeline receipts.
   - Added `PYTHONDONTWRITEBYTECODE=1` inside `run_deterministic_quality_checks` failure-excerpt capture so untracked `__pycache__` files do not mutate `source_diff_sha256` across stalled-progress checks.
4. **Context-Rich Dispatcher & Per-Requirement Tracking (`quality/context.py`, `quality/service.py`, `projects/service.py`):**
   - Closed `EQD-D05`: `build_project_context` / `format_prompt_context` now supply `candidate_diff`, active `requirements` + statuses, `failure_excerpt`, and `available_employees` alongside AST symbols, `repomap`, intents, open gaps, verified memory, and verification tools.
   - `run_eqd_pipeline` persists per-requirement QCA `requirement_statuses` in `eqd_requirements`, feeds exact `failure_excerpt` back on corrective iterations, and supports per-step `model`, `timeout_s`, and `max_turns` overrides in `sub_assignments`.

---

## 3. ACT-04 — Live Gate G1 & Unseen Transfer Engineering Qualification

### Pre-Consolidation Failure Baseline (`affbb6f`)
- `~/.horus/baselines/post-h7/eqd_g1_ledger_live.json` (`qwen3-8b-16k:latest`, `sandbox_mode=direct_host_subprocess`) passed the `3` visible + sealed `calc.py` / `formatters.py` checks (`protected_test_tampered=false`), while its self-authored `tests/test_ledger_regression.py` failed all `7/7` assertions (`3/10` sealed overall in `vrcpt_5a514c3303184b`, `accepted=False`). Because that prior temporary candidate workspace (`/tmp/horus_eqd_live_f65swghb`) was cleaned at the end of that session, verbatim assertion tracebacks for those 7 failures are not on disk; preserved H6–H7 logs (`~/.horus/baselines/post-h7/raw/t1_visible_reg_out.txt`, `raw/t1_reg7_only_out.txt`) document the recurring regression-test assertion mismatch failure mode (authored tests asserting truncated/incorrect string outputs against conforming implementations).

### Consolidated Live Runs (`use_os_sandbox=True` -> `bwrap_isolated`)

| Task | Model | Iterations / Steps | Sandbox Mode | Candidate Tests | Sealed Hidden Receipt (`outcome_class`) | Verdict & Notes |
|---|---|---|---|---|---|---|
| **G1 `ledger`** (`act04_g1_ledger_qwen3/summary.json`) | `qwen3-8b-16k:latest` | `1` iter, `2` edits (`0` failed on `EQD-003`/`EQD-004`, `2` failed on `EQD-002` before succeeding) | `bwrap_isolated` | **`9/9` passed** (`8/8` `test_ledger_regression.py` + `1/1` protected) | **`11/11` passed** (`vrcpt_6ebdcc4e77bd46`, `passed`, `protected_test_tampered=false`) | **`accepted: true`** (`R1..R9` verified). Caveat: `calc.py` retained 2 unreachable dead lines (`L11–12`) below `return`. |
| **G1 `ledger`** (`act04_g1_ledger_qiskit14b.json`) | `qiskit-coder:14b` | `1` iter, `2` edits, `0` failed edits (`EQD-002` 2 turns, `EQD-003` 2 turns, `EQD-004` 3 turns) | `bwrap_isolated` | **`9/9` passed** (`8/8` `test_ledger_regression.py` + `1/1` protected) | **`11/11` passed** (`vrcpt_8452910eedd849`, `passed`, `protected_test_tampered=false`) | **`accepted: true`** (`R1..R9` verified). Caveat: `calc.py` (`L10–11`) and `formatters.py` (`L8`) retained unreachable dead lines below `return`. |
| **Unseen Transfer `inventory`** (`act04_unseen_transfer.json`) | `qiskit-coder:14b` | `2` iters (`TRF-001` & `TRF-002` edited cleanly; `TRF-003` hit `max_turns` & `repeated_identical_calls`) | `bwrap_isolated` | `0` in `test_inventory_regression.py` (`returncode=5`) | **`3/3` production+protected passed**, required new tests **`0` collected** (`vrcpt_72b019a03ed349`, `zero_tests_collected`, `protected_test_tampered=false`) | **`accepted: false` (`status=failed`)**. `T1/T2/T3/T5` verified; `T4` failed cleanly without false completion. |

---

## 4. ACT-05 — Independent Quality Control (`HORUS-QCA`) Qualification (`qwen3-8b-16k:latest`)

- **Pre-Calibration Baseline (`~/.horus/baselines/post-h7/act05_qca_eval.json`):** Across 6 cases (3 defective, 3 clean), `qwen3-8b-16k` reported `finding_count=1` on all 3 defective cases and `0` on all 3 clean cases, yet returned `verdict=accepted` on all 6 (`TP=0/3, TPR=0.0, FP=0/3, FPR=0.0`) because non-blocking categories/severities bypassed blocking checks.
- **Calibration Update (`src/horus/quality/service.py`):** Updated `run_independent_qc_review` with explicit HORUS-SES-001 Section 9 `P0`/`P1`/`P2`/`P3` definitions and added the `mandatory_req_failed` check (rejects when a mandatory requirement is marked `"failed"` alongside any non-stylistic finding, while keeping pure `stylistic`/`P3` notes with verified requirements `"accepted"`).
- **Post-Calibration Balanced 8-Case + Corrective Result (`~/.horus/baselines/post-h7/act05_qca_eval_v2.json`, `bwrap_isolated`):**
  - **Defect Detection (`TP = 4/5`, `TPR = 0.80`):** Rejected `def_missing_val` (`P1`), `def_wrong_bound` (`P1`), `def_incomplete_req` (`2 P1` findings), and `def_invalid_test_expect` (`P1` — detected wrong discounted price `1100` vs `900` despite passing pytest).
  - **Missed Defect (`FN = 1/5`):** Accepted `def_unnecessary_edit` (`findings=[]`), missing an out-of-scope uncommitted modification to `billing.py`.
  - **False Positives (`FP = 0/3`, `TN = 3/3`, `FPR = 0.00`):** Accepted `ok_clean_nochange_1`, `ok_clean_nochange_2`, and `ok_clean_valid_diff_3` without inventing defects.
  - **Integrity Checks:** `read_only_all_ok = True`; `credentials_awarded_from_seed_only = False` (`0` rows in `thoth_qualifications` from seeding/QCA alone).
  - **Single-Step Corrective Probe (`def_missing_val`):** Honest failure on a single-step `6`-turn budget (`accepted=False`, `status=failed`, `iterations=2`, `vrcpt_6486a94055c048`, `eqdrev_d1b2ba1673f4`, protected test untouched `R3=verified`, `R1/R2=failed`).

---

## 5. ACT-06 & ACT-07 — Unified CLI, Clean Install, Autonomous Tools & Continuous Engineering

- **Platform Tool Registration (`src/horus/engine/cli.py`, `src/horus/quality/service.py`):** Added `--with-platform-tools` (also enabled by `--with-all-tools`) exposing `quality_inspect`, `quality_verify`, `quality_findings`, `dispatch_status`, `projects_poll`, `thoth_catalog`, `workforce_status`, and `memory_retrieve` in `horus chat` / `horus engine run|resume`.
- **Clean Offline Editable Install (`env -u PYTHONPATH`):** Verified in disposable `/tmp/horus_act06_venv` via `pip install --no-index --no-build-isolation --no-deps -e /home/osiris/src/quantum-osiris/horus-s4-s5`. Running from `/tmp` with `PYTHONPATH` unset exited `0` for `horus --version` (`horus 0.1.0`), `horus self status --repo ... --json` (`installed_artifact_mismatch: false`), `horus doctor --db ... --json` (`fts5_enabled: true`, Ollama listener PID `565` verified), `horus quality inspect`, `horus dispatch status`, `horus projects list`, and `horus chat --help`.
- **Autonomous Tool Sessions Preserved (`qwen3-8b-16k:latest`):** Live model-selected trajectories verified for Browser CDP (`~/.horus/baselines/post-h7/act06_browser_session.jsonl`, `CONFIRMED:HORUS-ACT06-99`), Windows Desktop UIA (`~/.horus/baselines/post-h7/act06_desktop_session.jsonl`, `HORUS_ACT06_MODEL_DESKTOP_OK`), and GitHub/self/gap inspection (`~/.horus/baselines/post-h7/act06_github_session.jsonl`).
- **Continuous S4 + Restart Recovery (`~/.horus/baselines/post-h7/act07_continuous_demo.json`, `bwrap_isolated`):**
  - Git commit modification on `math_mod.py` queued `1` task (`task_bd9bea05ef6948`); duplicate `poll_project_events` queued `0`.
  - `tick_scheduler` remediated under `bwrap_isolated` + passed read-only QCA review (`eqdrev_b626b265f946`, `vrcpt_091f8f8b072b42`, `passed=True`, `status=completed`).
  - Reopening a fresh SQLite connection confirmed persisted state (`restart_projects=1`, `restart_reviews=1`, task `completed` in queue) and confirmed dormancy when idle (`post_restart_poll_dormant=True`, `post_restart_tick_dormant=True`).

---

## 6. ACT-08 — Scientific Evidence Reconciliation & Engineering Priorities

- **Preserved Null / Negative S5 Results (`docs/sprints/S5-REPORT.md`):**
  - **THOTH Remediation Pilot (`~/.horus/baselines/post-h7/s5_remediation_pilot.json`):** `qwen3-8b-16k:latest` scored `0/3` pre-test, `0/3` remediated post-test, and `1/3` no-instruction control (`delta_vs_control = -0.3333`, `credentials_awarded = False`).
  - **Preregistered Clean-Corpus Memory Smoke (`~/.horus/baselines/post-h7/s5_memory_smoke.json`):** `corpus_hygiene.clean = True` (`2` quarantined memories excluded), `no_memory: 0/6`, `clean_memory: 0/6`, `token_matched_control: 1/6` — honestly classified `null_result_retained` (`general_transfer_claimed: False`). Neither retrieval nor prompt-level remediation is claimed as proven competence improvement.
- **Prioritized Engineering Interventions Before Future Studies:**
  1. Empty/zero-test regression file generation (`TRF-003` wrote `tests/test_inventory_regression.py` with `collected=0`).
  2. Dead-code trailing lines left after `apply_edit` early-return replacements (`calc.py` / `formatters.py`).
  3. Multi-file out-of-scope diff detection in `HORUS-QCA` (`def_unnecessary_edit` miss on `billing.py`).
  4. JSON tool-call escaping and exact-context edit reliability on 8B models (also noted: transient Ollama `HTTP 500` during `14b -> 8b` cold model swap recovered after runner stabilization).

---

## 7. ACT-09 — Verification Summary, Migration, Install & Recovery Procedures

- **Deterministic Verification (After Final Code Edits):**
  - `git -C /home/osiris/src/quantum-osiris/horus-s4-s5 diff --check` -> exit code `0`.
  - Secret scan across `113` non-test files -> `0` suspicious filenames, `0` secret token hits.
  - Full `pytest` suite -> **`132 passed, 2 warnings in 69.22s`** (note: an earlier run under elevated host load experienced one 60s timeout flake in `test_horus_cli_works_from_isolated_dir_without_upstream`; standalone verification completed in `6.14s` and the clean full-suite re-run passed `132/132`).
- **Local Install, Launch, Recovery & Shutdown Commands:**
  ```bash
  # Clean offline editable install on Node Beta
  /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pip install \
    --no-index --no-build-isolation --no-deps -e /home/osiris/src/quantum-osiris/horus-s4-s5

  # Health check and unified chat launch (no manual PYTHONPATH needed)
  horus doctor --json
  horus chat --repo /path/to/repo --model qwen3-8b-16k:latest --profile --with-all-tools --prompt "<objective>"

  # Session crash recovery
  horus engine resume --repo /path/to/repo --session /path/to/session.jsonl

  # Bounded scheduler shutdown / pause
  horus projects pause <project_ref>
  ```
- **Persistent SQLite Migration Procedure (Pre-S4 DB -> Consolidated Schema):**
  ```bash
  cp "${HORUS_HOME:-$HOME/.horus}/horus.db" "${HORUS_HOME:-$HOME/.horus}/horus.db.bak.$(date -u +%Y%m%dT%H%M%SZ)"
  horus init --db "${HORUS_HOME:-$HOME/.horus}/horus.db"
  horus doctor --db "${HORUS_HOME:-$HOME/.horus}/horus.db" --json
  ```
  All S4/S5/EQD tables (`managed_projects`, `project_events`, `scheduled_tasks`, `operator_intents`, `eqd_requirements`, `eqd_reviews`, plus additive column upgrades in `_ensure_schema_upgrades`) apply idempotently without rewriting historical receipts or quarantined provenance rows.
- **Last-Known-Good Rollback Procedure:**
  ```bash
  git -C /home/osiris/src/quantum-osiris/horus checkout 8ae8235df5c948f858fbe15c099073a844aabece
  /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pip install \
    --no-index --no-build-isolation --no-deps -e /home/osiris/src/quantum-osiris/horus
  ```
