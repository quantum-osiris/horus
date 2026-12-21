# HORUS Engineering Takeover v2 — Phase A Baseline Report

**Timestamp (start):** `2026-12-21T16:26:18Z` (`2026-12-21 11:26 -0500`)
**Private Evidence Root:** `/home/osiris/.horus/evidence/p0-wsl-20261221T162618Z-f68b7885` (`mode 0700`)

---

## 1. Host & Runtime Environment

| Component | Observed Value |
|---|---|
| Host OS / Kernel | `Linux WIN-MDHKBVUCKME 6.18.58.1-microsoft-standard-WSL2 x86_64` |
| WSL Distro | `Ubuntu-D` (`Ubuntu 26.04.1 LTS`, `Resolute Raccoon`) |
| Python (HORUS `.venv`) | `Python 3.14.4` (`/home/osiris/src/quantum-osiris/horus/.venv/bin/python`) |
| Python (Compiler `.venvs/osiris`) | `Python 3.14.4` (`/home/osiris/.venvs/osiris/bin/python`) |
| Python 3.12 / 3.13 | `absent` (WSL has Python `3.14.4` only) |
| Node.js / pnpm | `node v22.24.0`, `npm 10.9.9`, `pnpm 10.34.9` (Note: P0-4 `scripts/test_isolated.py` pins Linux x64 `v24.22.3` SHA-256 `acbe4b8d...`) |
| Sandboxing & System | `bwrap` (`/usr/bin/bwrap`), `systemd-analyze` (`/usr/bin/systemd-analyze`), `git 2.53.0`, `gh 2.86.0`, `vercel 68.0.0`, `uv 0.11.26` |
| Ollama | `0.40.21` (loopback `http://127.0.0.1:11434`) |
| Java / Docker | `absent` |

### Installed `horus` Launcher Verification (Pre-Integration)

- `command -v horus` (from `/tmp`): `/home/osiris/.local/bin/horus`
- `readlink -f /home/osiris/.local/bin/horus`: `/home/osiris/src/quantum-osiris/horus/.venv/bin/horus`
- `horus --version`: `horus 0.1.0`
- `import horus`: `/home/osiris/src/quantum-osiris/horus/src/horus/__init__.py` (`0.1.0`, Python `3.14.4`)
- Live loopback services observed: `horus serve --port 8775`, `horus link --port 8777 --usb-port 8790` (untouched).

---

## 2. Active Repositories & Pre-Takeover Snapshot (R3)

All three active checkouts were snapshotted before any modification into `backup/pre-takeover-2026-12-21` (via isolated temporary `GIT_INDEX_FILE` without altering `.git/index`), plus tarball archives under `$EV/backups/`.

| Repo | Physical Root | Pre-Takeover Branch & HEAD | Dirty / Untracked | Backup Branch Commit | Working Takeover Branch |
|---|---|---|---|---|---|
| `horus` | `/home/osiris/src/quantum-osiris/horus` | `feat/unified-4track-hardening-and-oserror-20261221` @ `71f1916` | `0` dirty, `8` untracked | `3cfbdbb` | `horus/takeover-2026-12-21` |
| `dnalang-core` | `/home/osiris/src/quantum-osiris/dnalang-core` | `main` @ `f9cf3ba` (6 behind `65a5e5a`) | `5` dirty, `52` untracked | `d9475a9` | `horus/takeover-2026-12-21` (from `65a5e5a`) |
| `quantum-ide` | `/home/osiris/src/quantum-osiris/quantum-ide` | `feat/horus-local-sessions` @ `5f34bdb` (4 ahead / 30 from `9db25899`) | `10` dirty, `113` untracked | `72d255b` (+ git stash) | `horus/takeover-2026-12-21` (from `9db25899`) |

- **CI Workflows**:
  - `horus`: `.github/workflows/ci.yml` (NOTE: remote GH Actions run `50841766979` on `6649bcd` failed collection in `tests/test_track3_qpu_a1_e1_and_jobcard_gate.py` due to unconditional `import numpy as np` in `src/horus/research/qpu_qualification.py`).
  - `dnalang-core`: `.github/workflows/ci.yml` (`pytest`, `ruff`).
  - `quantum-ide`: `.github/workflows/ci.yml`, `.github/workflows/osiris-verify-capsule.yml`.

---

## 3. Continuity Inputs Verification

| Artifact | Expected | Observed SHA-256 / Status |
|---|---|---|
| `AGILE/Backlog/OSIRIS-HORUS-P0-2026-12-21.zip` | `52a6498520714bd8f3caf0816e14ad526bc57261a6942fb0f2eb06c4cb3725e7` | **EXACT MATCH** (`973` zip entries, `0` traversal/symlinks/dups) |
| `SHA256SUMS` inside archive | `972` listed files | `sha256sum --quiet -c SHA256SUMS` **PASS** (`972/972`) |
| `p0/patches/dnalang-core.patch` (`358` paths) | `770c60c7b74fdf1fcb8cd93e3d8ef7bd84f6f31a5de0f9eb27eaa4095c3faded` | **EXACT MATCH**; reconstructed tree `007474ecc31dfc245acd5cb26d7fab23389bdca4` **MATCH** |
| `p0/patches/horus.patch` (`46` paths) | `5cc4ef8772fa1f1649f00a0154cd1204abf9dc73660d343d501d4404aa37cc4b` | **EXACT MATCH**; reconstructed tree `9cbc50588f2e80c4158f49b49a53df36b103d880` **MATCH** |
| `p0/patches/quantum-ide.patch` (`8` paths) | `6945c225868ad87cd796de2883eb961296adc224300f8932d3333daeb32b6591` | **EXACT MATCH**; reconstructed tree `3423513f5eb0f0316ee30e22a38483f492f01278` **MATCH** |
| `p0/tools/check_release.py` | Exit `0` | Exit `0` (`HOLD production promotion. Target WSL receipt and release approval outstanding.`) |
| `AGILE/Backlog/Vibe_OSIRIS_P0_WSL.txt` | Present | SHA-256 `6293e11b3e80f2e7939a961108560af1f981e7add943eaca9f3c3d96e5370538` (`122` lines) |

---

## 4. Existing BlueQubit, Neon, Deployment & Credential Presence

### Code Inventory (Pre-Takeover)
- **BlueQubit**: SDK `0.20.0b1` installed in `horus/.venv` (note: `bluequbit.BlueQubitEstimatorV1` raises `AttributeError` on Qiskit `2.6.3` because `BaseEstimator` was removed in Qiskit 2.x; `BQClient` & V2 primitives work). SDK `0.19.1b1` in `.venvs/osiris`. No Python adapter module existed yet in `horus/src/horus/research/`; `quantum-ide/lib/bluequbit/router.ts` implements pure-TS routing & `quantum` broker-alias refusal.
- **Neon**: Public GitHub template `quantum-osiris/neon-branch-receipt-template` verified via `gh repo view`. `quantum-ide/db/migrations/001_neon_research_projects.sql` exists. No Neon workflow existed yet in `horus/src/horus/`.

### Read-Only Account & Deployment Checks (No Mutations, No Spend)
- **BlueQubit Accounts** (token fingerprints only, zero secrets logged):
  - `horus/.env.local` `BLUEQUBIT_API_TOKEN` (`sha256[:12]=8e84b0280c4a`): `devin@quantumosiris.com`, `balance = 0` (`$0.00`), `has_promo = False`.
  - `quantum-ide/.env.local` `BLUE_QUBIT_API_KEY` (`sha256[:12]=46bfea9532cb`): `osiris.dnalang@gmail.com`, `balance = 4488` cents (**`$44.88` remaining**), `promo_usage = 1012` cents (`$10.12` used of `$55.00` promo expiring `2027-01-02T23:59:59Z`).
- **Neon Account** (`NEON_API_KEY` in `horus/.env.local`):
  - `email = osiris.dnalang@gmail.com`, `plan = "free"`, org `org-divine-queen-98881623` (`plan = "free"`), 6 projects (`late-night-sage`, `neon-lime-island`, `neon-erin-queen`, `neon-sky-cloud`, `neon-teal-door`, `neon-aqua-engine`). `$500` startup credit requires a paid Launch/Scale plan; **not upgraded** per R5.
- **Vercel Deployments** (read-only):
  - `quantum-ide`: `www.quantumagentlab.com` (`dpl_HjTqzoGafBuSyHVxUCZMXLKQQfK7`) `READY` at `9db25899e139e70faa9a77d548a070963b9fc3ea`; personal/team latest `dpl_EM8M9JZt3BgB5rKZ1GGwznPRkF5t` `READY` at `38d141c88e`.
  - Standalone `horus` & `horus-5vdg` (`osirisdnalang-3344s-projects`): both fail at build with `Error: [PYTHON_ENTRYPOINT_NOT_FOUND]` because `quantum-osiris/horus` is a local loopback Python CLI/daemon, not a Vercel WSGI/ASGI web service.

### Credential Presence (Names Only — Values Never Read/Logged)
- `horus/.env.local`: `IBM_QUANTUM_TOKEN`, `GEMINI_API_KEY`, `BLUEQUBIT_API_TOKEN`, `ZENODO_TOKEN`, `MISTRAL_API_KEY`, `OPENAI_API_KEY`, `VECEL_API_TOKEN`, `VERCEL_TOKEN`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_URL`, `POSTGRES_*`, `SUPABASE_JWT_SECRET`, `SUPABASE_SECRET_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_ACCESS_TOKEN`, `TAILSCALE_AUTH_KEY`, `NEON_API_KEY`, `GITHUB_PERSONAL_ACCESS_TOKEN`, `VERCEL_OIDC_TOKEN`, `TAVILY_API_KEY`, `YOUTUBE_API_KEY`, `GOOGLE_API_KEY`.
- `quantum-ide/.env.local`: `VERCEL_OIDC_TOKEN`, `NEXT_PUBLIC_SUPABASE_URL`, `OSIRIS_WORKSPACE_SUPABASE_URL`, `SUPABASE_URL`, `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`, `OSIRIS_WORKSPACE_SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_PUBLISHABLE_KEY`, `NEXT_PUBLIC_SUPABASE_ANON_KEY`, `SUPABASE_SECRET_KEY`, `OSIRIS_MCP_SUPABASE_SECRET_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `SUPABASE_ACCESS_TOKEN`, `GOOGLE_GENERATIVE_AI_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `ZENODO_*`, `MISTRAL_API_KEY`, `BLUE_QUBIT_API_KEY`.
- `~/.qiskit`: present.
