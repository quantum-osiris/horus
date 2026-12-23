# HORUS Engineering Takeover v2 — Phase G Quantum Agent Lab Report

**Date (UTC):** `2026-12-21`
**Repository & Branch:** `/home/osiris/src/quantum-osiris/quantum-ide` on `horus/takeover-2026-12-21`
**Vercel Deployment Policy (R5):** **No Vercel production deploy performed** (`www.quantumagentlab.com` remains untouched at `READY`).

---

## 1. Preserved Honesty Model & Additions

Existing Quantum Agent Lab routes already tag browser execution `SIMULATED` (`hardware = false`) with SHA-256 receipts (`lib/quantum/evidence-receipt.ts`, `lib/quantum/evidence-taxonomy.ts`). Phase G extends that model cleanly across four modules + route + tests without weakening any existing contract:

| File | Responsibility & Honesty Controls |
|---|---|
| `lib/bluequbit/staging-contract.ts` | BlueQubit job staging defaults `dryRun = true` (`IDEAL SIM`, `hardware = false`, `$0.00` spend). Non-dry-run mode enforces authenticated user + non-empty `approvalToken` + `25%` per-run / `70%` cumulative / `30%` reserve budget caps + opaque `"quantum"` broker-alias rejection via `resolveBlueQubitDevice`. Exports `evaluateNeonJobHistoryState` returning explicit `UNAVAILABLE` / `EMPTY` / `READY` states (zero synthetic remote history) and strict wording: `"SDK compatible with BlueQubit and Neon. Neither integration implies official vendor endorsement or partnership."` |
| `lib/quantum/peaked-circuit.ts` | Compiles and locally solves `.qasm` circuits up to browser `MAX_QUBITS = 12` via `compileSource` & `simulateSource` (`IDEAL SIM`, `hardware = false`), computing peak bitstring, margin, Shannon entropy, and RFC 8785 canonical evidence JSON (`horus.qide.peaked-evidence.v1`). Strictly refuses `> 12` qubits (`EXCEEDS_BROWSER_QUBIT_LIMIT`, `tier: "UNAVAILABLE"`) and directs users to HORUS local Python solvers (`product_lightcone`, `clifford_stabilizer`, `mps_aer`). |
| `components/research/reproducibility-workbench.tsx` | Client workbench rendering the 4 coordinated panels: (1) Peaked-Circuit `.qasm` upload/paste/solve/JSON-export; (2) BlueQubit dry-run staging & budget gate inspector; (3) Reproducibility & Receipt Viewer displaying R6 `tier`, R7 integrity-only notice (`INTEGRITY_IS_NOT_VALIDITY`), SHA-256 digests, and CLI verify command; (4) Neon job-history status (`UNAVAILABLE` in offline preview) & schema references. |
| `app/reproducibility/page.tsx` | Server page at `/reproducibility` linking `/research`, `/verify`, and `/workbench`. |
| `tests/phase-g-reproducibility-bluequbit-peaked.test.mjs` | 4 Node test cases verifying dry-run defaults, live auth/approval/budget/alias gates, `UNAVAILABLE`/`EMPTY` Neon states, `"1010"` local peaked recovery, and `>12q` refusal. |

---

## 2. Verification Results (`task-703`, Freshly Executed After Final Edit)

| Check | Command | Observed Result |
|---|---|---|
| Prospective inventory check | `node scripts/import-prospective.mjs --check` | **`Verified 116 prospective circuits`** (exit `0`) |
| TypeScript route generation & check | `npx next typegen && npx tsc --noEmit` | **Exit `0` (`0` errors)** (`$EV/logs/qide_phase_g_tsc.log`) |
| ESLint on Phase G files | `npx eslint lib/bluequbit/staging-contract.ts ... tests/phase-g-reproducibility-bluequbit-peaked.test.mjs` | **Exit `0` (`0` errors)** (`$EV/logs/qide_phase_g_eslint.log`) |
| Full Node test suite | `node scripts/run-tests.mjs` | **`625/625` passed, `0` failed, `0` skipped** (`5480.58ms`; `$EV/logs/qide_phase_g_tests.log`) |
| Next.js production build | `npx next build` | **Exit `0`** (`/reproducibility` compiled & statically prerendered; `$EV/logs/qide_phase_g_build.log`) |
| Local loopback HTTP smoke test (ephemeral `:3199`) | `npx next start -H 127.0.0.1 -p 3199` (PID terminated on exit; `:3000` untouched) | **`GET /reproducibility -> 200`** (`len=45527`, disclosure check `True`), **`/research -> 200`**, **`/workbench -> 200`**, **`/verify -> 200`** |
