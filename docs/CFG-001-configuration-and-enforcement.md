# CFG-001 — Runtime configuration and enforcement paths (discovery)

Issue #32 (epic #31). Recorded 2026-12-19 on Node Beta. Read-only discovery: it changes no active
configuration. `horus-vibe.toml` stays inactive.

## Runtime revision (Beta)

| Item | Value |
|---|---|
| Installed command | `~/.local/bin/horus` → `/home/osiris/src/quantum-osiris/horus/.venv/bin/horus` |
| Import path | `/home/osiris/src/quantum-osiris/horus/src/horus/__init__.py` (Python 3.14.4) |
| Branch / HEAD | `feat/flagship-foundation` at `2917753` (local only, not pushed) |
| Dirty state | operator edits in `CLAUDE.md`, `README.md`, untracked `AGILE/`, `horus_directory-12-18-26.txt`; plus this work in progress |
| Node Alpha | NOT_RUN: the Fold was not attached over adb (`adb devices` empty) during this session |

## Where configuration is read

| Source | Location | Consumers |
|---|---|---|
| Layered settings (authoritative) | `src/horus/configuration/settings.py` (`REGISTRY` :172, `load_settings` :392, `update_settings` :504); CLI `src/horus/configuration/cli.py` (`horus config`) | console and `horus run` (`src/horus/cli.py` `_cmd_tui`, `_cmd_headless_run`, `_console_worker`, `_generation_settings`), TUI appearance (`src/horus/tui/rendering/theme.py` `_appearance_settings`), service (`src/horus/service.py` `ServicePlan.from_settings`) |
| Layers | defaults < `$HORUS_HOME/config.toml` < `<repo>/.horus/config.toml` (project-safe keys only) < env (`HORUS_OLLAMA_HOST`) < flags | every value reports its source (`horus config`) |
| HORUS home | `src/horus/config.py:39` `get_horus_home` (`HORUS_HOME` or `~/.horus`) | database, journals, token, locks, logs |
| Vibe profile (strict) | `src/horus/configuration/{loader,schema,validator,models,vibe_adapter}.py` | `settings_from_vibe` / `horus config import-vibe` (dry run unless `--apply`) |
| Model context sizes | `src/horus/engine/profiles.py` `get_profile` | `HorusRuntimeController` when `models.context_tokens = 0` (auto) |
| Ollama availability | `src/horus/inference/ollama.py:372` `OllamaInferenceProvider`, `probe_tags` :484 | `horus config validate`, `horus status`, console health |
| Session persistence | `src/horus/tui/runtime.py:52` `TUI_SESSIONS_SQL`, `_sync_session_row` :372; journals `src/horus/protocol/events.py:281` `SessionEventJournal` | console, `horus run`, service, IDE, phone |

Unknown or ill-typed settings are rejected by `validate_value` and reported, never used. Strict
profile validation rejects unknown security-sensitive keys (`configuration/schema.py:122`).

## Mutating tool paths and the mission boundary

`authorize_action` (`src/horus/missions/capabilities.py:139`) is the only enforcement boundary. A
mission reaches it either through the environment (`HORUS_MISSION_ID` + `HORUS_MISSION_DB`,
`src/horus/missions/enforcement.py:46` `MissionBoundary.from_env`) or through the dispatcher's
`mission_id` (`src/horus/quality/orchestrator.py`, pre-dispatch and post-review authorizations).

| Path | Where | Governed when a mission is set? |
|---|---|---|
| `write_file`, SEARCH/REPLACE, unified diff, `*** Begin Patch` | `src/horus/engine/tools.py` `_check_permitted` :414 → `_enforce_mission("edit")` :302; DONE recorded after the write (`_record_mission` :339) | Yes, per edit |
| Shell commands (`run_command`) | `src/horus/engine/tools.py:740` → `_enforce_mission("test"/"build", record_now=True)`; then denylist, redirect checks, OS sandbox (network off) | Yes, per command |
| Multi-file transactional commit | `src/horus/engine/transaction.py:159` `EditTransaction.commit` (`enforce_mission=True` by default) | Yes, per batch |
| PQE FILE/patch blocks | `src/horus/quality/pqe.py:356` `apply_pqe_mutations` → `EditTransaction(repo)` | Yes, per batch |
| External engines (aider, vibe, opencode, codex, goose, pi, antigravity) | `src/horus/engines/base.py` (subprocesses in the workspace) | **At dispatch and after the run**: the engine must be in the signed manifest's `allowed_engines` (`quality/orchestrator.py`, routing with `mission_context["allowed_engines"]`), and the dispatcher authorizes before and after. The engine's own writes are not authorized one by one; the post-run guard checks file scope, protected tests and secrets, and rolls back a violation |
| Job cards | `src/horus/job/run.py:127` | Separate model: writes only files named on the approved card, in a work copy |
| `/undo` | `src/horus/tui/commands/registry.py:324` (`checkpointer.undo_last`) | No (restores a HORUS checkpoint) |
| Dispatcher rollback | `quality/procedures.py` `TransactionalWorkspaceGuard._restore_file` | No (restores pre-task bytes after a violation) |

**When no mission is set** (the console, `horus run` and service sessions by default), every path
above runs under the local protections only: OS sandbox for commands (bubblewrap, no network),
protected tests, permitted-file scope, secret-path refusal, the shell denylist, transactional
writes and the post-task guard. This is the "routine engineering is authorized" mode.

## Gaps for CFG-004 (#35)

1. `ConfigurationPolicy` (`src/horus/configuration/policy.py:112`) is implemented and tested but no
   tool path calls it, so profile restrictions (sensitive paths, command allowlist, deny) apply
   nowhere yet. Composition point: the same two Toolbox hooks (`_check_permitted`, `run_command`).
2. External engines cannot be authorized write by write (they are separate programs). Under a
   mission they run only when the manifest's `allowed_engines` names them, so the operator decides;
   the post-run guard is the remaining check.
3. Whether everyday sessions should run under an implicit per-repository mission is an operator
   decision (it would change the console's behavior); not decided here.
