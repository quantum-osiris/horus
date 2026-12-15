```yaml
sprint: S4
baseline_commit: 65212f98ebe387e1bd3563b2435c1dadf759f19e
branch: sprint/post-h7-s4-s5
status: passed
requirements: [SYS-016, SYS-017, SYS-018, SYS-019, SYS-020]
implemented_paths:
  - src/horus/db.py
  - src/horus/cli.py
  - src/horus/desktop/bridge.py
  - src/horus/projects/__init__.py
  - src/horus/projects/service.py
  - src/horus/projects/cli.py
  - tests/test_s4_projects_scheduler.py
verification:
  deterministic_suite_note: "Verified cleanly via tests/test_s4_projects_scheduler.py (3/3) and full 128-item suite prior to S5/EQD additions; final full pytest re-run covers S4+S5+EQD."
  live_artifact: /home/osiris/.horus/baselines/post-h7/s4_gate_g4_live.json
model_runs:
  model: qwen3-8b-16k:latest
  model_digest: f6aba21a1ed56a51a9a9a3f5fcf67045389dfd8942bc4fa41bb036d0c964daa5
  change_impact_task: "completed, passed=True, edits_applied=1, receipt=vrcpt_5a9d62cc97b548"
  duplicate_poll_and_tick: "tasks_queued=0, dormant=True"
  unqualified_task: "escalated_to_thoth (missing rust-systems)"
  no_change_task: "completed, no_change_verified=True, edits_applied=0, receipt=vrcpt_e12585bb41c643"
  gap_proposal_promotion: "completed, passed=True, edits_applied=1, receipt=vrcpt_aacd6290fb9948"
known_limitations:
  - "Live Gate G4 demonstration executed in an isolated temp git repo using --no-sandbox (use_os_sandbox=False) on direct subprocesses; OS-level bwrap sandbox isolation is separately tested in test_s0_baseline_integrity.py."
  - "Event detection uses bounded explicit poll (`horus projects poll`), avoiding background infinite daemons."
```

# HORUS Sprint S4 Engineering Report (Gate G4)

## 1. Delivered Capabilities (`src/horus/projects/`, `src/horus/db.py`, `src/horus/desktop/bridge.py`)
- **Additive SQLite Schema (`src/horus/db.py`):** Added `managed_projects`, `project_events`, `scheduled_tasks`, and `operator_intents` tables cleanly without modifying existing tables or creating parallel persistence stores.
- **Persistent Lifecycle & AST Change Impact (`src/horus/projects/service.py`):**
  - `register_project`, `list_projects`, `pause_project`, `resume_project`.
  - `poll_project_events` detects git revision and file-tree digest changes, uses `ast` import inspection to locate impacted test modules (`_impacted_tests_ast`), deduplicates by `dedup_key`, and queues a single `change_impact` task (or returns dormant when idle).
- **Bounded Scheduler & Qualification Gate (`tick_scheduler`, `select_qualified_employee`):**
  - Recovers expired `claimed`/`running` leases on tick without re-running completed work.
  - Enforces priority ordering (explicit/change tasks ahead of promoted gap proposals), write-target conflict serialization, active permission (`execute_assignment`) + live `verified_credential` gating (escalating missing competencies to `escalated_to_thoth`), repeated-failure circuit breaker (`repeated_failure_stopped`), genuine no-change handling, and operator-intent separation (`requires_protected_or_destructive` never auto-authorized via `inferred_intent`).
- **Desktop Lifecycle Bookkeeping Fix (`src/horus/desktop/bridge.py`):** `close_launched_app` prunes exited Windows 11 launcher stub `spawned_pid` entries sharing the closed process name from `_launched_pids`.
- **CLI Integration:** Exposed `horus projects {register,list,pause,resume,poll,tick,queue,pause-task,cancel-task,assign,enqueue,promote-gap,intent-add,intent-list}`.

## 2. Independent & Live Gate G4 Verification
- **Deterministic Suite (`tests/test_s4_projects_scheduler.py`, 3/3 passed in 1.13s):** Verified event detection -> single task, deduplicated re-poll, expired lease crash recovery, write-target serialization, permission & qualification blocking + escalation, genuine no-change verification, gap promotion, repeated-failure circuit breaker, intent separation, and `spawned_pid` cleanup.
- **Live Gate G4 (`qwen3-8b-16k:latest`, `~/.horus/baselines/post-h7/s4_gate_g4_live.json`):**
  - Broken `calc.py` (`x * 3`) -> `poll_project_events` queued 1 task (`task_187f94c7f41541`) -> `tick_scheduler` executed `qwen3-8b-16k:latest` in an isolated candidate workspace -> `completed` (`passed=True`, `edits_applied=1`, `vrcpt_5a9d62cc97b548`).
  - Duplicate poll + idle tick -> `tasks_queued=0`, `dormant=True`.
  - Unqualified `rust-systems` task -> `escalated_to_thoth`.
  - Genuine no-change task -> `completed` (`no_change_verified=True`, `edits_applied=0`, `vrcpt_e12585bb41c643`).
  - HORUS gap proposal (`gap_live_doc`) -> `completed` (`passed=True`, `edits_applied=1`, `vrcpt_aacd6290fb9948`) with zero human-written patches.
