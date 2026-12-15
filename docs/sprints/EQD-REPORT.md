```yaml
component: HORUS-SES-001 Engineering Quality Directorate (EQD)
requirements: [SYS-031, SYS-032, SYS-033, SYS-034, SYS-035, SYS-036, SYS-037, SYS-038, SYS-039, SYS-040]
branch: sprint/post-h7-s4-s5
baseline_commit: 65212f98ebe387e1bd3563b2435c1dadf759f19e
implemented_paths:
  - src/horus/db.py
  - src/horus/cli.py
  - src/horus/workforce/service.py
  - src/horus/workforce/cli.py
  - src/horus/quality/__init__.py
  - src/horus/quality/context.py
  - src/horus/quality/verifier.py
  - src/horus/quality/service.py
  - src/horus/quality/cli.py
  - tests/test_eqd_quality_directorate.py
  - tests/test_workforce_lifecycle.py
  - tests/test_datasets.py
  - tests/test_acceptance_blackbox.py
  - tests/test_s0_baseline_integrity.py
verification:
  live_artifact: /home/osiris/.horus/baselines/post-h7/eqd_g1_ledger_live.json
model_runs:
  model: qwen3-8b-16k:latest
  model_digest: f6aba21a1ed56a51a9a9a3f5fcf67045389dfd8942bc4fa41bb036d0c964daa5
  g1_ledger_eqd: "status=failed, accepted=False, iterations=2, total_edits=7 (0 edit failures), protected_test_tampered=False, required_new_test=tests/test_ledger_regression.py (collected=7, passed=0, failed=7), sealed_hidden_overall=3/10 passed (calc+formatters passed 3/3 visible+hidden while generated test_ledger_regression.py failed 7 assertions; QCA rejected cleanly with no false completion)"
  qca_hidden_defect_probe: "verdict=rejected, P0 confirmed_defect on mod.py, gap_upserted=gap_9c161fc107224d, read_only_verified=True (316 prompt / 103 compl tokens)"
  valid_no_change_probe: "accepted=True, iterations=1, total_edits=0, verifier_receipt=vrcpt_b03cdedd340343 (2861 prompt / 78 compl tokens)"
  cross_repo_inspect: "modified_any_repo=False across horus-s4-s5 and dnalang-core"
known_limitations:
  - "On Gate G1 ledger, bounded EQD sub-assignments enabled 8B qwen3-8b-16k to fix both calc.py and formatters.py (passing the 3 visible+hidden tests) and author tests/test_ledger_regression.py, but its 7 self-authored regression tests failed due to assertion/API mismatch, so EQD rejected completion honestly."
  - "Optional static linters (`ruff`, `mypy`, `pyright`) are probed dynamically and currently reported as `available: false` in the air-gapped environment."
```

# HORUS-SES-001 — Engineering Quality Directorate (EQD) Report

## 1. Critical Defect §5 Closure (`workforce/service.py`, `workforce/cli.py`)
- Production evaluations (`capability_class` in `{'deterministic_verification', 'live_inference'}`) in `evaluate_assignment()` now validate `required_new_tests_json` items inside `verification_receipts` (`exists=True, collected>=1, passed>=1, failed==0, errors==0, returncode==0`), and **only** evaluations backed by a verified passing `vrcpt_*` receipt promote to `thoth_professional_experience`.
- Unreceipted legacy evaluations are never auto-promoted (`test_s0_baseline_integrity.py`), and `horus workforce evaluate` enforces `require_verifier_receipt=True` by default for production capability classes unless `--allow-legacy-unreceipted` is supplied (`fixture_driven` / `unverified` sandbox evaluations remain supported cleanly).

## 2. Implemented EQD Architecture (`src/horus/quality/`)
- **`context.py` (`build_project_context`, `format_prompt_context`):** Assembles canonical git/runtime identity, structural AST symbol & module-to-test index, `repomap`, active `operator_intents`, open `gap_proposals`, retrieved verified `memory_entries`, and available local tools without dumping full repositories.
- **`verifier.py` (`discover_verification_tools`, `run_deterministic_quality_checks`):** Probes `python3`, `pytest`, `ruff`, `mypy`, `pyright`, and `git`; runs AST compilation across `.py` files, secret scanning, optional linters, and `horus.verifier.run_independent_verification`.
- **`service.py`:**
  - `seed_eqd_roles_and_qualifications()`: Seeds distinct `HORUS-PQE` (`horus-pqe-qualification`) and `HORUS-QCA` (`horus-qca-qualification`) courses/labs/exams.
  - `bind_task_requirements()` / `get_task_requirements()`: Tracks `R1..Rn` requirements in `eqd_requirements`.
  - `run_independent_qc_review()`: Strict read-only QC review (enforces workspace digest invariance before/after review, reads actual disk diff + requirements, cannot override failed deterministic checks, upserts confirmed P0/P1 defects into `gap_proposals`, stores `eqd_reviews`).
  - `run_eqd_pipeline()`: Closed-loop `Intent -> Context -> PQE Sub-Assignments -> Deterministic Checks -> QCA Review -> Corrective Redispatch` with stalled-progress detection and zero-false-positive no-change acceptance.
  - `inspect_cross_repo_quality()`: Read-only multi-repository revision, dependency, and test audit.
- **`cli.py`:** Exposes `horus quality {inspect,verify,review,findings,repair,report,seed-roles}` and `horus dispatch {status,queue}`.

## 3. Live Local-Model Acceptance (`qwen3-8b-16k:latest`, `~/.horus/baselines/post-h7/eqd_g1_ledger_live.json`)
- **Gate G1 `ledger` via Bounded EQD (`R1..R9`, `EQD-002..EQD-004`):**
  - 2 iterations, 7 AST-clean edits (`0` failed edits), `protected_test_tampered: false` (`tests/test_ledger.py` unchanged), authored `tests/test_ledger_regression.py` (`7` tests collected).
  - Independent verifier & QCA rejected both iterations (`vrcpt_8fef6a9308104c`, `vrcpt_6f8bbc4594204d`, review `eqdrev_c15ca6556586`, `accepted: false`, `status: failed`) because `tests/test_ledger_regression.py` failed 7 assertions while the visible+sealed hidden tests on `calc.py` + `formatters.py` passed (`3/10` overall in sealed receipt `vrcpt_5a514c3303184b`).
- **Live Hidden-Defect Rejection:** `qwen3-8b-16k:latest` QCA inspected `mod.py` (`safe_div` missing `ValueError` on `b <= 0`), rejected it (`eqdrev_5aa5d716594e`, `P0` gap `gap_9c161fc107224d`), with `read_only_verified: true`.
- **Live Valid No-Change Acceptance:** On already-valid `ok-probe`, completed in 1 iteration with `0` edits (`accepted: true`, `vrcpt_b03cdedd340343`).
- **Self & Cross-Repo Inspection:** Verified `horus-s4-s5` (`80` modules, `24` test files) and `dnalang-core` (`44c5a924`, `75` `.py` files, `has_tests: true`) with `modified_any_repo: false`.
