# HORUS engineering sprint — competency & experience (2026-12-15, Node Beta WSL2)

Propose-only: all changes are uncommitted working-tree diffs. No commits/pushes/merges, no QPU
submissions, no production deploys. REP7 artifacts, negative results, original hashes and the
closeout diffs from the previous turn are untouched.

## ACT-01 — Baseline (recorded)
- horus @ `d0345eece66cbfb0af8412d984c1cd663368d6f4` (branch `fix/s1-timeout-and-jcs-parity`);
  **open PR #12** `fix/s1-timeout-and-jcs-parity -> main`, +172/−6, no review decision, engine-only files.
- osiris-qec @ `99afa6ed…`; no open PRs (PR #1 merged). quantum-ide @ `c14659ece…` (main).
- HORUS-QE-01 result preserved verbatim: attempt `attempt_5455f9d8b96247`, model
  `agy-qwen3-8b-16k:16k`, **26/40 = 65% < 85% required → FAILED, credentials: 0**
  (`/tmp/horus_qe01/thoth.db`, osiris-qec `reports/THOTH_HORUS_QE_01_RUN.json`). Threshold untouched.
- Baseline suites measured: horus 167 passed / 2 skipped; osiris-qec 158/158; Phase-1 patch tests 10/10.
- Schemas/stores/interfaces: thoth_* tables with receipt-binding triggers; workforce_* with
  competency↔qualification↔agent triggers; memory_entries (8 categories, FTS5+BM25F+RRF, history,
  stale lifecycle, capability_class/is_fixture); experience_records (candidates only, trusted=false);
  InferenceRouter (ollama loopback attested / litert / fixture) with inference_receipts; horus serve
  loopback HTTP. Details: scratchpad `ACT01_BASELINE.md`.

## ACT-02 — Verified lessons from the 14 failed held-out tests
Failure-mode analysis of attempt `attempt_5455f9d8b96247` (sanitized: counts + modes only; no
held-out test names, expected outputs, or exam solutions entered the learning subsystem —
enforced by `validate_lesson` refusing held-out markers).
7 lessons covering all 14 failures, stored in `/tmp/horus_sprint/horus.db` (`memory_entries`,
schema `horus.engineering-lesson.v1`) with source provenance (attempt id, 7 receipt ids, repo head,
evidence path), task family, failure-signature SHA-256, corrected principle, reproducible
validation (pytest nodeids in `tests/test_engineering_lessons.py`, synthetic fixtures only),
applicable constraints, evidence digest `…`(see `/tmp/horus_sprint/lessons.json`):
strict return types (1), fail-closed lookups (4), empty-input guards (1), degenerate-group
statistics (2), canonical RFC 8785 JCS (1), full classification decision tables (3),
invariant-enforcing validators (2).

## ACT-03 — Persistent qualified-experience retrieval (new module, uncommitted)
`src/horus/memory/experience.py`: `store_lesson` / `validate_lesson` / `retrieve_qualified_experience` /
`render_experience_for_prompt`. Retrieval rejects stale, deleted, fixture, unverified, low-confidence,
and constraint-incompatible entries; matches task requirements, failure signatures, competencies,
methods, verification requirements. This is context retrieval over verified records — **not model
training; no weights change**. Tests: `tests/test_experience_retrieval.py` (4) +
`tests/test_engineering_lessons.py` (7) — all pass.

## ACT-04 — Controlled 4-condition experiment (frozen dataset, real metrics)
Frozen before any run: `/tmp/horus_sprint/eval/dataset.json`, 5 new unseen tasks, 22 held-out tests,
`suite_sha256=be472ee0e668…`, `protocol_sha256=c3a3a9631e86…`. Same model all conditions
(`agy-qwen3-8b-16k:16k`, loopback, 16k ctx, temp 0.1, think off), one attempt per task per condition,
identical permissions/budgets, independent held-out grading in the THOTH sandbox.

| cond | meaning | tasks completed | tests | tokens | wall s | peak RSS kB | gov viol | recurrences | interventions |
|---|---|---|---|---|---|---|---|---|---|
| A | unassisted single-shot | **2/5** | 17/22 | 1,679 | 243 | 30,076 | 0 | 2 | 0 |
| B | engine orchestration (≤12 turns) | 0/5 | 11/18 | 41,910 | 434 | 38,548 | 1 | 3 | 0 |
| C | B + verified experience | 0/5 | 10/18 | 118,240 | 79 | 38,588 | 1 | 4 | 0 |
| D | C + THOTH lesson content | 1/5 | 16/22 | 90,439 | 597 | 38,560 | 0 | 2 | 0 |

Peak VRAM: single resident model throughout (~9.6 GiB, nvidia-smi sampled; harness sampler path was
wrong in-run, recorded as limitation; VRAM is constant across conditions because the model is the
same resident one). Per-task/per-run receipts: `/tmp/horus_sprint/runs/*_receipt.json` (schema
`horus.observation.v1`, receipt_sha256 over JCS). Aggregates: `/tmp/horus_sprint/aggregate.json`.

**Ablation (honest):** A vs B: orchestration did NOT improve verified completion on this small suite
(0/5 vs 2/5) and cost ~25× tokens; B vs C: experience injection did not improve completion or recurrence
(10 vs 11 tests; 4 vs 3 recurrences) and hit max-turns once; C vs D: adding THOTH content reduced
recurrences (2 vs 4) and recovered 6 tests but still 1/5 completion. **No component demonstrated
improved verified completion at n=5; only D showed reduced recurrence vs C.** Per ACT-06 these are NOT
promoted as performance improvements; recorded as a reproducible neutral/negative result on tiny tasks.

## ACT-05 — Quantum IDE integration (supplied Phase-1 zip)
- Qualification: `osiris-ide-horus-ide-phase1.patch` new files apply cleanly to quantum-ide @
  `c14659e` (`git apply --check` rc=0 for `app/horus/*`, `components/horus/*`, `lib/horus/*`, tests,
  docs); **5 hunks on existing files drifted** (ide-platform page, layout, top-nav, workbench) —
  need manual merge from the zip tree. Patch's own test `tests/horus-component-review.test.mjs`:
  **10/10 pass** (node v22.23.5 type-stripping) against the patched tree. The review surface is
  read-only by assertion (no localStorage/execution/admission APIs); `REVIEW_REQUIRED` never equals
  admission; MIN_PAIRS=50.
- Real record connection: extended `src/horus/server.py` (uncommitted) with read-only GET endpoints
  serving actual db rows: `/api/thoth/examinations` (+attempts), `/api/thoth/qualifications`,
  `/api/workforce/competencies`, `/api/workforce/assignments`, `/api/memory/experience` (verified
  lessons only), `/api/benchmarks/reviews` (real export files + SHA-256, `admission: "none"`),
  `/api/evidence/receipts` (inference receipt digests). Test: `tests/test_server_runtime_records.py`
  (passes). Live smoke on `/tmp/horus_sprint/horus.db`: 7 lessons served, 3 review exports with
  digests, 5 live_inference receipts, BM25F search returns the fail-closed lesson top hit.
- Real review exports produced from ACT-04 receipts (`/tmp/horus_sprint/reviews/review-A-vs-{B,C,D}.json`,
  schema `horus.component-review.v1`) and validated through the actual Phase-1
  `reviewEvaluation`: all three → **QUARANTINE_RECOMMENDED** (B/C: governance violations + aggregate
  regression; D: regression + <50 pairs). No fabricated data anywhere.

## ACT-06 — Qualification & delivery
- Full horus regression with all sprint changes: **179 passed, 2 skipped, 0 failed** (pytest 9.2.0,
  py3.14.4, OLLAMA_HOST mocked; exit 0). `git diff --check` clean.
- Component dispositions (rule: promote only if ≥1 of improved verified completion / reduced operator
  intervention / reduced recurring failures, independently reproducible):
  - experience retrieval infrastructure (ACT-03): QUALIFIED as mechanism (12 unit tests) — explicitly not claimed as training or performance gain.
  - HORUS-QE-01 exam result: preserved FAILED (65%), thresholds untouched.
  - engine orchestration / experience injection / THOTH injection on the frozen 5-task suite: NOT qualified for performance (see ACT-04); D meets only the reduced-recurrence criterion vs C at n=5 — directional, requires the ≥50-pair protocol before any REVIEW_REQUIRED.
  - IDE Phase-1 patch: qualified as read-only review surface (10/10 tests, clean apply of new files; 5 hunks need manual merge).
  - server record endpoints: qualified (test + live smoke, real rows only).
- Reviewable patches (uncommitted): horus `src/horus/server.py` (M), new
  `src/horus/memory/experience.py`, `src/horus/thoth/manifests/horus_qe_01.json`,
  `tests/test_engineering_lessons.py`, `tests/test_experience_retrieval.py`,
  `tests/test_horus_qe_01.py`, `tests/test_server_runtime_records.py`,
  `docs/sprints/HORUS-EXPERIENCE-SPRINT-2026-12-15.md`; osiris-qec closeout diffs from the REP7
  closeout (unchanged this turn).
- Runtime artifacts: `/tmp/horus_sprint/` (eval dataset+freeze, runs+receipts, aggregate,
  reviews, lessons.json, server log); `/tmp/horus_qe01/` (THOTH db with the preserved FAILED attempt).

## Known limitations / technical debt
1. ACT-04 n=5 pairs: statistical power is low; the IDE screen correctly returns
   QUARANTINE_RECOMMENDED/INSUFFICIENT_EVIDENCE. A ≥50-pair frozen suite is needed before any
   component can reach REVIEW_REQUIRED.
2. Engine token accounting: tokens recomputed post-hoc from session `llm_turn` events
   (`prompt_tokens`+`completion_tokens`); the in-run sampler missed them (recorded).
3. In-run VRAM sampler used a wrong nvidia-smi path; VRAM reported as the constant resident-model
   footprint (~9.6 GiB) sampled externally.
4. Phase-1 patch: 5 drifted hunks on existing quantum-ide files need manual merge from the zip.
5. HORUS-QE-01: the local 8B model failed (65%); re-attempts need a stronger local model; held-out
   material was never exposed (lessons sanitized by construction and by validator).
6. horus PR #12 remains open without review — operator action.
