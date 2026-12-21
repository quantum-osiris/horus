```yaml
sprint: AGILE-S1-S5-PLAN
date: 2026-12-20
baseline_commit: 5b850977a11ace3d42d723096d8fe4cde198370a
branch: feat/agile-research-integrity-20261220
status: active
roadmap_schema: horus.agile.roadmap.v1
triage_schema: horus.agile.triage.v1
triage_lock_sha256: d6ffa7968f44c9e7d9661ad8ad0313397a12779f3f0da7be1ad0ffdbc3d56586
verification:
  agile_plan_check: "python3 -I AGILE/plan.py check -> PASS 14 cards, 5 sprints, acyclic dependencies and pinned DNA policy"
  agile_plan_tests: "python3 -I -B AGILE/tests/test_plan.py -> 18 passed (Beta x86_64 0.078s; Alpha aarch64 0.064s)"
  dna_triage_verify: "python3 -I -B AGILE/check_dna.py <dnalang-core@4069d44> -> PASS 256/256 reference evaluations"
  product_witness_baseline: "python3 -I -B AGILE/witness.py -> 5 tests, 2 controls passed, 4 expected baseline failures exposing HA-01 and HA-02"
  beta_pytest_full: ".venv/bin/python -m pytest -q -p no:cacheprovider --ignore=tests/test_s3_browser_desktop.py -> rc=0 (964 collected: 963 passed, 1 skipped)"
  beta_live_aer_ha06: "horus run '/simulate bell 1000 7' + '/experiments rerun exp_20261220100445_2976c7' -> exp_20261220100447_31956e REPRODUCED (11:511, 00:489 in bwrap_isolated)"
  marrakesh_archive_check: "python3 -I AGILE/Backlog/horus_evidence_check.py --osiris-cli ../osiris-cli -> 499,712 circuit shots (244x2048) & 3 Ramsey cohorts exact match"
  alpha_fold8_pytest: "~/.venvs/horus-alpha/bin/python -m pytest -v tests/test_research_integrity.py tests/test_research_workbench.py tests/test_scope_paths.py tests/test_stale_write_guard.py -> 32 passed, 1 skipped in 0.58s (Android 17 aarch64 Python 3.14.10)"
next_action: "python3 -I AGILE/plan.py brief HA-01"
```

# HORUS — Evidence-Governed Agile Sprint Execution Plan (Sprints 1–5)

**Date:** 2026-12-20 · **Organization:** Agile Defense Systems LLC · **Product Owner:** Devin Phillip Davis
**Canonical Product:** `/home/osiris/src/quantum-osiris/horus` (`horus 0.1.0`)
**Machine-Readable Backlog:** `AGILE/Backlog/roadmap.json` (`14` stories, `HA-01`–`HA-14`)
**Advisory Policy Organism:** `AGILE/triage.dna` (`lang dna 0.5;`, locked at `AGILE/triage.lock.json`, `256/256` states verified)

---

## 1. Operational Baseline & Workspace Reconciliation (2026-12-20)

### 1.1 Dual-Substrate Runtime Status
- **Node Beta (`x86_64` WSL2 Ubuntu-D):**
  - Canonical checkout `/home/osiris/src/quantum-osiris/horus` (1 worktree); `~/.local/bin/horus` -> `.venv/bin/horus` -> `src/horus`.
  - Services active (`systemctl --user`): `horus.service` (`127.0.0.1:8775`), `horus-link.service` (`127.0.0.1:8777` TLS+token phone link), `horus-ide.service` (`127.0.0.1:3000` Quantum Agent Lab).
  - Sandbox & inference: `bwrap` net+pid isolation verified; Ollama reachable (`22` local models, `0` cloud fallbacks); `7` coding engines `AVAILABLE` (`native_horus`, `antigravity`, `aider`, `opencode`, `vibe`, `pi`, `codex`).
  - Research toolchain: DNA-Lang `0.4.0` + `qiskit-aer 0.18.4` in `~/.venvs/osiris` (Python `3.14.4`), running inside `bwrap_isolated`.
- **Node Alpha (`SM-F971U1` Galaxy Z Fold 8, Android 17 `aarch64`, USB `RFGLA2L296N`):**
  - `~/.local/bin/osiris-adb` updated (backup at `~/.osiris/state/osiris-adb.bak-20261220`) so `tcp:8776->tcp:8777` (`horus-link.service`) is preserved alongside `18022->8022` (Termux `sshd`), `8080->8080` (Edge Bridge), `8790->8790` (`osiris.cli-worker.v1`), and `8788->8788` (`scrubbed_blocked: 0`, `unauthorized_tunnels: 0`).
  - Dedicated WSL->Termux Ed25519 SSH (`ssh node-alpha` on `127.0.0.1:18022`) active; bidirectional probes from Fold 8 verified `https://127.0.0.1:8776` (TLS handshake + fail-closed `401`) and `http://127.0.0.1:8790/health` (`200 ONLINE`).
  - Termux `~/horus` synced to commit parity with Beta (`chat.md` preserved) and `~/src/osiris-cli` fast-forwarded to `origin/main` (`283b51ad`).

### 1.2 Patch & Uncommitted Cross-Repo Intake Matrix

| Artifact / Working Tree | Repo | Verified Disposition | Next Engineering Step |
|---|---|---|---|
| `AGILE/HORUS_AGILE.zip` + `AGILE/adoption.patch` | `horus` | **APPLIED & VERIFIED** (`18/18` plan tests, `256/256` DNA lock, CI step added) | Active planning baseline (`AGILE/plan.py next` -> `HA-01`) |
| `AGILE/Backlog/HORUS_Research_Integrity.patch` | `horus` | **APPLIED & VERIFIED** (`HA-06` code + `6/6` unit tests + live Aer Bell replay) | Bind formal `HA-06` receipt after `HA-01` lands |
| `HORUS_procedure_diagnostics.patch` & `HORUS_write_accounting_tests.patch` | `horus` | **ALREADY PRESENT** (`git apply --reverse --check` -> `rc=0`, landed in PR #38) | Do not re-apply; keep archived in `AGILE/Backlog/` |
| Pre-existing dirty `CLAUDE.md`, `README.md`, root drafts | `horus` | **PRESERVED UNTOUCHED** | Reconcile into `docs/` on operator review (`TASKS.md` open item) |
| Phase B/C dirty tree (`optional_deps.py`, `pennylane.py`, `compositional_verify.py`) | `dnalang-core` | **PRESERVED UNTOUCHED** on local `main` (`f9cf3ba`, 1 PR behind `origin/main` `4069d44`) | Branch off `4069d44`, carry edits forward cleanly under `HA-07` / `W2` |
| `feat/horus-local-sessions` (`38c2a64`, 11 dirty files) | `quantum-ide` | **PRESERVED UNTOUCHED** (draft PR #70 + workbench staging edits) | Reconcile & test under `HA-08` (incl. `ibm-ionq.ts:16` legacy host fix) |
| `feat/keyboard-typing-ai-20261220` (`414f5c3`, 1 dirty doc) | `osiris-android` | **PRESERVED UNTOUCHED** (226 JVM + 6 Fold IME E2E tests verified 2026-12-20) | Carry into `HA-10` (UID/network boundary + manual ISIS voice mic check) |
| Phase A/B dirty tree (`providers/__init__.py`, `models_cli.py`, `osiris_rqc_framework.py`, `corpus_provenance.py`, CN-01 receipt) | `osiris-cli` | **PRESERVED UNTOUCHED** on local `main` (`d48ca89d`, 16 commits behind `origin/main` `283b51ad`) | Move onto feature branch off `283b51ad` under `HA-11` / `W1` |

---

## 2. Sprint 1–5 Execution Roadmap (`HA-01`–`HA-14`)

Cadence: 5-day review intervals, dependency-ordered (never start a story before its `depends` reach `RECORDED`), single active writer per project, maximum 2 corrective retries per candidate before stopping on a repeated failure signature.

### Sprint 1 — Reliable Task Identity (`P0`, `horus`)
**Increment Exit Demo:** Mutate a verified requirement, retransmit an identical request without/with a changed payload, and simulate an expired worker completing late after cancellation; old receipts remain bound only to old requirement text, zero duplicate queue rows or late overwrites occur.

| ID | Title & Scope | Current Baseline Evidence | Acceptance (`R1`–`R3`) & Exit Gate |
|---|---|---|---|
| **HA-01** | **Freeze requirement evidence**<br>`src/horus/quality/service.py`, `src/horus/db.py`, `tests/test_eqd_quality_directorate.py`, `tests/test_agile_requirements.py` | **OPEN (Reproduced):** `AGILE/witness.py` (`test_HA01_changed_requirement_cannot_inherit_verification`) fails because editing `R1` behavior or `mandatory` keeps `('verified', 'synthetic-A')`. | Unchanged `R1` keeps receipt; changed text/mandatory flag or removed req creates pending revision or conflict while preserving receipt history; stale reviewer & interrupted multi-row rebind fail closed atomically. |
| **HA-02** | **Deduplicate accepted work** *(needs HA-01)*<br>`src/horus/projects/{service,cli}.py`, `src/horus/sessions.py`, `src/horus/db.py`, `tests/test_agile_admission.py` | **OPEN (Reproduced):** `AGILE/witness.py` exposes 2 failures: missing intent key creates 2 rows; changed objective under same `dedup_key` silently returns original row. | Durable operation key binds decision, target, objective, requirement revision, budget, and destination; concurrent retries yield 1 row; changed payload under same key returns explicit conflict. |
| **HA-03** | **Fence interrupted writers** *(needs HA-02)*<br>`src/horus/projects/service.py`, `src/horus/db.py`, `src/horus/missions/authorization.py`, `tests/test_agile_recovery.py` | **OPEN (Source gap):** `projects/service.py` requeues expired leases, but completion updates need lease-generation + owner fencing. | Monotonic lease generation fences claims, renewals, writes, and completions; kill-after-write + late expired worker + in-flight cancellation produce zero extra writes in multi-process controllable-clock tests. |

### Sprint 2 — A Verified Interrupted Repair (`P0`, `horus`)
**Increment Exit Demo:** Execute a fresh held-out two-module repair via installed `horus` on local Ollama, interrupt after write 1, preserve an intervening neighboring user edit, resume to completion with a failing-on-original / passing-on-candidate regression test, and verify mission + mandatory `bwrap` enforcement across all 4 entry routes.

| ID | Title & Scope | Current Baseline Evidence | Acceptance (`R1`–`R3`) & Exit Gate |
|---|---|---|---|
| **HA-04** | **Carry mission scope through every worker** *(needs HA-02, HA-03)*<br>`src/horus/tui/runtime.py`, `sessions.py`, `projects/service.py`, `quality/orchestrator.py`, `missions/`, `configuration/` | **OPEN (Traced):** `tui/runtime.py` chat-worker (`L1109`) and procedure (`L1209`) omit `mission_id`/`mission_store`; mission commands need mandatory `bwrap` (no host fallback); opt-in desktop/gap tools bypass `#35`; Vibe alias import bug (`#34`). | Bind settings digest, workspace, exact files, acceptance set, model digest, competency, and budget before tool 1 and every retry across chat, procedure, scheduler, and retry; Discuss mode refuses all writes/dispatch; denials debit zero budget. |
| **HA-05** | **Recover a real two-file repair** *(needs HA-04)*<br>`src/horus/quality/`, `projects/service.py`, `sessions.py`, `tui/`, `tests/test_agile_continuity.py` | **PARTIAL:** Single-run coupon task passed (`31s` on `qwen25c-7b-16k`), while native `qwen25c-7b` skipped README lines on a multi-requirement task. | Fresh unseen two-module fixture + neighboring user edit + outside sealed tests; interrupt after write 1, resume in fresh process, prove `baseline_rc=1` (assertion) / `repaired_rc=0`, compare `--engine aider` / `opencode` where appropriate. |
| **HA-06** | **Reject invalid experiment evidence** *(needs HA-01)*<br>`src/horus/research/{experiments,toolchain}.py`, `tests/test_research_{workbench,integrity}.py` | **CODE & LIVE AER VERIFIED (2026-12-20):** `HORUS_Research_Integrity.patch` applied; `6/6` new unit tests + `test_research_workbench.py` pass on Beta & Fold 8; live Aer Bell `1000`-shot replay verified (`exp_20261220100445_2976c7` -> `exp_20261220100447_31956e`). | Code, unit regressions, and live `bwrap_isolated` Qiskit-Aer pass are complete; record formal task/receipt linkage once `HA-01` lands. |

### Sprint 3 — One Record Across Clients (`P1`, `dnalang-core` · `quantum-ide` · `horus` · `osiris-android`)
**Increment Exit Demo:** Compile the 5 `dna::}{::lang` portability fixtures with explicit provenance, interrupt a Beta task after 1 write, inspect and resume once from Fold 8 over USB/TLS (`8776->8777`), open the redacted export in local Quantum Agent Lab (`127.0.0.1:3000`), and verify NEXUS/ISIS input isolation on Fold 8.

| ID | Title & Scope | Current Baseline Evidence | Acceptance (`R1`–`R3`) & Exit Gate |
|---|---|---|---|
| **HA-07** | **Preserve one circuit across tools** *(needs HA-06)*<br>`dnalang-core`: `examples/`, `docs/grammar/`, `dnalang/{lower,qc_ir}.py`, `tests/test_agile_portability.py` | **IN PROGRESS (Dirty tree):** `origin/main` is at `4069d44` (S0–S3b landed); local checkout at `f9cf3ba` has uncommitted `optional_deps.py`, `pennylane.py`, `compositional_verify.py`; Lab TS parser rejects `meta` and `lang dna 0.5;`. | Rebase/branch cleanly on `4069d44`; freeze source, grammar (`0.4` default / `0.5` strict), IR, QASM digests, bit-ordering (`X@q0` -> `01`, `X@q1` -> `10`), and barrier disclosures across all 5 fixtures. |
| **HA-08** | **Review local evidence in the Lab** *(needs HA-05, HA-07)*<br>`quantum-ide`: `app/horus/`, `components/horus/`, `lib/horus/`, `lib/quantum/`, `tests/` | **IN PROGRESS (Branch `feat/horus-local-sessions` @ `38c2a64`):** Live local session Playwright spec passes (`33.7s`); review workspace hashes canonical JSON vs HORUS raw file bytes; `ibm-ionq.ts:16` uses retired IBM URL. | Expose both `file_sha256` and `canonical_export_sha256`; import `horus.experiment.v1` without mislabeling Aer as TS statevector; reject duplicate keys/tampered counts; hosted Lab never calls laptop loopback. |
| **HA-09** | **Resume on the Fold without losing edits** *(needs HA-05)*<br>`horus`: `android/`, `src/horus/link/`, `src/horus/sessions.py`, `tests/test_agile_mobile.py` | **TRANSPORT READY (2026-12-20):** `horus-link.service` + `org.horus.app` (`0.1.0`) paired over USB `8776->8777`; `osiris-adb` scrub conflict fixed; Fold 8 `~/horus` synced. Unplug/restart E2E task drill still `NOT_RUN`. | Unplug USB after write 1, reject unpinned peer, reconnect twice, verify offline draft never auto-dispatches, resume assignment once on Fold 8 and match final Beta independent receipt. |
| **HA-10** | **Protect NEXUS and ISIS input** *(needs HA-09)*<br>`osiris-android`: `app/src/`, `app/build.gradle.kts`, `docs/` | **PARTIAL (`feat/keyboard-typing-ai-20261220` @ `414f5c3`):** 226 JVM + 6 Fold IME E2E tests pass (ask-first Replace, password Zero-Telemetry badge). App manifest still holds `INTERNET`; voice mic tap `NOT_RUN`. | Verify merged APK permissions/UID boundary, both Fold 8 open/closed postures, password/payment/incognito zero-leakage, offline typing when broker/model absent, and attended ISIS voice preview. |

### Sprint 4 — Evidence, Archive Replay & Controlled Learning (`P1`, `osiris-cli` · `horus` · `quantumosiris-site`)
**Increment Exit Demo:** Reconstruct the archived `ibm_marrakesh` CN-01 null result (`499,712` circuit shots) from raw payloads on a clean branch, run the first counterbalanced paired HORUS efficacy study (`B5`), and generate a local `quantumosiris-site` preview with traced denominators and errata.

| ID | Title & Scope | Current Baseline Evidence | Acceptance (`R1`–`R3`) & Exit Gate |
|---|---|---|---|
| **HA-11** | **Replay an archived null result (`W1`/`B1`)** *(needs HA-06)*<br>`osiris-cli`: `phase3/`, `osiris_cli/corpus_provenance.py`, `tests/test_agile_archive.py` | **VERIFIED IN ISOLATION / DIRTY ON `main`:** `horus_evidence_check.py --osiris-cli` verified all `244 x 2,048 = 499,712` circuit shots and 3 Ramsey cohorts (`31,418/40,960`, `33,383/40,960`, `74,010/102,400` at `16.384 us`); Vibe's Phase A/B fixes sit uncommitted on `main` behind `origin/main` by 16 commits. | Port Phase A/B fixes (`providers/__init__.py` lazy import, real Aer `quantum simulate`, fail-closed `osiris_rqc_framework.py`, `corpus_provenance.py` `17` verified / `33` missing-sidecar quarantine) onto a clean branch off `283b51ad`; keep locked CN-01 primary and A-3 exploratory. |
| **HA-12** | **Qualify the method on fresh tasks (`B5`)** *(needs HA-05, HA-08)*<br>`horus`: `src/horus/{experiments,thoth,workforce,benchmarks}/`, `tests/test_agile_transfer.py` | **BASELINE NULL RETAINED:** Earlier 6-task smoke (`0/6` vs `1/6` char-matched control) had prompt-length confounding; Lab `horus.component-review.v1` screen (`10/10` tests) requires `>=50` matched pairs, sign-test `p < 0.05`. | Preregister task families, pinned model digest, tokenizer-matched neutral control, verified retrieval, and retrieval-miss logging; run feasibility pilot separate from `>=50`-pair locked study; fixture runs earn zero credentials. |
| **HA-13** | **Prepare a correction-aware public record** *(needs HA-08, HA-11)*<br>`quantumosiris-site`: `public/`, `data/`, `scripts/` | **READY BASELINE (`8fa85dd`):** PR #4 merged and live; aggregate shot counts across repo manifests still disagree (`251,904` / `499,712` / `3,392,904`) unless scoped per dataset. | Build local preview (`verify_site.py: SITE_VERIFIED`) separating `CLASSICAL_SIMULATION`, `ARCHIVED_HARDWARE`, and model studies, citing per-dataset shot denominators and preserving errata. Stop at local preview (no deploy without operator yes). |

### Sprint 5 — Local Release Rehearsal & Retirement (`P2`, `horus`)
**Increment Exit Demo:** Restore an offline backup into an isolated target, run the full Alpha -> Beta -> Lab -> local site preview journey without copying chat transcripts, and verify clean rollback.

| ID | Title & Scope | Current Baseline Evidence | Acceptance (`R1`–`R3`) & Exit Gate |
|---|---|---|---|
| **HA-14** | **Rehearse recovery and retirement** *(needs HA-08, HA-10..HA-13)*<br>`horus`: `docs/sprints/`, `tests/test_agile_release.py`, `src/horus/service.py`, `AGILE/` | **PRECONDITIONS:** Consolidation (`1` repo, `1` runtime) and dual-node bundle sync complete; Windows restart / physical USB unplug resilience and isolated DB restore drill remain `NOT_RUN`. | Rehearse full snapshot restore, stale client, missing model, incompatible export, and disconnected Fold 8 fallback; resolve `pyopenssl 25.3.0` vs `cryptography 51.0.1` constraint in `.venv`; sign off local rehearsal report and exception ledger. |

---

## 3. Parallel Zero-Spend Scientific & Provider Tracks (`W1`–`W5`, `B1`–`B6`)

Ordered strictly so local zero-spend tracks complete before any external cloud or hardware gate:
1. **`W1` / `B1` (Zero-spend, Sprint 4 / `HA-11`):** Forensic re-derivation of archived IBM corpus (`CN-01` Marrakesh `499,712` shots verified; extend to `QEC-001` `dbtl2vb2kf8s73c9a0d0` and `corpus_provenance.py`).
2. **`W2` / `B2` (Zero-spend, after `HA-07`):** Direct `qc_ir.Circuit` -> PennyLane `default.qubit` vs Qiskit Aer (`~/.venvs/osiris`) differential conformance across the 5 grammar fixtures + rotations (`TVD` within shot-noise bound; fail closed on unsupported ops).
3. **`W3` (Zero-spend, local):** Small Hamiltonian variational check comparing parameter-shift gradients against finite differences and exact diagonalization.
4. **`B3` / `B4` (Zero-spend, mocked SDKs):** Unified HORUS provider contract (`validate`, `estimate`, `submit`, `status`, `result`, `cancel`) proving `0` network calls on missing/expired/reused/mismatched single-use tokens or budget overrun.
5. **`W4` / `B6` (BlueQubit cloud sim — GATED):** Blocked until `BLUEQUBIT_API_TOKEN` rotation and explicit per-run cost estimate approval (`bluequbit 0.20.0b1` read-only auth verified `1` historical `$0.00` CPU job `x3sll1B4BjgjAEdh`).
6. **`W5` (IBM Heron r2 physical QPU — HARD-BLOCKED):** Blocked on IBM Quantum account reopening (`HTTP 401` code `1219` / Nov 22 account closure), credential rotation, and single-use `JobCard` target/shots/budget authorization.

---

## 4. Operator Decisions Required (Exception-Only Gates)

Routine local engineering (`HA-01` -> `HA-05`, `HA-07` -> `HA-13` local candidates) requires **no further prompts** and proceeds automatically. Operator input is needed only for these external or policy choices:

1. **Publish / Merge Completed Local Branches:**
   - `horus`: PR #43 (`feat/link-usb-autostart-20261220` @ `5b85097`, CI green) and this branch (`feat/agile-research-integrity-20261220`, local + synced to Fold 8).
   - `osiris-android`: `feat/keyboard-typing-ai-20261220` (`414f5c3`).
   - `quantum-ide`: Draft PR #70 (`feat/horus-local-sessions` @ `38c2a64`).
2. **`dna::}{::lang` Language Rulings (`HA-07`):**
   - Grammar ambiguities `A1`–`A3` (duplicate `meta`, duplicate block keys, duplicate `fitness`): reject as hard errors in `0.5` now (while keeping `0.4` legacy compatibility), or warn for one release first?
   - `dnalang/seq_ops.py`: fold into main grammar, keep as standalone module, or retire?
3. **CN-01 Marrakesh Governance Ruling (`HA-11`):**
   - Confirm locked preregistration (`correlated_noise_01_live_analysis.json`, train slots `0..3`, held-out transfer null `p = 0.8214`) as **Primary** and unpublished `CN01-A3` (`train_slots = [1,2,4,7]`, `H0` selected) as **Exploratory Sensitivity Analysis** across all reports and site copy.
4. **Credential Rotation & External Provider Policy (`W4`/`W5`):**
   - Rotate `BLUEQUBIT_API_TOKEN` and clean `.env.local` typo duplicates (`VEWCEL_API_TOKEN`, `SUPABASE_ACCCESS_TOKEN`) before any `W4` cloud simulation; keep `W5` IBM QPU submissions on hold unless/until the IBM Quantum account is reopened.
