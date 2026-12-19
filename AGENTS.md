# HORUS — operating instructions for coding agents

`CLAUDE.md` is the **master specification** (design intent, decisions, history). This file is the **current operating guide**. If they disagree about how to run or test, this file wins; if they disagree about direction, ask the operator.

## Where things are
- Repo: `/home/osiris/src/quantum-osiris/horus` (Ubuntu-D WSL; Windows: `\\wsl.localhost\Ubuntu-D\home\osiris\src\quantum-osiris\horus`). One clone, one worktree. Do not add clones, launchers or a separate editor product.
- Command: `horus` → `~/.local/bin/horus` → `.venv/bin/horus` → `horus.cli:main` → `src/horus`. Verify with `cd /tmp && command -v horus && python -c "import horus;print(horus.__file__)"` using `.venv/bin/python`.
- Sibling IDE: `/home/osiris/src/quantum-osiris/quantum-ide` (Quantum Agent Lab).
- Parked/superseded copies live in `~/_osiris_attic/` (never in the workspace).

## Run
- Console: `horus` (local Ollama; no cloud fallback). Headless: `horus run --repo <path> "<task>"`; slash commands work too: `horus run --session <id> --repo <path> "/checkpoint"` / `"/resume"`.
- Service for the IDE: `horus serve --repo <path>` (loopback 8775, token in `$HORUS_HOME/serve.token`).
- Engines: `horus engines list`.

## Test
- `.venv/bin/python -m pytest -q -p no:cacheprovider` (add `--ignore=tests/test_s3_browser_desktop.py` off-Windows). The desktop test drives real Windows Notepad via PowerShell; it closes only its own tab and fails if any other tab changes.

## Rules
- Preserve user edits. Interrupted work resumes with `/resume`; after outside edits run `/checkpoint` first.
- Propose-only git: commit locally if asked; never push, merge, deploy or force-push without the operator's yes.
- Never print secrets (`.env.local`, tokens).

## Recovery
- Pre-consolidation snapshots: `src/quantum-osiris/.consolidation-backups/`, `~/_osiris_attic/horus-consolidation-20261218/`.
- Task list: `TASKS.md`.
