# Repo state

- id: `20261207-repo-state`
- updated: 2026-12-07
- volatility: high
- tags: `state`, `git`, `deploy`
- related: `20261207-open-defects`, `20261207-quantum-ide-production`, `20261207-workspace-and-tests`
- sources: DEV-ENVIRONMENT-AND-ROADMAP v0.8 (2026-12-07; C09, P23-P31, R26, E24-E33); Antigravity walkthrough of 2026-12-07 for the superseded morning state
- summary: Last recorded branch, HEAD, CI and deploy state of the four core repos on 2026-12-07, and how to capture it again before relying on it.

State goes stale within a session. The rows below say what the roadmap
recorded on 2026-12-07. Before you build on a row, capture it again with the
commands at the end and quote your own output in the handover.

## Core repos on 2026-12-07 (v0.8)

| Repo | Branch and HEAD | CI and tests as recorded | Status |
|---|---|---|---|
| quantum-ide | `main` = `origin/main` @ `94b0a31f` | 433/433 unit, 27/27 planner, 10/10 worker, 73/73 Next.js 16 routes | VERIFIED in v0.8 (E30, E33) |
| osiris-cli | `main` = `origin/main` @ `bf14cc6a` (PR #113 + PR #114 merged: `osiris sync`, 4-provider `GovernedQpuGateway`, `OSIRIS-VOICE-1` sanitizer/eval) | 16/16 CI checks green (Python 3.9-3.12, lint, quantinuum, Vercel); `scripts/verify_p0.sh` 13/13 passed | VERIFIED in v0.9 |
| osiris-android | `main` = `origin/main` @ `159c488f` (`org.osiris.android.app` namespace, `0.0310` stub removed, GitHub Actions Android CI) | Android CI `47848615480` green across all 10 Gradle modules; Fold 8 Android 17 SDK 37 | VERIFIED in v0.9 |
| osiris-governance | `main` = `origin/main` @ `91412450` (adds `alpha_beta_sync_store.py` durable file-locked queue & nonce store) | 408 passed, 1 skipped; CI run `47845955029` green | VERIFIED in v0.9 |
| osiris-mobile-termux | `main` = `origin/main` @ `17070e31` (SYS-025 lite-tier parity) | CI run `47845972234` green (Python 3.10-3.13, kotlin-jvm, tmux-layout) | VERIFIED in v0.9 |

- v0.8 records 0/0 parity with `origin/main` and 0 dirty tracked files in all
  four (R26), and that each push happened only after explicit operator
  authorization (C09).
- Rollbacks named in v0.8: `git revert -m 1 44018a08` (osiris-cli merge) and
  `git revert af89d8a9` (governance). Operator actions only (SKILL.md I1).
- Every other repo (dnalang-core, osiris-qec, bridge, organism_sim,
  osiris-edge-bridge, the portfolio and the rest) has no recorded state in
  v0.8. Treat it as unknown.

## quantum-ide production deploys (v0.8)

| Commit | What | Deployment | Status |
|---|---|---|---|
| `94b0a31f` | CERN WAF `User-Agent` fix, current production | `dpl_8LGiumTVwJ1BLBA2DUes5BRqgZ5P` and Git deploy `dpl_GcyozDKkehMxvHmHF3wtPUv3FncU`, both READY | VERIFIED (E30) |
| `b47adc5a` | Canonical `308` to `www` | `dpl_8AxWSumEZJTe7rGMd5yxahgJT4DD` | VERIFIED (E29) |
| `d32775a8` | Rotated Supabase keys, 431/431 unit | live HTTP 200 | VERIFIED (E28, P23) |

## Superseded (kept so old logs make sense)

- v0.7 B15: all four repos had uncommitted work. Closed by v0.8.
- Morning of 2026-12-07: osiris-cli on `fix/operator-footguns` @ `00aca039`
  (pushed, no PR yet), osiris-android on `feat/osiris-nexus-ime` @ `4022c2c`,
  quantum-ide @ `d32775a`. An untracked `osiris_voice_1_distillation_studio.tsx`
  and its `...tsx:Zone.Identifier` download marker sat in the osiris-cli root;
  the marker must never be committed. Check whether they are still there.

## Capture it again (read-only, offline, one repo per block)

```bash
cd ~/src/quantum-osiris/<repo>
git rev-parse --abbrev-ref HEAD; git rev-parse --short=8 HEAD
git status -sb | head -n 1      # ahead/behind is relative to the last fetch, not live
git status --short
git log --oneline -n 3
```

`git fetch` and any CI, Vercel or GitHub query need network approval in this
session (SKILL.md I3). Without it, say that remote state was not checked.
Open defects and their acceptance tests: [Open defects](open-defects.md).
Production origin and env: [Quantum Agent Lab production](quantum-ide-production.md).
