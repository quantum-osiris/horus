# HORUS configuration and enforcement paths

Issues #31–37. This map covers the Python runtime, console and service workers. The
review started from `4e4035bd447aef887509a1e430ddcb87eca61d24` on GitHub.
**Leave the operator's `horus-vibe.toml` inactive.** Local tests use disposable
settings and a simulated Ollama endpoint. Current Alpha and Beta qualification is pending.

## Runtime evidence for #32

The following is the preserved **historical** Node Beta discovery from 2026-12-19.
It cannot establish which revision either device runs today.

| Item | Historical observation |
|---|---|
| Installed command | `~/.local/bin/horus` → `/home/osiris/src/quantum-osiris/horus/.venv/bin/horus` |
| Import path | `/home/osiris/src/quantum-osiris/horus/src/horus/__init__.py` (Python 3.14.4) |
| Branch / HEAD | `feat/flagship-foundation` at `2917753` (local only) |
| Dirty state | Operator edits in `CLAUDE.md`, `README.md`, untracked `AGILE/`, `horus_directory-12-18-26.txt` and work in progress |
| Node Alpha | The Fold was absent from `adb devices` during the original session. No revision recorded. |

On each actual device, run the following from the reviewed checkout using the
interpreter named by its installed launcher. This example assumes the repo venv.
Keep the normal PATH so a stale installation is detectable.

```sh
command -v horus
.venv/bin/python -I -B scripts/inspect_config_runtime.py
```

Record the JSON separately for WSL2 and Termux. The probe reports the checkout,
revision, branch, dirty flag, command, resolved launcher, interpreter and module path.
It uses Git without optional locks, inspects the launcher and locates the module
without invoking HORUS. It exits nonzero on mismatch or missing evidence. Inspect
wrappers manually. A dirty bit alone cannot establish which files differ. Preserve
all local edits and never reset a working tree for this check.

## Source map for #33, #34 and #36

Paths below are relative to `src/horus/`. Symbols identify the entry points across revisions.

| Path | Responsibility |
|---|---|
| `config.py` · `get_horus_home` | Resolve the operator's data directory, including journals and config. |
| `configuration/settings.py` · `REGISTRY`, `load_settings`, `update_settings` | Merge defaults, user TOML, project-safe keys, environment and flags in increasing precedence. Report each source. A project cannot replace user restrictions. |
| `configuration/loader.py` · `parse_toml_bytes`, `configuration/schema.py`, `configuration/vibe_adapter.py`, `configuration/validator.py` · `preview`, `validate_runtime` | Parse UTF-8 with `tomllib`, validate nested fields, names, permissions and limits, and resolve provider and model references. Runtime checks take separate inventory and resource inputs. |
| `configuration/settings.py` · `settings_from_vibe`, `configuration/cli.py` · `_cmd_import_vibe`, `_model_problem` | Preview the resolved model tag, endpoint, generation limits and supported preferences. An explicit apply checks the candidate endpoint before writing, rejects a conflicting environment override and leaves the existing restrictions setting alone. |
| `cli.py` · `_cmd_tui`, `_cmd_headless_run`, `_generation_settings`, `sessions.py`, `service.py` · `ServicePlan.from_settings` | Supply configuration to console, headless runs and service sessions. |
| `inference/router.py` · `InferenceRouter.select_provider`, `inference/ollama.py` · `OllamaInferenceProvider`, `resolve_model_tag` | Keep provider selection and native Ollama resolution on the existing inference path. A Vibe alias resolves to the declared tag. Native requests normalize the OpenAI-compatible `/v1` suffix. |
| `engine/ollama_chat.py` · `OllamaChat.check_dispatch`, `engine/profiles.py` · `get_profile`, `tui/runtime.py`, `quality/{cli,service,orchestrator,pqe}.py` | Guard native chat before sending messages. Check local inventory, measured disqualifications, advertised context capacity and GPU contention. A warm copy of the same model can stay resident. Do not pull, evict or select a cloud fallback. Every `OllamaChat` that `engine/`, `job/`, `projects/` and `thoth/cli.py` build themselves uses this guard. |
| `workbench_api.py` · `refuse_gpu_contention` | Daily brief summary, two-model comparison and capture synthesis refuse to load a model beside one they did not ask for, unless `--allow-gpu-contend` or `HORUS_ALLOW_GPU_CONTEND=1` says so. Capture then uses its deterministic template. |
| `tui/rendering/theme.py`, `tui/input/completion.py`, `tui/runtime.py` | Apply Gruvbox and file autocomplete. Filter protected paths from completions. Report unsupported mouse capture, sticky prompt, notifications and concurrent subagent limits when requested. |

`horus config import-vibe /path/to/profile.toml` previews without applying or
contacting Ollama. A preview does not certify model availability. The apply path
and `horus config validate` require live metadata. Missing `/api/show` on older
servers leaves capacity unknown. A measured limit or remote-model declaration
returned by the server is enforced. The operator separately selects any tool
restrictions via `security.restrictions_profile`. Importing appearance and model
settings never enables or replaces that policy.

## Authority and mutation map for #35

`configuration/enforcement.py` combines the current policy and open session
restrictions. `configuration/policy.py` can only refuse an operation. An
unreadable selected profile or invalid user security configuration denies tools.
Neither `ask`, `allow` nor `smart_approve` grants authority. Bypass is rejected.
With no mission, HORUS retains its ordinary local authorization and protection
rules, including any configured restrictions. An incomplete mission binding
fails closed.

`missions/enforcement.py` · `MissionBoundary.enforce` calls
`missions/capabilities.py` · `authorize_action`. The dispatcher also supplies
explicit worker context via `worker_mission`. Check the current grant and
request binding on retries. A replay cannot authorize another target or repeat
a completed effect. Record completion only after the authorized action.

| Action | Source and decision |
|---|---|
| File creation, replacement, edits and patches | `engine/tools.py` · `Toolbox._check_permitted`, `write_file`, `stage_edit` check paths, restrictions and binding. `engine/transaction.py` · `EditTransaction.commit` rechecks the batch before writing and enforces mission edit authorization. This includes `quality/pqe.py` · `apply_pqe_mutations`. |
| HORUS's own settings, profiles and mission record | `configuration/enforcement.py` · `control_file_refusal`. Under a profile or a mission no tool or batch may write them, by name, link or hard link, even when the repository contains `HORUS_HOME`. |
| Team integration into the shared workspace | `quality/team_orchestrator.py` · `_integrate_part_files` checks every path before writing any, then authorizes and records the batch as its own `edit`. |
| Commit, branch, push and pull request | `configuration/enforcement.py` · `governed_effect`, used by `github_ops/service.py`, `worker/dispatch.py` · `approve` and `self_state/upgrade.py`. The branch being written is the one the mission scope is checked against. |
| `:8790` agent dispatch | `worker/dispatch.py` · `refuse_if_governed`. External agents bring their own tools, so none starts under a profile or a mission. Checked when a task is submitted and again before it runs. |
| Shell, structured checks and operator `!` | `tui/runtime.py` · `execute_governed_shell`, `engine/{loop,structured_tools}.py`, `engine/tools.py` · `run_command_result`, `run_check` retain approval checks and apply tool, command, mission and sandbox checks. |
| Baselines, tests and verification | `verifier.py` · `governed_verification` and `quality/{procedures,pqe,test_engineer,verifier}.py` use the governed toolbox for restricted runs. Refusal cannot fall back to an unrestricted host command. Mandatory containment failure remains a failure. A refused run proves nothing: it is never a killed mutant, a test that fails on the old code or a failing grade. `thoth/sandbox.py` has no OS containment, so a governed session cannot use it. |
| Approved job cards | `job/run.py` · `_job_effect` checks the live grant for effects in the work copy. Card scope, tool permissions, mission checks and isolation all apply. |
| External engines and checkpoint restore | `engines/base.py` blocks external engines under a mission or restrictions profile. `tui/commands/registry.py` blocks workspace `/undo` in these modes because it cannot authorize each restored path. Use governed edits for individual files. |
| Recovery | `engine/transaction.py` and `quality/procedures.py` restore original bytes after failed changes. Session validation precedes recovery on a switch. Internal recovery is distinct from an operator-requested workspace restore. |

`sandbox_os.py` · `_profile_read_masks` hides protected files and hard-link
aliases in the isolated workspace. Profile-restricted shell commands see a
read-only workspace with networking disabled and Git metadata hidden. Commands
that need writable sources or `.git` may fail. Missing required isolation or
incomplete mask discovery blocks the command.

Text that HORUS puts in a prompt itself follows the same read rules.
`repository.py` · `TraversalResult.read_text` covers the repository map, relevant
files and both indexes. `configuration/enforcement.py` · `read_gate`,
`prompt_source` and `prompt_diff` cover `@file`, the PQE, S9, planner and reviewer
prompts and the diffs given to reviewers. A file is judged by every name it has in
the repository, hard links included, and patterns ignore letter case.

`configuration/policy.py` · `_started_commands` also judges the programs that
`env`, `timeout`, `xargs`, `sh -c`, `find -exec` and similar launchers start. It
errs toward refusing and is not a shell parser. The OS sandbox is what limits a
command that runs.

Under a mission a repeated command is a replay only while the project's files are
unchanged. HORUS's own verification is authorized afresh each time. It has no
network and a read-only workspace, so there is no effect to repeat, and an old
receipt says nothing about the current files.

These stay outside the boundary on purpose, because the operator runs them and no
model can call them: the workbench file and diff views, the console `/diff`,
`horus config`, `horus mission`, and the desktop and browser commands. Circuit
files are written to `HORUS_HOME`, not to the repository.

## Session evidence and rollback for #37

`configuration/session.py` · `runtime_identity` records the settings version and
digest, model, provider, redacted host, context, compaction, generation limits,
source revision, mission identity, mission store digest and tool restrictions.
`tui/runtime.py` writes the session row and uses `protocol/events.py` ·
`SessionEventJournal` for configuration events. `read_runtime_identity` and
`check_session_mission` distinguish legacy rows with no identity from corrupt
records or a changed mission. A changed configuration is compared on resume.

The initial restrictions remain a floor across restarts. A stricter live profile
takes effect immediately. Controllers sharing a worker process conservatively
intersect all open floors, including across threads. Closing a controller removes
its floor only. Concurrent sessions can therefore be more restricted than they
would be in separate processes.

`configuration/settings.py` · `_atomic_write`, `restore_previous` implement
one-step `horus config undo` for settings, independently of workspace `/undo`.
`configuration/activation.py` provides private staged replacement and verified
backup restoration. Tests exercise both on temporary files, including exact
CRLF preservation and refused writes through sibling symlinks.

## Verification and remaining qualification

| Coverage | Tests under `tests/` |
|---|---|
| Installation and checkout drift | `test_cfg_discovery.py` |
| Strict preview, mapping and availability | `test_cfg_registry_regression.py`, `test_cfg_ollama_dispatch.py`, `test_config*.py`, `test_vibe_adapter.py`, `test_inference.py` |
| Denials, revocation, replay, symlinks, hard links and isolation | `test_cfg_mission_regression.py`, `test_cfg_sandbox.py`, `test_mission*.py`, `test_restrictions_profile.py` |
| Paths that once went around the profile, the mission or the GPU guard | `test_cfg_bypass_regression.py` |
| Import, restart, rollback, operator shell and verifier denials | `test_cfg_workflow.py`, `test_settings.py` |
| Terminal restoration, compact layout, preferences and session identity | `tui/`, `integration/pty/`, `test_cfg_resume_regression.py`, `test_session_configuration.py` |

For release qualification, collect both installation reports, compare the actual
revision and local edits with the reviewed patch, and repeat the checks using
disposable settings on each device. Verify native terminal restoration after
interrupt, narrow Termux layout, local model availability, two conversational
turns against each node's own Ollama process and rollback. Record any unavailable
isolation as a blocked capability. Neither a simulated response nor a successful
desktop test qualifies a physical node.
