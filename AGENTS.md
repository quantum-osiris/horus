# HORUS — operating instructions for coding agents

`CLAUDE.md` is the **master specification** (design intent, decisions, history). This file is the **current operating guide**. If they disagree about how to run or test, this file wins; if they disagree about direction, ask the operator.

## Where things are
- Repo: `/home/osiris/src/quantum-osiris/horus` (Ubuntu-D WSL; Windows: `\\wsl.localhost\Ubuntu-D\home\osiris\src\quantum-osiris\horus`). One clone, one worktree. Do not add clones, launchers or a separate editor product.
- Command: `horus` → `~/.local/bin/horus` → `.venv/bin/horus` → `horus.cli:main` → `src/horus`. Verify with `cd /tmp && command -v horus && python -c "import horus;print(horus.__file__)"` using `.venv/bin/python`.
- Sibling IDE: `/home/osiris/src/quantum-osiris/quantum-ide` (Quantum Agent Lab).
- Parked/superseded copies live in `~/_osiris_attic/` (never in the workspace).

## Run
- Everything: `horus up --repo <path> [--repo <path>] [--ide /home/osiris/src/quantum-osiris/quantum-ide]` starts the loopback service (127.0.0.1:8775, token in `$HORUS_HOME/serve.token`) and the web IDE (127.0.0.1:3000) as systemd user units (restart on failure, start at login), waits for health checks and prints them. `horus status` (exit 3 if unhealthy), `horus down [--disable]`, `horus service logs|restart|unit|uninstall`. A copy started by hand is replaced only with `--replace`; a foreign process on the port is never touched. Flags are remembered (`service.repos`, `ide.path`). `horus serve` still runs the service in the foreground.
- Console: `horus` (local Ollama; no cloud fallback). `horus`, `horus run` and `horus serve` start `ollama serve` when the loopback Ollama address is not answering and no other server is there (log `$HORUS_HOME/logs/ollama-serve.log`; off with `horus config set models.start_ollama false`). Headless: `horus run --repo <path> "<task>"`; slash commands work too: `horus run --session <id> --repo <path> "/checkpoint"` / `"/resume"`.
- Interrupted work: a request whose process died is marked INTERRUPTED when the service starts. Resume it with `/resume`, the IDE's Resume button or `POST /api/sessions/<id>/resume`; files changed meanwhile need an explicit "continue from the files as they are". It is still judged against the files as they were when the request first started (`$HORUS_HOME/request_originals`).
- Settings: `horus config` lists every setting with value and source (default < `~/.horus/config.toml` < `<repo>/.horus/config.toml` < env < flag). `set <key> <value> [--project]`, `get`, `reset`, `undo`, `validate` (checks the model is installed), `export`/`import`, `profile save|apply`, `import-vibe <file>` (dry run unless `--apply`).
- Regression tests: a task that asks for one must add a new test file that fails on the original code (a failing assertion, not an import error) and passes on the result, or it is not VERIFIED_SUCCESS.
- Engines: `horus engines list`.
- Phone & Android: `horus up --phone` runs `horus-link.service` (keeps USB `adb reverse` `8776->8777` + `link.usb_ports` open; `--no-phone` disables); `horus link --usb`; `/pair [list|remove <id>|off]`. Build Android (`android/`): `./gradlew :app:assembleDebug` and `./gradlew :keyboard:assembleDebug` (JDK 17+, SDK 37).
- Research: `/quantum`, `/circuit`, `/simulate`, `/experiments` run DNA-Lang + Qiskit-Aer in `bwrap` with no network (`CLASSICAL_SIMULATION`). Without Aer (Termux), `/simulate` uses the pure-Python `research/local_sim.py`, and the record names it.

## Test
- `.venv/bin/python -m pytest -q -p no:cacheprovider` (add `--ignore=tests/test_s3_browser_desktop.py` off-Windows). The desktop test drives real Windows Notepad via PowerShell; it closes only its own tab and fails if any other tab changes.

## Rules
- Preserve user edits. Interrupted work resumes with `/resume`; after outside edits run `/checkpoint` first.
- Git: committing your own work on a feature branch is routine (never on `main`, never another agent's uncommitted work); never push, merge, deploy or force-push without the operator's yes.
- Never print secrets (`.env.local`, tokens).

## Recovery
- Pre-consolidation snapshots: `src/quantum-osiris/.consolidation-backups/`, `~/_osiris_attic/horus-consolidation-20261218/`.
- Task list: `TASKS.md`.

## Project planning
- Read `AGILE/AGENTS.md`, `AGILE/README.md` and `TASKS.md` before accepting a story. Use `horus agile board` and `horus agile onboard HA-01 --role reviewer` with the relevant story and role. The existing HORUS task, mission and verification records remain authoritative.
- Preserve user edits and original tests. Resume an owned assignment before starting another. Scope, acceptance, negative cases and rollback are in `AGILE/Backlog/roadmap.json`.

## Git Mainline Policy
- Commit, merge verified work directly into `main`, push `origin/main`, and delete merged feature/claude/codex branches automatically once tests pass. Only ask approval for destructive history rewrites (`reset --hard`, force-push) or paid hardware/production spend.
