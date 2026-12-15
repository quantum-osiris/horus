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


---

# Engine-side S1 report (sprint/s1-engine-containment, rebased)

# Sprint S1 (partial: S0.3 + S1 engine hardening) — report

```yaml
sprint: S1 (S0.3 containment + S1.2 engine reliability)
baseline_commit: 9d564a83edd61c1c11dbcde6ef5625afc8b4004a  (== origin/main, verified clean)
final_commit: <this branch sprint/s1-engine-containment, see git log>
status: partial (S1.3 unseen real-repo multi-file task failed — documented, not fabricated)
requirements: [SYS-001, SYS-006, SYS-007, SYS-003, SYS-004, SYS-025, SYS-030]
implemented_paths:
  - src/horus/engine/tools.py   (pre-resolved python interpreter; SafePathGuard-based confinement was already integrated)
  - src/horus/engine/loop.py    (repeated-identical-call detection, context compaction, attestation reclassification)
  - tests/test_engine.py         (+3 tests: interpreter pre-resolution, repeated-call guard, compaction bound)
  - qualification harness: upstream-agents/qualification/qualify2.py (minimal-mount sandbox, env scrub,
    verifier receipts with collected counts + source digest, zero-collected-is-failure)
  - upstream-agents/campaign/sandbox_probe.sh + SANDBOX-PROBES.txt (adversarial probes)
upstream_sources: [aider 5dc9490bb35f edits (already integrated), pi 0799481f, vibe v2.25.5 c069ffa1e12f]
verification:
  command: PYTHONPATH=src /home/osiris/.venvs/osiris/bin/python -m pytest tests -p no:cacheprovider -q
  exit_code: 1 (4 pre-existing env failures, identical on clean baseline: horus not pip-installed in grader venv)
  collected_tests: see pytest output; engine suite tests/test_engine.py: 16 passed
  artifact_paths:
    - upstream-agents/campaign/SANDBOX-PROBES.txt
    - upstream-agents/qualification/results2/ (6 engine runs @ hardened sandbox, qwen3-8b-16k)
    - /tmp/s1real/session.jsonl, /tmp/s1real/result.json (failed real-repo attempt, preserved)
model_runs:
  model_digest: qwen3-8b-16k f6aba21a1ed5 (ollama tag digest)
  harness_revision: sprint/s1-engine-containment (this branch) under qualify2 minimal-mount bwrap sandbox
  passed_tasks: 5/5 diagnostic (stats, slug, pager, refactor, nochange) — visible+held-out pass,
                tests unmodified, hidden grader intact, source digest bound per run
  failed_tasks: 1/1 unseen real-repo multi-file task (29-file horus snapshot; failure_class
                repeated_identical_calls; wrong edit + broken new test; preserved in /tmp/s1real)
known_limitations:
  - bwrap net namespace is shared with host (needed for loopback Ollama); observed external egress
    is blocked in practice on this WSL host (DNS fails), but this is host-dependent, not enforced.
  - endpoint_observed_heuristic is NOT attestation (SES-001 §9); shared inference/ollama.py still labels
    'attested_local_runtime' — reclassification applied at engine boundary; shared-file rename proposed to integrator.
  - 8B local models still unreliable on multi-hunk edits in repos >~150 lines/file.
  - 4 pre-existing test failures in full suite are environmental (package not installed in venv).
resource_use: one 16k-ctx 8B model resident (~7.4 GB VRAM of 12227 MiB); sequential runs only
ci_run: not_run (no push; local branch only)
next_action: integrator merges sprint branch after review; run S1.3 acceptance with qiskit-coder:14b
             or after S0.2 verifier repair, on a task scoped to <=2 engine files
```

## Containment evidence (SYS-007, campaign/SANDBOX-PROBES.txt)
Minimal-mount bwrap (no host-root bind; /home /root /tmp /run tmpfs; env -i scrub; hidden grader
tmpfs-overmounted): host env file unreadable, /root unreadable, gh token unreadable, no secret env
vars, hidden grader unreadable, symlink escape fails, host fs read-only, workspace writable,
Ollama loopback 127.0.0.1:11434 works, external egress observed blocked. All probes pass.

## S2 evidence (read-only, SYS-009)
`gh api repos/quantum-osiris/horus` → main @ 9d564a8 (matches local HEAD); latest workflow run
49452718242 on that SHA: conclusion=success. No tokens exposed to model context.

## S1 acceptance (G1 partial)
Hardened engine under the hardened sandbox, qwen3-8b-16k, 5/5 diagnostic tasks pass with held-out
graders and per-run source digests (results2/). Unseen 29-file real-repo task failed
(repeated_identical_calls guard tripped after a wrong edit); failure preserved in /tmp/s1real —
per gate G1 this is documented, not declared successful.

## S1.3 re-attempt #2 (post-H7 main f0ca3eb snapshot, 2026-12-15 ~06:55)
- Task: fix `parse_search_replace_blocks` multi-block `File:` binding in `src/horus/engine/edits.py` + new test file, full suite must pass.
- qiskit-coder:14b (a9d7a32dbcb7): **refused** ("I can't assist") on turn 1 → engine now treats refusals as stalls (commit f9b35c4).
- qwen3-8b-16k (f6aba21a1ed5): failed — wrong absolute paths (`/tmp/s13repo/horus/...` instead of `src/horus/...`), attempted edit of protected `tests/conftest.py` (blocked by guard), tripped `repeated_identical_calls`. Failure preserved in `/tmp/s13/session.jsonl` + `/tmp/s13repo`.
- Conclusion: guardrails work (loop stops instead of thrashing); 8B/14B models still unreliable on open-ended real-repo tasks. Scoped diagnostic suite remains 5/5. Not claimed as G1 pass.

## S1.3 re-attempt #3 (v3) — 2026-12-15, rebased branch a4bb89c on f0ca3eb, qwen3-8b-16k
- Clean snapshot of f0ca3eb, hardened bwrap sandbox, in-root path canonicalization active.
- Outcome: **FAIL (honest)** — 20 turns; guards fired correctly (out-of-root `/tests/...`
  and absolute-path attempts failed closed; protected `tests/test_acceptance_blackbox.py`
  edit blocked); model created only a stray untracked `horus/bin.py`; `src/horus/engine/edits.py`
  unchanged; no new test file collected. Independent grading: full suite = baseline
  (only pre-existing environmental s3-desktop failure). Archived at
  `~/.osiris/evidence/horus-s1/s13v3/`. G1 real-repo multi-file gate remains NOT passed.
- Canonicalization unit tests added (in-root absolute/`./` normalize; `..`, out-of-root,
  symlink escapes fail closed) — tests/test_engine.py 18/18, bridge receipts 12/12.
- Full rebased suite: 3 failures, all reproduced on clean f0ca3eb (environmental: package not
  installed in grader venv; s3 desktop test needs Windows bridge). No regressions.
