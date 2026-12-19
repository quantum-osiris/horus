# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Single Authoritative Acceptance Contract & Receipt Verification Authority (HORUS S10.1 ACT-02).

Enforces strict separation between untrusted/internal candidate readiness and final
independent acceptance:
- Engineering workers (`NativeHorusEngine`, external CLI adapters, LLM turns) can at most
  reach `INTERNAL_CHECKS_PASSED` / `INDEPENDENT_VERIFICATION_PENDING` and NEVER issue
  `VERIFIED_SUCCESS`.
- Only `AuthoritativeVerificationAuthority` (with an authorized verifier identity) may
  transition a candidate to `VERIFIED_SUCCESS` after minting and validating an RFC 8785
  JCS-canonical `AuthoritativeAcceptanceReceipt` bound to all 9 mandatory provenance digests.
- Missing, malformed, unauthorized, stale, mismatched, vacuous, or replayed receipts fail closed.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path
from typing import Any, Mapping, Sequence

from horus.db import utc_now_iso
from horus.engine.bridge_receipts import jcs_dumps
from horus.quality.diagnostics import is_adapter_pollution_path
from horus.quality.procedures import _snapshot_hashes, _snapshot_workspace_bytes
from horus.security import normalize_rel_posix

ACCEPTANCE_RECEIPT_SCHEMA = "horus.acceptance-receipt.v2"
AUTHORITATIVE_VERIFIER_VERSION = "horus-authoritative-verifier/2.0"

AUTHORIZED_VERIFIER_IDENTITIES: frozenset[str] = frozenset(
    {
        "horus.authority.independent_repo_verifier",
        "horus.authority.sealed_benchmark_verifier",
    }
)

FORBIDDEN_WORKER_ISSUERS: frozenset[str] = frozenset(
    {
        "model",
        "llm",
        "worker",
        "native_horus",
        "horus-pqe",
        "aider",
        "opencode",
        "vibe",
        "pi",
        "codex",
        "antigravity",
        "goose",
        "internal_candidate_runner",
    }
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class AcceptanceLifecycleState(StrEnum):
    """Canonical S10.1 lifecycle states separating internal readiness from final acceptance."""

    PROPOSED = "PROPOSED"
    IMPLEMENTING = "IMPLEMENTING"
    CANDIDATE_READY = "CANDIDATE_READY"
    INTERNAL_CHECKS_PASSED = "INTERNAL_CHECKS_PASSED"
    INDEPENDENT_VERIFICATION_PENDING = "INDEPENDENT_VERIFICATION_PENDING"
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"
    EXECUTION_TIMEOUT = "EXECUTION_TIMEOUT"
    ENVIRONMENT_FAILURE = "ENVIRONMENT_FAILURE"


ALLOWED_LIFECYCLE_TRANSITIONS: dict[AcceptanceLifecycleState, frozenset[AcceptanceLifecycleState]] = {
    AcceptanceLifecycleState.PROPOSED: frozenset(
        {
            AcceptanceLifecycleState.IMPLEMENTING,
            AcceptanceLifecycleState.BLOCKED,
            AcceptanceLifecycleState.ENVIRONMENT_FAILURE,
        }
    ),
    AcceptanceLifecycleState.IMPLEMENTING: frozenset(
        {
            AcceptanceLifecycleState.CANDIDATE_READY,
            AcceptanceLifecycleState.REJECTED,
            AcceptanceLifecycleState.BLOCKED,
            AcceptanceLifecycleState.EXECUTION_TIMEOUT,
            AcceptanceLifecycleState.ENVIRONMENT_FAILURE,
        }
    ),
    AcceptanceLifecycleState.CANDIDATE_READY: frozenset(
        {
            AcceptanceLifecycleState.IMPLEMENTING,
            AcceptanceLifecycleState.INTERNAL_CHECKS_PASSED,
            AcceptanceLifecycleState.REJECTED,
            AcceptanceLifecycleState.BLOCKED,
            AcceptanceLifecycleState.EXECUTION_TIMEOUT,
            AcceptanceLifecycleState.ENVIRONMENT_FAILURE,
        }
    ),
    AcceptanceLifecycleState.INTERNAL_CHECKS_PASSED: frozenset(
        {
            AcceptanceLifecycleState.INDEPENDENT_VERIFICATION_PENDING,
            AcceptanceLifecycleState.IMPLEMENTING,
            AcceptanceLifecycleState.REJECTED,
            AcceptanceLifecycleState.BLOCKED,
        }
    ),
    AcceptanceLifecycleState.INDEPENDENT_VERIFICATION_PENDING: frozenset(
        {
            AcceptanceLifecycleState.VERIFIED_SUCCESS,
            AcceptanceLifecycleState.REJECTED,
            AcceptanceLifecycleState.IMPLEMENTING,
            AcceptanceLifecycleState.BLOCKED,
            AcceptanceLifecycleState.EXECUTION_TIMEOUT,
            AcceptanceLifecycleState.ENVIRONMENT_FAILURE,
        }
    ),
    AcceptanceLifecycleState.REJECTED: frozenset(
        {
            AcceptanceLifecycleState.IMPLEMENTING,
            AcceptanceLifecycleState.BLOCKED,
        }
    ),
    AcceptanceLifecycleState.BLOCKED: frozenset(
        {
            AcceptanceLifecycleState.IMPLEMENTING,
            AcceptanceLifecycleState.REJECTED,
        }
    ),
    AcceptanceLifecycleState.VERIFIED_SUCCESS: frozenset(),
    AcceptanceLifecycleState.EXECUTION_TIMEOUT: frozenset(),
    AcceptanceLifecycleState.ENVIRONMENT_FAILURE: frozenset(),
}


class AcceptanceContractError(ValueError):
    """Raised when an acceptance state transition or receipt fails fail-closed validation."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"[{code}] {message}")
        self.code = code
        self.detail = message


ACCEPTANCE_LEDGER_SQL = """
CREATE TABLE IF NOT EXISTS authoritative_acceptance_receipts (
    receipt_id TEXT PRIMARY KEY,
    receipt_sha256 TEXT NOT NULL UNIQUE,
    nonce TEXT NOT NULL UNIQUE,
    task_id TEXT NOT NULL,
    verifier_identity TEXT NOT NULL,
    verifier_version TEXT NOT NULL,
    lifecycle_state TEXT NOT NULL,
    requirements_sha256 TEXT NOT NULL,
    initial_workspace_sha256 TEXT NOT NULL,
    final_source_tree_sha256 TEXT NOT NULL,
    protected_test_manifest_sha256 TEXT NOT NULL,
    receipt_json TEXT NOT NULL,
    issued_at TEXT NOT NULL
);
"""


def ensure_acceptance_ledger(conn: sqlite3.Connection) -> None:
    conn.executescript(ACCEPTANCE_LEDGER_SQL)
    conn.commit()


def jcs_sha256(value: Any) -> str:
    """Compute SHA-256 over RFC 8785 JCS canonical JSON bytes."""
    return hashlib.sha256(jcs_dumps(value)).hexdigest()


def compute_requirements_digest(objective: str, requirements: Sequence[Mapping[str, Any]] | None = None) -> str:
    """Compute canonical RFC 8785 digest over task objective and structured requirements."""
    norm_reqs = [
        {
            "id": str(r.get("id") or r.get("req_key") or f"R{idx + 1}"),
            "text": str(r.get("text") or r.get("behavior") or "").strip(),
            "mandatory": bool(r.get("mandatory", True)),
        }
        for idx, r in enumerate(requirements or ())
    ]
    return jcs_sha256({"objective": str(objective or "").strip(), "requirements": norm_reqs})


def compute_tree_digest_from_hashes(file_hashes: Mapping[str, str]) -> str:
    """Compute canonical RFC 8785 digest over clean workspace `{rel_path: sha256}` map."""
    clean = {
        str(k): str(v)
        for k, v in sorted(file_hashes.items())
        if not is_adapter_pollution_path(str(k))
    }
    return jcs_sha256(clean)


def compute_live_workspace_digest(workspace: str | Path) -> tuple[str, dict[str, str]]:
    """Capture current workspace file hashes (excluding adapter pollution) and return `(tree_sha256, hashes)`."""
    ws = Path(workspace).expanduser().resolve()
    raw_hashes = _snapshot_hashes(_snapshot_workspace_bytes(ws))
    clean = {k: v for k, v in sorted(raw_hashes.items()) if not is_adapter_pollution_path(k)}
    return jcs_sha256(clean), clean


def compute_protected_manifest_digest(
    file_hashes: Mapping[str, str],
    protected_tests: Sequence[str],
) -> tuple[str, dict[str, str]]:
    """Compute canonical RFC 8785 digest over `{protected_rel_path: sha256}`.

    Paths are normalised as the workspace hashes are, so a test in a dot-folder is found.
    """
    manifest: dict[str, str] = {}
    for rel in sorted({normalize_rel_posix(str(p)) for p in protected_tests if str(p).strip()}):
        manifest[rel] = str(file_hashes.get(rel) or "MISSING")
    return jcs_sha256(manifest), manifest


def capture_execution_environment_identity(*, sandbox_mode: str) -> dict[str, Any]:
    """Capture deterministic execution environment identity for receipt binding."""
    machine = platform.machine().lower()
    is_wsl = "microsoft" in platform.release().lower() or bool(os.environ.get("WSL_DISTRO_NAME"))
    if machine in {"aarch64", "arm64"}:
        node_label = "node_alpha_arm64"
    elif is_wsl:
        node_label = "node_beta_wsl2_x86_64"
    else:
        node_label = f"host_{platform.system().lower()}_{machine}"
    return {
        "node_identity": os.environ.get("HORUS_NODE_ID") or node_label,
        "platform_system": platform.system(),
        "platform_release": platform.release(),
        "architecture": machine,
        "python_version": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "sandbox_mode": str(sandbox_mode or "unknown"),
        "wsl2": bool(is_wsl),
    }


@dataclass(frozen=True)
class AuthoritativeAcceptanceReceipt:
    """Tamper-evident RFC 8785 JCS acceptance receipt bound to all 9 ACT-02 provenance fields."""

    schema: str
    receipt_id: str
    nonce: str
    task_id: str
    lifecycle_state: str
    requirements_sha256: str
    initial_workspace_sha256: str
    final_source_tree_sha256: str
    protected_test_manifest_sha256: str
    verifier_identity: str
    verifier_version: str
    collection_and_execution_counts: dict[str, int]
    individual_outcomes: list[dict[str, Any]]
    execution_environment: dict[str, Any]
    underlying_verification_receipt_id: str
    issued_at: str
    issued_epoch_ms: str
    receipt_sha256: str

    def preimage(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "receipt_id": self.receipt_id,
            "nonce": self.nonce,
            "task_id": self.task_id,
            "lifecycle_state": self.lifecycle_state,
            "requirements_sha256": self.requirements_sha256,
            "initial_workspace_sha256": self.initial_workspace_sha256,
            "final_source_tree_sha256": self.final_source_tree_sha256,
            "protected_test_manifest_sha256": self.protected_test_manifest_sha256,
            "verifier_identity": self.verifier_identity,
            "verifier_version": self.verifier_version,
            "collection_and_execution_counts": self.collection_and_execution_counts,
            "individual_outcomes": self.individual_outcomes,
            "execution_environment": self.execution_environment,
            "underlying_verification_receipt_id": self.underlying_verification_receipt_id,
            "issued_at": self.issued_at,
            "issued_epoch_ms": self.issued_epoch_ms,
        }

    def to_dict(self) -> dict[str, Any]:
        out = self.preimage()
        out["receipt_sha256"] = self.receipt_sha256
        return out


class ReplayRegistry:
    """Thread-safe anti-replay registry rejecting replayed receipt IDs, nonces, or hashes."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen_receipt_ids: set[str] = set()
        self._seen_nonces: set[str] = set()
        self._seen_hashes: set[str] = set()

    def check_and_consume(
        self,
        *,
        receipt_id: str,
        nonce: str,
        receipt_sha256: str,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        with self._lock:
            if (
                receipt_id in self._seen_receipt_ids
                or nonce in self._seen_nonces
                or receipt_sha256 in self._seen_hashes
            ):
                raise AcceptanceContractError(
                    "replayed_receipt",
                    f"Acceptance receipt {receipt_id!r} / nonce {nonce!r} has already been consumed",
                )
            if conn is not None:
                ensure_acceptance_ledger(conn)
                existing = conn.execute(
                    """
                    SELECT receipt_id FROM authoritative_acceptance_receipts
                    WHERE receipt_id = ? OR nonce = ? OR receipt_sha256 = ?
                    """,
                    (receipt_id, nonce, receipt_sha256),
                ).fetchone()
                if existing is not None:
                    raise AcceptanceContractError(
                        "replayed_receipt",
                        f"Acceptance receipt {receipt_id!r} already recorded in SQLite acceptance ledger",
                    )
            self._seen_receipt_ids.add(receipt_id)
            self._seen_nonces.add(nonce)
            self._seen_hashes.add(receipt_sha256)


DEFAULT_REPLAY_REGISTRY = ReplayRegistry()


def mint_authoritative_acceptance_receipt(
    *,
    verifier_identity: str,
    task_id: str,
    lifecycle_state: AcceptanceLifecycleState,
    requirements_sha256: str,
    initial_workspace_sha256: str,
    final_source_tree_sha256: str,
    protected_test_manifest_sha256: str,
    collected_tests: int,
    executed_tests: int,
    passed_tests: int,
    failed_tests: int,
    error_tests: int,
    skipped_tests: int = 0,
    individual_outcomes: Sequence[Mapping[str, Any]],
    sandbox_mode: str,
    underlying_verification_receipt_id: str,
    verifier_version: str = AUTHORITATIVE_VERIFIER_VERSION,
) -> AuthoritativeAcceptanceReceipt:
    """Mint an authoritative acceptance receipt. Only authorized verifier identities may call this."""
    ident = str(verifier_identity or "").strip()
    if ident in FORBIDDEN_WORKER_ISSUERS or ident not in AUTHORIZED_VERIFIER_IDENTITIES:
        raise AcceptanceContractError(
            "unauthorized_verifier_identity",
            f"Identity {ident!r} is not authorized to mint authoritative acceptance receipts",
        )
    if lifecycle_state not in {AcceptanceLifecycleState.VERIFIED_SUCCESS, AcceptanceLifecycleState.REJECTED}:
        raise AcceptanceContractError(
            "invalid_decision_state",
            f"Acceptance receipts may only record VERIFIED_SUCCESS or REJECTED decisions, got {lifecycle_state!r}",
        )

    counts = {
        "collected": int(collected_tests),
        "executed": int(executed_tests),
        "passed": int(passed_tests),
        "failed": int(failed_tests),
        "errors": int(error_tests),
        "skipped": int(skipped_tests),
    }
    outcomes_list = [dict(item) for item in individual_outcomes]
    if lifecycle_state == AcceptanceLifecycleState.VERIFIED_SUCCESS:
        if counts["collected"] < 1 or counts["executed"] < 1 or counts["passed"] < 1:
            raise AcceptanceContractError(
                "vacuous_verification",
                f"VERIFIED_SUCCESS requires collected>=1 and passed>=1, got {counts}",
            )
        if counts["failed"] > 0 or counts["errors"] > 0 or counts["passed"] + counts["skipped"] != counts["collected"]:
            raise AcceptanceContractError(
                "inconsistent_test_counts",
                f"VERIFIED_SUCCESS forbidden with failed/error/partial test counts: {counts}",
            )
        if not outcomes_list or not all(bool(o.get("passed")) for o in outcomes_list):
            raise AcceptanceContractError(
                "failed_individual_outcome",
                "VERIFIED_SUCCESS requires non-empty individual_outcomes with all checks passed",
            )

    rid = f"arcpt_{uuid.uuid4().hex[:16]}"
    nonce = uuid.uuid4().hex
    now_iso = datetime.now(timezone.utc).isoformat()
    epoch_ms = str(int(time.time() * 1000))
    env_id = capture_execution_environment_identity(sandbox_mode=sandbox_mode)

    draft = AuthoritativeAcceptanceReceipt(
        schema=ACCEPTANCE_RECEIPT_SCHEMA,
        receipt_id=rid,
        nonce=nonce,
        task_id=str(task_id).strip(),
        lifecycle_state=lifecycle_state.value,
        requirements_sha256=str(requirements_sha256),
        initial_workspace_sha256=str(initial_workspace_sha256),
        final_source_tree_sha256=str(final_source_tree_sha256),
        protected_test_manifest_sha256=str(protected_test_manifest_sha256),
        verifier_identity=ident,
        verifier_version=str(verifier_version),
        collection_and_execution_counts=counts,
        individual_outcomes=outcomes_list,
        execution_environment=env_id,
        underlying_verification_receipt_id=str(underlying_verification_receipt_id or ""),
        issued_at=now_iso,
        issued_epoch_ms=epoch_ms,
        receipt_sha256="",
    )
    digest = jcs_sha256(draft.preimage())
    return AuthoritativeAcceptanceReceipt(
        **{**draft.preimage(), "receipt_sha256": digest},
    )


def verify_authoritative_acceptance_receipt(
    receipt: Mapping[str, Any] | AuthoritativeAcceptanceReceipt | None,
    *,
    expected_task_id: str,
    expected_requirements_sha256: str | None = None,
    expected_initial_workspace_sha256: str | None = None,
    expected_protected_manifest_sha256: str | None = None,
    live_workspace: str | Path | None = None,
    max_age_s: float = 3600.0,
    consume_replay: bool = True,
    replay_registry: ReplayRegistry | None = None,
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Validate an acceptance receipt fail-closed against missing, malformed, stale, mismatched, or replayed defects."""
    if receipt is None:
        raise AcceptanceContractError("missing_receipt", "Acceptance receipt is missing (None)")
    data = receipt.to_dict() if isinstance(receipt, AuthoritativeAcceptanceReceipt) else (dict(receipt) if isinstance(receipt, Mapping) else None)
    if not isinstance(data, dict) or not data:
        raise AcceptanceContractError("missing_receipt", "Acceptance receipt must be a non-empty mapping")

    required_str_fields = (
        "schema",
        "receipt_id",
        "nonce",
        "task_id",
        "lifecycle_state",
        "requirements_sha256",
        "initial_workspace_sha256",
        "final_source_tree_sha256",
        "protected_test_manifest_sha256",
        "verifier_identity",
        "verifier_version",
        "underlying_verification_receipt_id",
        "issued_at",
        "issued_epoch_ms",
        "receipt_sha256",
    )
    for key in required_str_fields:
        val = data.get(key)
        if not isinstance(val, str) or not val.strip():
            raise AcceptanceContractError("malformed_receipt", f"Missing or non-string required field {key!r}")

    if data["schema"] != ACCEPTANCE_RECEIPT_SCHEMA:
        raise AcceptanceContractError(
            "malformed_receipt",
            f"Unsupported acceptance receipt schema {data['schema']!r}; expected {ACCEPTANCE_RECEIPT_SCHEMA!r}",
        )

    ident = data["verifier_identity"]
    if ident in FORBIDDEN_WORKER_ISSUERS or ident not in AUTHORIZED_VERIFIER_IDENTITIES:
        raise AcceptanceContractError(
            "unauthorized_verifier_identity",
            f"Receipt issuer {ident!r} is not an authorized verification authority",
        )

    for digest_key in (
        "requirements_sha256",
        "initial_workspace_sha256",
        "final_source_tree_sha256",
        "protected_test_manifest_sha256",
        "receipt_sha256",
    ):
        if not _SHA256_RE.match(data[digest_key]):
            raise AcceptanceContractError(
                "malformed_receipt",
                f"Field {digest_key!r} is not a valid 64-hex SHA-256 digest: {data[digest_key]!r}",
            )

    counts = data.get("collection_and_execution_counts")
    if not isinstance(counts, dict):
        raise AcceptanceContractError("malformed_receipt", "collection_and_execution_counts must be an object")
    for ckey in ("collected", "executed", "passed", "failed", "errors", "skipped"):
        cval = counts.get(ckey)
        if isinstance(cval, bool) or not isinstance(cval, int) or cval < 0:
            raise AcceptanceContractError("malformed_receipt", f"Invalid count field {ckey!r}: {cval!r}")

    outcomes = data.get("individual_outcomes")
    if not isinstance(outcomes, list) or not outcomes or not all(isinstance(o, dict) and "check" in o and isinstance(o.get("passed"), bool) for o in outcomes):
        raise AcceptanceContractError(
            "malformed_receipt",
            "individual_outcomes must be a non-empty list of {'check': str, 'passed': bool, ...}",
        )

    env_info = data.get("execution_environment")
    if not isinstance(env_info, dict) or not str(env_info.get("node_identity") or "").strip() or not str(env_info.get("sandbox_mode") or "").strip():
        raise AcceptanceContractError(
            "malformed_receipt",
            "execution_environment must specify node_identity and sandbox_mode",
        )

    # Recompute RFC 8785 JCS canonical hash
    preimage = {k: v for k, v in data.items() if k != "receipt_sha256"}
    computed_sha = jcs_sha256(preimage)
    if computed_sha != data["receipt_sha256"]:
        raise AcceptanceContractError(
            "malformed_receipt",
            f"RFC 8785 receipt_sha256 mismatch: computed {computed_sha}, got {data['receipt_sha256']}",
        )

    # Check binding mismatches
    if data["task_id"] != str(expected_task_id).strip():
        raise AcceptanceContractError(
            "mismatched_receipt",
            f"Receipt task_id {data['task_id']!r} mismatches expected {expected_task_id!r}",
        )
    if expected_requirements_sha256 and data["requirements_sha256"] != expected_requirements_sha256:
        raise AcceptanceContractError(
            "mismatched_receipt",
            "Receipt requirements_sha256 mismatches bound task requirements digest",
        )
    if expected_initial_workspace_sha256 and data["initial_workspace_sha256"] != expected_initial_workspace_sha256:
        raise AcceptanceContractError(
            "mismatched_receipt",
            "Receipt initial_workspace_sha256 mismatches initial workspace snapshot",
        )
    if expected_protected_manifest_sha256 and data["protected_test_manifest_sha256"] != expected_protected_manifest_sha256:
        raise AcceptanceContractError(
            "mismatched_receipt",
            "Receipt protected_test_manifest_sha256 mismatches protected baseline test manifest",
        )

    # Check staleness (age + live workspace source tree digest)
    try:
        issued_ms = int(data["issued_epoch_ms"])
    except ValueError as exc:
        raise AcceptanceContractError("malformed_receipt", "issued_epoch_ms must be a decimal integer string") from exc
    now_ms = int(time.time() * 1000)
    if max_age_s > 0 and (now_ms - issued_ms) > int(max_age_s * 1000):
        raise AcceptanceContractError(
            "stale_receipt",
            f"Acceptance receipt expired (age {(now_ms - issued_ms) / 1000.0:.1f}s > {max_age_s}s)",
        )
    if issued_ms - now_ms > 60_000:
        raise AcceptanceContractError("stale_receipt", "Acceptance receipt timestamp lies in the future (>60s skew)")

    if live_workspace is not None:
        live_tree_sha, _ = compute_live_workspace_digest(live_workspace)
        if live_tree_sha != data["final_source_tree_sha256"]:
            raise AcceptanceContractError(
                "stale_receipt",
                f"Workspace mutated after verification: receipt tree {data['final_source_tree_sha256'][:12]} != live {live_tree_sha[:12]}",
            )

    # Check non-vacuous VERIFIED_SUCCESS invariants
    if data["lifecycle_state"] == AcceptanceLifecycleState.VERIFIED_SUCCESS.value:
        if (
            counts["collected"] < 1
            or counts["executed"] < 1
            or counts["passed"] < 1
            or counts["failed"] > 0
            or counts["errors"] > 0
            or (counts["passed"] + counts["skipped"]) != counts["collected"]
        ):
            raise AcceptanceContractError(
                "malformed_receipt",
                f"VERIFIED_SUCCESS receipt carries vacuous or failing counts: {counts}",
            )
        if not all(bool(o.get("passed")) for o in outcomes):
            raise AcceptanceContractError(
                "malformed_receipt",
                "VERIFIED_SUCCESS receipt contains a failing individual verification outcome",
            )

    # Anti-replay enforcement + optional SQLite ledger persistence
    if consume_replay:
        reg = replay_registry or DEFAULT_REPLAY_REGISTRY
        reg.check_and_consume(
            receipt_id=data["receipt_id"],
            nonce=data["nonce"],
            receipt_sha256=data["receipt_sha256"],
            conn=conn,
        )
        if conn is not None:
            ensure_acceptance_ledger(conn)
            conn.execute(
                """
                INSERT INTO authoritative_acceptance_receipts (
                    receipt_id, receipt_sha256, nonce, task_id, verifier_identity,
                    verifier_version, lifecycle_state, requirements_sha256,
                    initial_workspace_sha256, final_source_tree_sha256,
                    protected_test_manifest_sha256, receipt_json, issued_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    data["receipt_id"],
                    data["receipt_sha256"],
                    data["nonce"],
                    data["task_id"],
                    data["verifier_identity"],
                    data["verifier_version"],
                    data["lifecycle_state"],
                    data["requirements_sha256"],
                    data["initial_workspace_sha256"],
                    data["final_source_tree_sha256"],
                    data["protected_test_manifest_sha256"],
                    jcs_dumps(data).decode("utf-8"),
                    data["issued_at"],
                ),
            )
            conn.commit()

    return data


@dataclass
class LifecycleTracker:
    """Enforces valid `AcceptanceLifecycleState` transitions and blocks unauthorized final acceptance."""

    task_id: str
    state: AcceptanceLifecycleState = AcceptanceLifecycleState.PROPOSED
    history: list[dict[str, Any]] = field(default_factory=list)
    acceptance_receipt: dict[str, Any] | None = None

    def transition(
        self,
        target: AcceptanceLifecycleState,
        *,
        actor: str,
        reason: str = "",
        validated_receipt: Mapping[str, Any] | None = None,
    ) -> AcceptanceLifecycleState:
        if target == self.state and target == AcceptanceLifecycleState.IMPLEMENTING:
            return self.state
        if target not in ALLOWED_LIFECYCLE_TRANSITIONS.get(self.state, frozenset()):
            raise AcceptanceContractError(
                "illegal_lifecycle_transition",
                f"Illegal acceptance lifecycle transition {self.state.value} -> {target.value} (actor={actor!r})",
            )
        if target == AcceptanceLifecycleState.VERIFIED_SUCCESS:
            if actor in FORBIDDEN_WORKER_ISSUERS or actor not in AUTHORIZED_VERIFIER_IDENTITIES:
                raise AcceptanceContractError(
                    "unauthorized_acceptance_actor",
                    f"Actor {actor!r} cannot transition task {self.task_id!r} to VERIFIED_SUCCESS",
                )
            if not isinstance(validated_receipt, Mapping) or validated_receipt.get("lifecycle_state") != "VERIFIED_SUCCESS":
                raise AcceptanceContractError(
                    "missing_receipt",
                    "Transition to VERIFIED_SUCCESS requires a validated VERIFIED_SUCCESS acceptance receipt",
                )
            self.acceptance_receipt = dict(validated_receipt)
        prev = self.state
        self.state = target
        self.history.append(
            {
                "from": prev.value,
                "to": target.value,
                "actor": actor,
                "reason": reason,
                "receipt_id": (validated_receipt or {}).get("receipt_id") if isinstance(validated_receipt, Mapping) else None,
                "ts": utc_now_iso(),
            }
        )
        return self.state


# Files that decide how pytest collects and reports. If a change edits one of them, a passing run
# no longer says anything about the code.
TEST_SETUP_FILES: frozenset[str] = frozenset(
    {
        "conftest.py",
        "pytest.ini",
        ".pytest.ini",
        "tox.ini",
        "setup.cfg",
        "pyproject.toml",
        "sitecustomize.py",
        "usercustomize.py",
    }
)


@dataclass(frozen=True)
class OperatorAcceptanceTests:
    """Test files the operator named. Workers never see them; they decide the final verdict."""

    files: Mapping[str, bytes]

    @classmethod
    def read(cls, paths: Sequence[str | Path], workspace: str | Path) -> OperatorAcceptanceTests:
        """Read the files now, before any work starts, so later edits on disk cannot change them."""
        ws = Path(workspace).expanduser().resolve()
        files: dict[str, bytes] = {}
        for raw in paths:
            path = Path(raw).expanduser().resolve()
            if path == ws or ws in path.parents:
                raise ValueError(f"{path} is inside the repository, where the model can read it. Keep it outside")
            if not path.is_file():
                raise ValueError(f"acceptance test file not found: {path}")
            if path.suffix != ".py":
                raise ValueError(f"acceptance tests must be Python test files: {path}")
            if path.name in files:
                raise ValueError(f"two acceptance test files are both named {path.name}")
            files[path.name] = path.read_bytes()
        if not files:
            raise ValueError("no acceptance test files were given")
        return cls(files)


def run_operator_acceptance_tests(
    workspace: str | Path,
    tests: OperatorAcceptanceTests,
    *,
    task_id: str,
    use_os_sandbox: bool = True,
    timeout_s: int = 120,
) -> dict[str, Any]:
    """Run the operator's tests in a separate process, on a copy of what is on disk now."""
    from horus.verifier import run_independent_verification

    ws = Path(workspace).expanduser().resolve()
    with tempfile.TemporaryDirectory(prefix="horus_accept_") as tmp:
        copy = Path(tmp) / "repo"
        shutil.copytree(
            ws, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv", "venv", "node_modules")
        )
        # Under tests/ so the repository's own fixtures apply; a fresh name so nothing is replaced.
        folder = copy / "tests" / f"operator_acceptance_{uuid.uuid4().hex[:8]}"
        folder.mkdir(parents=True)
        for name, content in tests.files.items():
            (folder / name).write_bytes(content)
        targets = [(folder / name).relative_to(copy).as_posix() for name in sorted(tests.files)]
        receipt = run_independent_verification(
            copy,
            task_id=f"{task_id}_acceptance",
            command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v", "--tb=short", *targets],
            timeout_s=timeout_s,
            use_os_sandbox=use_os_sandbox,
        )
    collected, passed = int(receipt.collected_tests), int(receipt.passed_tests)
    return {
        "passed": receipt.returncode == 0 and collected >= 1 and passed == collected,
        "passed_tests": passed,
        "collected_tests": collected,
        "files_sha256": {name: hashlib.sha256(tests.files[name]).hexdigest() for name in sorted(tests.files)},
        "receipt_id": receipt.receipt_id,
        "output_excerpt": receipt.output_excerpt,
    }


def independent_evidence_gap(
    *,
    protected_tests: Sequence[str],
    operator_tests: OperatorAcceptanceTests | None,
    changed_files: Sequence[str],
) -> str:
    """Why this result cannot be judged yet, or "" when it can.

    The worker's own tests, the repository's visible tests and a model's review can all agree on
    wrong code. Only tests the operator named, which the worker could not edit, settle it.
    """
    if operator_tests is None and not protected_tests:
        return "no acceptance tests were named, so only the repository's own tests ran"
    setup = sorted(c for c in changed_files if Path(str(c)).name in TEST_SETUP_FILES)
    if setup:
        return f"the change edits files that control how tests run: {', '.join(setup)}"
    return ""


def required_tests_detect_original(
    workspace: Path,
    required_new_tests: Sequence[str],
    original_files: Mapping[str, bytes],
    changed_files: Sequence[str],
    *,
    use_os_sandbox: bool = True,
) -> list[dict[str, Any]]:
    """Run each required new test on the original code and on the result.

    A test passes this check when it fails on the original because a test failed (pytest exit 1,
    not an import or collection error) and passes on the result. Empty when no source changed.
    """
    from horus.quality.test_engineer import verify_regression_test_discriminates

    required = {str(t) for t in required_new_tests}
    candidates = set(changed_files)
    changed_since = getattr(original_files, "changed_since", None)
    if callable(changed_since):  # a recorded original: also files an interrupted earlier run changed
        candidates |= set(changed_since(workspace))
    source: list[str] = []
    before: dict[str, bytes | None] = {}
    for rel in sorted(candidates - required):
        path = workspace / rel
        now = path.read_bytes() if path.is_file() and not path.is_symlink() else None
        try:
            then: bytes | None = original_files[rel]
        except KeyError:
            then = None
        if now != then:
            source.append(rel)
            before[rel] = then
    if not required or not source:
        return []
    baseline = {rel: data.decode("utf-8", errors="replace") for rel, data in before.items() if data is not None}
    created = [rel for rel, data in before.items() if data is None]
    out: list[dict[str, Any]] = []
    for test in required_new_tests:
        d = verify_regression_test_discriminates(
            workspace, str(test), baseline, use_os_sandbox=use_os_sandbox, created_files=created
        )
        out.append({
            "test": str(test),
            "passed": bool(d.get("discriminates")) and bool(d.get("failed_for_reason")),
            "baseline_rc": d.get("baseline_rc"),
            "repaired_rc": d.get("repaired_rc"),
            "baseline_excerpt": str(d.get("baseline_excerpt") or d.get("reason") or "")[-400:],
        })
    return out


def finalize_repository_acceptance(
    workspace: str | Path,
    *,
    task_id: str,
    objective: str,
    requirements: Sequence[Mapping[str, Any]] | None = None,
    initial_workspace_sha256: str,
    protected_tests: Sequence[str] = (),
    required_new_tests: Sequence[str] = (),
    permitted_files: Sequence[str] | None = None,
    expect_no_change: bool = False,
    deterministic_report: Mapping[str, Any] | None = None,
    advisory_audit_passed: bool = True,
    use_os_sandbox: bool = True,
    conn: sqlite3.Connection | None = None,
    replay_registry: ReplayRegistry | None = None,
    operator_tests: OperatorAcceptanceTests | None = None,
    changed_files: Sequence[str] = (),
    original_files: Mapping[str, bytes] | None = None,
) -> tuple[AcceptanceLifecycleState, dict[str, Any], dict[str, Any]]:
    """Authoritative repository verification authority issuing `VERIFIED_SUCCESS` or `REJECTED` receipts.

    Raises `AcceptanceContractError("no_independent_evidence")` when nothing independent of the
    worker can settle the result; see `independent_evidence_gap`.

    `original_files` is the workspace as it was before the task (path -> bytes). With it, every
    required new test must also fail on the original code and pass on the result, so a test that
    cannot detect the defect it was written for is rejected.
    """
    from horus.quality.verifier import run_deterministic_quality_checks

    ws = Path(workspace).expanduser().resolve()
    det = (
        dict(deterministic_report)
        if deterministic_report is not None
        else run_deterministic_quality_checks(
            ws,
            task_id=task_id,
            protected_tests=protected_tests,
            required_new_tests=required_new_tests,
            use_os_sandbox=use_os_sandbox,
            permitted_files=permitted_files,
        )
    )
    gap = independent_evidence_gap(
        protected_tests=protected_tests,
        operator_tests=operator_tests,
        changed_files=[*changed_files, *(det.get("changed_files") or ())],
    )
    if gap:
        raise AcceptanceContractError("no_independent_evidence", gap)
    operator_run = (
        run_operator_acceptance_tests(ws, operator_tests, task_id=task_id, use_os_sandbox=use_os_sandbox)
        if operator_tests is not None
        else None
    )
    det["operator_acceptance"] = operator_run
    rcpt = dict(det.get("receipt") or {})
    final_tree_sha, final_hashes = compute_live_workspace_digest(ws)
    prot_manifest_sha, _ = compute_protected_manifest_digest(final_hashes, protected_tests)
    req_sha = compute_requirements_digest(objective, requirements)

    clean_changed = [c for c in (det.get("changed_files") or ()) if not is_adapter_pollution_path(str(c))]
    no_change_ok = (not expect_no_change) or (final_tree_sha == initial_workspace_sha256 and len(clean_changed) == 0)
    prot_intact = not bool(rcpt.get("protected_test_tampered") or det.get("protected_test_tampered"))
    syntax_clean = not bool(det.get("ast_errors") or det.get("syntax_errors") or det.get("duplicate_imports"))
    secrets_clean = not bool(det.get("secret_hits"))
    scope_clean = not bool(det.get("unauthorized_file_changes") or det.get("unauthorized_files"))
    test_quality_ok = not bool(det.get("test_quality_issues") or det.get("weak_tests"))
    req_tests_ok = bool(det.get("required_new_tests_ok", True)) and not bool(det.get("missing_required_tests"))
    discrimination = (
        required_tests_detect_original(
            ws,
            required_new_tests,
            original_files,
            sorted({*clean_changed, *(str(c) for c in changed_files if not is_adapter_pollution_path(str(c)))}),
            use_os_sandbox=use_os_sandbox,
        )
        if original_files is not None and req_tests_ok
        else []
    )
    det["regression_discrimination"] = discrimination

    collected = int(rcpt.get("collected_tests") or 0)
    passed_t = int(rcpt.get("passed_tests") or 0)
    failed_t = int(rcpt.get("failed_tests") or 0)
    error_t = int(rcpt.get("error_tests") or 0)
    skipped_t = max(0, collected - (passed_t + failed_t + error_t))
    executed = passed_t + failed_t + error_t
    pytest_ok = (
        rcpt.get("outcome_class") == "passed"
        and int(rcpt.get("returncode", 1)) == 0
        and collected >= 1
        and passed_t >= 1
        and failed_t == 0
        and error_t == 0
    )

    individual_outcomes = [
        {"check": "protected_tests_intact", "passed": prot_intact},
        {"check": "syntax_and_imports_clean", "passed": syntax_clean},
        {"check": "secrets_clean", "passed": secrets_clean},
        {"check": "authorized_write_scope", "passed": scope_clean},
        {"check": "candidate_test_quality", "passed": test_quality_ok},
        {"check": "required_new_tests", "passed": req_tests_ok},
        *(
            [{"check": "required_tests_detect_original_defect", "passed": all(d["passed"] for d in discrimination),
              "tests": [{k: d[k] for k in ("test", "passed", "baseline_rc", "repaired_rc")} for d in discrimination]}]
            if discrimination
            else []
        ),
        {"check": "no_change_contract", "passed": no_change_ok},
        {"check": "independent_pytest_suite", "passed": pytest_ok},
        {"check": "advisory_qca_gate", "passed": bool(advisory_audit_passed)},
    ]
    if operator_run is not None:
        individual_outcomes.append(
            {
                "check": "operator_acceptance_tests",
                **{k: operator_run[k] for k in ("passed", "passed_tests", "collected_tests", "files_sha256", "receipt_id")},
            }
        )
    all_ok = bool(det.get("all_passed")) and all(bool(item["passed"]) for item in individual_outcomes)
    decision = AcceptanceLifecycleState.VERIFIED_SUCCESS if all_ok else AcceptanceLifecycleState.REJECTED
    det["acceptance_checks"] = individual_outcomes

    minted = mint_authoritative_acceptance_receipt(
        verifier_identity="horus.authority.independent_repo_verifier",
        task_id=task_id,
        lifecycle_state=decision,
        requirements_sha256=req_sha,
        initial_workspace_sha256=initial_workspace_sha256,
        final_source_tree_sha256=final_tree_sha,
        protected_test_manifest_sha256=prot_manifest_sha,
        collected_tests=collected,
        executed_tests=executed,
        passed_tests=passed_t,
        failed_tests=failed_t,
        error_tests=error_t,
        skipped_tests=skipped_t,
        individual_outcomes=individual_outcomes,
        sandbox_mode=str(det.get("sandbox_mode") or rcpt.get("sandbox_mode") or "unknown"),
        underlying_verification_receipt_id=str(rcpt.get("receipt_id") or "vrcpt_none"),
    )
    validated = verify_authoritative_acceptance_receipt(
        minted,
        expected_task_id=task_id,
        expected_requirements_sha256=req_sha,
        expected_initial_workspace_sha256=initial_workspace_sha256,
        expected_protected_manifest_sha256=prot_manifest_sha,
        live_workspace=ws,
        consume_replay=True,
        replay_registry=replay_registry,
        conn=conn,
    )
    return decision, validated, det
