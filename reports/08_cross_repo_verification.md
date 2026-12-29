# Sprint 08 cross-repository verification

29 December 2026 · Linux x86-64 · Local tests and simulated circuits only

| Component | Source checked |
| --- | --- |
| HORUS | [212a6d2](https://github.com/quantum-osiris/horus/commit/212a6d2e8ce0e5c3cd2bdae6c86e2f6f0dca92fb) with [registry test e726a2e](https://github.com/quantum-osiris/horus/commit/e726a2e03bb06004c13f131a430a29320326a0f3) and [terminal readiness test b9b73de](https://github.com/quantum-osiris/horus/commit/b9b73deb949900afdba3a1850c78493995a8c28f) on the [reconciled baseline](08_baseline_reconciliation.md) |
| Quantum Agent Lab | [2cf4972](https://github.com/quantum-osiris/quantum-ide/commit/2cf4972567c57d5341371b1c4c502688ed657965) on main at `9d2f07d` |
| OSIRIS API | Exact v1.9.0 contract from `osiris-cli` at `201619de` |
| Research replay | `dnalang-core` at `a0095c2a076d1cb96ca5f3ed07b7f7087936f824`, data only |

The integration check used a production build on loopback and a temporary Git fixture. The reviewer separately checked mutation protection and request identity. Full suites and focused reruns overlap. Do not sum their totals.

## Cross-repository behavior

**Passed.** From HORUS, `python -I -B scripts/check_qal_sessions.py ../quantum-ide` started the two local services with temporary state and no provider configuration. QAL listed sessions, created one and read it back. A cross-origin write returned 403. A saved conversation sent through the proxy produced a built-in, read-only reply. The file named by the simulated assistant remained unchanged. The event stream excluded that assistant instruction. The same request was idempotent and changed content under the same ID returned 409. No response exposed the server token. The check stopped both services and removed its fixture.

## HORUS

A disposable Python 3.12.14 environment outside the checkout used `python -m pip install -e '.[full]'` and pytest 9.2.0. The isolated runner verified Node 24.22.3 and the Bubblewrap PID and network isolation probe. It used temporary home and state directories. The Windows Notepad test is excluded by the Linux runner.

| Command from HORUS | Outcome |
| --- | --- |
| `python3 -I -B AGILE/plan.py check` | Passed, 14 cards and five planning sprints. This checks planning invariants only. |
| `python3 -I -B AGILE/tests/test_plan.py` | 18 passed |
| `python -I -B scripts/test_isolated.py tests/test_devlog.py tests/test_sessions.py tests/test_service_recovery.py` | 49 passed on the completed devlog changes |
| `python -I -B scripts/test_isolated.py tests/test_devlog.py tests/test_engine.py tests/test_proposals.py tests/test_config_security.py tests/test_config_integration.py tests/test_mission_enforcement_transaction.py tests/test_cfg_mission_regression.py tests/test_session_assignments.py tests/test_console_answers.py tests/test_home_console.py tests/test_chat_resume_effects.py tests/tui/test_workspace_app.py` | 197 passed on the final commit, covering transcript review, shell and transaction checks, proposals, assignment handling and both console front ends |
| `python -I -B scripts/test_isolated.py` | Initial run had two failures. See the final rerun below. |
| `HORUS_ANDROID_RECORDS=/tmp/s8/records python -m pytest -q -o addopts= tests/test_android_dnalang_records.py` | 6 passed against freshly emitted adapter records |
| `git diff --check 3d967df..b9b73de` | Passed |

### Python regression results

The first full run started during development. Of 2,204 cases, 2,186 passed, 16 were skipped and two failed. There were also 45 passing subtests. The first failure was the 60-second timeout of the isolated Section 15 CLI test during concurrent builds. It passed in 31.18 seconds on an isolated retry with the original limit.

The other failure reproduced without concurrent builds. A command count of 46 predated the local `/gateway` added by [dd2de17](https://github.com/quantum-osiris/horus/commit/dd2de17e14f4061cdfaf170b4ed561f6784a83d5). The [test-only correction](https://github.com/quantum-osiris/horus/commit/e726a2e03bb06004c13f131a430a29320326a0f3) requires all original names, one gateway, no duplicates and no gateway in the fixed-provider QAL registry. No runtime command or permission changed. All 46 related cases passed.

```bash
python -I -B scripts/test_isolated.py tests/test_challenger_adversarial.py::test_horus_cli_works_from_isolated_dir_without_upstream
python -I -B scripts/test_isolated.py tests/test_team_orchestration.py tests/tui/test_tui_protocol_security_and_commands.py tests/tui/test_qal_terminal.py tests/test_settings.py tests/test_shared_research_contracts.py tests/test_stale_write_guard.py
python -I -B scripts/test_isolated.py --collect-only
```

The completed checkout collected 2,215 distinct cases in 153 files. The final verification split the collected files into four consecutive groups, each with its own temporary home. The test path list in each command ran from the first to the last file inclusive in pytest collection order. Each group ran `python -I -B scripts/test_isolated.py --junitxml=/tmp/s8/finalN.xml <file list>`. An interrupted attempt produced no results and was restarted.

| Group | First file | Last file | Files | Passed | Failed | Skipped |
| --- | --- | --- | ---: | ---: | ---: | ---: |
| 1 | `tests/integration/pty/test_pty_e2e.py` | `tests/test_devlog.py` | 44 | 581 | 0 | 15 |
| 2 | `tests/test_e2e_section15.py` | `tests/test_neon_gateway.py` | 34 | 480 | 0 | 0 |
| 3 | `tests/test_p0_planning_approval_memory_regressions.py` | `tests/test_s5_thoth_remediation_and_memory.py` | 25 | 402 | 0 | 1 |
| 4 | `tests/test_s6_hardening_and_self_upgrade.py` | `tests/tui/test_workspace_on_screen.py` | 50 | 734 | 2 | 0 |

The group manifests matched the complete collected path list without overlap. The JUnit files showed **2,197 passes, two failures and 16 skips** in the four-group run. The previous CLI timeout passed in 33 seconds with the 60-second deadline intact. The updated registry check passed too.

Both failures were in `tests/tui/test_terminal_restore.py` on the workspace console. Before sending Ctrl-C or SIGTERM the test treated silence after initial output as evidence of readiness. A delayed pseudo-terminal reproduced this premature return. [The test now waits for raw mode](https://github.com/quantum-osiris/horus/commit/b9b73deb949900afdba3a1850c78493995a8c28f) within the same 15-second deadline. All original mode and shutdown assertions remain. Application code was unchanged.

The two terminal files passed 17 cases on an isolated retry before the correction and again afterward. Three concurrent runs of the four restoration cases then passed, 12 executions total. These repeated cases contribute only once to the coverage count.

```bash
python -I -B scripts/test_isolated.py --junitxml=/tmp/s8/restore.xml tests/tui/test_terminal_restore.py tests/tui/test_qal_terminal.py
python -I -B scripts/test_isolated.py --junitxml=/tmp/s8/fixrestore.xml tests/tui/test_terminal_restore.py tests/tui/test_qal_terminal.py
# Three concurrent invocations
python -I -B scripts/test_isolated.py tests/tui/test_terminal_restore.py
```

**Final coverage across runs — 2,204 distinct passes, 11 skipped, zero unresolved failures.** This combines the four groups with the post-fix terminal run and optional dependency checks below. Each rerun case matched an original JUnit class and test name. The complete suite was not rerun after the terminal test correction.

Five optional PDF, compiler and simulation cases were verified in a second environment using the sibling source at `3f89aa8`. The three files passed all **33 cases**, including PDF intake, real compiler lowering, a 200-shot simulated Bell circuit and a reproducible rerun. The environment used pypdf 7.4.2, Qiskit 2.6.3 and Aer 0.18.4.

```bash
mkdir -p /tmp/s8/circuit-source
git -C ../dnalang-core archive --format=tar 3f89aa8 | tar xf - -C /tmp/s8/circuit-source
python -m venv /tmp/s8/circuit-check
/tmp/s8/circuit-check/bin/python -m pip install -q -e '.[full,capture-pdf]' -e /tmp/s8/circuit-source
/tmp/s8/circuit-check/bin/python -I -B scripts/test_isolated.py --junitxml=/tmp/s8/extra2.xml tests/test_capture_cli.py tests/test_capture_handoff.py tests/test_research_workbench.py
```

The remaining Linux skips require the separately approved Antigravity SDK (10) or live Ollama streaming (1). Neither was enabled. The Windows desktop exclusion is outside the Linux total.

### Android

From `horus/android`, with JDK 17, Gradle 9.1.0 and a local SDK, both builds completed. Test counts came from Gradle XML. The first invocation reused the adapter task, so the second forced a fresh run to emit evidence. The IME contract module reported `NO-SOURCE`.

```bash
export HORUS_ANDROID_RECORDS=/tmp/s8/records
gradle --console=plain --max-workers=2 -Phorus.envFile=/dev/null :dnalang-adapter:test :app:testDebugUnitTest :app:assembleDebug
gradle --console=plain --max-workers=2 -Phorus.envFile=/dev/null :dnalang-adapter:test --rerun :keyboard:testDebugUnitTest :keyboard:assembleDebug :ime-contract:testDebugUnitTest
```

**393 passed**, comprising 337 app, 29 keyboard and 27 adapter cases, zero errors, failures or skips. Kotlin emitted warnings including nullable types and deprecated Android APIs. These were debug assemblies with no release credentials. There was no device installation, emulator qualification or APK publication.

## Quantum Agent Lab

Verification used Node 24.22.3, pnpm 10.34.9 and Python 3.12.14. The setup used `pnpm install --frozen-lockfile`, `python -m pip install --only-binary=:all: -r worker/requirements-signatures.txt` and `python -m pip install --only-binary=:all: jsonschema`. The installed cryptography and jsonschema versions were 50.0.0 and 4.26.0. No production credentials were required.

| Command from quantum-ide | Outcome |
| --- | --- |
| `pnpm build` | Passed twice, including after API copy changes |
| `pnpm exec tsc --noEmit` | Passed |
| `pnpm lint` | Passed with 170 warnings and zero errors |
| `bash scripts/check_brand_hygiene.sh` | Passed SYS-024 and brand checks |
| `pnpm test` | 1,105 passed, zero failures, one missing sibling fixture |
| `pnpm test:planner` | 27 passed after installing jsonschema for the two schema tests |
| `pnpm test:worker` | 12 conformance and provenance cases plus 18 BlueQubit cases passed |
| `python3 -B -m unittest tests/test_verify_osiris_pr.py tests/test_phase56_receipts.py` | 24 passed. The capsule gate reported no changed receipt or bundle artifacts. |
| `git diff --check 9d2f07d..2cf4972` | Passed |

### Failure accounting and independent replay

The initial `node scripts/run-tests.mjs` run had 1,099 passes, four failures and one skip. Two signature checks passed after installing the pinned worker dependency. A client-bundle scan ran against an incomplete concurrent build and passed after compilation. The remaining failure exposed an older API contract. The [consolidation report](08_qal_consolidation.md) records its correction and the two added tests.

The sibling `dnalang-core` checkout at `3f89aa8` lacked `research_library/prospective/manifest.json`. The available `horus/takeover-2026-12-21` revision supplied the exact pinned manifest with SHA-256 `8e4dd097ba9d365585c7df0ef209c42c5c588e2ed55d43e37eb42c5744f4cc7b`. Only regular research data files were extracted into a temporary sibling directory. The original checkouts remained in place. The temporary QAL export used `git checkout-index --all --prefix=/tmp/s8/replay/quantum-ide/` and `pnpm install --offline --frozen-lockfile`. The matching OSIRIS contract was supplied from its recorded revision. All four tests in `node scripts/run-tests.mjs tests/prospective-library.test.mjs` passed, including mutation rejection.

**Final replay — 1,106 passed, zero failures, zero skips.** The first lower-priority run (`nice -n 8 pnpm test`) overlapped browser testing. It reported 1,104 passes, a native sweep failure at the 20-second cutoff and one missing-build skip. After the production build completed, a normal-priority `pnpm test` in the same isolated export passed the complete set in 53.9 seconds. No timeout, receipt digest, compiler setting or assertion changed.

### Browser coverage

```bash
pnpm exec playwright install chromium --only-shell
pnpm start -H 127.0.0.1 -p 3105
# Second terminal
PLAYWRIGHT_BASE_URL=http://localhost:3105 OSIRIS_ARTIFACT_DIR=/tmp/s8/screens pnpm exec playwright test --workers=2 --output=/tmp/s8/browser-out
```

The first attempt used a numeric origin. The simulation endpoint returned 400 on that origin and 200 on the configured localhost origin. The run was stopped and restarted using the repository default. Calibration, dark-port and echo then passed with the original origin checks intact.

**137 of 139 distinct cases passed across configurations.** The default production run had 133 passes, five skips and one 60-second timeout in Frontier Discovery. The original 60-second limit and all assertions stayed in place. The isolated rerun, `PLAYWRIGHT_BASE_URL=http://localhost:3105 OSIRIS_ARTIFACT_DIR=/tmp/s8/screens pnpm exec playwright test tests/e2e/frontier-discovery.spec.ts --workers=1 --output=/tmp/s8/frontier-out`, passed in 26.3 seconds. The combined result does not establish that the full parallel run is free of timing sensitivity.

All three Neon-gated tests passed in the separate export with the following settings. They exercised anonymous redirects and mocked account, workspace and model APIs. No live Neon account or production persistence was tested.

```bash
export QAL_IDENTITY_BACKEND=neon
pnpm build
node node_modules/next/dist/bin/next start -H 127.0.0.1 -p 3106
# Second terminal with the same identity backend
PLAYWRIGHT_BASE_URL=http://localhost:3106 pnpm exec playwright test tests/e2e/neon-admin.spec.ts tests/e2e/neon-copilot.spec.ts --workers=1 --output=/tmp/s8/neon-out
```

Two `horus-live-sessions.spec.ts` cases remain skipped. These require a local model, restartable service and appropriate live session or repository fixtures. The disposable proxy check above covers the built-in review path only.

## Exclusions

No live QPU, cloud job, production deployment, database migration, real sign-in or physical device test was attempted. Simulation results confer no hardware or workforce qualification. Missing source inputs, test skips and device dependencies remain in the [closure record](08_sprint_closure.md).
