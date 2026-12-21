# Workspace layout and offline tests

- id: `20261207-workspace-and-tests`
- updated: 2026-12-07
- volatility: medium
- tags: `workspace`, `tests`
- related: `20261207-repo-state`, `20261207-open-defects`, `20261207-skill-roots-and-sync`, `20261207-governance-authority`, `20261207-lessons-learned`
- sources: workspace-root AGENTS.md and osiris-cli AGENTS.md v6.0.0 (operator-supplied, 2026-12-07); DEV-ENVIRONMENT-AND-ROADMAP v0.6-v0.8
- summary: What each top-level folder of the quantum-osiris workspace is, the exact offline test commands per repo, and the test-isolation rules to keep true.

The live `~/src/quantum-osiris/AGENTS.md` and each repo's `GEMINI.md` and
`AGENTS.md` win over this note. Re-check `pyproject.toml` or `package.json`
before you depend on a version below.

## Layout

- The root `~/src/quantum-osiris` (WSL2, user `osiris`) is not a git repo. Each
  top-level folder is its own checkout with its own tests; 20 git repos sit
  under it. VERIFIED (v0.6 E3, A01).
- Gate-0 `GEMINI.md` copies (byte-identical): `bridge/`, `osiris-governance/`,
  `dnalang-core/`, `organism_sim/`, `osiris-cli/`. From the root AGENTS.md.

| Path | Stack | Notes |
|---|---|---|
| `osiris-cli/` | Python >=3.9 (CI runs 3.9-3.12); qiskit, pytket, rfc8785>=0.1.4, bluequbit==0.19.1b1, cryptography | L0-L8 contracts in `osiris-cli/AGENTS.md`. `osiris_cli/claims.py` (SYS-024), `payload_gate.py` (SYS-025), `osiris_cli/living.py` (SYS-026). |
| `osiris-cli-echo/` | same | Staging worktree of osiris-cli (`experiments/echo_fez_confirmatory/`). Never edit both copies for one change. |
| `osiris-governance/` | Python >=3.10; rfc8785, cryptography | `CapabilityGovernor`, `ReplayAdapter`, `alpha_beta_sync.py`; `docs/OSIRIS_DEVELOPER_COPILOT_GUIDELINES.md`. `archive/replay-core-2026-09/` is frozen. |
| `dnalang-core/` | Python >=3.10; qiskit>=1.3, rfc8785>=0.1.4 | `dnalang/` DSL (organism, gene, genome), `lcid.py`, `quarantine.py`, `ledger.py`, `action_dsl`, `examples/*.dna` |
| `organism_sim/` | Python >=3.10; NumPy, dnalang>=0.2.0 | Preregistered scorecards in `results/` |
| `bridge/` | Python >=3.9; qiskit-aer | Joins the organism_sim controller with dnalang-core DD search; `schemas/`, `results/` |
| `osiris-qec/` | Python >=3.11; pytket>=2.18, rfc8785==0.1.4, bluequbit==0.19.1b1 | [[16,2,4]] Wen-plaquette compiler. ISA SHA-256 locks are frozen. |
| `quantinuum-qccd-showcase/` | Python >=3.10; pytket, qnexus, guppy, selene-sim | Zero-credential offline showcase |
| `intersect-multi-experiment-workflow/` | Python >=3.10, `src/` layout | `SHA256SUMS.txt` is frozen |
| `quantum-ide/` | Next.js 16 and TypeScript (pnpm@10.34.9 via corepack) + Python worker | Quantum Agent Lab, served at `https://www.quantumagentlab.com` |
| `quantum-osiris-portfolio/` | Next.js 16 (pnpm@12.3.4) | quantumosiris.com app |
| `quantumosiris-site/` | Static site | Deployed to quantumosiris.com |
| `osiris-edge-bridge/` | Kotlin, Android, Gradle | Loopback server on Alpha 127.0.0.1:8080. `build_apk.ps1` holds the signing pin. |
| `osiris-android/`, `android/osiris-android/` | Kotlin, Android, Gradle | Two separate projects. NEXUS IME v2 lives in `osiris-android/`. Confirm which one the task targets. |
| `osiris-mobile-termux/` | Python for Termux | Termux bootstrap and on-device services |
| `maf-bridge/` (or the root) | Python >=3.9, stdlib only | OSIRIS x Microsoft Agent Framework Phase 0 prototype |
| `osiris-research-archive/`, `osiris-node-alpha-snapshot/` | Archives | Read-only. `osiris-node-alpha-snapshot/repos/*` are stale copies. |
| `GAP_REPORT.md` | Audit | ACC-01 to ACC-06 matrix against the OSIRIS v6.3.0 spec |

## Offline test commands

From the root AGENTS.md (section 4), one repo at a time. Suites are expected to
pass with no network, no Ollama and no QPU credentials.

```bash
(cd osiris-cli && pytest -o cache_dir=/tmp/osiris_pytest_cache -q tests/)
(cd osiris-governance && pytest -q)
(cd dnalang-core && pytest -q)
(cd organism_sim && pytest -q)
(cd bridge && pytest -q tests/)
(cd osiris-qec && pytest -q)                    # pytest.ini: testpaths=tests, pythonpath=.
(cd quantinuum-qccd-showcase && pytest -q)
(cd intersect-multi-experiment-workflow && pytest -q)   # pythonpath=src

# quantum-ide: custom runner plus Python unittest, not vitest or jest
(cd quantum-ide && corepack pnpm test)          # node scripts/run-tests.mjs
(cd quantum-ide && corepack pnpm test:planner)  # python3 -B -m unittest discover -s osiris/tests
(cd quantum-ide && corepack pnpm test:worker)   # worker conformance and receipt provenance
(cd quantum-ide && corepack pnpm lint && corepack pnpm exec tsc --noEmit)

(cd quantum-osiris-portfolio && pnpm test && pnpm typecheck)
(cd osiris-edge-bridge && tools/test_jvm.sh && tools/compile_check.sh)   # desktop JVM, no device

# maf-bridge Phase 0 (stdlib, offline), from its folder
python -m pytest -q
python osiris_maf_bridge.py example-plan.json
```

### osiris-cli verification protocol (osiris-cli AGENTS.md section 6)

Run all four from `osiris-cli/` and report exact exit codes and counts:

```bash
python3 scripts/bootstrap_osiris_agents.py --verify-only
python3 -m py_compile osiris_cli/*.py osiris_cli/providers/*.py
pytest -o cache_dir=/tmp/osiris_pytest_cache -q tests/
git diff --check; git status --short
```

Definition of done there: new and changed tests pass offline on `aarch64` and
`x86_64`; `verify_chain` and `verify_chain_tail` pass on old and new ledger
entries; 0 stub functions (`payload_gate.py`), 0 orphan runs, 0 phantom
citations or unbacked metrics marked `distill_eligible`.

Before every handover, inside the repo you changed: `git diff --check` and
`git status --short`.

## Test isolation to keep true

- `osiris-cli/tests/conftest.py` points `OLLAMA_HOST` at `http://127.0.0.1:9`
  and sets `OSIRIS_GEMMA_MOCK=1` unless `OSIRIS_TEST_LIVE_OLLAMA=1`. It also
  sends `OSIRIS_ENCLAVE_DIR`, `OSIRIS_EXEC_JOURNAL` and
  `OSIRIS_EXEC_ARTIFACTS_DIR` to throwaway temp dirs. Do not set
  `OSIRIS_TEST_LIVE_OLLAMA=1` without approval.
- Sibling packages are found at run time
  (`osiris_cli/probes.py:resolve_sibling_repo`,
  `genome_ledger.ledger_src_candidates()`), never through hard-coded paths.
- External HTTP calls use injected fetch implementations with short timeouts
  (the Research Radar uses `AbortSignal.timeout(8000)`), so conformance tests
  never need a network. Do not add network access to pass a test.
- Use `python3 -B` (or `PYTHONDONTWRITEBYTECODE=1`) so test runs leave no
  `__pycache__` in the tree.
- A targeted file list (for example `tests/test_bluequbit_adapter.py`) is a
  subset. Say so, and run the full suite before calling a change done.

## Conventions

- UTF-8 and LF for `.py`, `.md`, `.sh`, `.json`, `.jsonl`, `.dna` so SHA-256
  matches across nodes. Keep checkouts on the WSL2 ext4 filesystem, not
  `/mnt/c` (see [Lessons learned](lessons-learned.md)).
- Fail-closed path access: `SafePathGuard`, or `Path.resolve()` plus
  `is_relative_to(workspace_root)`.
- Preregistration (hypothesis, procedure, pass or fail) ships before results.
  Negative results stay in version-controlled scorecards (`bridge/results/`,
  `organism_sim/results/`, `osiris-cli/experiments/*/README.md`).
- Node Alpha: Termux on aarch64, 300 s horizon, terminals under 100 columns.
  Node Beta: WSL2 on x86_64, 1800 s horizon. Do not assume `pkg` or `apt`, a
  terminal width or a GPU.
- Approval and gate rules: [Authority, gates and execution classes](governance-authority.md).
- Minimum ignore policy for every repo (root AGENTS.md section 6); five
  secondary repos still lack it (B02 in [Open defects](open-defects.md)):

```gitignore
.env
.env.*
!.env.example
apikey_*.json
*.pem
*.key
```

Current HEADs and CI results: [Repo state](repo-state.md). Which skills live
inside osiris-cli and why this skill stays out: [Skill roots and sync](skill-roots-and-sync.md).
