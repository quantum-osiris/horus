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

## CFG-004 (#35): restrictions profile, now enforced (2026-12-19)

Turning a profile on is one operator step: `horus config set security.restrictions_profile <file>`
(user-level only; a repository's `.horus/config.toml` cannot set or clear it). Nothing else activates
one, so `horus-vibe.toml` stays inactive. `src/horus/configuration/enforcement.py` loads it with the
strict validator and every check is deny-only (`ConfigurationPolicy`); when a mission is active,
`authorize_action` still decides after these checks pass.

| Path | Check | Profile tool |
|---|---|---|
| `read_file`, `grep` (files skipped, protected folder refused) | path, and the file a link reaches | `read_file` |
| `write_file`; any tool that creates a file | path + tool permission | `write_file` |
| `apply_edit`, SEARCH/REPLACE, diffs, patches, structured edits | path + tool permission | `edit` |
| `run_command` | tool permission, allowlist, sensitive commands, no chaining or substitution, named paths; OS sandbox required (no host fallback), network off | `bash` |
| `EditTransaction.commit` (PQE, procedure engines) | every staged path, before any byte is written | `edit` / `write_file` |
| Job cards (`job/run.py`) | read, run and write actions, even when on the approved card | as above |
| External engines | refused (BLOCKED) while a profile is in force: their own tool calls cannot be checked one by one | — |

Fail closed: a profile that cannot be read or fails validation (including
`bypass_tool_permissions = true`) refuses every file and command tool until it is fixed or turned off.
Never honored, whatever the profile says: `allow`/`ask` grant nothing; `outside_workdir` (HORUS never
leaves the repository); web tools (none exist, commands run with the network off);
`utility_models.smart_approve` (a model never approves an action). `horus config validate` and
`/context` print what is restricted. Operator `!commands` in the console stay under the operator's own
approval prompt and are not profile tools.

Found and fixed on the way: `**/x` patterns did not match a file at the repository's top level
(`**/.env` missed `.env`), so a profile's sensitive patterns could miss top-level files.

Adversarial tests (`tests/test_restrictions_profile.py`, 15): profile off by default even with the
file present; every write path, creation as `write_file`, a refused batch writing nothing; protected
files for read, write, grep; a link inside the repository reaching a protected file; commands outside
the allowlist, sensitive, chained, substituted or naming protected paths never reach the shell; no host
fallback when the sandbox is missing; a real connection attempt from the sandbox fails (network off) and
no web tools appear; unreadable, malformed and bypass profiles block tools; `allow` never widens test
protection, workspace confinement or `permitted_files`; a repository cannot clear the setting; a revoked
mission still denies under a permissive profile; a recorded write cannot be replayed past a new
restriction; external engines blocked; job cards checked.

Still open (operator decision, not decided here): whether everyday sessions should run under an
implicit per-repository mission. It would change the console's behavior.

## CFG-006 (#37): each session records its configuration

New and resumed sessions (console, `horus run`, service, browser) store what they run under in
`tui_engineering_sessions.configuration` (column added to older databases; their rows stay readable):
settings digest, model, provider, inference host (credentials and query removed), context window,
temperature, output limit, mission ID, HORUS source revision, and the restrictions in force (tool
names, permissions and patterns only). Each resume appends a `session.configuration` event.

A resumed session never runs under looser restrictions than it started with: the recorded ones stay
in force alongside the current ones until a new session starts. Stricter settings apply at once. A
`session.configuration_changed` notice says what changed since the session last ran (each setting by
name, a widening against the start, a profile that can no longer be used), once: the service runs every
browser request as a resume, so later requests do not repeat it. Putting a profile back as the session
started needs no notice. Tests: `tests/test_session_configuration.py` (restart, loosen then roll back,
turned off, stricter, broken mid-session, edited in place, announced once, old records, secrets).
