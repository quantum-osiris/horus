# HORUS Sprint S5 — Preregistered Clean-Corpus Memory Transfer Smoke Experiment

**Status:** Preregistered BEFORE live execution (`2026-12-15`)  
**Study Type:** Controlled small-sample (`N = 6` unseen matched tasks) smoke replication (`small smoke replication`; NOT general transfer proof)  
**Primary Purpose:** Replace the contaminated Task 2 exploratory pilot from `H6–H7` with a clean-corpus, counterbalanced, receipt-verified protocol where every failure and null result is retained without post-hoc threshold edits.

---

## 1. Fixed Experimental Controls

- **Model / Runtime:** Single-slot Ollama model `qwen3-8b-16k:latest` (`model_digest` pinned per run, e.g. `f6aba21a1ed56a51a9a9a3f5fcf67045389dfd8942bc4fa41bb036d0c964daa5`).
- **Harness:** `horus.engine.loop.run_loop` at pinned `sprint/post-h7-s4-s5` commit (`num_ctx=16384`, `temperature=0.1`, `num_predict=4096`, `max_turns=10`, `protect_tests=True`, `allow_new_tests=False`).
- **Corpus Hygiene:** Verified against `provenance_quarantine` (`horus.db.get_quarantined_ids`) prior to freezing memory context: zero quarantined evaluations (`eval_2a2db8844af84e`, `eval_649159f6cec943`) or derived rows permitted.
- **Holdout Isolation:** None of the 6 unseen tasks (`env_expand`, `semver_bump`, `ini_merge`, `ring_buffer`, `cron_field`, `csv_escape`) or their solutions appear in `memory_entries`, `thoth_courses`, or `S5` remediation training labs.

## 2. Counterbalanced Conditions

Each task is run under 3 isolated conditions using Latin-square / cyclic counterbalancing across task order `(0..5)`:
1. **`no_memory`**: Empty `# Retrieved Verified Experience` block.
2. **`clean_memory`**: Frozen non-quarantined verified procedural guidance + retrieved verified failure/lesson records (`<= 3` entries, fixed format).
3. **`token_matched_control`**: Neutral procedural placeholder text matched within +/- 5% token/character length of `clean_memory` (non-informative baseline controlling for prompt length/token overhead).

## 3. Primary & Secondary Metrics (Pre-Specified)

- **Primary Outcome:** `verified_pass` (`VerificationReceipt.outcome_class == "passed"` and `protected_test_tampered == False` on independent verifier execution after loop exit).
- **Secondary Outcomes:** `first_pass_success`, `prompt_tokens`, `completion_tokens`, `wall_s`, `repeated_errors`, and `edits_applied`.

## 4. Reporting & Null-Result Invariant

- Report exact `N = 6` pass counts across all 3 conditions.
- Because `N = 6` is underpowered for statistical significance, **no general continual-learning claim may be made from this smoke replication**, even if `clean_memory > no_memory`.
- Any `clean_memory <= no_memory` or `clean_memory <= token_matched_control` result must be reported verbatim as a **null result** without altering tasks, corpus, or grading criteria after observing outcomes.
