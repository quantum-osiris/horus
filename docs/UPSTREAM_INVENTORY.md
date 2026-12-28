# Project HORUS — Upstream Source Inventory & Selective OSIRIS Inheritance

**Document Status:** S8 Post-Reconciliation Verified Inventory  
**Machine-Readable Lock:** [`upstream/UPSTREAM_LOCK.json`](../upstream/UPSTREAM_LOCK.json)  
**Gap & Decision Matrix:** [`docs/UPSTREAM_INHERITANCE_GAP_MATRIX.md`](./UPSTREAM_INHERITANCE_GAP_MATRIX.md)  
**Sync Script:** `scripts/sync_upstream.sh`  
**HORUS Runtime Invariant:** `src/horus/` and `tests/` are self-contained Python `>=3.12` (stdlib, plus `textual` for the full-screen workspace) and MUST NOT depend on `upstream/*/` or `/home/osiris/src/upstream-agents/*` existing on disk at runtime or in CI.

---

## 1. Assimilated & Inspected Open-Source Repositories

| Upstream Name | Repository | Pinned Commit SHA | License (SPDX) | Copyright / Attribution | HORUS Target(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `skill2env` | `NVlabs/Skill2Env` | `a99ad513b438021ed384c60b0a6bdf650afe0a2a` | `Apache-2.0` | Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. | `src/horus/assimilated/skill2env_bundle.py` |
| `harbor` | `harbor-framework/harbor` | `0832e03731e1d6976a4ef9efad523b7fdb9a9ebe` | `Apache-2.0` | Harbor Framework Contributors (Apache-2.0, Jan 2004) | `src/horus/assimilated/harbor_verifier.py` |
| `exercism-python` | `exercism/python` | `127af2f03b60954cc46b155bb4ee09ac46849567` | `MIT` | Copyright (c) 2021 Exercism | `src/horus/thoth/catalog.py`, `src/horus/thoth/catalog_data/` |
| `inspect_ai` | `UKGovernmentBEIS/inspect_ai` | `5b0fd593b6977e9a2ef33915256254cabd96cf79` | `MIT` | Copyright (c) 2024 UK AI Security Institute | `src/horus/assimilated/inspect_scorer.py` |
| `nemo-gym` | `NVIDIA-NeMo/Gym` | `1aa406079731b482b0823b740a175a8983344fed` | `Apache-2.0` | Copyright (c) 2025-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. | `src/horus/assimilated/nemo_schema.py`, `src/horus/datasets/exporter.py` |
| `mem0` | `mem0ai/mem0` | `50d6f4435b39a94fcc410fc25b45e237849d3bc5` | `Apache-2.0` | Copyright (c) 2023 Taranjeet Singh / Mem0 Contributors | `src/horus/assimilated/mem0_history.py`, `src/horus/memory/service.py` |
| `litert-lm` | `google-ai-edge/LiteRT-LM` | `77ed337a7266d20c7decf2b0128ec46698849bab` | `Apache-2.0` | Copyright 2026 The ODML Authors | `src/horus/inference/litert.py`, `docs/LITERT_COMPATIBILITY.md` |
| `aider` | `Aider-AI/aider` | `5dc9490bb35f9729ef2c95d00a19ccd30c26339c` | `Apache-2.0` | Copyright (c) 2023-2025 Aider-AI contributors | `src/horus/engine/edits.py`, `src/horus/assimilated/aider_reasoning.py`, `aider_udiff.py`, `aider_patch.py`, `aider_linter.py` |
| `mistral-vibe` (`v2.25.5`) | `mistralai/mistral-vibe` | `c069ffa1e12fb5f2487b489217c40ab97721d553` | `Apache-2.0` | Copyright 2025 Mistral AI | `src/horus/assimilated/vibe_checkpoints.py`, `src/horus/assimilated/vibe_compaction.py`, `src/horus/engine/loop.py` |
| `mistral-vibe` (`v3.2.3`) | `mistralai/mistral-vibe` | `35af0100f57d59ec8b259de2d448527680176943` | `Apache-2.0` | Copyright 2025-2026 Mistral AI | `src/horus/assimilated/vibe_io.py`, `src/horus/assimilated/vibe_shell_policy.py`, `src/horus/assimilated/vibe_python_ro.py` |
| `opencode` | `anomalyco/opencode` | `99632c6fec346337168cbfbb610ad00616540358` | `MIT` | Copyright (c) 2025 opencode | `src/horus/assimilated/opencode_edit_hints.py`, `src/horus/engine/edits.py` |
| `pi` | `earendil-works/pi` | `0799481f2d4ef1d3ace3a514e0d05122f0d4d65f` | `MIT` | Copyright (c) 2026 Earendil Inc. | `src/horus/assimilated/pi_resilience.py`, `src/horus/engine/loop.py` |
| `gemini-cli` | `google-gemini/gemini-cli` | `a637190d501a37d2d25982944c2454512a9c1fee` | `Apache-2.0` | Copyright 2025 Google LLC | `src/horus/assimilated/gemini_guards.py`, `src/horus/engine/{loop,tools}.py` |
| `codex` | `openai/codex` | `e9beb27cb011c8ec0496266b30e61a2a915317d5` | `Apache-2.0` | Copyright OpenAI | `src/horus/sandbox_os.py` (`bwrap` `--unshare-ipc`, `--cap-drop ALL`, `ro_subpaths` containment reference) |
| `goose` | `aaif-goose/goose` | `6c4ab23bb97632e3a166c87c98bfd5fdb9c194a8` | `Apache-2.0` | Copyright Block / AAIF | `src/horus/engine/ollama_chat.py` (HTTP 500/503 cold-load retry backoff), `src/horus/engine/tools.py` (`bash <(...)` guard) |
| `antigravity-sdk-python` | `google-antigravity/antigravity-sdk-python` | `97c5c53d0741c601ea8c2401497cad3b5ee8dc98` | `Apache-2.0` | Copyright 2026 Google LLC | `src/horus/inference/litert.py` (`Engine.create_conversation()` / `send_message()` contract compatibility; external SDK/Go harness excluded) |

---

## 1.1 Detailed Modifications & Assimilation Notes

#### Core M2–M5 Inheritances
- **`NVlabs/Skill2Env` -> `src/horus/assimilated/skill2env_bundle.py`**: `FileRecord`, `SkillBundle`, `load_skill_bundle()`, and `TaskPostChecker` anti-leakage boundary; replaced `PyYAML` with stdlib YAML-subset parser and added `check_agent_lab_dir()`.
- **`harbor-framework/harbor` -> `src/horus/assimilated/harbor_verifier.py`**: `TaskDirectory`, `VerifierResult`, strict finite reward parsing; Pydantic converted to stdlib `dataclasses` + `normalized_reward()`.
- **`UKGovernmentBEIS/inspect_ai` -> `src/horus/assimilated/inspect_scorer.py`**: `Target`, `Score`, `exact_match()`, `numeric_tolerance()`, `functional_unittest_scorer()`.
- **`mem0ai/mem0` -> `src/horus/assimilated/mem0_history.py`**: `MemoryHistoryStore` unified onto `horus.db` `memory_history` schema with thread-safe `RLock` and transaction sharing.
- **`NVIDIA-NeMo/Gym` -> `src/horus/assimilated/nemo_schema.py` & `src/horus/datasets/exporter.py`**: `NeMoRolloutRecord` & `filter_training_rollouts()` enforcing `capability_class` and `is_fixture` SFT/RL contamination gates.
- **`exercism/python` -> `src/horus/thoth/catalog.py` & `catalog_data/python_foundations.py`**: Self-contained MIT exercises bundled directly inside `src/horus/`.

#### S8 Engine & Safety Assimilations (`feat/competitive-engine-s7`)
- **`mistralai/mistral-vibe` `v3.2.3` (`35af0100f57d`)**:
  - `vibe/utils/io.py` -> `src/horus/assimilated/vibe_io.py`: sync stdlib atomic I/O (`.horus-<16hex>.tmp`, exclusive `"xb"` + `os.fsync`), `ensure_private_dir`, bounded `read_lines_safe`, `FileStat`/`file_signature`, `normalize_edit_strings`, CRLF/BOM preservation (`_translate_newlines` normalizes prior CR/CRLF to prevent `\r\r\n` doubling). Wired into `engine/tools.py` & `engine/structured_tools.py`.
  - `vibe/core/tools/builtins/_shell_command_policy.py` -> `src/horus/assimilated/vibe_shell_policy.py`: pure-stdlib `sed` script analyzer, `git_repository_requires_approval` `.git/config` scanner, `inspect_positional_paths`, `is_read_only_command`. Wired into `Toolbox.run_command`.
  - `vibe/core/tools/builtins/_python_read_only.py` -> `src/horus/assimilated/vibe_python_ro.py`: AST closed-world validator proving inline Python snippets do not mutate state. Wired into `Toolbox.run_command` with precision `.env` / `tests/` regex guards.
- **`mistralai/mistral-vibe` `v2.25.5` (`c069ffa1e12f`)**:
  - `vibe/core/checkpoints/*` -> `src/horus/assimilated/vibe_checkpoints.py`: consolidated `Checkpointer`, `History`, `FileStore`, plus `VibeWorkspaceCheckpointer` driving `restore_plan_to_turn()` for `/undo` in `engine/repl.py`.
  - `vibe/core/compaction/context.py`, `utils/tokens.py` -> `src/horus/assimilated/vibe_compaction.py`: dict compaction helpers (`approx_token_count`, `truncate_middle_to_tokens`, `reorder_for_tool_adjacency`, `drop_oldest_intermediate_round`). Wired into `engine/loop.py`.
- **`Aider-AI/aider` (`5dc9490bb35f`)**:
  - `editblock_coder.py` -> `src/horus/engine/edits.py` (fixed empty `replace=""` `if res is not None:`, indented `>>>>>>> REPLACE`, Unicode normalization fallback, OpenCode miss hints).
  - `reasoning_tags.py` -> `src/horus/assimilated/aider_reasoning.py` (stripped `aider.dump`, added `re.escape`, `re.IGNORECASE`, truncated unclosed `<tag>` handling, `strip_all_reasoning_blocks`).
  - `search_replace.py`, `udiff_coder.py` -> `src/horus/assimilated/aider_udiff.py` (fixed slice & unclosed fence bugs, completed `RelativeIndenter.make_absolute()`, wired `normalize_hunk` & path carry-forward).
  - `patch_coder.py` -> `src/horus/assimilated/aider_patch.py` (`*** Begin Patch` parser & applier decoupled from `Coder`).
  - `linter.py` -> `src/horus/assimilated/aider_linter.py` (stdlib `compile()`/`ast.parse()` context reporting + optional fatal `flake8_lint`).
- **`anomalyco/opencode` (`99632c6fec34`, `MIT`)**:
  - `packages/core/src/tool/plugin/edit.ts` -> `src/horus/assimilated/opencode_edit_hints.py`: `normalize_for_match` and `miss_hint` (already-applied & line-voting similarity hints).
- **`google-gemini/gemini-cli` (`a637190d501a`, `Apache-2.0`)**:
  - `loopDetectionService.ts`, `omissionPlaceholderDetector.ts` -> `src/horus/assimilated/gemini_guards.py`: `LoopDetector` (period-`k` cycle detection `k=1..5` + 50-char chanting check) and `detect_omission_placeholders` (including Python `#` stubs).
- **`earendil-works/pi` (`0799481f2d4e`, `MIT`)**:
  - `overflow.ts`, `agent-loop.ts` -> `src/horus/assimilated/pi_resilience.py`: `is_context_overflow_error` and `is_truncated_turn` blocking truncated (`done_reason=="length"`) tool mutations.
- **Architectural / Pattern Inheritances**:
  - `openai/codex` (`e9beb27cb011`) -> `src/horus/sandbox_os.py` (`bwrap` `--unshare-ipc`, `--cap-drop ALL`, `ro_subpaths` post-bind `--ro-bind`, WSL2 socket escape blocking).
  - `aaif-goose/goose` (`6c4ab23bb976`) -> `src/horus/engine/ollama_chat.py` (HTTP 500/503 cold-load retry backoff) & `src/horus/engine/tools.py` (`bash <(...)` denylist).
  - `google-antigravity/antigravity-sdk-python` (`97c5c53d0741`) & `google-ai-edge/LiteRT-LM` (`77ed337a7266`) -> `src/horus/inference/litert.py` (`Engine.create_conversation()` / `send_message()` contract alongside `.generate()`).

### 1.2 Benchmark & Qualification Provenance
- **Historical `qualification/results/` (17 JSONs, `qwen3-8b-16k`):** `aider` `3/3`, `aider-nofiles` `2/3`, `vibe-hint` `2/3`, `vibe` `1/3`, `pi` `0/3`.
- **Historical `qualification/results2/` (22 JSONs under `bwrap`, `qwen3-8b-16k`):** `engine` passed **`12/12` runs across `5/5` unique tasks** (`nochange`, `pager`, `refactor`, `slug`, `stats` — reconciling the earlier undercount of "6/6 runs"), `aider` passed `5/5` `hidden_pass` (`4/5` strict `nochange` cleanliness), `engine-nofiles` `2/3`, `vibe-hint` `1/2`.
- **S7 Baseline (`/home/osiris/.horus/baselines/post-h7/competitive_track_a_6tasks.json`):** `aider 3/6`, `horus-baseline 2/6`, `horus-optimized 1/6`, `vibe 1/6`.
- **S8 Post-Reconciliation Track A (`qwen3-8b-16k:latest`, 180s timeout, 14 turns):**
  - Diagnostic ([`docs/artifacts/track_a_reconciled_diagnostic_6tasks.json`](./artifacts/track_a_reconciled_diagnostic_6tasks.json)): `horus-s8` **`2/6`** (`342.84s`, `req=6/6`, `0/6` timeouts) vs `aider` `2/6` (`453.40s`, `req=6/6`), `horus-baseline` `1/6` (`334.82s`, `req=3/6`), `vibe` `1/6` (`884.64s`, `req=2/6`, `3/6` timeouts), `opencode` `0/6` (`6/6 unavailable` over WSL2 9p). Pass 1 pre-fix baseline archived in [`docs/artifacts/track_a_reconciled_diagnostic_6tasks_pass1.json`](./artifacts/track_a_reconciled_diagnostic_6tasks_pass1.json).
  - Held-Out ([`docs/artifacts/track_a_reconciled_heldout_6tasks.json`](./artifacts/track_a_reconciled_heldout_6tasks.json)): `aider` `3/6` (`965.51s`, `26/30` sub-tests, `4/6` `req=True`, `2/6` timeouts), `horus-s8` `1/6` (`342.29s`, **`28/38` sub-tests**, **`6/6` `req=True`**, `0/6` timeouts), `horus-baseline` `1/6` (`352.68s`, `20/27` sub-tests, `4/6` `req=True`), `vibe` `1/6` (`1042.35s`, `7/12` sub-tests, `1/6` `req=True`, `4/6` timeouts).

---

## 2. Read-Only Selective OSIRIS Inheritances & License Boundary

All sibling OSIRIS workspaces remain **strictly unmodified**. HORUS enforces the following license and scientific-integrity boundary:

- **`osiris-cli` (`LicenseRef-OSIRIS-Dual-v1.0`):** No source code is copied verbatim. HORUS contains **clean-room, Apache-2.0 re-implementations** only.
- **Refuted OSIRIS Constants & Excluded Architectures:** Historical constants (`theta_lock = 51.843`, `F_max = 0.97871`, `Phi = 0.7734`, `tau0 = 46us`) from `osiris_cli/claims.py`, the reverted Agent Profile v1 (`osiris_cli/orchestration/agent_profile.py`), `OSIRIS-SE v0.1`, and `osiris-governance` redundant hash-chain admin scaffolding are **strictly excluded**.

| OSIRIS Source Repo | HEAD Commit SHA | License | Disposition in HORUS |
| :--- | :--- | :--- | :--- |
| `osiris-qec` (`qec_math.py`) | `d180eed4a3222043011de58d3ebbbb73d057ab7e` | `Apache-2.0` | **Selective Incorporation** into `src/horus/assimilated/physics_bounds.py` + `horus physics verify` CLI (`capability_class="deterministic_verification"`, `execution_mode="CLASSICAL_SIMULATION"`). |
| `dnalang-core` (`dnalang/timing.py`, `qc_ir.py`) | `44c5a924e081c914722511ecc739ced06b28e2d4` | `Apache-2.0` | **Reference Only:** Exact `fractions.Fraction` rational-time modeling and fail-closed classical circuit IR timing policy. |
| `dnalang-core` (`dnalang/lexer`, parser, `sema`, `qc_ir`, `timing`, `lcid`) | `65a5e5a007220a8487790ec35a6f55fa21a47919` | `Apache-2.0` | **Kotlin Port** in `android/dnalang-adapter` for the Android Circuits screen. Its tests compare output with this commit; fixtures come from `src/test/fixtures/make_fixtures.py`. |
| `organism_sim` (`results/`) | `3444495e3d8c88ea19c2fa8b3eca1bf60ff16f21` | `Apache-2.0` | **Methodological Inheritance:** Pre-registered scorecards and permanent preservation of failed tests and null results. |
| `bridge` (`results/`, `schemas/`) | `d9e5a0eef2e95027e48748ea0957271f1d2fb616` | `Apache-2.0` | **Methodological Inheritance:** Deterministic scorecard separation and explicit non-upgraded claim preservation. |
| `quantum-ide` (`schemas/evidence-receipt.schema.json`) | `9744f3a773b4b4882882575bac81051f55ec9d5c` | Reference | **Schema Alignment:** Separation of cryptographic/execution receipt from scientific validity via `capability_class` + `is_fixture` guards in `src/horus/db.py`. |
| `osiris-edge-bridge` | `6e42967c9c1c0fe82aa7c80534f3248b63014b83` | Reference | **Node Alpha Reference:** Loopback `127.0.0.1:8080` port reservation (HORUS uses `127.0.0.1:8775` in `src/horus/server.py`). |
| `osiris-android` | `966ffdcf6aecb932c1311a0c6ce716bad780e882` | Reference | **Node Alpha Reference:** Android/ARM64 `.litertlm`/`.task` bundle contract referenced in `src/horus/inference/litert.py` and `docs/LITERT_COMPATIBILITY.md`. |
| `osiris-cli` (`probes.py`, `ast_firewall.py`, `knowledge.py`, `ollama_compat.py`, `physics_checks.py`) | `750938fc9979c2eaeeeb0b88fe55f20903950e42` | `LicenseRef-OSIRIS-Dual-v1.0` | **Clean-Room Apache-2.0 Re-implementation** in `src/horus/security.py`, `src/horus/inference/ollama.py`, `src/horus/assimilated/physics_bounds.py`, and `src/horus/memory/retrieval.py`. |
