```yaml
campaign: HORUS Final Release Hardening (P0 #1-#4), S6 Self-Upgrade Bootstrap & Permanent Install
branch: release/hardening-s6-activation
base_commit: fab3e515e32ab58122805dcc49fcbbeb12e5d0e9
pr_target: quantum-osiris/horus:main
verification:
  pytest_command: "PYTHONPATH=/home/osiris/src/quantum-osiris/horus-hardening/src /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pytest -p no:cacheprovider -v --tb=short /home/osiris/src/quantum-osiris/horus-hardening/tests"
  pytest_result: "137 passed, 4 warnings in 66.47s (0:01:06)"
  secret_scan: "116 non-test files scanned (src/, docs/, .github/, pyproject.toml, README.md), suspicious_names=0, token_hits=0"
live_runs:
  p0_4_scope_rejection: "~/.horus/baselines/post-h7/hardening_p0_verification.json (verdict=rejected, sandbox_mode=bwrap_isolated, unauthorized_file_changes=['billing.py'], receipt=vrcpt_bcc6d57c2a794e)"
  s6_self_upgrade_live: "~/.horus/baselines/post-h7/s6_self_upgrade_live.json (status=failed, accepted=false, sandbox_mode=bwrap_isolated, operational_repo_diff_unchanged=true, receipt=vrcpt_d1f8aa654e5b4d, review=eqdrev_3646c63487b0)"
```

# Project HORUS — Final Release Hardening (`P0` #1–#4) & S6 Self-Upgrade Bootstrap Report

**Organization:** Agile Defense Systems LLC  
**Lead Architect:** Devin Phillip Davis  
**Hardening Branch:** `release/hardening-s6-activation` (branched cleanly from merged PR `#2` `main` @ `fab3e515e32ab58122805dcc49fcbbeb12e5d0e9`)

---

## 1. Closed `P0` Production Defects

| Priority | Requirement | Root Cause Closed | Modified Files / Symbols | Deterministic Regression Coverage |
|---|---|---|---|---|
| **P0 #1** | Remove unsandboxed diagnostic execution | `quality/verifier.py` spawned an unsandboxed `subprocess.run([sys.executable, "-m", "pytest", ...])` on `not all_passed`, and bare `ruff` copied host `os.environ`. | [`verifier.py`](../../src/horus/verifier.py) (`VerificationReceipt.output_excerpt` excluded from `to_dict()` / `receipt_sha256`, `--tb=short` on sandboxed argv), [`quality/verifier.py`](../../src/horus/quality/verifier.py) (removed diagnostic pytest subprocess, sandboxed `ruff` via `run_in_os_sandbox` with `_isolated_verifier_env`) | `test_p0_1_no_unsandboxed_diagnostic_pytest_subprocess` |
| **P0 #2** | Enforce mandatory production containment | `require_os_sandbox` did not propagate end-to-end across EQD/scheduler/doctor, and `evaluate_assignment` did not block `direct_host_subprocess` / `unsandboxed_host_fallback` under strict containment. | [`cli.py`](../../src/horus/cli.py) (`horus doctor --json` `"os_sandbox"` probe), [`quality/verifier.py`](../../src/horus/quality/verifier.py), [`quality/service.py`](../../src/horus/quality/service.py), [`projects/service.py`](../../src/horus/projects/service.py), [`workforce/service.py`](../../src/horus/workforce/service.py), [`quality/cli.py`](../../src/horus/quality/cli.py), [`projects/cli.py`](../../src/horus/projects/cli.py) (`--require-sandbox`) | `test_p0_2_mandatory_sandbox_containment_and_receipt_rejection` |
| **P0 #3** | Authoritative receipt-to-assignment binding | `workforce_assignments` did not persist authoritative `task_id`, `candidate_workspace`, or `required_new_tests`, and EQD/scheduler callers passed `receipt.task_id` back as `expected_task_id`. | [`db.py`](../../src/horus/db.py) (`workforce_assignments` columns + `_ensure_schema_upgrades`), [`workforce/service.py`](../../src/horus/workforce/service.py) (`assign_agent`, `bind_assignment_execution`, `evaluate_assignment` DB-bound checks), [`quality/service.py`](../../src/horus/quality/service.py), [`projects/service.py`](../../src/horus/projects/service.py) | `test_p0_3_authoritative_db_assignment_binding_blocks_omitted_kwargs_and_replay` |
| **P0 #4** | Deterministic permitted-file enforcement | Edit-time and post-execution checks allowed out-of-scope file modifications (`billing.py` miss in `ACT-05`). | [`engine/tools.py`](../../src/horus/engine/tools.py) & [`engine/loop.py`](../../src/horus/engine/loop.py) (`Toolbox._check_permitted`, `permitted_files`), [`quality/verifier.py`](../../src/horus/quality/verifier.py) (`_detect_workspace_changed_files`, `unauthorized_file_changes`), [`quality/service.py`](../../src/horus/quality/service.py) (deterministic `P0` `confirmed_defect` in `run_independent_qc_review`), [`quality/cli.py`](../../src/horus/quality/cli.py) (`--permit-file`) | `test_p0_4_permitted_files_edit_time_and_post_execution_p0_rejection` |

---

## 2. S6 Recoverable Self-Engineering Bootstrap

- **Implemented Module (`src/horus/self_state/upgrade.py`):**
  - `inspect_and_select_self_deficiency(repo_root, conn)`: captures canonical `OperationalSnapshot`, scans open gaps and EQD findings, and ranks highest-priority deficiencies (`P0 -> P1 -> P2 -> P3`).
  - `prepare_recoverable_candidate_upgrade(...)`: captures pre-upgrade `baseline_snapshot.json`, creates an isolated git worktree (`create_candidate_worktree`), turns linked worktree copies into independent git baselines in [`_clone_candidate_workspace`](../../src/horus/projects/service.py), runs `run_eqd_pipeline` with `permitted_files`, `use_os_sandbox=True`, and `require_os_sandbox=True`, syncs only verified permitted files back to the candidate worktree, and writes `upgrade_manifest.json` with exact review/activation and rollback commands without touching the operational checkout.
- **CLI & Tooling Exposure:** Added `horus self upgrade-prepare` in [`self_state/cli.py`](../../src/horus/self_state/cli.py) and `self_upgrade_prepare` in `register_platform_tools` ([`quality/service.py`](../../src/horus/quality/service.py)).

---

## 3. Live Verification Outcomes (`qwen3-8b-16k:latest`, `require_os_sandbox=True`)

1. **Live `P0` #4 Scope Enforcement (`~/.horus/baselines/post-h7/hardening_p0_verification.json`):**
   - Scenario: `def_unnecessary_edit` with uncommitted `billing.py` modification outside `permitted_files=["app.py", "tests/test_app.py"]`.
   - Result: `all_passed=False`, `sandbox_mode="bwrap_isolated"`, `unauthorized_file_changes=["billing.py"]`, `verdict="rejected"`, deterministic `P0 confirmed_defect` finding generated (`vrcpt_bcc6d57c2a794e`, `read_only_verified=True`).
2. **Live S6 Recoverable Self-Upgrade (`~/.horus/baselines/post-h7/s6_self_upgrade_live.json`):**
   - Scenario: Ran `prepare_recoverable_candidate_upgrade` on `/home/osiris/src/quantum-osiris/horus-hardening` (`fab3e515`) targeting `FORBIDDEN_SECRET_PATTERNS` hardening in `src/horus/security.py` + `tests/test_security_secret_patterns.py`.
   - Infrastructure & Isolation Result: Canonical inspection identified `gap_5218c2f6570a4f` (`P1`); created isolated candidate worktree `horus/self-upgrade-upg_3643ad6aff0b`; executed inside `bwrap_isolated`; protected tests untouched (`R3=verified`); operational repository remained completely clean (`operational_repo_diff_unchanged=True`, `snapshot_modified_files_after=[]`).
   - Model Execution Result (Honest Failure Retained): `status="failed"`, `accepted=False`, `iterations=2`, `synced_files=[]`, `R1=failed`, `R2=failed` (`vrcpt_d1f8aa654e5b4d`, `eqdrev_3646c63487b0`; total runtime ~19m24s including full 132-item `bwrap` pytest runs). HORUS rejected incomplete self-edits safely while keeping the live codebase uncorrupted. Next `P1` efficiency priorities remain structured AST/function editing primitives and scoped test execution for small local models.

---

## 4. Verification Summary, Permanent Daily-Use Install & Rollback

- **Full Offline Regression Suite:** `137 passed, 4 warnings in 66.47s` (includes 5 new `tests/test_s6_hardening_and_self_upgrade.py` tests across `P0` #1–#4 and S6).
- **Hygiene & Secret Scan:** `git diff --check` exited `0`; secret scan across non-test source/doc files (`0` suspicious filenames, `0` token hits).
- **Permanent Editable Install on Node Beta (Applied After Merge to `main`):**
  ```bash
  /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pip install \
    --no-index --no-build-isolation --no-deps -e /home/osiris/src/quantum-osiris/horus
  ln -sfn /home/osiris/src/quantum-osiris/horus/.venv/bin/horus /home/osiris/.local/bin/horus
  env -u PYTHONPATH horus --version
  env -u PYTHONPATH horus doctor --json
  env -u PYTHONPATH horus self status --repo /home/osiris/src/quantum-osiris/horus --json
  ```
- **Rollback Procedure:**
  ```bash
  git -C /home/osiris/src/quantum-osiris/horus checkout fab3e515e32ab58122805dcc49fcbbeb12e5d0e9
  /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pip install \
    --no-index --no-build-isolation --no-deps -e /home/osiris/src/quantum-osiris/horus
  ```
