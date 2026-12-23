# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Phase F ephemeral Neon branch workflow with 30m TTL, failure-safe cleanup, and signed receipts."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from horus.engine.bridge_receipts import jcs_dumps
from horus.research.contracts import (
    ExecutionTier,
    ExperimentManifest,
    ProvenanceArchive,
    SignedReceipt,
)

DEFAULT_NEON_BASE_URL = "https://console.neon.tech/api/v2"
EPHEMERAL_BRANCH_PREFIX = "horus-ephemeral-"
PROTECTED_BRANCH_NAMES = frozenset({"main", "master", "prod", "production", "default", "primary"})
FORBIDDEN_SUPERUSER_ROLES = frozenset({"postgres", "rdsadmin", "neon_superuser"})
MAX_TTL_MINUTES = 30
SCHEMA_SQL_PATH = Path(__file__).resolve().parent / "sql" / "001_horus_experiments.sql"

_SECRET_SUBSTRINGS = (
    ("postgresql://", "[REDACTED_PG_URI]"),
    ("postgres://", "[REDACTED_PG_URI]"),
)
_SECRET_PATTERNS = (
    re.compile(r"napi_[A-Za-z0-9_-]{8,}"),
    re.compile(r"npg_[A-Za-z0-9_-]{8,}"),
    re.compile(r"Bearer\s+[A-Za-z0-9._-]{8,}"),
    re.compile(r"postgres(?:ql)?://[^\s\"'<>]+"),
)
_SENSITIVE_KEY_NAMES = frozenset({
    "password", "connection_uri", "connection_uris", "uri", "dsn", "api_key", "secret", "token",
})


class NeonPolicyError(ValueError):
    """Raised when an operation targets production, violates role bounds, or omits expiry."""


class NeonWorkflowError(RuntimeError):
    """Raised when a Neon API or SQL workflow step fails (after cleanup)."""


def redact_secrets(value: Any) -> Any:
    """Recursively redact DSNs, bearer tokens, passwords, and API keys from logs/receipts."""
    if isinstance(value, str):
        text = value
        for rx in _SECRET_PATTERNS:
            text = rx.sub("[REDACTED_SECRET]", text)
        for marker, repl in _SECRET_SUBSTRINGS:
            if marker in text:
                text = text.replace(marker, repl)
        return text
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            if str(k).lower() in _SENSITIVE_KEY_NAMES:
                out[k] = "[REDACTED]"
            else:
                out[k] = redact_secrets(v)
        return out
    if isinstance(value, list):
        return [redact_secrets(item) for item in value]
    return value


def neon_key_fingerprint(env_var: str = "NEON_API_KEY") -> dict[str, Any]:
    raw = os.environ.get(env_var, "")
    if not raw.strip():
        return {"env_var": env_var, "present": False, "sha256_prefix": None}
    return {
        "env_var": env_var,
        "present": True,
        "sha256_prefix": hashlib.sha256(raw.strip().encode("utf-8")).hexdigest()[:12],
    }


def validate_ephemeral_target(
    *,
    branch_name: str,
    role_name: str,
    ttl_minutes: int,
    allow_owner_role: bool = False,
    target_dsn_hint: str = "",
) -> None:
    """Enforce production isolation, least-privilege DB role, and <=30m branch expiry."""
    bname = (branch_name or "").strip().lower()
    if not bname or bname in PROTECTED_BRANCH_NAMES or any(
        tok in bname for tok in ("prod", "production", "main-db")
    ):
        raise NeonPolicyError(f"refusing protected/production branch target: {branch_name!r}")
    if not bname.startswith(EPHEMERAL_BRANCH_PREFIX):
        raise NeonPolicyError(
            f"ephemeral branch name must start with {EPHEMERAL_BRANCH_PREFIX!r} (got {branch_name!r})"
        )
    if target_dsn_hint and any(tok in target_dsn_hint.lower() for tok in ("prod", "production")):
        raise NeonPolicyError("production database DSN is never a permitted target")

    role = (role_name or "").strip().lower()
    if not role or role in FORBIDDEN_SUPERUSER_ROLES:
        raise NeonPolicyError(f"least-privilege guard rejected high-privilege DB role: {role_name!r}")
    if role == "neondb_owner" and not allow_owner_role:
        raise NeonPolicyError(
            "least-privilege guard prefers dedicated scoped role over 'neondb_owner' unless allow_owner_role=True"
        )

    if type(ttl_minutes) is not int or not (1 <= ttl_minutes <= MAX_TTL_MINUTES):
        raise NeonPolicyError(f"ttl_minutes must be in [1, {MAX_TTL_MINUTES}] (got {ttl_minutes!r})")


def estimate_branch_run_cost_cents(*, compute_cu: float = 0.25, ttl_minutes: int = 30) -> dict[str, Any]:
    """Conservative upper-bound cost model in integer cents (Launch compute ~$0.14/CU-hr)."""
    # Upper-bound assuming full TTL active (autosuspend reduces real usage further; free tier covers allowance).
    hours = max(1, ttl_minutes) / 60.0
    usd = compute_cu * hours * 0.14
    cents = max(1, int(round(usd * 100)))
    return {
        "compute_cu": compute_cu,
        "ttl_minutes": ttl_minutes,
        "upper_bound_cost_cents": cents,
        "note": "Upper-bound model assuming zero autosuspend over full TTL; dry_run=True incurs $0.00.",
    }


class NeonHTTPClient:
    """Stdlib Neon API v2 client supporting injection for zero-network verification."""

    def __init__(self, api_key: str, base_url: str = DEFAULT_NEON_BASE_URL, timeout: float = 20.0) -> None:
        if not api_key.strip():
            raise NeonPolicyError("NEON_API_KEY must be set for live API access")
        self._key = api_key.strip()
        self._base = base_url.rstrip("/")
        self._timeout = timeout

    def _req(self, method: str, path: str, body: Any = None, query: dict[str, str] | None = None) -> Any:
        url = self._base + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        payload = None if body is None else json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=payload, method=method)
        req.add_header("Authorization", f"Bearer {self._key}")
        req.add_header("Accept", "application/json")
        if payload is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self._timeout) as resp:
                raw = resp.read().decode("utf-8") or "null"
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            detail = redact_secrets(exc.read().decode("utf-8", errors="replace")[:300])
            raise NeonWorkflowError(f"Neon HTTP {exc.code}: {detail}") from exc

    def list_branches(self, project_id: str) -> list[dict[str, Any]]:
        return list(self._req("GET", f"/projects/{project_id}/branches").get("branches") or [])

    def create_branch(
        self, project_id: str, name: str, parent_id: str | None, expires_at: str
    ) -> dict[str, Any]:
        branch: dict[str, Any] = {"name": name, "expires_at": expires_at}
        if parent_id:
            branch["parent_id"] = parent_id
        return self._req("POST", f"/projects/{project_id}/branches", {"branch": branch, "endpoints": [{"type": "read_write"}]})

    def wait_for_operations(self, project_id: str, operation_ids: list[str]) -> None:
        for op_id in operation_ids:
            op = self._req("GET", f"/projects/{project_id}/operations/{op_id}")["operation"]
            if op.get("status") in {"failed", "error", "cancelled"}:
                raise NeonWorkflowError(f"Neon operation {op_id} failed: {op.get('status')}")

    def connection_uri(self, project_id: str, branch_id: str, database: str, role: str) -> str:
        res = self._req(
            "GET",
            f"/projects/{project_id}/connection_uri",
            query={"branch_id": branch_id, "database_name": database, "role_name": role},
        )
        return str(res["uri"])

    def delete_branch(self, project_id: str, branch_id: str) -> dict[str, Any]:
        return self._req("DELETE", f"/projects/{project_id}/branches/{branch_id}")

    def get_branch_status(self, project_id: str, branch_id: str) -> int:
        try:
            self._req("GET", f"/projects/{project_id}/branches/{branch_id}")
            return 200
        except NeonWorkflowError as exc:
            if "HTTP 404" in str(exc):
                return 404
            raise


def run_schema_and_acceptance_sql(
    conn: Any,
    *,
    manifest: ExperimentManifest,
    raw_counts: dict[str, int],
    receipt_stub: dict[str, str],
) -> dict[str, Any]:
    """Deterministically apply idempotent SQL schema, seed fixtures, and run SQL acceptance assertions."""
    schema_sql = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    schema_sha256 = hashlib.sha256(schema_sql.encode("utf-8")).hexdigest()

    # Apply schema statement-by-statement for both psycopg and sqlite3 compatibility
    clean_sql = "\n".join(
        ln for ln in schema_sql.splitlines() if not ln.lstrip().startswith("--")
    )
    statements = [stmt.strip() for stmt in clean_sql.split(";") if stmt.strip()]
    for stmt in statements:
        conn.execute(stmt)

    # Idempotent fixture inserts (safe to replay twice without duplicates)
    m_dict = manifest.to_dict()
    conn.execute(
        """
        INSERT INTO horus_experiment_manifests
            (manifest_id, manifest_sha256, source_hash, compiler_revision, circuit_hash,
             backend, shots, seed, tier, cost_estimate_cents, approval_ref, analysis_plan_hash, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(manifest_id) DO NOTHING
        """ if isinstance(conn, sqlite3.Connection) else
        """
        INSERT INTO horus_experiment_manifests
            (manifest_id, manifest_sha256, source_hash, compiler_revision, circuit_hash,
             backend, shots, seed, tier, cost_estimate_cents, approval_ref, analysis_plan_hash, created_at)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (manifest_id) DO NOTHING
        """,
        (
            m_dict["manifest_id"],
            manifest.manifest_sha256(),
            m_dict["source_hash"],
            m_dict["compiler_revision"],
            m_dict["circuit_hash"],
            m_dict["backend"],
            m_dict["shots"],
            m_dict["seed"],
            m_dict["tier"],
            m_dict["cost_estimate_cents"],
            m_dict["approval_ref"],
            m_dict["analysis_plan_hash"],
            m_dict["created_at"],
        ),
    )

    job_id = f"job_{manifest.manifest_id}"
    placeholder = "?" if isinstance(conn, sqlite3.Connection) else "%s"
    conn.execute(
        f"""
        INSERT INTO horus_experiment_jobs (job_id, manifest_id, provider, external_job_id, status, created_at)
        VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})
        ON CONFLICT (job_id) DO NOTHING
        """,
        (job_id, m_dict["manifest_id"], "local", job_id, "COMPLETED", m_dict["created_at"]),
    )

    counts_json = json.dumps(raw_counts, sort_keys=True)
    counts_sha = hashlib.sha256(counts_json.encode("utf-8")).hexdigest()
    top_bs = max(raw_counts.items(), key=lambda kv: kv[1])[0] if raw_counts else ""
    total_shots = sum(int(v) for v in raw_counts.values())
    result_id = f"res_{manifest.manifest_id}"
    conn.execute(
        f"""
        INSERT INTO horus_experiment_results
            (result_id, job_id, raw_counts_json, raw_counts_sha256, total_shots, top_bitstring, recorded_at)
        VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})
        ON CONFLICT (result_id) DO NOTHING
        """,
        (result_id, job_id, counts_json, counts_sha, total_shots, top_bs, m_dict["created_at"]),
    )

    conn.execute(
        f"""
        INSERT INTO horus_signed_receipts
            (receipt_id, manifest_id, tier, payload_sha256, key_id, signature_hex, verified_at)
        VALUES ({placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder}, {placeholder})
        ON CONFLICT (receipt_id) DO NOTHING
        """,
        (
            receipt_stub["receipt_id"],
            m_dict["manifest_id"],
            m_dict["tier"],
            receipt_stub["payload_sha256"],
            receipt_stub["key_id"],
            receipt_stub["signature_hex"],
            m_dict["created_at"],
        ),
    )

    # Acceptance SQL checks: verify counts and verify negative cost CHECK constraint rejects invalid writes
    row_counts = {}
    for tbl in (
        "horus_experiment_manifests",
        "horus_experiment_jobs",
        "horus_experiment_results",
        "horus_signed_receipts",
    ):
        row = conn.execute(f"SELECT COUNT(*) FROM {tbl}").fetchone()
        row_counts[tbl] = int(row[0])
        if row_counts[tbl] < 1:
            raise NeonWorkflowError(f"acceptance SQL check failed: table {tbl} has 0 rows")

    constraint_rejected = False
    try:
        conn.execute(
            f"""
            INSERT INTO horus_experiment_manifests
                (manifest_id, manifest_sha256, source_hash, compiler_revision, circuit_hash,
                 backend, shots, seed, tier, cost_estimate_cents, approval_ref, analysis_plan_hash, created_at)
            VALUES ({','.join([placeholder] * 13)})
            """,
            ("bad_neg", "f" * 64, "a" * 64, "rev", "b" * 64, "cpu", 10, 1, "IDEAL SIM", -5, "no", "c" * 64, m_dict["created_at"]),
        )
    except Exception:
        constraint_rejected = True
    if not constraint_rejected:
        raise NeonWorkflowError("CHECK constraint check failed: negative cost was accepted")

    return {
        "schema_sha256": schema_sha256,
        "row_counts": row_counts,
        "negative_cost_constraint_rejected": constraint_rejected,
        "top_bitstring": top_bs,
        "total_shots": total_shots,
    }


def sweep_orphan_branches(
    client: Any,
    project_id: str,
    *,
    now_utc: datetime | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Identify and delete expired/abandoned horus-ephemeral-* branches; never touch protected branches."""
    now = now_utc or datetime.now(UTC)
    branches = client.list_branches(project_id)
    candidates: list[dict[str, Any]] = []
    deleted_ids: list[str] = []
    confirmed_404: list[str] = []

    for br in branches:
        bname = str(br.get("name") or "")
        bid = str(br.get("id") or "")
        if br.get("default") or br.get("protected") or bname.lower() in PROTECTED_BRANCH_NAMES:
            continue
        if not bname.startswith(EPHEMERAL_BRANCH_PREFIX):
            continue
        exp_raw = br.get("expires_at")
        expired = False
        if exp_raw:
            exp_dt = datetime.fromisoformat(str(exp_raw).replace("Z", "+00:00"))
            expired = exp_dt <= now
        else:
            # No expires_at on an ephemeral horus branch is itself an orphan violation
            expired = True
        if expired:
            candidates.append({"branch_id": bid, "branch_name": bname, "expires_at": exp_raw})
            if not dry_run:
                del_res = client.delete_branch(project_id, bid)
                ops = [op["id"] for op in (del_res.get("operations") or []) if "id" in op]
                client.wait_for_operations(project_id, ops)
                deleted_ids.append(bid)
                if client.get_branch_status(project_id, bid) == 404:
                    confirmed_404.append(bid)

    return {
        "dry_run": dry_run,
        "candidates": candidates,
        "deleted_ids": deleted_ids,
        "confirmed_404": confirmed_404,
    }


@dataclass
class NeonBranchReceiptRunner:
    """Orchestrates HORUS task -> ephemeral branch -> SQL -> cleanup -> signed receipt + audit log."""

    audit_log_path: Path
    archive_root: Path
    client: Any | None = None
    pg_connect_fn: Callable[[str], Any] | None = None

    def _append_audit(self, event: dict[str, Any]) -> dict[str, Any]:
        clean = redact_secrets(dict(event))
        prev = "0" * 64
        if self.audit_log_path.is_file():
            lines = [ln.strip() for ln in self.audit_log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if lines:
                prev = str(json.loads(lines[-1])["entry_sha256"])
        clean["prev_sha256"] = prev
        clean["entry_sha256"] = hashlib.sha256(jcs_dumps(clean)).hexdigest()
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(clean, sort_keys=True) + "\n")
        return clean

    def run_ephemeral_check(
        self,
        *,
        task_id: str,
        project_id: str,
        manifest: ExperimentManifest,
        raw_counts: dict[str, int],
        branch_name: str | None = None,
        parent_branch_id: str | None = None,
        database_name: str = "neondb",
        role_name: str = "horus_runner",
        allow_owner_role: bool = False,
        ttl_minutes: int = 30,
        dry_run: bool = True,
        target_dsn_hint: str = "",
    ) -> dict[str, Any]:
        """Run isolated schema/fixture/acceptance workflow with strict cleanup on every failure path."""
        ts_slug = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        bname = branch_name or f"{EPHEMERAL_BRANCH_PREFIX}{task_id}-{ts_slug}"
        validate_ephemeral_target(
            branch_name=bname,
            role_name=role_name,
            ttl_minutes=ttl_minutes,
            allow_owner_role=allow_owner_role,
            target_dsn_hint=target_dsn_hint,
        )
        cost_est = estimate_branch_run_cost_cents(ttl_minutes=ttl_minutes)
        now = datetime.now(UTC)
        expires_at = (now + timedelta(minutes=ttl_minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")

        if dry_run:
            # Verify SQL & constraints locally against ephemeral in-memory SQLite without calling Neon API
            conn = sqlite3.connect(":memory:")
            try:
                sql_res = run_schema_and_acceptance_sql(
                    conn,
                    manifest=manifest,
                    raw_counts=raw_counts,
                    receipt_stub={
                        "receipt_id": f"rcpt_{task_id}",
                        "payload_sha256": manifest.manifest_sha256(),
                        "key_id": "pending",
                        "signature_hex": "pending",
                    },
                )
            finally:
                conn.close()

            receipt = SignedReceipt.create(
                payload=redact_secrets({
                    "task_id": task_id,
                    "project_id": project_id,
                    "branch_name": bname,
                    "branch_expires_at": expires_at,
                    "role_name": role_name,
                    "dry_run": True,
                    "sql_verification": sql_res,
                    "estimated_cost_cents": cost_est["upper_bound_cost_cents"],
                    "actual_cost_cents": 0,
                }),
                tier=ExecutionTier.IDEAL_SIM,
                hardware=False,
                receipt_filename=str(self.archive_root / task_id / "receipt.json"),
            )
            idx = ProvenanceArchive.write_bundle(
                self.archive_root / task_id,
                manifest=manifest,
                raw_counts=raw_counts,
                analysis_code_sha256=sql_res["schema_sha256"],
                receipt=receipt,
            )
            audit = self._append_audit({
                "task_id": task_id,
                "project_id": project_id,
                "branch_name": bname,
                "dry_run": True,
                "outcome": "DRY_RUN_SQL_VERIFIED",
                "estimated_cost_cents": cost_est["upper_bound_cost_cents"],
                "actual_cost_cents": 0,
            })
            return {
                "status": "DRY_RUN",
                "tier": receipt.tier.value,
                "branch_name": bname,
                "expires_at": expires_at,
                "spent_cents": 0,
                "sql_verification": sql_res,
                "receipt": receipt.to_dict(),
                "archive_dir": str(self.archive_root / task_id),
                "archive_index": idx,
                "audit_entry": audit,
            }

        # Live or injected Neon API lifecycle with mandatory try/finally cleanup
        if self.client is None:
            raise NeonPolicyError("live client instance is required when dry_run=False")
        created = self.client.create_branch(project_id, bname, parent_branch_id, expires_at)
        branch = created["branch"]
        branch_id = str(branch["id"])
        op_ids = [op["id"] for op in (created.get("operations") or []) if "id" in op]

        teardown: dict[str, Any] = {"branch_id": branch_id, "ok": False}
        sql_res: dict[str, Any] | None = None
        run_error: str | None = None

        try:
            self.client.wait_for_operations(project_id, op_ids)
            conn_uri = self.client.connection_uri(project_id, branch_id, database_name, role_name)
            if self.pg_connect_fn is None:
                raise NeonWorkflowError("pg_connect_fn is required when executing SQL on Neon branch")
            conn = self.pg_connect_fn(conn_uri)
            del conn_uri
            try:
                sql_res = run_schema_and_acceptance_sql(
                    conn,
                    manifest=manifest,
                    raw_counts=raw_counts,
                    receipt_stub={
                        "receipt_id": f"rcpt_{task_id}",
                        "payload_sha256": manifest.manifest_sha256(),
                        "key_id": "pending",
                        "signature_hex": "pending",
                    },
                )
            finally:
                if hasattr(conn, "close"):
                    conn.close()
        except Exception as exc:
            run_error = str(redact_secrets(f"{type(exc).__name__}: {exc}"))
        finally:
            # Always delete branch and confirm 404 even if SQL/ops failed
            del_attempts = 0
            last_td_err: str | None = None
            while del_attempts < 2:
                del_attempts += 1
                try:
                    del_res = self.client.delete_branch(project_id, branch_id)
                    del_ops = [op["id"] for op in (del_res.get("operations") or []) if "id" in op]
                    self.client.wait_for_operations(project_id, del_ops)
                    status_after = self.client.get_branch_status(project_id, branch_id)
                    teardown = {
                        "branch_id": branch_id,
                        "status_after_delete": status_after,
                        "ok": status_after == 404,
                    }
                    last_td_err = None
                    break
                except Exception as td_exc:
                    last_td_err = str(redact_secrets(f"{type(td_exc).__name__}: {td_exc}"))
                    time.sleep(0.01)
            if last_td_err is not None:
                teardown = {"branch_id": branch_id, "ok": False, "error": last_td_err}

        receipt_payload = redact_secrets({
            "task_id": task_id,
            "project_id": project_id,
            "branch_id": branch_id,
            "branch_name": bname,
            "branch_expires_at": branch.get("expires_at") or expires_at,
            "role_name": role_name,
            "sql_verification": sql_res,
            "teardown": teardown,
            "run_error": run_error,
            "estimated_cost_cents": cost_est["upper_bound_cost_cents"],
        })
        receipt = SignedReceipt.create(
            payload=receipt_payload,
            tier=ExecutionTier.CLOUD_SIM,
            hardware=False,
            cloud=True,
            receipt_filename=str(self.archive_root / task_id / "receipt.json"),
        )
        idx = ProvenanceArchive.write_bundle(
            self.archive_root / task_id,
            manifest=manifest,
            raw_counts=raw_counts,
            analysis_code_sha256=(sql_res or {}).get("schema_sha256", hashlib.sha256(SCHEMA_SQL_PATH.read_bytes()).hexdigest()),
            receipt=receipt,
        )
        audit = self._append_audit({
            "task_id": task_id,
            "project_id": project_id,
            "branch_id": branch_id,
            "teardown_ok": teardown.get("ok"),
            "run_error": run_error,
            "estimated_cost_cents": cost_est["upper_bound_cost_cents"],
        })

        if run_error is not None or not teardown.get("ok"):
            raise NeonWorkflowError(f"Neon workflow failed (teardown_ok={teardown.get('ok')}): {run_error or teardown.get('error')}")

        return {
            "status": "COMPLETED",
            "tier": receipt.tier.value,
            "branch_id": branch_id,
            "teardown": teardown,
            "sql_verification": sql_res,
            "receipt": receipt.to_dict(),
            "archive_dir": str(self.archive_root / task_id),
            "archive_index": idx,
            "audit_entry": audit,
        }
