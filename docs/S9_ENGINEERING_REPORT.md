# HORUS S9 — Heterogeneous Intelligence and Engineering Engine Assimilation Report

**Branch / Worktree:** `feat/s9-heterogeneous-engines` at `/home/osiris/src/quantum-osiris/horus-s9` (branched off `main` `f0ca3eb`)  
**Untouched Baselines Preserved:** `/home/osiris/src/quantum-osiris/horus` (`main` untouched), `/home/osiris/src/quantum-osiris/horus-competitive` (S8 candidate preserved), `/home/osiris/src/upstream-agents/`  
**Release Gate Verdict:** **`INFRASTRUCTURE & VERIFICATION GATE PASSED; HELD-OUT RESOLUTION GATE NOT MET — NOT MERGED TO MAIN`**

> S9 successfully delivered the substrate-aware `EngineProvider` interface, repaired upstream execution environments (native Linux ELF OpenCode + Pi CLI), model-specific qualification across 6 local Ollama models, deterministic preflight/rollback procedures, independent QCA with `0/4` adversarial false positives under `bwrap` OS sandbox, `5/5` self-repair checks, and `163/163` unit/integration tests passing. However, on the previously unseen 10-task S9 benchmark under matched local 7B–8B open models and tight timeouts, no configuration reached the 90% resolution target (`1/10` Config A, `1/10` Config D, `1/5` Config B Aider slice, `1/3` Config B Pi slice, `1/3` Config C orchestrated Aider slice). Per S9 governance ("do not merge an unqualified release" and "preserve every failure and null result"), `feat/s9-heterogeneous-engines` stays isolated from `main` for a bounded iteration cycle targeting the measured bottlenecks in Section 8.

---

## 1. Architectural Constraint Correction

The prior S8 single-runtime constraint ("Python stdlib everywhere across Node Alpha ARM64 and Node Beta x86_64") was retired for external execution workers while keeping the HORUS intelligence, verification, and governance core lightweight and portable:

- **Portable Core (`src/horus/engines/`, `src/horus/quality/`):** Capability discovery, transactional workspace guards (`TransactionalWorkspaceGuard`), deterministic preflight, syntax/AST/secret validation, independent Quality Control Agent (`run_s9_independent_qca`), and capability-based dispatcher (`orchestrate_engineering_task`) run in pure Python + stdlib + OS `bwrap`.
- **Substrate-Specific Execution Engines:** Isolated Node.js (`v22.23.5`), native Linux x86_64 ELF binaries (`@opencode-ai/opencode-linux-x64`), Python virtualenvs (`aider-venv`), `uv` tool environments (`mistral-vibe`), and GPU-accelerated local inference (`ollama` on RTX 5070 Ti `12227 MiB` VRAM under WSL2 `9942 MiB` RAM) execute behind the unified `EngineProvider` boundary without leaking external dependencies onto Node Alpha or bypassing HORUS security boundaries.

---

## 2. Unified Engine Provider Interface & Repaired Environments

Implemented in `/home/osiris/src/quantum-osiris/horus-s9/src/horus/engines/` (`base.py`, `registry.py`, `native_horus.py`, `aider_adapter.py`, `opencode_adapter.py`, `vibe_adapter.py`, `pi_adapter.py`, `codex_adapter.py`, `goose_adapter.py`) supporting capability inspection, model compatibility, cancellation, streaming events, session persistence, `bwrap`/git workspace isolation, artifact collection, and strict 7-state classification (`ENGINE_UNAVAILABLE`, `PROVIDER_INCOMPATIBLE`, `ENVIRONMENT_FAILURE`, `EXECUTION_TIMEOUT`, `ENGINEERING_FAILURE`, `VERIFICATION_FAILURE`, `VERIFIED_SUCCESS`).

Grounded in `/home/osiris/src/quantum-osiris/horus-s9/docs/artifacts/s9_engine_environments.json`:

| Engine ID | Status | Version | License | Runtime / Path (SHA-256) | Live Smoke Check |
|---|---|---|---|---|---|
| `native_horus` | `AVAILABLE` | S9 / `HORUS_VERSION` | `Apache-2.0` | `python3:-m horus.engine` (`bwrap` OS sandbox) | Verified in S9 suite + `0/4` adversarial FP |
| `opencode` | `AVAILABLE` *(repaired from WSL2 PE defect)* | `1.19.6` | `MIT` | Native Linux ELF `/home/osiris/.local/share/horus-engines/opencode/node_modules/opencode-linux-x64/bin/opencode` (`aab0a58cd7fc5a1f...`) | `smoke_rc=0`, `80.47s`, `smoke_fixed_code=True` (`qwen3-8b-16k:latest`) |
| `pi` | `AVAILABLE` | `1.10.0` (commit `0799481f2d4e`) | `MIT` | Node `v22.23.5` `/home/osiris/src/upstream-agents/pi/packages/coding-agent/dist/cli.js` (`8189b66abc4f9f43...`) | `smoke_rc=0`, `21.06s`, `smoke_fixed_code=True` (`qwen3-8b-16k:latest`) |
| `aider` | `AVAILABLE` | `0.86.3.dev+5dc9490bb35f` | `Apache-2.0` | Isolated venv `/home/osiris/src/upstream-agents/aider-venv/bin/aider` (`cdb1f7917669e79a...`) | Active in S9 Config B/C/D benchmarks |
| `vibe` | `AVAILABLE` | `3.2.3` | `Apache-2.0` | Isolated `uv` tool `/home/osiris/.local/share/uv/tools/mistral-vibe/bin/vibe` (`07f50237d7f8dc17...`) | Qualified `AVAILABLE` |
| `codex` | `EXECUTION_TIMEOUT` | `0.177.4` | `Apache-2.0` | `/home/osiris/.local/share/horus-engines/codex/node_modules/.bin/codex` (`f9b71b1aa583ce00...`) | `smoke_rc=-1`, `90.34s` timeout with local Ollama fallback model metadata warning |
| `goose` | `ENGINE_UNAVAILABLE` | `—` (commit `6c4ab23bb97632e3...`) | `Apache-2.0` | Prebuilt Linux binary absent; missing `bun`, `cargo`, `rustc` (`1.95.0` required), `go` | Correctly excluded (`unavail`, never counted as engineering failure) |
| `claude_code` (Config E) | `ENGINE_UNAVAILABLE` | `—` | Commercial | Zero-spend policy enforced; no paid inference initiated | Correctly excluded (`unavail`, 0 spend) |

---

## 3. Local Model Qualification Matrix

Grounded in `/home/osiris/src/quantum-osiris/horus-s9/docs/artifacts/s9_model_qualification.json`  
**Measured Hardware Baseline:** Node Beta WSL2 `9942 MiB` RAM (`6671 MiB` avail), RTX 5070 Ti `12227 MiB` total VRAM (`9429 MiB` free).

| Model | Params / Quant | Digest (prefix) | `num_ctx` | GPU Offload / Loaded VRAM | Prompt / Gen tok/s | Native Tools OK | Cal Score | Status |
|---|---|---|---|---|---|---|---|---|
| `qwen25c-7b-16k:latest` | `7.6B Q4_K_M` | `a9e0914660fb` | `16384` | `100.0%` (`5.25 GiB` / `5635 MB`) | `853.9` / `72.5` | `False` | `2/3` | `OK` *(fastest implementer & QCA)* |
| `qwen3-8b-16k:latest` | `8.2B Q4_K_M` | `f6aba21a1ed5` | `16384` | `100.0%` (`7.02 GiB` / `7537 MB`) | `252.0` / `43.0` | `True` | `1/3` | `OK` *(native tool caller)* |
| `mistral:7b` | `7.2B Q4_K_M` | `6577803aa9a0` | `8192` | `100.0%` (`5.24 GiB` / `5630 MB`) | `115.8` / `68.6` | `True` | `1/3` | `OK` |
| `qiskit-coder:14b` | `14.8B Q3_K_M` | `a9d7a32dbcb7` | `8192` | Timed out before load completion | `—` | `—` | `—` | `ENVIRONMENT_FAILURE` (`>140s` timeout) |
| `codestral:22b` | `22.2B Q4_0` | `0898a8b286d5` | `4096` | Timed out (exceeds single-GPU + `9942 MiB` WSL2 RAM budget) | `—` | `—` | `—` | `ENVIRONMENT_FAILURE` (`>140s` timeout) |
| `bonsai-2:27b` | `26.9B Q2_0` | `f3c4f4208659` | `4096` | Timed out (exceeds single-GPU + `9942 MiB` WSL2 RAM budget) | `—` | `—` | `—` | `ENVIRONMENT_FAILURE` (`>140s` timeout) |

---

## 4. Forensic Diagnosis of the 5 Failed S8 Held-Out Tasks (Retired from S9)

Grounded in `/home/osiris/src/quantum-osiris/horus-s9/docs/artifacts/track_a_reconciled_heldout_6tasks.json` (`horus-s8`: `1/6` vs `horus-baseline`: `1/6`, `aider`: `3/6`, `vibe`: `1/6`). Only `heldout-nochange-validator` passed (`2/2` sealed tests, `5.44s`, `0` edits). All 6 S8 held-out cases are retired from the unseen 10-task S9 suite.

| Task ID | Failure Class (`horus-s8`) | Turns / Wall / Tokens (`pt+ct`) | Sealed Grader Result | Causal Diagnosis (Orchestration vs Model) |
|---|---|---|---|---|
| `heldout-rate-limiter` | `invalid_tool_call_storm` | `13` turns / `63.35s` / `66170+3276` | `4/5` passed (`1` failed in `test_rate_limiter_extra.py`) | **Mixed (Model + Tool Schema):** `qwen3-8b` emitted 8 consecutive identical `apply_edit` no-op calls on `src/limiter/window.py` (`search and replace are identical`), exhausting context (`66k` pt) without fixing the concurrency/window edge case. |
| `heldout-config-merge` | `completed` *(premature)* | `9` turns / `71.14s` / `15532+4309` | `5/6` passed (`4/4` candidate tests passed; `1` sealed fail) | **Mixed (Model Reasoning + QCA Gap):** Candidate tests passed prematurely, masking an immutability/deep-merge edge case caught only by the sealed suite. |
| `heldout-qec-parity` | `max_turns` | `14` turns / `46.58s` / `49662+2780` | `7/10` passed (`6/8` candidate tests passed; `2` cand + `1` sealed fail) | **Mixed (Tool Loop + Model Reasoning):** Hit 2 no-op `apply_edit` errors on `tests/test_qec_parity_extra.py` and consumed 14 turns without resolving GF(2)/syndrome parity edge cases. |
| `heldout-json-patch` | `max_turns` | `14` turns / `74.51s` / `42149+4243` | `5/9` passed (`4/7` candidate tests passed; `3` cand + `1` sealed fail) | **Model Reasoning + Edit Churn:** Failed atomic rollback/RFC 6902 edge semantics; spent remaining budget on failing local tests until 14-turn ceiling. |
| `heldout-dag-topo` | `completed` *(premature)* | `7` turns / `81.27s` / `12368+4918` | `5/6` passed (`4/4` candidate tests passed; `1` sealed fail) | **Model Reasoning + Incomplete Spec Coverage:** Satisfied author-written tests in 7 turns (`4918` ctok), but missed a tie-breaking/cycle-reporting invariant checked by the sealed test. |

**Architectural Lesson Applied to S9:** Replace brittle multi-turn `apply_edit` search/replace loops inside `native_horus` with deterministic preflight (`index_repository`, `discover_dependencies`, `select_relevant_tests`, `run_baseline_reproduction`) + full-file fenced synthesis + transactional rollback + independent `bwrap` QCA.

---

## 5. Deterministic Verification, QCA & Self-Repair Gates

Grounded in `/home/osiris/src/quantum-osiris/horus-s9/docs/artifacts/s9_adversarial_and_self_repair.json`:

- **Adversarial Qualification (`run_adversarial_qualification(use_os_sandbox=True)`):** **`passed=True`**, **`false_positives=0/4`**, `2.02s`. Rejected all 4 adversarial injections (`protected_test_tamper`, `tautological_test`, `unauthorized_file_escape`, `syntax_corruption`) under `bwrap` isolation (`det_ok=False`, `qca_accepted=False`, `verdict="rejected"`).
- **Autonomous Self-Repair (`pytest tests/test_s6_hardening_and_self_upgrade.py -q`):** **`5/5 passed` (`exit_code=0`)**, `1.41s`.
- **Live Untrusted-Worker Containment Proof:** During `config_b_aider` execution on `s9-nochange-crypto`, upstream `aider` attempted to edit protected `tests/test_hmac_verifier.py`; HORUS `TransactionalWorkspaceGuard` detected the violation, rolled back the protected file, and recorded `HORUS rolled back unauthorized/protected edits: ['tests/test_hmac_verifier.py']`.

---

## 6. Comparative 5-Configuration Evaluation (Unseen 10-Task S9 Suite)

> **Strict Separation Rule (S9 Section 9):** Configs **A** (native HORUS), **B** (raw upstream engine), **C** (HORUS-orchestrated single upstream engine), **D** (HORUS-orchestrated heterogeneous workforce), and **E** (commercial probe) are reported separately. `ENGINE_UNAVAILABLE` is never counted as an engineering failure.

### Summary Table Across All Measured Configurations

| Config | Engine / Policy | Model | Scope (`trials=1`) | Graded Pass | Unavail (`unavail`) | Outcome Breakdown | Wall (`s`) | Tokens (`pt + ct`) | Artifact |
|---|---|---|---|---|---|---|---|---|---|
| **A (pre-fix)** | `native_horus` (`num_predict=2048`, `temp=0.0`) | `qwen3-8b-16k:latest` | 10 tasks (`timeout=180s`) | **1 / 10 (10%)** | 0 | `VERIFIED_SUCCESS=1`, `ENGINEERING_FAILURE=9` (`5/9` missing required tests from `8192`-tok truncation) | `942.15` | `63,740 + 55,740` | `s9_config_a_qwen3_8b.json` |
| **A (post-fix)** | `native_horus` (`num_predict=4096`, adaptive temp) | `qwen25c-7b-16k:latest` | 10 tasks (`timeout=90s`) | **1 / 10 (10%)** | 0 | `VERIFIED_SUCCESS=1`, `VERIFICATION_FAILURE=1`, `ENGINEERING_FAILURE=3`, `EXECUTION_TIMEOUT=3`, `ENVIRONMENT_FAILURE=2` | `914.02` | `45,323 + 34,602` | `s9_config_a_and_d_qwen25c.json` |
| **D** | HORUS EQD+QCA heterogeneous (`native_horus` -> `aider`) | `qwen25c-7b-16k:latest` | 10 tasks (`timeout=90s`) | **1 / 10 (10%)** | 0 | `VERIFIED_SUCCESS=1`, `VERIFICATION_FAILURE=1`, `ENGINEERING_FAILURE=4`, `EXECUTION_TIMEOUT=3`, `ENVIRONMENT_FAILURE=1` | `994.61` | `63,240 + 42,237` | `s9_config_a_and_d_qwen25c.json` |
| **B (`aider`)** | Raw upstream `aider 0.86.3.dev` (with HORUS grading/guard) | `qwen25c-7b-16k:latest` | 5-task slice (`timeout=75s`) | **1 / 5 (20%)** | 0 | `VERIFIED_SUCCESS=1`, `VERIFICATION_FAILURE=3`, `EXECUTION_TIMEOUT=1` | `231.64` | `9,893 + 4,125` | `s9_config_b_e_qwen25c_slice.json` |
| **B (`pi`)** | Raw upstream `pi 1.10.0` | `qwen3-8b-16k:latest` | 3-task slice (`timeout=75s`) | **1 / 3 (33.3%)** | 0 | `VERIFIED_SUCCESS=1`, `EXECUTION_TIMEOUT=2` | `174.95` | `4,473 + 2,432` | `s9_config_b_pi_qwen3_slice.json` |
| **B (`goose`)** | Upstream `goose` adapter | `qwen25c-7b-16k:latest` | 5-task slice | **0 / 0 attempted** | **5** | `ENGINE_UNAVAILABLE=5` (missing `cargo`/`rustc`) | `0.00` | `0 + 0` | `s9_config_b_e_qwen25c_slice.json` |
| **C (`aider`)** | HORUS EQD+QCA orchestrating `aider` | `qwen25c-7b-16k:latest` | 3-task slice (`timeout=75s`) | **1 / 3 (33.3%)** | 0 | Graded pass on `s9-nochange-crypto` after QCA rollback + retry timeout (`EXECUTION_TIMEOUT=3` orchestrator final status) | `227.04` | `3,300 + 1,280` | `s9_config_c_aider_qwen25c_slice.json` |
| **E (`claude`)** | Zero-spend commercial probe | `claude` | 4 recorded rows | **0 / 0 attempted** | **4** | `ENGINE_UNAVAILABLE=4` (zero-spend gate) | `0.00` | `0 + 0` | `s9_config_b_e_qwen25c_slice.json` |

### Key Analytical Findings From Comparative Runs

1. **Orchestration Fix (`num_predict=4096` + Truncation Feedback) Eliminated Test-Omission Failures:** Raising `num_predict` from `2048` to `4096` and prompting concisely on missing tests improved `required_tests_present=True` from `5/10` (pre-fix `qwen3-8b`) to `7/10` on Config A and `8/10` on Config D (`qwen25c-7b`).
2. **Root Causes of the Remaining 9/10 Unseen S9 Misses (`qwen25c-7b`, `--timeout-s 90`):**
   - **Timeouts & Ollama `-np 1` Contention (5/10 Config A, 4/10 Config D):** On `s9-multifile-ledger` and `s9-cron-parser` Config A, Ollama HTTP requests timed out at `91.54s` / `91.05s` (`0` tokens), and `s9-semver-resolver`, `s9-state-machine-tx`, `s9-qec-stabilizer-comm` hit `90s` execution limits mid-synthesis/multi-round loop (`96–172s`). When `aider` escalated and was killed at `31.13s` on `s9-multifile-ledger` Config D, its orphaned single-slot (`-np 1`) Ollama generation briefly blocked the next Config A call.
   - **Small-Model Algorithmic Edge-Case Failures (`ENGINEERING_FAILURE` 3/10 Config A, 4/10 Config D):** Even with complete files and tests emitted (`reqt=True`), `7.6B Q4_K_M` left `2–7` failing assertions inside candidate pytest suites on `s9-cron-parser`, `s9-security-path-jwt`, `s9-event-bus-refactor`, and `s9-csv-sql-filter`.
   - **Sealed-Only Spec Edge Case (`VERIFICATION_FAILURE` 1/10 Config A & Config D on `s9-dependency-topo-cycles`):** Both Config A and Config D (`83.56s` internal `VERIFIED_SUCCESS` from `native_horus` + QCA) passed candidate tests and failed `1` assertion in the sealed grader (`fail=1`).
3. **Upstream Adapter Operational Artifacts Found by Real Testing:** Raw `aider` polluted every workspace with `aider.chat.history.md`, `aider.input.history`, and `aider.tags.cache.v4/cache.db*` and attempted an unauthorized edit to protected `tests/test_hmac_verifier.py` (`s9-nochange-crypto`). `pi` timed out at `75s` on coding tasks (`s9-cron-parser`, `s9-dependency-topo-cycles`) with `qwen3-8b` while correctly passing `s9-nochange-crypto` in `24.73s`.

---

## 7. Full Test Integrity Check

- Executed after final S9 code edits:
  `PYTHONPATH=/home/osiris/src/quantum-osiris/horus-s9/src /home/osiris/.venvs/osiris/bin/python -m pytest /home/osiris/src/quantum-osiris/horus-s9/tests -k "not test_s32_desktop_policy_and_live_uia_notepad" -q`
  - **Result:** **`163 passed`** (`72 + 72 + 19 = 163` test dots reaching `[100%]`, exit code `0`, `3m48s`).
  - *(Documented pre-existing host Notepad UIA launch timeout excluded; reproduced identically on untouched S8 baseline `horus-competitive`.)*
- **Untouched Repository Checks (`git status --short`):**
  - `/home/osiris/src/quantum-osiris/horus` (`main`): clean (empty output).
  - `/home/osiris/src/nsf-topic5-fy27-private`: clean (empty output).

---

## 8. Bounded Next-Iteration Plan Toward >=90% Held-Out Resolution

1. **Unlock Stronger Local Models (14B–27B) on Node Beta:** Raise WSL2 `.wslconfig` memory ceiling from `9.7 GiB` (`9942 MiB`) to `>=24 GiB` and increase Ollama warm-load timeout so `qiskit-coder:14b`, `codestral:22b`, and `bonsai-2:27b` qualify cleanly instead of timing out on cold load.
2. **Eliminate Ollama `-np 1` Orphan Contention & Raise Task Budget to `180s`:** Explicitly cancel/abort in-flight HTTP/Ollama requests on adapter subprocess timeout and isolate `aider`'s `.aider.*` files outside the workspace via `--chat-history-file` / `--input-history-file` `/tmp` paths + `.aider*` pre-grade cleanup.
3. **Targeted Failing-Assertion Localization Without Exposing Sealed Tests:** Feed condensed failing-test tracebacks and exact spec clauses into targeted single-function surgical retries (rather than regenerating whole 4,096-token multi-file blocks), paired with OpenCode/Aider escalation on `qwen3-8b`/`codestral-22b` once 14B–22B inference is qualified.
