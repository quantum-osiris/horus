# HORUS Workspace Recovery & Collaborative Multi-Engine TEAM Execution Report

- **Repository**: `/home/osiris/src/quantum-osiris/horus`
- **Branch / HEAD (at report close)**: `main` @ `064cb84e93c26bbcde444d2d52bba37d43130edb` (`Merge pull request #46 from quantum-osiris/horus/unify-20261223`)
- **Installed Runtime**: `/home/osiris/.local/bin/horus` -> `.venv/bin/horus` (`horus 0.1.0`)
- **Execution Tiers (`R6`)**:
  - Repository verification & pytest suites: `IDEAL SIM` / local deterministic execution
  - THOTH qualification & live 4-engine `TEAM` benchmark: local Ollama inference (`qwen25c-7b-16k:latest`, `qwen3-8b-16k:latest`) + `bwrap_isolated` verification (`$0.00` external API/QPU spend)

---

## 1. Executive Summary

Both core tracks — **P0 workspace/runtime recovery** and the **collaborative multi-engine `TEAM` execution policy** — are implemented, integrated on disk, and verified against the installed `/home/osiris/.local/bin/horus` CLI:

1. **P0 Workspace & Runtime Recovery**: Oversized/historical bundles were relocated with byte-for-byte SHA-256 verification into `~/_osiris_attic/`, reducing the active repository scan footprint under both the `32 MiB` (`walk_repository`) and `64 MiB` (`WorkspaceScan`) budgets (`27.87 MiB` across `1,357` files on `main @ 064cb84`). Atomic checkpoint rollback (`VibeWorkspaceCheckpointer.atomic()`), explicit `?` read-only routing, distinct `scan_incomplete` messaging, `F2..F5` dashboard tab/hotkey alignment, `workforce_snapshot(include_nodes=False)` latency hardening, and live `/home/osiris/.local/bin/horus` `/checkpoint` execution all pass.
2. **Collaborative `TEAM` Policy (`HORUS_Team_Kit` + Multi-Engine Orchestration)**: `native_horus` remains the default single-worker engine (`engineering.policy = "single"`), explicit `--engine` selection is preserved, and the separate `team` policy coordinates **Pi (`1.10.0`) -> OpenCode (`1.19.6`) -> Aider (`0.86.3.dev+5dc9490bb35f`) -> Mistral Vibe (`3.2.7` / `3.2.9`) -> Independent QCA + Separate Operator Acceptance** with zero concurrent writes to the live tree and zero worker self-certification.
3. **Genuine Live 4-Engine Acceptance & NeMo Export**: Using only local Ollama inference (`$0.00` spend), `/home/osiris/.local/bin/horus run --json --team --procedure` completed the `HORUS_Team_Kit/case/project` repair on the first pass (`VERIFIED_SUCCESS`, `252.59s`), passing `4/4` public tests (`vrcpt_7702b25d9e9e49`) and `6/6` separate operator acceptance tests (`arcpt_bed230c20b1244a2`) while leaving `src/report.py` and the public test files byte-identical, followed by a clean `horus dataset export --mode sft_rl` rollout export (`verifier_reward = 1.0`, `secret_filtered_count = 0`).
4. **Full Repository Suite**: `.venv/bin/python -m pytest -o addopts="" -q -p no:cacheprovider --ignore=tests/test_s3_browser_desktop.py` passed **`1,319 passed, 1 skipped, 45 subtests passed`** (`864.26s`, exit `0`); `AGILE/tests/test_plan.py` passed **`18 passed, 33 subtests passed`** (`0.14s`).

---

## 2. P0 Workspace Footprint Recovery & Installed Runtime Verification

### 2.1 Attic Relocations & Manifests (Verified SHA-256)

| Archive Batch | Attic Destination & Manifest | Files Moved | Total Size |
|---|---|---:|---:|
| Initial recovery (`2026-12-22`) | `/home/osiris/_osiris_attic/horus-workspace-recovery-20261222/RELOCATION_MANIFEST.json` | 15,432 (887 git-tracked) | 484.62 MiB (`508,162,735 B`) |
| Post-PR #46 untracked cleanup (`2026-12-23`) | `/home/osiris/_osiris_attic/horus-workspace-recovery-20261223/RELOCATION_MANIFEST.json` | 4 (all untracked) | 137.19 MiB (`143,850,856 B`) |
| External kit staging (outside repo) | `/home/osiris/_osiris_attic/horus-team-kit-20261222/HORUS_Team_Kit` | 14 | Kept outside `horus` |

Post-PR #46 untracked entries relocated in `2026-12-23` batch:
- `AGILE/Backlog/horus-ai-studio-app.zip` (`143,836,477 B`, SHA-256 `fc9750f2a7e58572e9db24144a9bb38d5c6a8ee8daf3b42b8feb5c17b6e245ef`, superseded by tracked commit `da88b07`) + `:Zone.Identifier` (`49 B`, `e35abf416d497f14ed364674105362507266ae9538fec41b0250c689f3f7fc48`).
- `AGILE/Backlog/HORUS_Team_Kit.zip` (`14,241 B`, SHA-256 `9bba003d8e11447b2bf42e6a314e1dd4d82373ec43cb96d6eef188b3900bf916`, kept outside the workspace) + `:Zone.Identifier` (`89 B`, `1db8c93c4c6f0efa5de718141788c3efa270a205fdec11bd9b8b3c30c4fd3fab`).

### 2.2 Four-Scanner Footprint & Live `/checkpoint` Verification (`main @ 064cb84`)

| Verification Check | Observed Result | Limit / Target | Status |
|---|---|---|---:|
| `_fast_workspace_fingerprint` | `sha256=e9df13901017218cf84c10e095fdca796fd411053479c8263a016a7ce01ac124` (`not_incomplete=True`) | `< 64 MiB` / not incomplete | PASS |
| `walk_repository(TraversalLimits())` | `1,357` files, `29,226,146 B` (`27.87 MiB`), `truncated=False` | `< 32 MiB`, complete | PASS |
| `_snapshot_workspace_bytes` | `1,357` files, `29,226,146 B` (`27.87 MiB`) | `< 64 MiB`, complete | PASS |
| `VibeWorkspaceCheckpointer.save_checkpoint` | `ok`, `tracked_files=1,381` | Atomic rollback preserved | PASS |
| `/home/osiris/.local/bin/horus run --json --task "/checkpoint"` | `ok: true`, `"Checkpoint #1 saved (1381 tracked files, tree_sha256=e9df13901017)."` | Installed CLI exit `0` | PASS |

### 2.3 Key P0 & UI Fixes Implemented

- `src/horus/assimilated/vibe_checkpoints.py`, `src/horus/tui/runtime.py`, `src/horus/tui/state/store.py`: Atomic checkpoint metadata rollback (`atomic()`), explicit `?` read-only routing without mutation, and explicit `scan_incomplete` (`observed_sha == "incomplete"`) diagnostics distinct from outside-edit `reconcile_required`.
- `src/horus/tui/views/dashboard.py`: Aligned tab bar `tabs = ("Console", "System", "Workforce", "Evidence")` with `composer.py` hotkeys (`F2`..`F5`).
- `src/horus/tui/runtime.py` (`workforce_snapshot(include_nodes=False)`), `src/horus/engines/base.py` (`_VERSION_PROBE_CACHE`), `src/horus/engines/registry.py` (thread-safe parallel `ThreadPoolExecutor` discovery): Eliminated the `10.4s` cold `discover_resources()` stall on `F4:Workforce` switches so `test_pty_dashboard_alt_screen_and_session_recovery` passes well within its timeout.
- `src/horus/verifier.py`: Added `os` import and put `workspace/src` + `workspace` on `PYTHONPATH` in `_isolated_verifier_env` so `from src.<mod>` packages verify cleanly under `bwrap`.

---

## 3. Collaborative `TEAM` Architecture & Hardened Engines

### 3.1 Unified Policy Routing & Command Surface (`len(COMMAND_SPECS) == 40` Preserved)

- **Configuration & CLI**: Added `POLICIES = ("single", "heterogeneous", "team")` in `src/horus/configuration/settings.py` (default `engineering.policy = "single"`, `engineering.engine = "native_horus"`), `--policy` / `--team` CLI flags in `src/horus/cli.py`, and `--team` / `--policy` / `--engine` flags on `/work`, `/dispatch`, and `/plan` in `src/horus/tui/commands/registry.py`.
- **Unified Runtime & Service**: `HorusRuntimeController._effective_dispatch_target()`, `switch_policy()`, `_run_chat_task`, `dispatch_procedure_work`, and `SessionService` (`src/horus/sessions.py`) all honor `policy` and `engine_id` uniformly without altering `len(COMMAND_SPECS) == 40`.
- **Protocol & Live TUI Visualization**: Registered `"team.planned"`, `"team.part.updated"`, and `"team.review.completed"` in `src/horus/protocol/events.py` (`VALID_EVENT_TYPES`), reduced into `TuiState` (`src/horus/tui/state/store.py`) and rendered across `src/horus/tui/views/inline.py`, `dashboard.py`, and `headless.py`.

### 3.2 Kit Overlay, Orchestrator, & Hardened Upstream Engine Adapters

- **Kit Overlay (`src/horus/quality/team_plan.py`, `tests/test_team_plan.py`)**: Installed unmodified from `HORUS_Team_Kit.zip`; enforces bounded JSON plan validation, disjoint file ownership, dependency-layer compilation (`layers`), self-review prohibition, and check coverage.
- **Orchestrator (`src/horus/quality/team_orchestrator.py`) & THOTH (`src/horus/thoth/team_qualification.py`)**:
  - Persists plans, isolated part attempts, reviews, and verified missions in SQLite (`team_plans`, `team_part_runs`, `team_reviews`, `team_mission_runs`).
  - Excludes active `planner` (`pi`) and `reviewer` (`vibe`) from `eligible_writers` when dedicated writers (`opencode`, `aider`, `native_horus`) exist, while preserving per-engine THOTH-qualified models (`opencode -> qwen3-8b-16k:latest`, `aider -> qwen25c-7b-16k:latest`).
  - Runs each DAG part in an isolated disposable `copy_workspace` temp directory serialized on `_OLLAMA_GPU_LOCK`, scopes parent instructions cleanly via `_scope_objective_for_part`, validates strict non-symlink owned-file writes, rejects outside edits via stale-baseline detection, and routes peer-review findings into targeted `CorrectiveWorkOrder` cycles before independent QCA (`finalize_repository_acceptance`) + NeMo `sft_rl` export gating (`src/horus/datasets/exporter.py`).
- **Engine Capabilities Probed (`discover_all_engines(refresh=True)`)**:

| Engine ID | Status | Version | License | `bwrap` | Binary SHA-256 Prefix |
|---|---|---|---|---|---|
| `native_horus` | `AVAILABLE` | `0.1.0` | `Apache-2.0` | `True` | `-` |
| `pi` | `AVAILABLE` | `1.10.0` | `MIT` | `True` | `8189b66abc4f9f43` |
| `opencode` | `AVAILABLE` | `1.19.6` | `MIT` | `True` | `aab0a58cd7fc5a1f` |
| `aider` | `AVAILABLE` | `0.86.3.dev+5dc9490bb35f` | `Apache-2.0` | `True` | `cdb1f7917669e79a` |
| `vibe` | `AVAILABLE` | `3.2.9` (was `3.2.7` during live run) | `Apache-2.0` | `True` | `70aef1dad2a217e8` |
| `antigravity` | `AVAILABLE` | `0.1.24` | `Apache-2.0` | `True` | `-` |
| `codex` | `AVAILABLE` | `0.177.4` | `Apache-2.0` | `False` | `f9b71b1aa583ce00` |
| `goose` | `ENGINE_UNAVAILABLE` | `None` | `Apache-2.0` | `False` | `cargo/rustc not installed` (never substituted/counted) |

Hardening applied to adapters:
- `src/horus/engines/opencode_adapter.py`: Loopback `_ollama_no_think_proxy` injecting `"reasoning_effort": "none"` for `qwen3` models, capping `max_tokens <= 2048` for `16k` Ollama context windows, filtering tool schemas to file/search tools (`read`, `edit`, `write`, `patch`, `multiedit`, `grep`, `glob`, `list`), plus `--auto --title "horus-task"` and read-only permissions on `expect_no_change=True`.
- `src/horus/engines/aider_adapter.py`: Added `--no-suggest-shell-commands`, `--read` scoping for non-owned files, `--chat-mode ask` on read-only runs, and `--no-git` when `.git` is absent.
- `src/horus/engines/vibe_adapter.py` & `src/horus/engines/pi_adapter.py`: Added `--thinking off` and read-only tool allowlists (`--enabled-tools read_file` / `--tools read,grep,find,ls`) under `confine_external_argv`.

---

## 4. Live THOTH Qualification & 4-Engine `TEAM` Benchmark Evidence

### 4.1 Live THOTH Qualification Records (`/tmp/horus_live_team_run/horus_home/horus.db`)

All 5 locally qualified engines hold `live_inference` (`is_fixture=0`, `score=1.0`, `1/1`) competency records bound to exact Ollama model SHA-256 digests and `bwrap_isolated` verification receipts:

| Engine | Model (`digest` prefix) | Competencies Qualified | Verification Receipt | Inference Receipt |
|---|---|---|---:|---:|
| `pi` | `qwen25c-7b-16k:latest` (`a9e0914660fbb802...`) | `repository_comprehension`, `correct_no_change_decisions` | `vrcpt_993c3145aabe45` | `rcpt_2c2a6421e7af49ab` |
| `opencode` | `qwen3-8b-16k:latest` (`f6aba21a1ed56a51...`) | `repository_comprehension`, `fault_localization`, `source_editing`, `regression_testing`, `tool_invocation` | `vrcpt_d7cc0d74bb3844` | `rcpt_b2473448dbc4411c` |
| `aider` | `qwen25c-7b-16k:latest` (`a9e0914660fbb802...`) | `repository_comprehension`, `fault_localization`, `source_editing`, `regression_testing`, `tool_invocation` | `vrcpt_a444103ab00046` | `rcpt_70c07ef038e149a9` |
| `vibe` | `qwen25c-7b-16k:latest` (`a9e0914660fbb802...`) | `repository_comprehension`, `security_engineering`, `independent_verification`, `correct_no_change_decisions` | `vrcpt_dfd094b69d5043` | `rcpt_69353889de114eed` |
| `native_horus` | `qwen25c-7b-16k:latest` (`a9e0914660fbb802...`) | `repository_comprehension`, `fault_localization`, `source_editing`, `regression_testing`, `tool_invocation` | `vrcpt_317e9c6138194d` | `rcpt_cf1404e1e82248e6` |

### 4.2 Installed CLI Live 4-Engine `TEAM` Run (`task_bcac73b7e29a4edb8a9e2781498445ce`)

- **Command**:
  `HORUS_HOME=/tmp/horus_live_team_run/horus_home /home/osiris/.local/bin/horus run --json --team --procedure --repo /tmp/horus_live_team_run/project --db /tmp/horus_live_team_run/horus_home/horus.db --accept-with /tmp/horus_live_team_run/operator_only/test_operator.py --task "$(cat /home/osiris/_osiris_attic/horus-team-kit-20261222/HORUS_Team_Kit/case/TASK.md)"`
- **Outcome**: `VERIFIED_SUCCESS` (`ok: true`, `procedure_state: ACCEPTANCE`, `accepted: 1`, `wall_s: 252.59`, exit `0`).

| Stage | Engine / Model | Artifact / Row ID | Scope / Action | Result / Hashes |
|---|---|---|---|---|
| 1. Plan | `pi` (`qwen25c-7b-16k:latest`) | `plan_digest=61a9f1cac3bd44f65bca4b411990b83fab3a716040054070b0befd79c34e948f` | 2-layer DAG (`["bit_order"]`, `["histogram"]`), `reviewer=vibe` | Validated by `compile_plan`; baseline `12e7ebde...` |
| 2. Layer 0 | `opencode` (`qwen3-8b-16k:latest`) | `tpr_e83cf352cf0d` (`82.01s`, 4202/161 tok) | `src/bit_order.py` only -> `return "".join(bits[i] for i in order)` | `INTEGRATED`, `checks_passed=1`, file SHA `a885fe94...` |
| 3. Layer 1 | `aider` (`qwen25c-7b-16k:latest`) | `tpr_7ac987a80b3f` (`53.57s`, 1600/295 tok) | `src/histogram.py` only -> `totals[key] = totals.get(key, 0) + shots` | `INTEGRATED`, `checks_passed=1`, file SHA `d414529e...` |
| 4. Review | `vibe` (`qwen25c-7b-16k:latest`) | `trev_194ac0be899c` (`51.62s`) | Read-only audit of candidate diff & files | `verdict="approved"`, `findings=[]`, `changed_files=[]` |
| 5. Verify | HORUS QCA + Independent Acceptance | `vrcpt_7702b25d9e9e49` + `arcpt_bed230c20b1244a2` | 4 public tests (`bwrap_isolated`) + 6 hidden operator tests | `"6 of 6 acceptance tests passed in a separate process"`, `VERIFIED_SUCCESS` |

Protected / external files verified byte-identical after completion:
- `src/report.py`: `08e4b8e188e4adad721cc95d062638a7a2fa50d14f240bfd280a211b96865ebb` (unchanged)
- `tests/test_bit_order.py`: `83f8cdfcc3273daa4b1a31eec62d19310a0eef64dfc427315b54f3158efa9d67` (unchanged)
- `tests/test_histogram.py`: `0372d25556a46358fd1b8679da51b005d79c8e95731b64e747e73f3f832a9865` (unchanged)
- `/tmp/horus_live_team_run/operator_only/test_operator.py`: `b5fc2babfcc42aa1425af06834bc884d7e76d810d97d317782d1accbb1c678ee` (kept outside repo & unchanged)

### 4.3 NeMo `sft_rl` Rollout Export

- **Command**:
  `HORUS_HOME=/tmp/horus_live_team_run/horus_home /home/osiris/.local/bin/horus dataset export --mode sft_rl --db /tmp/horus_live_team_run/horus_home/horus.db --out /tmp/horus_live_team_run/nemo_sft_rl.jsonl --json`
- **Observed Result**: Exit `0`, `exported_count: 2` (`total_candidates: 7`, `excluded_count: 5`), `capability_class_counts: {"live_inference": 2}`, `secret_filtered_count: 0`, `training_executed: false`, `weights_downloaded: false`.
- **Exported Record**: `task_id="team_mission:task_bcac73b7e29a4edb8a9e2781498445ce"`, `verifier_reward=1.0`, `provenance.acceptance_receipt_id="arcpt_bed230c20b1244a2"`, `provenance.verification_receipt_id="vrcpt_7702b25d9e9e49"`, `provenance.plan_digest="61a9f1cac3bd44f65bca4b411990b83fab3a716040054070b0befd79c34e948f"`.

---

## 5. Verification Summary & Repository State

- **Full Pytest Suite**: `.venv/bin/python -m pytest -o addopts="" -q -p no:cacheprovider --ignore=tests/test_s3_browser_desktop.py` -> **`1,319 passed, 1 skipped, 45 subtests passed in 864.26s`** (`0` failed; exit `0`; `tests/test_s3_browser_desktop.py` excluded per `AGENTS.md` Linux/WSL guidance as it drives Windows Notepad UIA).
- **PTY & Team Targeted Tests**: `.venv/bin/python -m pytest -o addopts="" -v -p no:cacheprovider tests/integration/pty/test_pty_e2e.py tests/test_team_orchestration.py` -> **`5 passed, 1 skipped in 25.23s`** (`0` failed).
- **AGILE Plan Suite**: `.venv/bin/python -m pytest -o addopts="" -q -p no:cacheprovider AGILE/tests/test_plan.py` -> **`18 passed, 33 subtests passed in 0.14s`**.
- **Line Endings & Hygiene**: `git diff --check -- src/ tests/ AGILE/` exited `0`; live loopback services (`127.0.0.1:8775`, `127.0.0.1:8777`, `127.0.0.1:3000`) remained healthy throughout; `/tmp/horus_live_team_run` retained outside repo for audit.
