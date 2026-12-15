```yaml
sprint: S0
baseline_commit: 9d564a83edd61c1c11dbcde6ef5625afc8b4004a
final_commit: "sprint/post-h7-s0-s3 (commit containing this report; base remains clean at 9d564a83edd61c1c11dbcde6ef5625afc8b4004a)"
status: passed
requirements: [SYS-001, SYS-002, SYS-003, SYS-004, SYS-005, SYS-006, SYS-007, SYS-008, SYS-009, SYS-010, SYS-011]
implemented_paths:
  - docs/baselines/HORUS-BASELINE-POST-H7.md
  - docs/sprints/S0-REPORT.md
  - src/horus/cli.py
  - src/horus/config.py
  - src/horus/datasets/exporter.py
  - src/horus/db.py
  - src/horus/engine/tools.py
  - src/horus/inference/ollama.py
  - src/horus/memory/retrieval.py
  - src/horus/sandbox_os.py
  - src/horus/self_state/__init__.py
  - src/horus/self_state/cli.py
  - src/horus/self_state/snapshot.py
  - src/horus/thoth/audit.py
  - src/horus/verifier.py
  - src/horus/workforce/service.py
  - tests/test_s0_baseline_integrity.py
upstream_sources:
  - none (stdlib/bwrap native OS isolation and SQLite/Python verification)
verification:
  command:
    - /home/osiris/src/quantum-osiris/horus/.venv/bin/python
    - -m
    - pytest
    - -p
    - no:cacheprovider
    - -v
    - --tb=short
    - /home/osiris/src/quantum-osiris/horus-post-h7/tests
  exit_code: 0
  collected_tests: 108
  passed_tests: 108
  artifact_paths:
    - docs/baselines/HORUS-BASELINE-POST-H7.md
    - ~/.horus/baselines/post-h7/raw/horus_live.db
    - ~/.horus/baselines/post-h7/horus_live_audited.db
model_runs:
  model_digest: not_applicable
  harness_revision: 9d564a83edd61c1c11dbcde6ef5625afc8b4004a
  passed_tasks: 0
  failed_tasks: 0
known_limitations:
  - .venv editable install metadata still points to /home/osiris/src/quantum-osiris/horus; running horus-post-h7 code requires PYTHONPATH=/home/osiris/src/quantum-osiris/horus-post-h7/src (reported honestly in runtime.deployed_source_dir).
  - Historical pre-S0 workforce evaluations without verification_receipts rows remain non-verified legacy rows unless explicitly audited/quarantined.
  - Loopback HTTP verification distinguishes verified local Ollama processes from non-Ollama listeners on the same host, and explicitly records cryptographic_attestation=false (not TEE/cryptographic proof).
  - Real local model authoring (S1), GitHub/resource discovery (S2), and browser/Windows computer-use bridges (S3) belong to Wave 2 after Gate G0 review.
resource_use: CPU offline suite + live bwrap kernel namespace probes; zero GPU/network calls and zero paid APIs.
ci_run: not_run (local sprint branch sprint/post-h7-s0-s3 not pushed prior to Gate G0 review)
next_action: Gate G0 review via enter_plan_mode, then Wave 2 (S1 + S2 + S3) parallel workstreams.
```

# HORUS Sprint S0 Engineering Report (Gate G0)

**Worktree:** `/home/osiris/src/quantum-osiris/horus-post-h7` (`sprint/post-h7-s0-s3`)  
**Clean Main Baseline:** `/home/osiris/src/quantum-osiris/horus` (`main` @ `9d564a83edd61c1c11dbcde6ef5625afc8b4004a`)  
**Engine Worktree (Untouched):** `/home/osiris/src/quantum-osiris/horus-engine` (`engine/ve3-intelligence-engine` @ `eba2f701d9cdcb02f9be8f08656659d8afdd7c50`)

---

## 1. Delivered Capabilities

### S0.1 Canonical Operational Source Representation & Baseline Preservation
- Implemented [`horus.self_state`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/self_state/__init__.py) (`snapshot.py`, `cli.py`) and registered `horus self {status,snapshot,verify-snapshot,reconstruct,worktree-create}` in [`cli.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/cli.py).
- `capture_operational_snapshot()` performs quiescent git + SHA-256 file-manifest capture (`SnapshotDivergenceError` if workspace mutates mid-capture), excludes secrets/artifacts (`.env*`, `*.key`, `*.pem`, `*.db`, `__pycache__`, etc.), records live Python `sys.modules` `horus.*` SHA-256 digests, and detects `installed_artifact_mismatch` when `horus.__file__` falls outside the target repository.
- `reconstruct_snapshot_workspace()` verifies per-file SHA-256 digests against the recorded manifest and rejects secret exclusions or path traversal (`..`).
- `create_candidate_worktree()` creates isolated `git worktree` checkouts non-destructively.
- Archived unmodified H6–H7 `/tmp/horus_h6_h7_live/` artifacts under restricted permissions at `~/.horus/baselines/post-h7/raw/` and documented H6–H7 discrepancy resolution in [`HORUS-BASELINE-POST-H7.md`](file:///home/osiris/src/quantum-osiris/horus-post-h7/docs/baselines/HORUS-BASELINE-POST-H7.md).

### S0.2 Authoritative Independent Verifier & Fail-Closed Provenance Quarantine
- Added [`horus.verifier.run_independent_verification`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/verifier.py): executes explicit `list[str]` argv (rejecting shell pipelines such as `pytest | tail`, `;`, `&&`), hashes `protected_tests` before and after execution, validates `required_new_tests` individually so 0-test or missing files fail closed, computes `source_diff_sha256`, and emits a content-hashed `VerificationReceipt`.
- Added `verification_receipts` (protected by `trg_verif_receipt_immutable` and `trg_verif_receipt_no_delete` SQLite triggers) and `provenance_quarantine` tables plus `record_verification_receipt` and `get_quarantined_ids` helpers in [`db.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/db.py).
- Updated [`workforce/service.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/workforce/service.py):
  - `evaluate_assignment()` enforces fail-closed validation on `vrcpt_*` receipts (rejects unknown IDs, receipt replay across evaluations, `passed=True` on non-passing outcomes or mismatched `artifact_digest`).
  - `improve_agent()` rejects quarantined evaluations.
  - `quarantine_evaluation()` cascades quarantine markers to `workforce_evaluations`, `thoth_professional_experience`, `memory_entries` (updating `status='superseded'` so FTS triggers/queries drop them cleanly), and `experience_records`.
- Updated [`memory/retrieval.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/memory/retrieval.py), [`config.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/config.py), [`datasets/exporter.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/datasets/exporter.py), and [`thoth/audit.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/thoth/audit.py) so quarantined descendants and unverified `vrcpt_*` rows are excluded from retrieval and datasets, while `audit_and_remediate_credentials()` reports `quarantined_evaluations` and `unverified_passed_evaluations`.
- Audited and quarantined `eval_2a2db8844af84e` and `eval_649159f6cec943` on `~/.horus/baselines/post-h7/horus_live_audited.db`, dropping derived `mem_4fddb1b64c634f`, `mem_cc4d4f84efe144`, `exp_ccbfeefc9a544a`, `exp_442bd86e98bf4e`, `xrec_2d7d0e4e4b9640`, and `xrec_0a1c557d6cf84d` from retrieval and exports while preserving verified `failed_approaches` (`mem_3d5f469d42ed43`, `mem_51cfc90a96e341`).

### S0.3 OS-Enforced `bwrap` Isolation & Honest Local Inference Identity
- Implemented [`horus.sandbox_os`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/sandbox_os.py) (`probe_bwrap_sandbox`, `run_in_os_sandbox`) using `bwrap --unshare-net --unshare-pid --die-with-parent`, read-only runtime binds, isolated `--tmpfs /tmp` mounted *before* `--bind <ws> <ws>`, isolated `/home/sandbox`, and explicit process-group cleanup on timeout.
- Integrated `run_in_os_sandbox` into `Toolbox._run_shell_bounded` in [`engine/tools.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/engine/tools.py) (with `use_os_sandbox: bool = True`, `require_os_sandbox: bool = False`, and `last_sandbox_mode`).
- Updated [`inference/ollama.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/src/horus/inference/ollama.py) with `verify_local_ollama_process()` (`/proc/net/tcp*` + `/proc/<pid>/fd` + `comm`/`cmdline` inspection), `trust_level`, `cryptographic_attestation: False`, `threat_model_note`, and optional `require_process_verification=True` rejecting non-Ollama local HTTP listeners.

---

## 2. Independent Verification Results

- `git -C /home/osiris/src/quantum-osiris/horus-post-h7 diff --check`: exited `0` (clean whitespace).
- Full offline pytest suite (`PYTHONPATH=/home/osiris/src/quantum-osiris/horus-post-h7/src /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pytest -p no:cacheprovider -v --tb=short /home/osiris/src/quantum-osiris/horus-post-h7/tests`):
  - **108 passed, 0 failed, 2 warnings in 43.64s** (`103` pre-existing H0–H7 tests + `5` comprehensive S0 tests in [`test_s0_baseline_integrity.py`](file:///home/osiris/src/quantum-osiris/horus-post-h7/tests/test_s0_baseline_integrity.py)).
  - Live `bwrap_isolated` kernel probes inside pytest confirmed: sibling hidden files outside workspace unreadable (`FileNotFoundError`), symlink escapes blocked (`FileNotFoundError`), host `~/.ssh` unreadable (`FileNotFoundError`), secret env vars stripped, outbound TCP blocked (`Errno 101 Network is unreachable`), timeout kills child process, and legitimate workspace `pytest` succeeds.
- Live CLI smoke in `/home/osiris/src/quantum-osiris/horus-post-h7`:
  - `horus self status --json` -> `loaded_from_repo: true`, `installed_artifact_mismatch: false`, `active_branch: "sprint/post-h7-s0-s3"`, `source_revision: "9d564a83edd61c1c11dbcde6ef5625afc8b4004a"`.
  - `horus self snapshot --out /tmp/horus_s0_snap.json --json` + `horus self verify-snapshot /tmp/horus_s0_snap.json --json` -> `verified: true`, `issues: []` (temp file cleaned up).

---

## 3. Gate G0 Outcome

**Gate G0 Status:** **PASSED** inside isolated worktree `/home/osiris/src/quantum-osiris/horus-post-h7` (`sprint/post-h7-s0-s3`).  
Ready for Wave 2 (`S1` Real Repo Software Engineering, `S2` Live GitHub + Resource Discovery + Dynamic Gap Analysis, `S3` Real Browser Control + Windows Computer-Use Bridge).
