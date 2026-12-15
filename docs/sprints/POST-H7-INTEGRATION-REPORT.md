```yaml
campaign: HORUS Post-H7 Integrated S0-S3 Reconciliation & Release Qualification (ACT-01..ACT-08)
release_candidate_branch: release/post-h7-s0-s3-rc
base_commit: f27e5a0ec5a788204ba237b4aed22689fcab0963
preserved_main: 9d564a83edd61c1c11dbcde6ef5625afc8b4004a
preserved_branches:
  horus_main: 9d564a83edd61c1c11dbcde6ef5625afc8b4004a
  horus_engine_ve4: eba2f701d9cdcb02f9be8f08656659d8afdd7c50
  horus_s1_mistral: 6726b02a1810783c0ca8327ede4674729ef94bb9
  horus_post_h7_s0_s3: f27e5a0ec5a788204ba237b4aed22689fcab0963
verification:
  pytest_command: "PYTHONPATH=/home/osiris/src/quantum-osiris/horus-rc/src /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pytest -p no:cacheprovider -v --tb=short /home/osiris/src/quantum-osiris/horus-rc/tests"
  pytest_result: "122 passed, 2 warnings in 60.16s (exit code 0)"
  git_diff_check: "exit code 0"
  clean_venv_install: "PASSED (pip install --no-index --no-build-isolation --no-deps; horus 0.1.0, self status + doctor --json verified offline)"
  secret_scan: "PASSED (123 files scanned, 0 suspicious filenames, 0 pattern hits)"
status: wave1_complete_ready_for_pr_and_wave2
```

# Project HORUS — Post-H7 S0–S3 Integration & Release Qualification Report

**Organization:** Agile Defense Systems LLC  
**Lead Architect:** Devin Phillip Davis  
**Release Candidate Worktree:** `/home/osiris/src/quantum-osiris/horus-rc` (`release/post-h7-s0-s3-rc`)  
**Scope Executed:** `ACT-01` through `ACT-08` (Wave 1 prior to `ACT-09` S4/S5 planning)

---

## 1. ACT-01 — Worktree Reconciliation & Ancestry Resolution

| Worktree | Branch | Exact Verified `HEAD` Commit | Upstream / Parent | Dirty Count | Status |
|---|---|---|---|---:|---|
| `/home/osiris/src/quantum-osiris/horus` | `main` | `9d564a83edd61c1c11dbcde6ef5625afc8b4004a` | `origin/main` (`9d564a83`) | 0 | Preserved untouched |
| `/home/osiris/src/quantum-osiris/horus-engine` | `engine/ve3-intelligence-engine` | `eba2f701d9cdcb02f9be8f08656659d8afdd7c50` | 4 VE4 commits above `5b051d8` (`c4770d9`, `d43243c`, `e1cc837`, `eba2f70`) | 0 | Preserved untouched |
| `/home/osiris/src/quantum-osiris/horus-s1` | `sprint/s1-engine-containment` | `6726b02a1810783c0ca8327ede4674729ef94bb9` | 1 commit above `9d564a83` | 0 | Preserved untouched |
| `/home/osiris/src/quantum-osiris/horus-post-h7` | `sprint/post-h7-s0-s3` | `f27e5a0ec5a788204ba237b4aed22689fcab0963` | 4 sprint commits above `9d564a83` (`e0ee68a`, `59c82b5`, `0c3ccef`, `f27e5a0`) | 0 | Preserved untouched |
| `/home/osiris/src/quantum-osiris/horus-rc` | `release/post-h7-s0-s3-rc` | Branched from `f27e5a0` + Wave 1 RC commit | `sprint/post-h7-s0-s3` | Clean upon commit | Release Candidate |

### Resolution of `6726b02` vs `9d564a8` Discrepancy
- `git reflog` on `sprint/s1-engine-containment` in `/home/osiris/src/quantum-osiris/horus-s1` confirms the branch was initialized from `9d564a83` at `22:27 EST`, and Mistral Vibe committed `6726b02a1810783c0ca8327ede4674729ef94bb9` (`docs/sprints/S1-REPORT.md`, `src/horus/engine/loop.py`, `src/horus/engine/tools.py`, `tests/test_engine.py`) later at `2026-12-14 23:13:16 -0500`.
- Antigravity's earlier baseline capture recorded `sprint/s1-engine-containment` before Mistral's commit landed. Both checkpoints represent real commits in chronological order, and zero history was lost or rewritten.

---

## 2. ACT-02 — Source Comparison & Selective Reconciliation

Antigravity's `horus-post-h7` (`f27e5a0`) was selected as the integration baseline because it implements the full S0–S3 architecture inside `src/horus/` without external runner dependencies (`qualify2.py`), while incorporating Mistral S1 (`6726b02`) and VE4 (`eba2f70`) mechanisms directly into the single engine codebase:

| Subsystem | `horus-post-h7` (`f27e5a0`) | `horus-s1` (`6726b02`) / VE4 (`eba2f70`) | RC Disposition |
|---|---|---|---|
| **Agent Loop & Profiles** | Single `run_loop`, `Session` crash-safe `action_key` replay, compaction, `tool_registrars` | VE4 `profiles.py`, failing-pytest `test_nudges`, broader `PROMISSORY_RE`; `6726b02` general `seen_call_keys` guard (nudge @ 3, break @ 5) | **Incorporated both:** added `src/horus/engine/profiles.py`, failing-pytest nudges, general `seen_call_keys` guard, plus `recent_read_calls.clear()` on `apply_edit` failure so recovery `read_file` calls are not blocked |
| **Honest Attestation Tier** | `/proc` listener verification in `inference/ollama.py` (`trust_level = "service_uid_observed_local"`, `cryptographic_attestation = False`) | `6726b02` reclassified unverified `attested_local_runtime` to `endpoint_observed_heuristic` in `loop.py` | **Merged safely:** `loop.py` populates `trust_level` + `cryptographic_attestation` from runtime attestation and reclassifies `attested_local_runtime` -> `endpoint_observed_heuristic` when process verification is absent |
| **Execution Sandbox** | Package-native `src/horus/sandbox_os.py` using `bwrap --unshare-net`, minimal mounts, hidden-path overlay, `env -i`, process-group reaping | External `qualify2.py` minimal-mount `bwrap` without `--unshare-net` (shared host net) | **Preserved** `sandbox_os.py` (`--unshare-net`); discarded duplicate external harness (`upstream-agents/campaign/sandbox_probe.sh` was absent in sibling workspace) |
| **Verifier Receipts** | Package-native `src/horus/verifier.py` + immutable SQLite `verification_receipts` (`outcome_class`, `collected_count`, `exit_code`, `source_diff_sha256`, `replay_token`) | External `qualify2.py` standalone verifier receipt JSON | **Preserved** package-native `verifier.py` & extended `workforce.service.evaluate_assignment` with `require_verifier_receipt` |
| **Browser & Desktop** | Live Chrome CDP (`src/horus/browser/`), Windows UIA bridge (`src/horus/desktop/`), GitHub (`github_ops/`), Resources (`resources/`), Gaps (`gaps/`), Self-State (`self_state/`) | Not present | **Preserved & extended** `desktop/bridge.py` (`desktop_launch_app` + `args`, `desktop_get_text`, `desktop_save_document`, `desktop_close_app`) and `gaps/analyzer.py` (`register_self_assessment_tools`) |
| **Unit Tests** | 118 tests across S0–S3 + H0–H7 | `+3` Mistral engine tests (`test_engine.py`) | **Incorporated** Mistral's 3 engine tests + added ACT-03/ACT-05/ACT-07 regression tests -> **122 passed** |

---

## 3. ACT-03 — Execution Containment Verification

Added and verified deterministic containment assertions in `tests/test_s0_baseline_integrity.py` (`pytest` 122/122 passed):
- **Enforced vs. Observed Network Isolation:** Spawning a live host `127.0.0.1` `ThreadingHTTPServer` and invoking `Toolbox.run_command` inside `sandbox_mode="bwrap_isolated"` confirms that **host loopback is reachable from the host inference path** (`urllib.request` on host) while **`bwrap --unshare-net` inside `Toolbox.run_command` deterministically blocks both outbound TCP and host loopback**.
- Existing containment checks verified: workspace R/W access, host credential confidentiality (`.env`, `/root`, `gh` config), symlink escape rejection, hidden exam dir isolation, protected test immutability, subprocess group cleanup, and timeouts.

---

## 4. ACT-04 — Live Gate G1 Results (Unseen 2-Module `ledger` Engineering Task)

Executed sequentially against an unseen isolated 2-module `ledger` task on `/home/osiris/src/quantum-osiris/horus-rc` (protecting visible `tests/test_ledger.py`, zero manual intervention, sealed hidden grading after termination):

| Run | Model (`digest` prefix) | Timeout / Phase | Turns | Edits (`ok/fail`) | Syntax / AST | Loop Receipt (`outcome_class`) | Source Diff SHA-256 | Sealed Hidden Tests | Verdict |
|---|---|---|---:|---:|---|---|---|---|---|
| 1 | `qwen3-8b-16k:latest` (`f6aba21a1ed56a51`) | `timeout_s=180` | 12 | `0 / 4` (`noop_blocked=2`) | Clean original | `vrcpt_fc70b6811cbe46` (`test_failed`) | `37998b073593311c...` | `4 failed` | **Failed (partial)** |
| 2a | `qiskit-coder:14b` (`a9d7a32dbcb71d95`) | `timeout_s=120` (cold load) | — | — | — | `llm_errors=3` (`failure_class=inference_error`) | — | — | **Cold-load timeout** |
| 2b | `qiskit-coder:14b` (`a9d7a32dbcb71d95`) | Warm retry (`timeout_s=300`) | 5 | `2 / 0` | **Clean valid Python AST** (AST guard eliminated `IndentationError`) | `vrcpt_cddee67dc88649` (`zero_tests_collected`; omitted `tests/test_ledger_regression.py`) | `b2fb36a1a6f1f99b...` | **`1 passed, 3 failed`** (`test_hidden_rounding_and_padding PASSED`; omitted `ValueError` validation guards) | **Partial qualification** |

**Honest Classification:** Gate G1 remains **partial**: S1 AST guard eliminated syntax corruption on `qiskit-coder:14b` (`edits_applied=2, edits_failed=0`, `test_hidden_rounding_and_padding` passed), and `test_ledger.py` remained untouched, but `qiskit-coder:14b` did not add the requested regression file (`zero_tests_collected`) and missed `ValueError` guards on 3 hidden tests. Neither run is claimed as full Gate G1 pass; Run 1 also surfaced and motivated the `recent_read_calls.clear()` fix on `apply_edit` failure in `loop.py`.

---

## 5. ACT-05 — Provenance & Institutional Memory Reconciliation

- **Raw Preservation:** `/home/osiris/.horus/baselines/post-h7/raw/horus_live.db` matches `/tmp/horus_h6_h7_live/horus_live.db` byte-for-byte (`SHA-256 = 11ff73057e7e72ec824cf98a304f2f08b4c8d849afdf1125968a41a713875b37`).
- **Audited Quarantine:** `/home/osiris/.horus/baselines/post-h7/horus_live_audited.db` quarantines intermediate evaluations `eval_2a2db8844af84e` and `eval_649159f6cec943`, excludes all contaminated positive memories and SFT rows (`LEAKED_BAD_IN_SFT: []`, `UNVER: 0`), while keeping verified `failed_approaches` memories (`mem_51cfc90a96e341`, `mem_3d5f469d42ed43`) retrievable.
- **Documentation & Enforcement:** Prepended the formal Post-H7 Epistemic Reconciliation Addendum to [`docs/H6_H7_VERIFICATION_REPORT.md`](../H6_H7_VERIFICATION_REPORT.md) reclassifying Task 2 as an exploratory contaminated-corpus pilot, and added `require_verifier_receipt: bool = False` enforcement in `src/horus/workforce/service.py` (covered by `tests/test_s0_baseline_integrity.py`).

---

## 6. ACT-06 — Live Model-Driven Computer-Use Qualifications (`qwen3-8b-16k:latest`)

All three acceptances ran live via `run_loop` + `Toolbox` on **`qwen3-8b-16k:latest`** (`f6aba21a1ed56a51a9a9a3f5fcf67045389dfd8942bc4fa41bb036d0c964daa5`, `trust_level = "service_uid_observed_local"`, `cryptographic_attestation = false`):

| Acceptance | Capability | Model-Selected Tool Sequence | Stats (`turns / tools / invalid / wall_s`) | Observed Real Outcome | Saved Trajectory |
|---|---|---|---|---|---|
| **A — Browser** | Live Windows Chrome 158 CDP + local HTTP app | `browser_navigate` -> `browser_get_text` -> `browser_fill` -> `browser_click` -> `browser_get_text` | `6 / 5 / 0 / 240.8s` (`prompt=9230`, `compl=176`, `errors=[]`) | Live Chrome DOM confirmed **`CONFIRMED:HORUS-ACT06-99`** (`ACT06_A_DOM_CONFIRMED: True`) | `~/.horus/baselines/post-h7/act06_browser_session.jsonl` |
| **B — Desktop** | Live Windows 11 Notepad + UIA | `desktop_launch_app` -> `desktop_inspect_tree` -> `desktop_type_text` (`uia_value_pattern`) -> `desktop_get_text` -> `desktop_save_document` -> `desktop_close_app` | `7 / 6 / 0 / 21.7s` (`prompt=18937`, `compl=246`, `errors=[]`) | Disk file `act06_note.txt` verified = `'HORUS_ACT06_MODEL_DESKTOP_OK'` (`ACT06_B_FILE_OK: True`); Notepad window PID `331368` closed, while exited Windows 11 launcher stub `spawned_pid` `294700` stayed in `owned_pids` bookkeeping | `~/.horus/baselines/post-h7/act06_desktop_session.jsonl` |
| **C — GitHub & Self** | Live `self_status` + `gh` API + `gaps_scan` + `read_file` | `self_status` -> `github_compare_local_remote` -> `github_list_workflows` -> `gaps_scan` -> `read_file` (`src/horus/engine/loop.py` L1-120) | `6 / 5 / 0 / 27.8s` (`prompt=27238`, `compl=615`, `errors=[]`) | Accurately reported branch `release/post-h7-s0-s3-rc` @ `f27e5a0`, remote `main` @ `9d564a83` (`HORUS CI` run `49452718242` `success`), gap `gap_410622bb25af4d` (`P1`: `deps:playwright_missing`), and concrete proposal + acceptance criteria | `~/.horus/baselines/post-h7/act06_github_session.jsonl` |

---

## 7. ACT-07 — Unified Operational Entry Point (`src/horus/engine/cli.py`)

Added unified `horus chat` and shared capability attachment flags across `horus engine run`, `horus engine resume`, and `horus chat`:
- Flags: `--with-github`, `--with-browser`, `--allow-host`, `--with-desktop`, `--allow-process`, `--desktop-save-dir`, `--with-self-tools`, `--with-all-tools`, and `--profile` (loads calibrated defaults from `profiles.py`).
- Tool sessions (`BrowserSession`, `WindowsDesktopBridge`) are managed and torn down deterministically inside `try / finally` blocks.
- Verified in `tests/test_s1_engine_reliability.py::test_s13_unified_cli_chat_profiles_and_registrars`.

---

## 8. ACT-08 — Release Verification, Limitations & Merge Procedure

### Verification Checks (Run After Final Code Edits)
- **Full Regression Suite:** `PYTHONPATH=/home/osiris/src/quantum-osiris/horus-rc/src /home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pytest -p no:cacheprovider -v --tb=short /home/osiris/src/quantum-osiris/horus-rc/tests` -> **`122 passed, 2 warnings in 60.16s`**.
- **Patch Hygiene:** `git -C /home/osiris/src/quantum-osiris/horus-rc diff --check` -> **`exit code 0`**.
- **Offline Clean-Environment Install:** Disposable `/tmp/horus_rc_clean_venv` installed `horus 0.1.0` via `pip install --no-index --no-build-isolation --no-deps`; `horus --version`, `horus self status --repo ... --json` (reporting `installed_artifact_mismatch: true` for non-editable wheel vs source tree), and `horus doctor --db ... --json` (`fts5_enabled: true`, `process_verification.verified: true` PID `565`) all succeeded (`exit code 0`). Temporary venv and build artifacts cleaned.
- **Secret & Dependencies Scan:** Scanned 123 candidate files in `horus-rc` -> `0` `.env*`/`*.key`/`*.pem` files, `0` secret token regex hits (`ghp_`, `github_pat_`, `sk-`, `sb_secret_`, `AIza`, `PRIVATE KEY`). Core `pyproject.toml` maintains `dependencies = []` on `requires-python = ">=3.12"`.

### Remaining Defects & Honest Limitations
1. **Gate G1 Partial Qualification:** Small local models (`qwen3-8b-16k`, `qiskit-coder:14b`) do not yet achieve reliable first-pass completion + regression-test authoring on unseen multi-module `ledger` tasks (`0/4` hidden on `qwen3-8b-16k`; `1/4` hidden, missing `test_ledger_regression.py` on `qiskit-coder:14b`); `qiskit-coder:14b` also requires `timeout_s >= 300` for cold VRAM load.
2. **Playwright Wheel Uninstalled (`gap_410622bb25af4d`, P1):** `horus-rc` intentionally avoids PyPI/Playwright installs offline; WSL2 native Playwright Chromium fails `libnspr4.so`, so browser CDP cleanly routes via Windows Chrome (`chrome.exe`).
3. **Desktop `spawned_pid` Bookkeeping:** In Windows 11 UWP/tabbed Notepad (`ACT-06` B), closing the active window PID (`331368`) succeeded cleanly, while the exited launcher stub `spawned_pid` (`294700`) remained in `WindowsDesktopBridge._launched_pids`; future cleanup in S4 should prune exited launcher PIDs on close.
4. **`self status` Without `--repo` Under Non-Editable Wheel:** Running `horus self status` from a large multi-repo parent workspace under a non-editable wheel falls back to `Path.cwd()`; pass `--repo <horus-repo>` or invoke from inside a HORUS checkout.
5. **Exploratory Task 2 Memory Pilot:** Clean-corpus cumulative memory replication remains deferred to Sprint S5.

### Installation & Launch Commands
```bash
# Editable offline install on Node Beta
cd /home/osiris/src/quantum-osiris/horus-rc
/home/osiris/src/quantum-osiris/horus/.venv/bin/python -m pip install --no-build-isolation --no-deps -e .

# Unified interactive / autonomous chat with all S2/S3 tools + model profile
horus chat --repo . --model qwen3-8b-16k:latest --profile --with-all-tools --prompt "<objective>"
```

### Proposed Non-Destructive Merge Procedure (Requires Operator Review)
Do **not** push or merge `main` automatically without review:
1. Inspect `git -C /home/osiris/src/quantum-osiris/horus-rc log --stat 9d564a83edd61c1c11dbcde6ef5625afc8b4004a..HEAD`.
2. Push branch `release/post-h7-s0-s3-rc` to `origin` and open a PR against `quantum-osiris/horus:main`.
3. Confirm GitHub Actions `HORUS CI` succeeds on Python 3.12, 3.13, and 3.14 on the PR head commit.
4. Fast-forward or `--no-ff` merge the reviewed PR into `main`, then pull in `/home/osiris/src/quantum-osiris/horus` and verify editable install (`horus self status --json` -> `installed_artifact_mismatch: false`).
