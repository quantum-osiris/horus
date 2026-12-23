# HORUS Engineering Takeover v2 — Phase F Neon Verification & Integration Report

**Date (UTC):** `2026-12-21`
**Session Live Neon Spend:** **`$0.00`** (`0` branches created against live Neon API; default `dry_run=True`)
**Cloned Template Location (`$EV`):** `/home/osiris/.horus/evidence/p0-wsl-20261221T162618Z-f68b7885/neon-branch-receipt-template` (`commit 3c63957`)

---

## 1. Account & Plan Status (Read-Only Neon API v2 Check, No Plan Change Performed)

| Endpoint | Observed Status | Findings |
|---|---|---|
| `GET /users/me` | `200` | Account: `osiris.dnalang@gmail.com` (`id: 9ae81bd1-...`, user-level `plan: free`, `projects_limit: 0`, auth providers: `vercelmp`, `github`, `keycloak`, `google`, `chatgpt`). Notice `engineering@quantumosiris.com` is NOT bound to this API key. |
| `GET /users/me/organizations` | `200` | Organization: `org-divine-queen-98881623` (`name: "Vercel: osirisdnalang-3344's projects"`, `managed_by: "vercel"`, **`plan: "launch"`**, `updated_at: "2026-12-21T23:17:16Z"`). |
| `GET /projects?org_id=org-divine-queen-98881623` | `200` | `6` projects observed: `late-night-sage` (PG 18), `neon-lime-island` (PG 18), `neon-erin-queen` (PG 18), `neon-sky-cloud` (PG 18), `neon-teal-door` (PG 18), `neon-aqua-engine` (PG 17). Note: `GET /projects` without `org_id` returns `HTTP 400 Bad Request`; `GET /organizations/{id}/subscriptions` returns `404`. |

---

## 2. Independent Verification of `quantum-osiris/neon-branch-receipt-template`

All 7 template claims were verified directly from source (`nbr/*.py`, `checks/*`), sample receipt (`receipts/2026-12-18-neon-run.json`), test suite, and `nbr verify` CLI:

1. **Create throwaway branch & 30-minute expiry (`PASS`)**: `nbr/neon_api.py` (`create_branch_body`) sets `"expires_at"` and `"endpoints": [{"type": "read_write"}]`; `nbr/cli.py` sets `--ttl-minutes` default `30`; `receipts/2026-12-18-neon-run.json` shows `branch_created_at: 2026-12-18T20:09:40Z`, `branch_expires_at: 2026-12-18T20:39:09Z` (~30m window).
2. **Deterministic migration (`PASS`)**: `nbr/checks.py` computes SHA-256 over `checks/plan.json` and `checks/001_migration.sql`; `nbr/executor.py` runs each migration file inside one transaction (`with conn.transaction(): conn.execute(step.sql_text)`).
3. **SQL checks (`PASS`)**: `assert_row_totals.sql` (`[["3", "17"]]`), `assert_constraint.sql` (`[["receipt_demo_items_qty_check", "CHECK ((qty >= 0))"]]`), and `observe_server_version.sql` (`[["18"]]`) normalize values via `normalize_rows` (`::text`) and record `rows_sha256` & `expect_sha256`.
4. **Branch delete (`PASS`)**: `nbr/cli.py` executes `api.delete_branch(...)` and `api.wait_for_operations(...)` inside a `finally:` block so teardown still runs after query failure.
5. **Confirm deletion (`PASS`)**: `nbr/neon_api.py` (`get_branch_status`) checks HTTP status expecting `404`; `teardown["ok"]` is `True` only when `status == 404` (`2026-12-18-neon-run.json` records `GET ... returned HTTP 404 branch not found`).
6. **Signed receipt (`PASS`)**: `nbr/receipt.py` signs `neon-branch-receipt/v1\0` + RFC 8785 canonical JSON of `body` with `Ed25519`, verifies internal consistency (`outcome`, plan order, `rows_sha256`), and strips secrets (`postgresql://`, `postgres://`, `npg_`, `password`, `connection_uri`, `api_key`).
7. **Public-key verify CLI & suite (`PASS` with note)**:
   - `python -m nbr verify receipts/2026-12-18-neon-run.json --pubkey receipts/2026-12-18-signer.pub --plan checks/plan.json` exited `0` (`OK: signature valid, key_id c469fc0f...`).
   - Template `pytest`: **`13 passed, 3 skipped`** (`3` local-PG end-to-end tests skipped because local `postgres` server binaries `PG_BIN` are absent on WSL).
   - **Honesty & API Gap Findings**: Template README explicitly states that `nbr run` (direct `neon-api+psycopg`) was tested against a mock Neon HTTP server + local PG 16, whereas `receipts/2026-12-18-neon-run.json` came from `nbr record` after Neon MCP calls. Template lacks dry-run mode, protected/production branch refusal before deletion, least-privilege role enforcement (`neondb_owner` is default), orphan-branch sweeping, and failure-injection tests.

---

## 3. HORUS Ephemeral Branch-Receipt Integration & Failure-Injection Results

| Artifact | Purpose & Safeguards |
|---|---|
| `src/horus/integrations/sql/001_horus_experiments.sql` | Idempotent `CREATE TABLE IF NOT EXISTS` schema (`horus_experiment_manifests`, `horus_experiment_jobs`, `horus_experiment_results`, `horus_signed_receipts`) with `CHECK` constraints on valid R6 `tier` values, `shots >= 0`, `cost_estimate_cents >= 0`, and FK cascades. |
| `src/horus/integrations/neon_branch_receipt.py` | Reuses HORUS shared `ExperimentManifest`, `SignedReceipt` (`horus.experiment-receipt.v1`), and `ProvenanceArchive`: `dry_run=True` default (verifies SQL schema/constraints/fixtures against in-memory SQLite at `$0.00`), enforces `ephemeral` branch prefix `horus-ephemeral-` & refuses protected/production targets (`main`, `master`, `prod`, `production`, `default`, prod DSNs), rejects superuser roles (`postgres`, `rdsadmin`, `neon_superuser`) and defaults to scoped `horus_runner`, requires `1 <= ttl_minutes <= 30`, wraps branch execution in `try/finally` delete + operation wait + HTTP `404` confirm (retrying delete once on transient error), exposes `sweep_orphan_branches`, scrubs secret URIs/passwords/tokens recursively (`redact_secrets`), models conservative upper-bound run cost in integer cents, and logs hash-chained `neon_audit.jsonl`. |
| `tests/test_neon_branch_receipt.py` | **12 passed in `0.15s`**: covers dry-run verification, idempotent double-execution, policy refusals, `sweep_orphan_branches`, secret redaction, and **9 parametrized failure-injection scenarios** (`create_branch`, `wait_operations`, `connection_uri`, `sql_migration`, `sql_acceptance`, `receipt_signing`, `delete_branch_once`, `confirm_404`, `delete_branch_always`) confirming **0 orphan branches** and zero plaintext credentials in audit logs. |
