```yaml
sprint: S5
baseline_commit: 65212f98ebe387e1bd3563b2435c1dadf759f19e
branch: sprint/post-h7-s4-s5
status: passed_with_honest_null_experimental_results
requirements: [SYS-021, SYS-022, SYS-023, SYS-024, SYS-025, SYS-026, SYS-027, SYS-028]
implemented_paths:
  - docs/sprints/S5-PREREGISTRATION.md
  - src/horus/thoth/catalog_data/se_remediation.py
  - src/horus/thoth/remediation.py
  - src/horus/thoth/cli.py
  - src/horus/experiments/__init__.py
  - src/horus/experiments/memory_transfer.py
  - src/horus/datasets/exporter.py
  - tests/test_s5_thoth_remediation_and_memory.py
verification:
  unit_suite: "tests/test_s5_thoth_remediation_and_memory.py (3/3), tests/test_datasets.py (2/2)"
  live_remediation_pilot: /home/osiris/.horus/baselines/post-h7/s5_remediation_pilot.json
  live_memory_smoke: /home/osiris/.horus/baselines/post-h7/s5_memory_smoke.json
model_runs:
  model: qwen3-8b-16k:latest
  model_digest: f6aba21a1ed56a51a9a9a3f5fcf67045389dfd8942bc4fa41bb036d0c964daa5
  remediation_pilot:
    diagnosed_deficiencies: [json_escaping_malformed_tool_call, edit_context_mismatch]
    pretest_passed: "0/3"
    posttest_remediated_passed: "0/3"
    posttest_no_instruction_control_passed: "1/3"
    delta_vs_pretest: 0.0
    delta_vs_control: -0.3333
    credentials_awarded: false
  memory_transfer_smoke:
    corpus_clean: true
    quarantined_memories_excluded: 2
    no_memory_passed: "0/6 (44,706 prompt / 2,523 compl tokens, 41.4s)"
    clean_memory_passed: "0/6 (52,574 prompt / 1,531 compl tokens, 33.8s)"
    token_matched_control_passed: "1/6 (50,326 prompt / 2,283 compl tokens, 48.0s)"
    result_classification: null_result_retained
    general_transfer_claimed: false
known_limitations:
  - "Small 8B model (`qwen3-8b-16k:latest`) scored 0/3 with remediation instruction vs 1/3 control in the narrow pilot and 0/6 (clean_memory) vs 1/6 (token_matched_control) in the N=6 memory smoke replication; prompt-level guidance alone did not solve boundary validation + regression test authoring on 8B within 6 turns."
  - "Full >=30-task SE curriculum and >=20-task adequately powered memory transfer study remain future S8+ benchmarks subject to stronger/adapted models."
```

# HORUS Sprint S5 Engineering Report (THOTH Remediation & Clean-Corpus Memory Experiment)

## 1. Delivered Capabilities
- **Trajectory Diagnosis & Role Remediation (`src/horus/thoth/remediation.py`, `catalog_data/se_remediation.py`):**
  - Implemented `extract_remediation_signals()` parsing actual JSONL trajectories for `test_authoring_omission`, `json_escaping_malformed_tool_call`, `edit_context_mismatch`, `ast_syntax_regression`, and `exception_contract_omission` with zero held-out answer leakage.
  - Seeded 9 role-specific SE skills (`repo-analysis`, `edit-reliability`, `test-authoring`, `tool-calling-json`, `git-operations`, `browser-operation`, `desktop-operation`, `security-containment`, `recovery-diagnostics`), `se-test-and-edit-remediation` practice labs (`TaskPostChecker` anti-leakage clean), strictly disjoint `PRETEST_TASKS` (3) & `POSTTEST_TASKS` (3), and distinct `professional-se-qualification` exam.
  - Exposed `horus thoth {seed-remediation,diagnose-trajectory,remediation-pilot}`.
- **Preregistered Clean-Corpus Memory Transfer Smoke Experiment (`docs/sprints/S5-PREREGISTRATION.md`, `src/horus/experiments/memory_transfer.py`):**
  - Written before live execution (`N = 6` unseen tasks: `env-expand`, `semver-bump`, `ini-merge`, `ring-buffer`, `cron-field`, `csv-escape`) across counterbalanced `no_memory`, `clean_memory`, and `token_matched_control` conditions, enforcing `verify_clean_corpus()` against `provenance_quarantine`.
- **Dataset Export Hygiene (`src/horus/datasets/exporter.py`):**
  - Added deterministic SHA-256 `split` (`train`/`validation`/`test`), `holdout_ids` exclusion (`holdout_excluded_count`), regex secret scrubbing (`secret_filtered_count`), and `lineage` (`source_revision`, `rights_status`).

## 2. Live Empirical Pilots & Dataset Check (`qwen3-8b-16k:latest`)
- **Remediation Pilot (`~/.horus/baselines/post-h7/s5_remediation_pilot.json`):**
  - Trajectory diagnosis on 4 preserved H6–H7 `task1_*_session.jsonl` logs identified `['json_escaping_malformed_tool_call', 'edit_context_mismatch']`.
  - Pre-test passed `0/3`; remediated post-test passed `0/3` (e.g., `vrcpt_e303b98323bc40`, `vrcpt_1c9d27f1337a4a`); no-instruction control passed `1/3` (`post-token-window`, `vrcpt_bc0db843fd7048`). Delta vs pre-test = `0.0`, delta vs control = `-0.3333`. `credentials_awarded = False`.
- **Clean-Corpus Memory Smoke (`~/.horus/baselines/post-h7/s5_memory_smoke.json`):**
  - Verified `corpus_hygiene.clean == True` (`2` quarantined memories excluded).
  - Across all 18 runs (`6` tasks x `3` counterbalanced conditions): `no_memory: 0/6`, `clean_memory: 0/6`, `token_matched_control: 1/6`. Classified honestly as **`null_result_retained`** (`general_transfer_claimed: False`).
- **Audited Dataset Export Hygiene (`horus_live_audited.db` with S5 holdouts excluded):**
  - `contextual`: `4` exported (`4` quarantined/fixture excluded, `0` secret hits, `train: 4`).
  - `sft_rl`: `37` exported (`11` excluded, `0` secret hits, `train: 29, validation: 7, test: 1`).
