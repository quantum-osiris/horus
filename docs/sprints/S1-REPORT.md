```yaml
sprint: S1
baseline_commit: e0ee68afdd6f4a7d7660ddffda647f518c3c8d2b
final_commit: "sprint/post-h7-s0-s3 (Sprint S1 commit)"
status: partial
requirements: [SYS-007, SYS-008, SYS-030]
implemented_paths:
  - docs/sprints/S1-REPORT.md
  - src/horus/engine/loop.py
  - src/horus/engine/session.py
  - src/horus/engine/tools.py
  - tests/test_s1_engine_reliability.py
upstream_sources:
  - pi agent-loop / mistral-vibe loop lineage (existing src/horus/engine/)
verification:
  command:
    - /home/osiris/src/quantum-osiris/horus/.venv/bin/python
    - -m
    - pytest
    - -p
    - no:cacheprovider
    - -v
    - --tb=short
    - /home/osiris/src/quantum-osiris/horus-post-h7/tests
  exit_code: 0
  collected_tests: 115
  passed_tests: 115
  artifact_paths:
    - docs/sprints/S1-REPORT.md
model_runs:
  model_digest: "f6aba21a1ed56a51a9a9a3f5fcf67045389dfd8942bc4fa41bb036d0c964daa5 (qwen3-8b-16k:latest), a9d7a32dbcb71d953f2d434e94492d6e7d0e6de3e9989600fd17d0fe97477fb5 (qiskit-coder:14b)"
  harness_revision: sprint/post-h7-s0-s3
  passed_tasks: 0
  failed_tasks: 2
known_limitations:
  - Both local models (qwen3-8b-16k:latest and qiskit-coder:14b) failed the unseen 2-module ledger task with collection_error (IndentationError in src/ledger/formatters.py) introduced via apply_edit fuzzy indent offset.
  - Per HORUS-PLAN-001 Gate G1, this failure is reported honestly with no fabricated pass; S1 targeted remediation gap is replacing/tightening fuzzy indent offset in src/horus/engine/edits.py and enforcing clean AST validity before committing partial Python edits.
resource_use: GPU local Ollama inference (~11.5 GiB VRAM during qiskit-coder:14b) + offline CPU pytest suite (115 passed in 47.61s).
ci_run: not_run (local sprint branch sprint/post-h7-s0-s3)
next_action: Commit Sprint S1 & S2, review Gate G1/G2 in plan mode, and proceed to Wave 2B (S3 browser & desktop bridges).
```

# HORUS Sprint S1 Engineering Report (Engine Reliability & Acceptance)

## 1. Delivered Engine Enhancements

- **Shared Tool Registry & Deterministic Environment (`src/horus/engine/tools.py`):**
  - Added `Toolbox.register_tool(schema, handler)` so GitHub (`S2`), Browser (`S3.1`), and Desktop (`S3.2`) tools attach to the single authoritative `Toolbox` instead of inventing duplicate agent loops.
  - Replaced post-failure double execution retry with pre-execution resolution of bare `python` command tokens to `python3` when `python` is absent from the sanitized `PATH`.
  - Automatically propagated `PYTHONPATH=<workspace>/src` inside `Toolbox._sanitized_env()` when `<workspace>/src` exists, matching `horus.verifier` so `src/`-layout Python packages run cleanly inside `bwrap` without spurious `pip install -e .` attempts.
  - Added non-blocking Python `ast.parse` diagnostic notes to `apply_edit` and `write_file` return messages when `.py` edits introduce `SyntaxError`/`IndentationError`.
- **Crash-Safe Idempotent Session Resume (`src/horus/engine/session.py`):**
  - Added `record_applied_action` and `applied_action_keys` JSONL events plus truncated trailing JSON line tolerance during crash recovery.
- **Compaction, No-Op Guard & Verifier Integration (`src/horus/engine/loop.py`):**
  - Added deterministic context compaction (`_compact_messages`), repeated read-only no-op call blocking (`noop_calls_blocked`), idempotent `action_key` replay skipping (`replayed_actions_skipped`), resume continuation prompt injection when resuming from an assistant turn, and optional `verify_command` execution returning `VerificationReceipt` metadata (`verifier_receipt_id`, `verifier_outcome_class`, `source_diff_sha256`).

---

## 2. Offline Verification Results

- `tests/test_s1_engine_reliability.py` + `tests/test_engine.py`: **16 passed**.
- Full repository offline suite (prior to final report doc commits): **115 passed, 0 failed in 47.61s** (`PYTHONPATH=/home/osiris/src/quantum-osiris/horus-post-h7/src /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pytest -p no:cacheprovider -v --tb=short /home/osiris/src/quantum-osiris/horus-post-h7/tests`).

---

## 3. Live Local-Model S1.3 Acceptance Runs (Exact Honest Outcomes)

Disposable unseen 2-module `src/ledger/{calc.py,formatters.py}` bugfix + required regression test + sealed external `/tmp/horus_s1_hidden/test_hidden.py` (`4 failed` pre-fix):

1. **Run A — `qwen3-8b-16k:latest` (`f6aba21a1ed56a51...`):**
   - Outcome: **FAILED** independent verification (`verifier_receipt_id: vrcpt_19bcaceb2ee147`, `verifier_outcome_class: collection_error`, `turns: 12`, `wall_s: 65.9`, `prompt_tokens: 34609`, `completion_tokens: 1716`, `edits_applied: 3`).
   - Behavior: Successfully fixed both validation and tax-order bugs in `src/ledger/calc.py` and authored `tests/test_ledger_regression.py` (`7` test functions), but left `def format_receipt_line` shifted by 4 spaces in `src/ledger/formatters.py` (`IndentationError`, sealed hidden `rc=2`).
2. **Run B — `qiskit-coder:14b` (`a9d7a32dbcb71d95...`) Interrupt & Resume Demonstration:**
   - **Phase 1 (interrupted at `max_turns=2`):** `turns: 2`, `tool_calls: 8`, `edits_applied: 3`, `PHASE1_APPLIED: 4` actions recorded, `wall_s: 41.4`, `prompt_tokens: 4419`, `completion_tokens: 780`.
   - **Phase 2 (resumed from JSONL, `max_turns=8`):**
     - `replayed_actions_skipped: 4` (proved idempotent session recovery skipped all 4 already-applied Phase-1 mutations).
     - `compactions: 2` (context compaction fired twice cleanly).
     - `verifier_receipt_id: vrcpt_cbd9d3de35854a`, `verifier_outcome_class: collection_error`, `wall_s: 95.8`, `prompt_tokens: 49680`, `completion_tokens: 1962`.
     - Outcome: **FAILED** hidden & verifier tests (`IndentationError: unexpected indent` on line 13 of `src/ledger/formatters.py`, sealed hidden `rc=2`).

**Diagnostic Conclusion:** Engine mechanics (`bwrap_isolated`, `PYTHONPATH=src` auto-propagation, context compaction, idempotent interrupt/resume, and independent verification) succeeded, while small-model `apply_edit` fuzzy indentation handling in `src/horus/engine/edits.py` caused `IndentationError` on both models. Remediation is retained honestly as an open engineering defect rather than suppressed.
