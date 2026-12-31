# [DRAFT — DO NOT SEND OR PUBLISH] Neon Ephemeral Branch Verification & API Feedback

**Prepared by:** Agile Defense Systems LLC / HORUS Engineering  
**Status:** Internal draft only — do not send or publish without explicit operator approval. Zero live Neon charges incurred.

---

## 1. Summary of Verified Ephemeral Branch-Receipt Workflow
We audited `quantum-osiris/neon-branch-receipt-template` (`commit 3c63957`) end-to-end and extended its pattern inside HORUS (`src/horus/integrations/neon_branch_receipt.py` + `src/horus/integrations/sql/001_horus_experiments.sql`):
- **Template Audit (`7/7` workflow properties verified in code & sample receipt `2026-12-18-neon-run.json`):** Throwaway branch creation (`POST /branches`), deterministic single-transaction migration, normalized (`::text`) SQL assertions, `try/finally` branch deletion, `GET` `HTTP 404` deletion confirmation, `30`-minute `expires_at` fail-safe, and `Ed25519` over RFC 8785 canonical receipts verified by CLI (`python -m nbr verify` -> `OK: signature valid`; template `pytest`: `13 passed, 3 skipped` where `3` skips reflect absent local `PG_BIN`).
- **HORUS Production Additions & 9-Stage Failure Injection:** Enforces `dry_run=True` default (verifying schema, `CHECK` constraints, and idempotent fixtures against SQLite at `$0.00`), rejects protected branches (`main`, `master`, `prod`, `production`, `default`) and production DSNs, rejects superuser DB roles, sweeps expired `horus-ephemeral-*` orphan branches, and passes **12/12 unit & failure-injection tests** (faults injected at branch create, wait operations, connection URI, migration, SQL acceptance, receipt signing, transient delete error, confirm 404, and permanent delete failure — leaving `0` orphan branches and zero plaintext credentials in `neon_audit.jsonl`).

## 2. Actionable API & Template Developer Experience Feedback
Observed during read-only account checks (`osiris.dnalang@gmail.com`) and integration engineering:
1. **User vs Organization Plan Ambiguity:** `GET /users/me` returns `"plan": "free"` with `projects_limit: 0`, whereas `GET /users/me/organizations` reveals the linked Vercel-managed org (`org-divine-queen-98881623`, holding all `6` projects) is actually on `"plan": "launch"`. Tooling that inspects only `/users/me` misdiagnoses billing eligibility.
2. **Project Listing Requires Explicit `org_id`:** `GET /projects` without `?org_id=...` returns `HTTP 400 Bad Request` for org-scoped API keys, while `GET /projects?org_id=...` succeeds (`HTTP 200`).
3. **Missing Subscriptions Inspection Route:** `GET /organizations/{id}/subscriptions` returned `HTTP 404 ("this route does not exist")` under REST v2.
4. **Template Hardening Gaps Identified:** `neon-branch-receipt-template` executes live writes without a `--dry-run` gate, defaults to `neondb_owner` rather than a scoped non-owner role, and lacks an expired-branch sweeper (`list_branches`). All four were implemented cleanly in HORUS without duplicating Neon.
