# HORUS | Planning, approval routing and memory

**Engineering review · 20 December 2026 · Node Beta · Proposed sprint**

**Pause agent writes in the affected checkout until the two research files are reconciled.** Keep the running session available as evidence. Avoid a whole-workspace undo, reset, stash, branch switch or new checkpoint. The runtime can report a failed turn after writes have reached disk.

## First action on Node Beta

Run this in WSL Bash outside HORUS. The example assumes the checker was downloaded into the Windows account’s Downloads folder. Its default checkout is `~/src/quantum-osiris/horus`.

```bash
python3 -I -B /mnt/c/Users/osiri/Downloads/horus_incident_check.py
```

The checker reads three named paths, compares 13 source files with the published revision, checks archive metadata and filters local HORUS protocol journals for the approval ID shown in the transcript. It invokes local Git for metadata. It never starts HORUS, applies edits, runs project code, displays raw messages or submits a command for approval.

| Observation | Decision |
|---|---|
| `approval_text_submitted_as_chat` | The exact approval text entered chat. The journal alone cannot distinguish a paste from leading whitespace. Preserve the request ID and original record if present. |
| `auth.decided` with `approve_once` | The broker recorded a decision. Look separately for the matching shell start, completion and return code. Both a decision and a chat event warrant investigation. |
| `matching_shell_call_finished` | The checker paired a matching target prefix and call ID. The published shell events lack an explicit grant ID. Treat this as supporting evidence. Validate the ZIP separately. |
| Missing, skipped, truncated or conflicting evidence | Leave the route and archive outcome unresolved. Use `--journal /absolute/path/to/session.protocol.jsonl` to narrow the scan. |
| Different source hashes or a changed branch, HEAD, index or file | Recheck the corresponding local code and pre-turn state before applying any repair. |

The checker reads up to 128 recent protocol journals, 64 MiB total, and reports skipped records or limits. It only reports the presence and size of request-original records. Its exit status describes completion of the check. It never certifies a clean workspace.

### Recover only the two affected paths

1. Coordinate with the other writer. Preserve the current bytes, index entries, branch, HEAD and the matching protocol and engine journal locally. Do not send raw logs or snapshots to an external service.
2. Locate the matching request under `$HORUS_HOME/request_originals/<request_id>.json` or the default `~/.horus/request_originals/`. Validate its workspace, request ID and commit. [OriginalFiles](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/quality/originals.py#L115-L135) uses a saved dirty-file override if present, otherwise the recorded Git commit for a Git-backed record. A missing record or ambiguous baseline needs separate evidence. The earlier status listing alone cannot establish the pre-turn bytes.
3. If `src/horus/research/__init__.py` is still empty and its pre-turn original is established, restore only that path from the verified original. The published 242-byte version contains a license and docstring. Its size alone is insufficient to authorize recovery. If the file has since changed, preserve the newer work.
4. If `tests/test_research_functionality.py` matches the exact generated 491-byte stub **and** it was absent before the turn, move only that file to a private recovery location outside test discovery. If it existed, compare its pre-turn version. Preserve any intervening edits. Do not touch the benchmark fixture.
5. Compare the two paths with their validated pre-turn state and confirm unrelated edits and the index are intact. Check the requested ZIP independently. No archive success is visible in the transcript.

## Evidence and revisions

The console excerpt names `feat/link-usb-autostart-20261220`. The attached log shows `feat/agile-research-integrity-20261220` at `2f4af2527100412af6cdab8ea47254c3530b058c` with 7 modified and 18 untracked entries at that instant (lines 89–116). The separate 52-file report is a different observation. GitHub could not resolve the local commit.

The offline probes used selected modules from [published main at da7f126](https://github.com/quantum-osiris/horus/commit/da7f126470f92144294efa43e0e003adb8d30cee). The ten compared modules also matched the published [phone-link branch at 5b85097](https://github.com/quantum-osiris/horus/commit/5b850977a11ace3d42d723096d8fe4cde198370a). The local dirty tree, its AGILE files and its journals remain unverified.

| Evidence | What it establishes |
|---|---|
| Pasted planning excerpt | Five successful reads and four failed edit dispatches on the same path. The fifth read trips the identical-call limit. The displayed proposed test write and pytest calls have no execution receipts in this excerpt. |
| Attachment lines 677–755 | An explicit no-change request produced seven refused writes. No receipt shows a tracked-file inventory. A narrow grep miss and one task file did not establish three unblocked assignments. |
| Attachment lines 757–830 | A one-time shell approval line was followed by a test write and four applied edits. The initializer went from 242 to 67 to 0 to 67 to 0 characters. Four test commands returned 2. The final read showed zero lines and HORUS reported five edits at the turn limit. The clipped errors do not identify the exact collection failure. |
| Attachment lines 25–51 and 564–594 | Three launches from the home directory ended with `Killed`. The kernel independently identifies three global OOM kills of HORUS. Anonymous RSS was 7.46, 7.87 and 7.86 GiB for PIDs 14618, 4985 and 4785. There is no PID binding between specific prompts and those kills. |
| Attachment lines 118, 631, 673–676 and 756–831 | The earlier EQD run showed four passing tests. It preceded the damaging turn. The later model-residency check is a separate snapshot. HORUS displayed 34–35% around the approval, while the 392k/400k gauge belonged to the separate Vibe interface. |

### Why a plan became edits

[Chat routing](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/tui/runtime.py#L909-L934) computes read-only status using [two intent checks](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/tui/intent.py). Both natural-language planning requests returned false for read-only and false for coding-procedure routing. They therefore reached ordinary chat with writes permitted. The [system prompt](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/engine/loop.py#L67-L86) directs the model to implement and verify. The [first-turn instructions](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/engine/loop.py#L287-L311) repeat that direction. Even the explicit read-only replay advertised edit tools. Backend enforcement did refuse the writes on that request.

The attempted `compute_digest` is Python **inside a string** for the [diag-ledger-multi fixture](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/benchmarks/competitive.py#L123-L151). Its generated path is `src/ledger/chain.py` and its annotation is `dict[str, Any]`. The benchmark module has zero Python function definitions named `compute_digest`. [list_tasks()](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/benchmarks/competitive.py#L810-L833) returned six diagnostic metadata dictionaries. Calling each dictionary as `task()` would fail.

The [tool loop](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/engine/loop.py#L894-L943) already sends error details back to the model. A failed edit clears recent-read history, which allows the same read again. The guard records calls **after dispatch**. The offline replay returned `SEARCH text not found in file` with nearby lines, five reads, four misses, zero edits, two compactions and `repeated_identical_calls`. A shorter retry threshold would still leave planning write-enabled.

### Why an approval can become another chat request

The [composer](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/tui/input/composer.py#L99-L116) classifies before [the inline view](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/tui/views/inline.py#L364-L430) strips whitespace. A fully pasted command is intentionally literal. An indented command also misses the slash path. Either can fall through to chat. The [typed slash handler](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/tui/commands/registry.py#L626-L653) decides and revalidates the pending shell action instead. This is one reproducible explanation for the transcript. Input provenance on the workstation is unknown.

| Scripted input | Model calls after submission | Mock shell calls | Broker | Scratch marker |
|---|---:|---:|---|---|
| Typed one-time approval | 0 | 1 | Consumed | Absent |
| Bracketed paste | 2 | 0 | Pending | Written |
| Leading space | 2 | 0 | Pending | Written |

The marker experiment used a scripted write followed by a scripted response. A separate replay of the recorded tool sequence, with synthetic exit-2 results and a blank last response, reproduced the five edits, empty initializer and `NO_ANSWER (max_turns)`. No model inference, real shell workload, archive creation or pytest run was needed.

[Empty SEARCH](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/engine/edits.py#L232-L244) means whole-file replacement. The [truncation guard](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/engine/tools.py#L237-L265) exempts files under 500 characters. A later exact removal can then erase the last line. A [tool card](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/tui/state/store.py#L149-L178) can display `AUTHORIZED` when denial metadata is missing. Tool dispatch can display `OK` while [test classification](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/engine/verification.py#L101-L113) records failure. The interface must expose all three facts separately.

### Why memory needs a separate fix

The [chat controller](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/tui/runtime.py#L921-L942) takes a pre-objective workspace checkpoint even on read-only turns, before calling the model. The [checkpointer](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/assimilated/vibe_checkpoints.py#L681-L730) scans files and retains their bytes in turn history. Its exclusions omit `.cache`. The [repository map](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/engine/repomap.py#L22-L94) already excludes several generated directories and limits accepted files to 2,000 at 256 KiB each. Directory enumeration and total work still need budgets. Separately, [request originals](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/quality/originals.py#L84-L103) read a file before enforcing their 16 MiB total limit.

**Measured in isolated Linux processes** with Python 3.12, a 256 MiB address-space ceiling, one small source file and unchanged 8 MiB binary files under a synthetic `.cache`. Values below are live Python allocations in MiB from `tracemalloc`, rounded. The repository map retained under 0.01 MiB on these fixtures.

| Cache input | First checkpoint | Second | Third |
|---:|---:|---:|---:|
| 0 | 0.00 | 0.00 | 0.00 |
| 8 | 8.00 | 16.00 | 24.00 |
| 32 | 32.00 | 64.00 | 96.01 |
| 48 | 48.00 | 96.01 | 144.01 |

On a separate 32 MiB synthetic home, ordinary and explicitly read-only chat both retained 32.06 MiB by the first scripted model call. The [existing slash plan](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/tui/commands/registry.py#L346-L392) declined home indexing and made no checkpoint. That command produces a lifecycle checklist. The backlog still needs evidence-based selection. These results prioritize the checkpoint path for investigation. The exact allocation site at each WSL kill remains unresolved. A checkpoint occurs per objective, not per read/edit pair.

## Sprint plan

These are **three proposed incident assignments** with independent starting tests. They are separate from the published [task ledger](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/TASKS.md). Its research integration and startup measurement are recorded outcomes. The S11 push decision remains with the operator. Coordinate file ownership before integrating changes, particularly in `tui/runtime.py` and `engine/loop.py`.

| Order | Owner and scope | Decisive acceptance evidence |
|---|---|---|
| 1 · P0 | Console owner. Keep slash and shell control inputs out of model chat. Change composer, inline dispatch, registry and event rendering. | Typed approval consumes exactly once. Replays, expired IDs, malformed input, pasted and indented approval text cause zero model calls and zero unauthorized actions. Preserve paste protection. Bind shell results to the approval ID and actual intended target. A denial displays as denied. Exit 2 cannot display a successful command. |
| 2 · P0 | Engine owner. Resolve planning intent before tool exposure. Separate inspection instructions from editing, restrict text-parsed edits too, and protect short files. | Both original planning prompts produce a scoped answer with zero repository writes, test runs or patch application. Unchanged deterministic failures dispatch once per operation, target and source digest. A corrected search still works. Explicit whole-file intent is required for replacement or erasure. Stop repeated A→B→A changes with the same failed check and report remaining diffs. |
| 3 · P0 | Runtime owner. Reuse [not_a_project](https://github.com/quantum-osiris/horus/blob/da7f126470f92144294efa43e0e003adb8d30cee/src/horus/quality/procedures.py#L94-L105) before scanning. Skip undo snapshots on inspection. Bound preimages, indexing and history. | Home and root refuse broad scans before file reads. Read-only chat creates zero workspace undo snapshots. Cache binaries remain unread. Repeated unchanged checkpoints do not retain repeated file bodies. Missing rollback capacity blocks the affected mutation and reports the reason. Undo preserves unrelated concurrent edits. |

**Acceptance for the requested sprint plan.** Pin branch, HEAD and dirty-state time. Read the tracked inventory with a bounded, NUL-delimited Git listing. Inspect the explicitly requested local backlog separately if it is untracked. Record sources, status, dependencies, owning module, verified test and acceptance evidence for each recommendation. Separate embedded examples from runtime symbols. Return fewer than three assignments if evidence supports fewer. Label proposed work and incomplete coverage.

**Verification order.** Start with the standalone tests, then run the relevant existing tests below from the coordinated checkout. Record actual exit codes and accepted changes. Use a separate reviewer to compare outputs and dirty paths. No whole-suite run is necessary to triage this incident.

```bash
cd "$HOME/src/quantum-osiris/horus" || exit 1
.venv/bin/python -I -B /mnt/c/Users/osiri/Downloads/horus_planning_regressions.py --repo "$PWD"
```

The regression file imports trusted HORUS code. It uses disposable project folders, scripted replies and mocked command results. **Baseline on the published source was 5 passes, 10 assertion failures, 0 errors.** The five controls covered typed approval replay protection, explicit no-change enforcement, a valid edit, a corrected search and the existing slash-plan guard. The ten failures represent proposed acceptance criteria. The read-only incident checker separately passed 10 of 10 fixture tests, including a file and Git metadata comparison.

```bash
.venv/bin/python -B -m pytest -q -p no:cacheprovider \
  tests/tui/test_tui_protocol_security_and_commands.py::test_multiline_composer_paste_containment_and_nexus_keyboard_chords \
  tests/tui/test_tui_protocol_security_and_commands.py::test_authorization_broker_grace_period_binding_and_replay_protection \
  tests/test_read_only_requests.py::test_a_question_cannot_change_files_even_when_the_model_tries \
  tests/test_engine.py::test_loop_repeated_identical_calls_stops \
  tests/test_index_bounds.py::test_plan_in_the_home_folder_does_not_index_it \
  tests/test_request_originals.py::test_too_much_uncommitted_content_is_not_recorded \
  tests/test_s8_reconciliation_inheritances.py::test_vibe_checkpoints_uses_history_restore_plan
```

The existing test names were checked in source. The command above is a proposed local verification step. The current WSL checkout was not run here.

**W1 follow-up.** On Beta, use a disposable synthetic home and independent runtime directory, leaving live services alone. Verify the requested ceilings before launching any reproduction process group (2 GiB memory, 512 MiB swap, 180 seconds). Compare slash planning, free-text planning and an explicit read-only request with a fixed model stub. Measure RSS, process-group memory and swap, memory events, file counts and bytes at request-original capture, checkpoint, index, first inference and result handling. Vary only one factor per run. A bounded non-reproduction stays inconclusive. Avoid a live home-directory sweep.

**Delivery boundary.** This review contains a proposed sprint and offline evidence. It made no changes to the live checkout, repository history, services, models, approvals or archive.
