# HORUS — Post-H7 Canonical Baseline

**Captured:** 2026-12-15T03:27Z (local 2026-12-14T22:27 EST)  
**Primary Checkout:** `/home/osiris/src/quantum-osiris/horus`  
**Sprint Worktree:** `/home/osiris/src/quantum-osiris/horus-post-h7` (`sprint/post-h7-s0-s3`)  
**Specification Reference:** `HORUS_Master_Systems_Engineering_Specification_v1.0.md` / `HORUS_Sprint_Execution_Plan_v1.0.md`

---

## 1. Revision & Runtime Correspondence

| Item | Verified State |
|---|---|
| `source_revision` (`main`) | `9d564a83edd61c1c11dbcde6ef5625afc8b4004a` |
| `remote_revision` (`origin/main`) | `9d564a83edd61c1c11dbcde6ef5625afc8b4004a` (clean) |
| `deployed_revision` (`.venv` editable) | Points to `/home/osiris/src/quantum-osiris/horus`; sprint worktree overrides via `PYTHONPATH=/home/osiris/src/quantum-osiris/horus-post-h7/src` (detected explicitly by `horus self status`) |
| `horus-engine` worktree | `/home/osiris/src/quantum-osiris/horus-engine` (`engine/ve3-intelligence-engine` @ `eba2f701d9cdcb02f9be8f08656659d8afdd7c50`) |
| Historical integration check | `5b051d8` is an ancestor of `main` (`643e588` merge); `horus-engine` has additional local commits (`c4770d9`, `d43243c`, `e1cc837`, `eba2f70`) preserved untouched in `/home/osiris/src/quantum-osiris/horus-engine` |
| Sibling repositories | Preserved untouched (`osiris-cli`, `dnalang-core`, `quantum-osiris-portfolio`, `quantum-ide` with pre-existing staged receipt moves) |

---

## 2. Preserved Raw Artifacts & Discrepancy Resolution

- **Restricted backup root:** `~/.horus/baselines/post-h7/raw/` (`chmod 700` dirs, `chmod 600` DB backup) holds an unmodified snapshot of `/tmp/horus_h6_h7_live/`.
- **Audited database copy:** `~/.horus/baselines/post-h7/horus_live_audited.db` applies S0.2 quarantine markers without mutating the preserved raw DB backup.

### Discrepancies Resolved Directly from Saved Outputs
1. **Qwen2.5-Coder Task 1 (`2/6` vs `3/6`):**  
   Direct pytest output after `task1_run2` (`rcpt_5561520f83f1469d`) shows `tests/test_parser.py` had **`2 failed, 1 passed` (`1/3`)**, sealed `test_parser_hidden.py` had **`2 failed, 1 passed` (`1/3`)**, and `tests/test_parser_regression.py` failed collection with `SyntaxError`. Thus actual score was **`2/6 = 0.3333`** (`eval_2b45792a52fe42`), matching the evaluation row. The prose artifact JSON generator mistakenly wrote `visible_passed: 2, hidden_passed: 1`.
2. **Evaluations `eval_2a2db8844af84e` & `eval_649159f6cec943`:**  
   - `eval_2a2db8844af84e` (`passed=True`, `score=1.0`, promoted `mem_4fddb1b64c634f`, `exp_ccbfeefc9a544a`) was recorded after `rev2` when `src/telemetry/parser.py` passed `3/3` visible + `3/3` hidden (`6/6`), while `tests/test_parser_regression.py` (`regtest2`) had `1 failed, 7 passed` (`7/8`, `pytest | tee` masked exit code 1).
   - `eval_649159f6cec943` (`passed=True`, `score=1.0`, promoted `mem_cc4d4f84efe144`, `xrec_0a1c557d6cf84d`) was recorded after `regtest5` when `tests/test_parser_regression.py` had `0` test functions collected (`49` bytes, `3/3` visible tests ran).
   - **Remediation:** Both rows are **quarantined** (preserving original rows in `horus_live_audited.db`, marking `provenance_quarantine` and `memory_entries.status='superseded'` so derived `mem_4fddb1b64c634f` and `mem_cc4d4f84efe144` are excluded from retrieval and dataset exports, while `mem_3d5f469d42ed43` and `mem_51cfc90a96e341` `failed_approaches` remain intact).
   - **Research implication:** Because Task 2 `Condition B` retrieved `mem_cc4d4f84efe144` and `mem_4fddb1b64c634f` prior to S0.2 quarantine, Task 2 telemetry must be treated as an initial `N=1` uncleaned pilot until replicated against a clean preregistered memory corpus in Sprint S5.

---

## 3. Host Capability Probe Summary (Node Beta, capture time)

- **Substrate:** WSL2 x86_64, `9.7 GiB` RAM, RTX 5070 Ti Laptop GPU (`12,227 MiB` VRAM, `1,791 MiB` used).
- **Sandbox (`bwrap`):** Kernel supports `bwrap --unshare-net --unshare-pid --die-with-parent` (`PID_NS_OK pid=2`, outbound TCP blocked with `Errno 101 Network is unreachable`).
- **Installed Ollama models (`0.40.21`):** 12 tags including `qwen3-8b-16k:latest` (`tools`), `qiskit-coder:14b` (`tools`), `qwen25c-7b-16k:latest` (fenced JSON tool fallback), and vision-capable `gemma3:4b` (`capabilities: vision`, `context length: 131072`).
- **Missing packages (to be addressed cleanly or scoped in S3):** `playwright`, `PIL`, `pyautogui`, `pywinauto`, `mss`, `fastapi`, `uvicorn`, `httpx`, `pydantic` are not yet installed in `/home/osiris/src/quantum-osiris/horus/.venv`; Playwright cached Chromium binary exists at `/home/osiris/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome`, and Windows host `powershell.exe` + `UIAutomationClient` + `System.Windows.Forms` (`2048x1280`) + Chrome/Edge binaries are available.
