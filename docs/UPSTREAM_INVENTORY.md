# Project HORUS — Upstream Source Inventory & Selective OSIRIS Inheritance

**Document Status:** M2 Verified Inventory  
**Machine-Readable Lock:** `upstream/UPSTREAM_LOCK.json`  
**Sync Script:** `scripts/sync_upstream.sh`  
**HORUS Runtime Invariant:** `src/horus/` and `tests/` are 100% self-contained and MUST NOT depend on `upstream/*/` directories existing on disk at runtime or in CI.

---

## 1. Assimilated Open-Source Repositories

All open-source checkouts are acquired shallowly/sparsely into `upstream/<name>/` (gitignored except `upstream/UPSTREAM_LOCK.json`, with nested `.git` stripped) and directly incorporated/adapted inside `src/horus/assimilated/` (and M3 `src/horus/thoth/catalog.py` / `catalog_data/`).

| Upstream Name | Repository | Pinned Commit SHA | License (SPDX) | Copyright / Attribution | HORUS Target(s) |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `skill2env` | `NVlabs/Skill2Env` | `a99ad513b438021ed384c60b0a6bdf650afe0a2a` | `Apache-2.0` | Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. | `src/horus/assimilated/skill2env_bundle.py` |
| `harbor` | `harbor-framework/harbor` | `0832e03731e1d6976a4ef9efad523b7fdb3a9ebe` | `Apache-2.0` | Harbor Framework Contributors (Apache-2.0, Jan 2004) | `src/horus/assimilated/harbor_verifier.py` |
| `exercism-python` | `exercism/python` | `127af2f03b60954cc46b155bb4ee09ac46849567` | `MIT` | Copyright (c) 2021 Exercism | `src/horus/thoth/catalog.py` (M3) |
| `inspect_ai` | `UKGovernmentBEIS/inspect_ai` | `5b0fd593b6977e9a2ef33915256254cabd96cf79` | `MIT` | Copyright (c) 2024 UK AI Security Institute | `src/horus/assimilated/inspect_scorer.py` |
| `nemo-gym` | `NVIDIA-NeMo/Gym` | `1aa406079731b482b0823b740a175a8983344fed` | `Apache-2.0` | Copyright (c) 2025-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved. | `src/horus/assimilated/nemo_schema.py`, `src/horus/datasets/exporter.py` (M5) |
| `mem0` | `mem0ai/mem0` | `50d6f4435b39a94fcc410fc25b45e237849d3bc5` | `Apache-2.0` | Copyright (c) 2023 Taranjeet Singh / Mem0 Contributors | `src/horus/assimilated/mem0_history.py` |
| `litert-lm` | `google-ai-edge/LiteRT-LM` | `77ed337a7266d20c7decf2b0128ec46698849bab` | `Apache-2.0` | Copyright 2026 The ODML Authors | `src/horus/inference/litert.py` (M1), `docs/LITERT_COMPATIBILITY.md` |
| `aider` | `Aider-AI/aider` | `5dc9490bb35f9729ef2c95d00a19ccd30c26339c` | `Apache-2.0` | Copyright (c) 2023-2025 Aider-AI contributors | `src/horus/engine/edits.py`, `src/horus/engine/repomap.py` (H6) |
| `pi` | `earendil-works/pi` | `0799481f2d4ef1d3ace3a514e0d05122f0d4d65f` | `MIT` | Copyright (c) 2026 Earendil Inc. | `src/horus/engine/loop.py` (architecture reference, H6) |
| `mistral-vibe` | `mistralai/mistral-vibe` (`v2.25.5`) | `c069ffa1e12fb5f2487b489217c40ab97721d553` | `Apache-2.0` | Copyright 2025 Mistral AI | `src/horus/engine/loop.py` (architecture reference, H6) |

---

### 1.1 Detailed Modifications & Incorporation Notes

#### `NVlabs/Skill2Env` -> `src/horus/assimilated/skill2env_bundle.py`
- **Upstream Source Files:** `skill2env/models.py`, `skill2env/bundle.py`, `skill2env/validation.py`
- **Incorporated Mechanisms:**
  - `FileRecord` (path, size, SHA-256 hex digest, kind `"text"`/`"binary"`, line count) and `SkillBundle` provenance aggregation (`digest` over null-delimited relative paths and SHA-256 bytes).
  - `load_skill_bundle()` with symlink-escape rejection and incremental UTF-8/NUL classification.
  - `TaskPostChecker` anti-leakage boundary (`PRIVILEGED_NAMES`, `FORBIDDEN_PUBLIC_NAMES`, `PostCheckReport`), checking that agent lab directories never materialize privileged solution/test/rubric artifacts, `reward.txt`/`reward.json`, credential files, or symlink escapes.
- **Modifications for HORUS:**
  - Removed external `PyYAML` hard dependency in favor of a lightweight stdlib YAML-subset frontmatter parser so `dependencies = []` stays zero-dependency on Python 3.12+.
  - Added `TaskPostChecker.check_agent_lab_dir()` and `TaskPostChecker.check_task_bundle(..., require_dockerfile=False)` so THOTH (M3) can enforce anti-leakage directly on Python lab directories (without requiring a Docker `Dockerfile` when executing pure-Python CPU labs).

#### `harbor-framework/harbor` -> `src/horus/assimilated/harbor_verifier.py`
- **Upstream Source Files:** `src/harbor/models/verifier/result.py`, `src/harbor/verifier/verifier.py`, `src/harbor/models/task/paths.py`
- **Incorporated Mechanisms:**
  - `TaskDirectory` (adapted from `TaskPaths`) modeling the canonical `instruction.md`, `tests/`, `solution/`, and `environment/` task directory layout with path-confinement validation.
  - `VerifierResult` (adapted from `harbor.models.verifier.result.VerifierResult`), `RewardFileNotFoundError`, `RewardFileEmptyError`, `VerifierOutputParseError`.
  - Strict reward parsing (`parse_reward_text`, `parse_reward_json`, `parse_verifier_rewards`) rejecting empty files, booleans, non-numeric strings, and non-finite floats (`NaN`, `Infinity`, `1e309` overflow).
- **Modifications for HORUS:**
  - Replaced `pydantic.BaseModel` with stdlib `dataclasses` so core HORUS requires zero external packages.
  - Added `normalized_reward()` helper clamping/validating rewards for HORUS's `[0.0, 1.0]` normalized scale and preserving `is_finite` invariants.

#### `UKGovernmentBEIS/inspect_ai` -> `src/horus/assimilated/inspect_scorer.py`
- **Upstream Source Files:** `src/inspect_ai/scorer/_metric.py`, `_target.py`, `_common.py`, `_match.py`
- **Incorporated Mechanisms:**
  - `Target` sequence abstraction (single string or sequence of acceptable targets, `.text` property).
  - `Score` dataclass (`value`, `answer`, `explanation`, `reason`, `metadata`) with `as_float()` / `as_bool()` / `as_str()` helpers and `value_to_float()`.
  - `exact_match()` and `numeric_tolerance()` scorers modeled on `inspect_ai`'s `match_str` / `no_response` / `_parse_number` boundary logic.
- **Modifications for HORUS:**
  - Replaced `pydantic` and async `TaskState` framework plumbing with synchronous stdlib dataclasses suitable for deterministic CPU verification.
  - Normalized all scalar `Score.value` outputs to `[0.0, 1.0]` (`0.0` incorrect, `1.0` correct, or fractional pass ratio for `functional_unittest_scorer`).
  - Added `functional_unittest_scorer(passed_count, total_count, ...)` for THOTH held-out functional examination grading.

#### `mem0ai/mem0` -> `src/horus/assimilated/mem0_history.py`
- **Upstream Source File:** `mem0/memory/storage.py` (`SQLiteManager`)
- **Incorporated Mechanisms:**
  - Audit mutation history tracking (`old_content`, `new_content`, `event`, `actor_id`, `role`, `is_deleted`, `created_at`) and safe schema inspection/migration patterns.
- **Modifications for HORUS:**
  - Aligned directly with HORUS's canonical `db.py` `memory_history` table (`id`, `entry_id`, `old_content`, `new_content`, `event`, `actor_id`, `role`, `is_deleted`, `created_at`) instead of creating a separate `history` table.
  - Supports both caller-supplied `sqlite3.Connection` (sharing transactions with `horus.db.connect()`) and standalone `:memory:`/file paths with thread-safe `RLock` and explicit `PRAGMA foreign_keys = ON`.

#### `NVIDIA-NeMo/Gym` -> `src/horus/assimilated/nemo_schema.py` & `docs/UPSTREAM_INVENTORY.md`
- **Upstream Source Files:** `nemo_gym/artifacts/rollout_rows.py`, `nemo_gym/agents/agent_outcome.py`, `nemo_gym/data/dataset_preparation.py`
- **Inspected Schema & Export Contract:**
  - NeMo Gym structures rollout rows as JSON-serializable records combining `messages` (or prompt/completion turns), `verifier_reward` (scalar float or reward mapping), `task_id` / `rollout_id`, failure/no-generation markers (`NG_NO_GENERATION_METADATA`, `NG_FAILURE_CLASS_KEY`), and sanitized payload stripping (`_rollout_for_export` omitting raw secret/media blobs and keeping provenance/timing/outcomes).
- **Modifications for HORUS:**
  - Implemented `NeMoRolloutRecord` (with `__post_init__` contract validation) and `filter_training_rollouts()` in `src/horus/assimilated/nemo_schema.py` using stdlib `dataclasses`, adding mandatory HORUS `capability_class` and `is_fixture` provenance fields so M5 `src/horus/datasets/exporter.py` can exclude `fixture_driven`/`unverified` trajectories from `sft_rl` exports by default while aligning with NeMo Gym JSONL conventions.

#### `exercism/python` -> M3 `src/horus/thoth/catalog.py` (Checkout Verified in M2)
- **Sparse Exercises Retrieved:** `two-fer`, `leap`, `isogram`, `pangram`, `hamming`, `rna-transcription`, `word-count`, `binary-search` (all MIT licensed).
- **M2 Disposition:** Sparse checkout verified and pinned at `127af2f03b60954cc46b155bb4ee09ac46849567` in `upstream/exercism-python/`. M3 will compile selected MIT exercises into self-contained `src/horus/thoth/catalog_data/` payloads so runtime and CI require zero `upstream/` presence.

#### `google-ai-edge/LiteRT-LM` -> M1 `src/horus/inference/litert.py` & `docs/LITERT_COMPATIBILITY.md`
- **Upstream Source Files:** `python/litert_lm/interfaces.py`, `python/litert_lm/model_info.py`
- **Inspected Contract:** `Backend` (`CPU`, `GPU`, `NPU`) descriptors, `AbstractEngine` (`model_path`, `backend`), and `.litertlm` / `.task` bundle detection. Verified against pinned commit `77ed337a7266d20c7decf2b0128ec46698849bab`.

#### `Aider-AI/aider`, `earendil-works/pi`, `mistralai/mistral-vibe` (`v2.25.5`) -> `src/horus/engine/` (H6 Reconciliation)
- **Incorporated Source (`aider`, `Apache-2.0`, `5dc9490bb35f`):**
  - `aider/coders/editblock_coder.py` -> `src/horus/engine/edits.py` (`prep`, `perfect_replace`, `replace_part_with_missing_leading_whitespace`, `match_but_for_leading_whitespace`, `perfect_or_whitespace`, `try_dotdotdots`, `replace_closest_edit_distance`, `replace_most_similar_chunk`). Modified to decouple from Aider's `Coder` class, operate on plain strings, and parse `<<<<<<< SEARCH / ======= / >>>>>>> REPLACE` blocks.
  - `aider/repomap.py` (concept reference) -> `src/horus/engine/repomap.py`: clean stdlib-only repository outline ranked by objective term overlap (`ast` for Python, regex for other languages, zero `tree-sitter` dependency).
- **Architecture References (`pi` MIT `0799481f2d4e`, `mistral-vibe v2.25.5` Apache-2.0 `c069ffa1e12f`):**
  - `src/horus/engine/loop.py`: single authoritative bounded agent loop (stream of assistant/tool messages, max-turns bound, tool-call dispatch, SEARCH/REPLACE text fallback, JSONL session replay).
- **Read-Only Qualification Benchmark Provenance (`/home/osiris/src/upstream-agents/qualification/results/` & `results2/`):**
  - On `qwen3-8b-16k` across the 5 benchmark tasks (`stats`, `slug`, `pager`, `refactor`, `nochange`): `horus-engine` (`--with-files`) passed **5/5** unique tasks (6/6 runs in `results2/`), `aider` passed **4/5** (`results2/`), and `vibe-hint` passed **3/5** across `results/` (`stats`, `pager`) and `results2/` (`nochange`).
  - Integrated from branch `engine/ve3-intelligence-engine` (`5b051d8`) via `git merge --no-ff`.

---

## 2. Read-Only Selective OSIRIS Inheritances & License Boundary

All sibling OSIRIS workspaces remain **strictly unmodified**. HORUS enforces the following license and scientific-integrity boundary:

- **`osiris-cli` (`LicenseRef-OSIRIS-Dual-v1.0`):** No source code is copied verbatim. HORUS contains **clean-room, Apache-2.0 re-implementations** only.
- **Refuted OSIRIS Constants & Excluded Architectures:** Historical constants (`theta_lock = 51.843`, `F_max = 0.97871`, `Phi = 0.7734`, `tau0 = 46us`) from `osiris_cli/claims.py`, the reverted Agent Profile v1 (`osiris_cli/orchestration/agent_profile.py`), `OSIRIS-SE v0.1`, and `osiris-governance` redundant hash-chain admin scaffolding are **strictly excluded**.

| OSIRIS Source Repo | HEAD Commit SHA | License | Disposition in HORUS |
| :--- | :--- | :--- | :--- |
| `osiris-qec` (`qec_math.py`) | `d180eed4a3222043011de58d3ebbbb73d057ab7e` | `Apache-2.0` | **Selective Incorporation** into `src/horus/assimilated/physics_bounds.py`: 4x4 Wen-plaquette `[[16,2,4]]` checkerboard stabilizer derivation, binary symplectic `Pauli` arithmetic, pure-Python GF(2) rank & membership solver, and `verify_wen_plaquette_code()`. Strictly labeled `capability_class="deterministic_verification"` and `execution_mode="CLASSICAL_SIMULATION"` (never `PHYSICAL_QPU`). |
| `dnalang-core` (`dnalang/timing.py`, `qc_ir.py`) | `44c5a924e081c914722511ecc739ced06b28e2d4` | `Apache-2.0` | **Reference Only:** Exact `fractions.Fraction` rational-time modeling and fail-closed classical circuit IR timing policy. |
| `organism_sim` (`results/`) | `3444495e3d8c88ea19c2fa8b3eca1bf60ff16f21` | `Apache-2.0` | **Methodological Inheritance:** Pre-registered scorecards and permanent preservation of failed tests and null results. |
| `bridge` (`results/`, `schemas/`) | `d9e5a0eef2e95027e48748ea0957271f1d2fb616` | `Apache-2.0` | **Methodological Inheritance:** Deterministic scorecard separation and explicit non-upgraded claim preservation. |
| `quantum-ide` (`schemas/evidence-receipt.schema.json`) | `9744f3a773b4b4882882575bac81051f55ec9d5c` | Reference | **Schema Alignment:** Separation of cryptographic/execution receipt from scientific validity (`scientific_validity: NOT_ESTABLISHED_BY_RECEIPT` equivalent via HORUS `capability_class` + `is_fixture` guards in `src/horus/db.py`). |
| `osiris-edge-bridge` | `6e42967c9c1c0fe82aa7c80534f3248b63014b83` | Reference | **Node Alpha Reference:** Loopback `127.0.0.1:8080` port reservation (HORUS uses `127.0.0.1:8775` in `src/horus/server.py` to avoid collision). |
| `osiris-android` | `966ffdcf6aecb932c1311a0c6ce716bad780e882` | Reference | **Node Alpha Reference:** Android/ARM64 `.litertlm`/`.task` bundle contract referenced in `src/horus/inference/litert.py` and `docs/LITERT_COMPATIBILITY.md`. |
| `osiris-cli` (`probes.py`, `ast_firewall.py`, `knowledge.py`, `ollama_compat.py`, `physics_checks.py`) | `750938fc9979c2eaeeeb0b88fe55f20903950e42` | `LicenseRef-OSIRIS-Dual-v1.0` | **Clean-Room Apache-2.0 Re-implementation** in `src/horus/security.py` (`SafePathGuard`, `ASTFirewall`), `src/horus/inference/ollama.py` (loopback SSRF & `_NoRedirectHandler`), `src/horus/assimilated/physics_bounds.py` (CODATA 2018 physical bounds `CONSISTENT`/`RULED_OUT` + refuted-constant guard), and M5 `src/horus/memory/retrieval.py` (BM25F + FTS5 + RRF). |
