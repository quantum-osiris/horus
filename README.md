# Project HORUS (`quantum-osiris/horus`)

**Organization:** Agile Defense Systems LLC  
**Lead Architect:** Devin Phillip Davis  
**License:** Apache-2.0

HORUS is the evolutionary, independently reconstructed successor to OSIRIS: a local-first intelligence development, computational education (THOTH), persistent institutional memory, and autonomous engineering workforce platform delivered as a Python package (`horus`) whose core needs only the standard library. The full-screen workspace adds Textual.

## Current checkout and agent instructions

- Canonical checkout: `/home/osiris/src/quantum-osiris/horus` (Ubuntu-D WSL; Windows sees the same files at `\\wsl.localhost\Ubuntu-D\home\osiris\src\quantum-osiris\horus`). One clone, one worktree; do not add clones, launchers or a separate editor product. The sibling web app is `../quantum-ide` (Quantum Agent Lab).
- Current operating guide for coding agents: [`AGENTS.md`](AGENTS.md). [`CLAUDE.md`](CLAUDE.md) is the preserved **master specification** and design/decision history. If they disagree about how to run or test, `AGENTS.md` wins; if they disagree about direction, ask the operator.
- Lightweight task ledger: [`TASKS.md`](TASKS.md).
- Installed command resolution: `~/.local/bin/horus` → `.venv/bin/horus` → `horus.cli:main` (`src/horus`). Verify from outside the checkout:
  ```bash
  cd /tmp && command -v horus
  /home/osiris/src/quantum-osiris/horus/.venv/bin/python -c "import horus; print(horus.__file__)"
  ```

### Layout

| Path | Purpose |
| :--- | :--- |
| `src/horus/cli.py` | Entry point (`horus`, subcommands `run`, `serve`, `engines`, `doctor`, `demo`, …). |
| `src/horus/tui/` | Console runtime, sessions, `/commands` (`checkpoint`, `resume`, …), inline and headless views. |
| `src/horus/tui/workspace/` | The full-screen workspace, the default on an interactive terminal. The only package that imports Textual. |
| `src/horus/quality/` | Engineering orchestrator (`orchestrator.py`), S10 procedure engine (`pqe.py`, `procedures.py`), independent verification/acceptance. |
| `src/horus/engines/` | Engine adapters: `native_horus`, `aider`, `opencode`, `vibe`, `pi`, `codex`, `antigravity`, `goose`. |
| `src/horus/engine/` | Agent loop, JSONL session persistence, profile/routing helpers. |
| `src/horus/server.py`, `sessions.py` | Loopback HTTP service used by the console and Quantum Agent Lab. |
| `tests/` | Pytest suite (offline; the Notepad desktop test is Windows-only). |
| `scripts/`, `docs/`, `upstream/` | Maintenance scripts, architecture/roadmap docs, upstream reference material. |

---

## Core Design Principles

1. **Zero-Dependency Core:** Core persistence (`SQLite 3` + `FTS5`), security guards (`SafePathGuard`, `ASTFirewall`), unified inference routing (`urllib.request`), and the local loopback HTTP API (`ThreadingHTTPServer` on `127.0.0.1`) run purely on Python `>=3.12` standard library modules. The package's one dependency, `textual`, draws the full-screen workspace; everything else, including the inline console and headless runs, works without it.
2. **Explicit Capability Provenance:** Every inference call, grading result, competency award, and dataset row carries a `capability_class`:
   - `live_inference`: Actual local model inference (Ollama or LiteRT-LM).
   - `deterministic_verification`: Direct executable verification against held-out functional tests (labels the *grading*, never the *authorship* of the graded code).
   - `fixture_driven`: Deterministic CPU-only test fixture responses (`is_fixture=1`).
   - `unverified`: Unavailable or unattested probes/paths, including operator-supplied code (`--code-file`, `--submission-dir`, `--code-dir`) that has no model-authorship receipt.
3. **Anti-Mock-Credential Invariant:** Enforced both in Python domain logic and in SQLite `CHECK` constraints and `BEFORE INSERT` / `BEFORE UPDATE` triggers: credentials (`verified_credential` qualifications/degrees/competencies, and therefore `production_qualified` workforce hires) are issued **only** from passed exam attempts whose submissions are model-authored — `live_inference` backed by a non-fixture `ollama`/`litert_lm` inference receipt whose recorded output is the graded code. `fixture_driven` or `unverified` runs (including reference solutions and operator code, however well they grade) can **never** earn them; they can only be recorded as `non_credentialed_fixture` / `fixture_sandbox_only`.
4. **Zero GPU Contention / Fail-Closed Routing:** `--provider auto` never silently falls back to test fixtures. When Ollama `/api/ps` reports an active resident model in GPU VRAM, `OllamaInferenceProvider` fails closed unless `--allow-gpu-contend` (`HORUS_ALLOW_GPU_CONTEND=1`) is explicitly supplied.

---

## Installation

### Offline Isolated Editable Install (Node Beta / Air-Gapped)

For `--no-build-isolation`, provision setuptools 77.0.3 or newer in the build environment.

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --no-build-isolation --no-deps -e .
```

### Standard Online / CI Install

```bash
python3 -m pip install -e ".[dev]"
```

The offline install above uses `--no-deps`, so the full-screen workspace also needs Textual there (`.venv/bin/python -m pip install 'textual>=8.2,<9'`). Without it `horus` says so and opens the inline console.

### Install HORUS on Android

For the integrated Quantum Agent Lab and Nexus sign-in, use the
[signed Lab Preview](https://github.com/quantum-osiris/horus/releases?q=Lab+Preview).
It installs alongside stable HORUS. Follow the [Lab Preview update steps](android/README.md#update-both-on-a-fold-8)
to sync the Termux CLI and get future signed updates.

[Download the latest signed HORUS.apk](https://raw.githubusercontent.com/quantum-osiris/horus/android-downloads/HORUS.apk)
on Android 13 or newer. Follow [one-time Termux setup](android/README.md#install-the-github-apk)
to install the CLI. **Update both** uses the same signed release for the CLI and the app.
No Android build tools are needed on the phone. Check the migration notes before switching
from a local build.

### Optional Neon AI Gateway

The [Android and Termux setup](android/README.md#neon-ai-gateway) shares one
development login and a local spending limit. Ollama remains the default. Run
`horus gateway login` in Termux, then `horus gateway` for the interactive
local and cloud model picker. In the HORUS terminal, use `/gateway models`,
`/gateway free <message>` and `/gateway status` for one-turn, free-only assistance.
The normal engineering session keeps its existing provider and authority.

### Build the Android app from Termux

In Termux, run `horus android update` once to install the latest `main`. After
[one-time setup](android/README.md#update-from-horus), HORUS checks GitHub when opened.
Tap **Update both** beside the commit IDs to build the APK and update the active Termux CLI
from the same commit. The gear opens **App updates** for progress and manual checks.
Confirm installation in Android and restart any open CLI sessions. Running
`horus android update` manually still builds just the app.

### The workspace

`horus` on an interactive terminal opens a full-screen workspace on the alternate buffer: a two-line header, the conversation, the composer and a key bar. On a terminal under 65 columns, such as a folded phone in Termux, it opens the inline console instead; an unfolded Fold is wide enough for the workspace. `horus --mode=workspace` opens the workspace on a narrow terminal too. The choice is made when `horus` starts: folding or unfolding afterwards resizes the console that is open rather than switching to the other one. Pipes, `TERM=dumb` and `horus run --json` stay plain text.

| Key | What it does |
| :--- | :--- |
| `Enter` / `Shift+Enter`, `Alt+Enter`, `Ctrl+J` | Send / new line |
| `/`, `@`, `!` | Commands, files and symbols, shell command |
| `Shift+Tab` | Next mode: chat (reads only), plan (reads only), agent, swarm (the `team` policy) |
| `Ctrl+P` | Command palette: models, engines, projects, verification, diff, compaction |
| `Ctrl+B` | Inspector: changed files, agents, Node Alpha, verification receipts |
| `Ctrl+O` | Open or close all thoughts and tools |
| `Esc` | Stop the work that is running |
| `?` | All keys |

### Console help and banner

Ask **What can you do?** for commands that match the current session. Type
**Create enhanced ASCII art banner for HORUS** or run `horus run "show HORUS banner"`
to print the wordmark. Both answers are built in. They use no model tokens and run
no project tools. A pasted startup card alone shows how to check the current
project and context. Mention a target file explicitly if you want it changed.

When a read-only investigation keeps repeating unchanged results, HORUS stops
requesting tools and tries one final answer within the remaining budget.
If the context is already full, check `/context` and use `/compact` or narrow
the question.

### Quantum Agent Lab terminal

In the hosted Linux terminal, run `horus` in the workspace. For model help, use
`/assist <question>`, then review the exact prompt in Quantum Agent Lab. Only this
turn goes to the free OSIRIS CPU model. File references stay literal and prior
turns remain in the session journal. Replies carry `[ASSERTED]` and cannot invoke
tools. Use `/repo` to inspect the active project, Esc to stop waiting, and `/exit`
to return to the shell.

The sandbox sets `HORUS_QAL_TERMINAL=1` and provides a root-owned Linux socket
at `/tmp/horus-assist.sock`. A missing socket, denial or timeout ends the request.
Standalone clients keep their configured local provider.

### Paste a terminal command

In either HORUS console, paste a single line beginning with `/` or `!`. Press **Enter** to
review it, then **Enter** again to submit that exact line. Edit and review again, or
press **Ctrl+C** to cancel. Trailing clipboard line breaks are fine. A multi-command
paste spanning several lines cannot run as a batch.

```text
/execute pytest -v --tb=short tests/test_example.py
```

`/execute <command>` uses the same shell policy as `!<command>`. When approval is required,
read the action and press **y** in the workspace or type `/approve <id>` in the inline
console. Approval and denial decisions must be typed. Project changes via `/repo <path>`
and pairing operations keep their existing direct-input checks. Plain pasted prose stays
in the normal conversation or planning flow.

After a CLI upgrade, restart HORUS in the environment where you run the console.

### Approvals and display

A command that changes something waits for `y`. Changes a turn made are already in the files; the bar under them keeps them (`y`), undoes them (`n`), shows the diff (`d`) or takes new instructions (`g`). `/repo <path>` attaches another project without leaving. The header shows `Tier-1 Verified` only for an accepted independent check with a receipt, and `—` for anything that was not measured.

`horus --mode=inline` (or `--inline`) opens the console that stays in the terminal's scrollback. `NO_COLOR=1` and `HORUS_ASCII_ONLY=1` apply to both.

### Local Studio capture

Import a UTF-8 `.dna`, `.qasm`, `.py` or `.md` file with `horus capture FILE --out study.horus.json`.
Imported files stay inert and retain their original content. Drafting from text requires Node on
`PATH` and uses the Studio module included in the wheel. For text-based PDFs, install the
`capture-pdf` extra. Output paths must be new.

```bash
printf '%s\n' 'Prepare a Bell pair with YY readout.' | horus capture - --target circuit --out bell.horus.json
horus capture bell.horus.json --inspect
horus capture bell.horus.json --show --out bell.dna
```

For local circuit checks, install a trusted checkout of `dnalang-core` in the same Python
environment. These commands check and lower the active DNA circuit without simulating it
or submitting it to hardware. The compiler's own commands are `dnalang check bell.dna`,
`dnalang lower bell.dna` and `dnalang qasm bell.dna`.

```bash
horus capture bell.horus.json --check
horus capture bell.horus.json --qasm --out bell.qasm
```

### Run DNA-Lang experiments, on a phone too

With `dnalang-core` installed next to HORUS, `/simulate bell 1000 7` compiles a circuit, simulates it
locally and saves the run; `/experiments` lists, shows, reruns, compares and exports saved runs.
`qiskit-aer` does the simulation where it is installed. Without it (Termux, a plain install) HORUS uses
its own exact simulator in plain Python, for up to 20 qubits entangled together. Every record names the
simulator. The same seed gives different counts under a different simulator, so a rerun across
simulators is a new comparison and not a reproduction. Neither one models noise or uses hardware.

### Review a provider target offline

Use `horus backends` to list catalog targets and check whether this process has
`IBM_QUANTUM_TOKEN` with `IBM_QUANTUM_CRN`, `BLUEQUBIT_API_TOKEN`, or Open Quantum
SDK credentials. The inventory displays no credentials and makes no provider
requests. BlueQubit CPU is a simulator.
An IBM catalog entry says nothing about current access or availability.

For explicit [Open Quantum discovery](https://docs.openquantum.com/core-sdk/backend-discovery/),
install the `openquantum` extra and provision `OPENQUANTUM_CLIENT_ID` and
`OPENQUANTUM_CLIENT_SECRET` from the [SDK Keys portal](https://www.openquantum.com/settings/keys).
When both variables are absent, `OPENQUANTUM_SDK_KEY_JSON` accepts the downloaded
JSON with `client_id`, `client_secret` and optional string metadata `created_at` and `warning` (8 KiB maximum). Use a secret
manager. Never pass keys on the command line. The command
`HORUS_BACKEND_CHECKS=1 horus backends --check open_quantum` uses the official
SDK to authenticate and count classes on the first catalog page (up to 20).
It never selects a billing organization, calls the scheduler or submits a job.

Download a backend review from Workbench and run
`horus backends --inspect backend-review.json`. This checks the format and
canonical digest locally. Compare its source and OpenQASM hashes against
the original files. A matching digest cannot authenticate a reviewer, attest
an execution, or authorize a job.

On a loopback server started with `horus serve --repo <path>`, authenticated
`GET /api/research/backends` returns the local inventory. A bearer-authenticated
`POST` to the same path accepts only `provider`, `target`, `sourceSha256`,
`qasmSha256` and `shots` (1–4,096) as JSON. It returns a local review record.
Neither endpoint can run a circuit or charge a provider account.

### Open Quantum jobs from Quantum Agent Lab

Follow the [Open Quantum setup and recovery guide](docs/open-quantum-lab.md) to enable
the separate Lab workflow. Select a backend and inspect the compiled circuit before
uploading it for a private quote. Only an interactive operator confirmation can dispatch
a job. The workstation records approval in Neon first. The existing offline review,
simulation and metadata check remain available independently.

---

## Quickstart

```bash
# Interactive console from a fresh shell (requires a TTY and local Ollama; no cloud fallback)
horus

# Inside the console: /status, /checkpoint, /resume, /verify, /exit

# Headless engineering task (records the objective immediately; Ctrl-C marks the session CANCELLED)
horus run --repo <dir> "<objective>"
horus run --session <id> --repo <dir> "/checkpoint"   # accept outside/user edits as new baseline
horus run --session <id> --repo <dir> "/resume"       # re-run the persisted objective

# Initialize HORUS_HOME (~/.horus by default) and SQLite WAL + FTS5 database
horus init

# Inspect environment, SQLite FTS5, security, and inference providers
horus doctor --json

# Run explicit fixture-driven inference (zero GPU contention, labeled fixture_driven)
horus infer --provider fixture --prompt "Explain deterministic grading" --json

# Start the loopback-only local HTTP API (default 127.0.0.1:8775; auth token in $HORUS_HOME/serve.token — never print it)
horus serve --repo /home/osiris/src/quantum-osiris/horus

# List qualified local/installed engines (native_horus, aider, opencode, vibe, …)
horus engines list
```

### Solve a Task and Prove It

```bash
# Keep your own test outside the repository. The model never sees it.
horus run --procedure --repo ~/code/app --accept-with ~/graders/test_accept.py "Fix clamp() in src/calc.py"
```

`VERIFIED_SUCCESS` appears only when the tests named with `--accept-with` pass in a separate process.
Without them the best outcome is `INDEPENDENT_VERIFICATION_PENDING`: the repository's own tests pass, and
nobody independent has checked the result.

### Section 15 End-to-End Demo

```bash
# CPU-only, offline: grades Exercism reference solutions labelled as TEST FIXTURES.
horus demo section15 --provider deterministic --verify-fixture-guard --json
```

The deterministic demo exercises the full THOTH + workforce + memory flow on the
non-credentialed path only: submissions are `fixture_driven`, the degree is
`non_credentialed_fixture`, the hire is `fixture_sandbox_only` (sandbox position, `run_lab_sandbox`
permission, `sandbox_assigned` project), experience is preserved and retrieved across a restart
but not recorded as professional experience, and the report states `"credentials_earned": false`.
The fixture guard also shows a production position rejecting the demo agent. Real
`verified_credential` / `production_qualified` outcomes require model-authored code:
`horus demo section15 --provider ollama` (uses the local GPU; not run in CI).

---

## Running Tests (CPU-Only, Offline)

```bash
# Linux/Mac (the real-Notepad desktop test only runs on Windows)
.venv/bin/python -m pytest -q -p no:cacheprovider --ignore=tests/test_s3_browser_desktop.py
```

> Note: on Node Beta (Ubuntu-D WSL) the real Notepad test runs against Windows via PowerShell and
> closes only its own test-owned tab; it is not meaningful on pure Linux. Use the repo `.venv/bin/python`;
> do not assume `python3` has the package installed.

---

## Troubleshooting

- **Bare `horus` fails with argparse `required: true` (subparser) when stdin is a pipe** — the plain `horus` console is an interactive TUI and expects a TTY. Use `horus run ...` for piped/headless input; use a real PTY/login shell to verify the console.
- **`/resume` asks to reconcile or exits after outside edits** — the session's recorded tree hash changed. Run `/checkpoint` first (this saves a checkpoint and updates the baseline), then `/resume`. The user edits stay intact.
- **Interrupted run** — Ctrl-C stops the active task and returns exit code `130`; the session row keeps `last_objective` and acceptance state `CANCELLED`. `/checkpoint` then `/resume` continues from the persisted objective.
- **Local model unavailable** — HORUS uses local Ollama (`http://127.0.0.1:11434`) by default and has no silent cloud fallback. Check the daemon and the model tag; do not download models without operator approval.
- **`--accept-with` rejected** — `--accept-with` is only valid together with `--procedure`; the pytest file must live outside the target repo.
- **`ENGINE_UNAVAILABLE` for an external engine** — inspect `horus engines list`; adapters invoke installed CLIs under an isolated temporary `HOME` so stored logins are not used. `native_horus` is the always-available default.
- **Known native-engine limits (2026-12-18 live checks)** — `native_horus` on `qwen25c-7b-16k` can skip requested new tests/README wording, and on a "change nothing" task it reported success while deleting a cosmetic blank line. Treat `VERIFIED_SUCCESS` from its own procedure as needing independent grading; compare with `--engine aider`/`opencode`.
- **Stray servers** — `ss -ltnp | grep -E '8775|3105|3106'`; stop only the PID you started. `~/.horus/serve.token` and `.env.local` are secrets: never print, copy or commit them.

---

## Recovery

- Pre-consolidation snapshots: `../.consolidation-backups/` and `~/_osiris_attic/horus-consolidation-20261218/` (includes `osiris-horus-ide-snapshot.tar.gz`).
- Original repo-root clutter (spec drafts, Zone.Identifier files, logs) is preserved outside the workspace at `~/_osiris_attic/horus-consolidation-20261218/repo-root-cleanup-20261218/` with a `MANIFEST.txt`.
- `.env.local` remains in the repo root, unread and ignored by git.
- Live proof evidence for the 2026-12-18 consolidation (fixture vs live labels, hidden graders, run logs, diffs) lives outside the repo at `../engineering-workspaces/horus-live-run-20261218/`; the immutable grader harness is `../engineering-workspaces/horus-live-check/`.
- Local branch `feat/s11-missions-hardening` has local-only commits; never push, merge, rewrite history or deploy without the operator's approval. Preserve untracked user work (for example `AGILE/`) when switching branches.

---

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — System architecture, SQLite schema invariants, security boundaries, and provider routing.
- [`docs/LITERT_COMPATIBILITY.md`](docs/LITERT_COMPATIBILITY.md) — Node Alpha (Android/ARM64) vs. Node Beta (WSL2/x86_64) LiteRT-LM compatibility investigation.
- [`docs/H6_H10_ROADMAP.md`](docs/H6_H10_ROADMAP.md) — H6–H10 preparation without premature harness lock-in or GPU campaign interference.
