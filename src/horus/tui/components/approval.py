# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Governed Execution Authorization Broker & Approval Dialog.

Inherits key safety invariants from:
- `mistralai/mistral-vibe` v2.25.5 (`c069ffa1e12f`, Apache-2.0) `approval_app.py`:
  500 ms typeahead grace period (`APPROVAL_GRACE_PERIOD_S = 0.5`) blocking accidental Enter bursts.
- `anomalyco/opencode` (`99632c6fec34`, MIT) `permission.tsx`: `approve_once` / `approve_scoped` / `deny`.
- HORUS S10 Section 11: Cryptographic binding to exact `(action, target_resources, execution_node)`
  hash, expiration enforcement, single-use replay prevention, and strict ban on model-text approval.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Sequence

from horus.db import utc_now_iso
from horus.tui.rendering.ansi import clip_to_width, sanitize_terminal_output
from horus.tui.rendering.theme import RenderProfile

APPROVAL_GRACE_PERIOD_S = 0.50


class AuthorizationError(PermissionError):
    """Raised when an action lacks valid, unexpired, unconsumed operator authorization."""


def _compute_action_sha256(action: str, targets: Sequence[str], node: str, scope: str) -> str:
    canonical = json.dumps(
        {
            "action": str(action),
            "targets": list(targets),
            "execution_node": str(node),
            "scope": str(scope),
        },
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


@dataclass
class AuthorizationRequest:
    authorization_id: str
    requested_action: str
    originating_worker: str
    target_resources: tuple[str, ...]
    execution_node: str
    authorization_scope: str
    expected_side_effects: str
    risk_classification: str  # "LOW" | "MEDIUM" | "HIGH" | "CRITICAL"
    ttl_s: float
    action_sha256: str
    created_at: str
    created_monotonic: float
    expires_monotonic: float
    status: str = "PENDING"  # "PENDING" | "APPROVED_ONCE" | "APPROVED_SCOPED" | "CONSUMED" | "DENIED" | "EXPIRED"
    decided_by: str = ""
    decided_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["target_resources"] = list(self.target_resources)
        return d


class AuthorizationBroker:
    """Backend-controlled authorization gate with action binding, TTL, grace period, and replay protection."""

    def __init__(self, *, grace_period_s: float = APPROVAL_GRACE_PERIOD_S) -> None:
        self.grace_period_s = max(0.0, float(grace_period_s))
        self._requests: dict[str, AuthorizationRequest] = {}
        self._scoped_grants: dict[tuple[str, str, str], float] = {}  # (scope, node, target_prefix) -> expires_monotonic
        self._audit_trail: list[dict[str, Any]] = []

    @property
    def audit_trail(self) -> list[dict[str, Any]]:
        return list(self._audit_trail)

    def pending_requests(self) -> list[AuthorizationRequest]:
        now_m = time.monotonic()
        out: list[AuthorizationRequest] = []
        for req in self._requests.values():
            if req.status == "PENDING":
                if now_m > req.expires_monotonic:
                    req.status = "EXPIRED"
                else:
                    out.append(req)
        return out

    def request_authorization(
        self,
        *,
        requested_action: str,
        originating_worker: str,
        target_resources: Sequence[str],
        execution_node: str = "node_beta_local",
        authorization_scope: str = "shell_exec",
        expected_side_effects: str = "Subprocess execution in workspace",
        risk_classification: str = "MEDIUM",
        ttl_s: float = 300.0,
    ) -> AuthorizationRequest:
        aid = f"auth_{uuid.uuid4().hex[:12]}"
        targets = tuple(str(t) for t in target_resources)
        now_m = time.monotonic()
        sha = _compute_action_sha256(requested_action, targets, execution_node, authorization_scope)
        req = AuthorizationRequest(
            authorization_id=aid,
            requested_action=str(requested_action),
            originating_worker=str(originating_worker),
            target_resources=targets,
            execution_node=str(execution_node),
            authorization_scope=str(authorization_scope),
            expected_side_effects=str(expected_side_effects),
            risk_classification=str(risk_classification).upper(),
            ttl_s=max(1.0, float(ttl_s)),
            action_sha256=sha,
            created_at=utc_now_iso(),
            created_monotonic=now_m,
            expires_monotonic=now_m + max(1.0, float(ttl_s)),
        )
        self._requests[aid] = req
        self._audit_trail.append({"event": "requested", "authorization_id": aid, "action_sha256": sha, "ts": req.created_at})
        return req

    def has_active_scoped_grant(self, *, scope: str, execution_node: str, target_prefix: str) -> bool:
        now_m = time.monotonic()
        exp = self._scoped_grants.get((scope, execution_node, target_prefix))
        if exp is None:
            return False
        if now_m > exp:
            self._scoped_grants.pop((scope, execution_node, target_prefix), None)
            return False
        return True

    def decide(
        self,
        authorization_id: str,
        *,
        decision: str,  # "approve_once" | "approve_scoped" | "deny"
        actor_source: str,  # MUST be "operator_interactive" or "operator_command" — NEVER "model_output" / "pasted_batch"
        enforce_grace_period: bool = False,
        scoped_ttl_s: float = 900.0,
    ) -> AuthorizationRequest:
        src = str(actor_source or "").strip().lower()
        if src in {"model", "model_output", "assistant", "worker", "llm", "untrusted_paste", "pasted_batch"}:
            raise AuthorizationError(
                f"Rejected authorization decision from untrusted actor_source={actor_source!r}: "
                "model-generated or pasted text cannot grant execution permissions"
            )
        if src not in {"operator_interactive", "operator_command"}:
            raise AuthorizationError(f"Unsupported authorization actor_source: {actor_source!r}")

        req = self._requests.get(authorization_id)
        if req is None:
            raise AuthorizationError(f"Unknown authorization_id: {authorization_id!r}")
        now_m = time.monotonic()
        if now_m > req.expires_monotonic:
            req.status = "EXPIRED"
            raise AuthorizationError(f"Authorization request {authorization_id} has expired")
        if req.status != "PENDING":
            raise AuthorizationError(
                f"Authorization request {authorization_id} is already in terminal/decided state {req.status!r}"
            )
        if enforce_grace_period and decision != "deny" and (now_m - req.created_monotonic) < self.grace_period_s:
            raise AuthorizationError(
                f"Typeahead grace-period guard ({self.grace_period_s:.2f}s) rejected premature approval keystroke"
            )

        dec_norm = str(decision).strip().lower()
        if dec_norm == "approve_once":
            req.status = "APPROVED_ONCE"
        elif dec_norm == "approve_scoped":
            if req.risk_classification == "CRITICAL":
                raise AuthorizationError("CRITICAL risk actions allow approve_once or deny only (no standing scoped grant)")
            req.status = "APPROVED_SCOPED"
            prefix = req.target_resources[0] if req.target_resources else "*"
            self._scoped_grants[(req.authorization_scope, req.execution_node, prefix)] = now_m + max(10.0, scoped_ttl_s)
        elif dec_norm == "deny":
            req.status = "DENIED"
        else:
            raise ValueError(f"Invalid decision {decision!r}; expected approve_once, approve_scoped, or deny")

        req.decided_by = src
        req.decided_at = utc_now_iso()
        self._audit_trail.append(
            {
                "event": "decided",
                "authorization_id": authorization_id,
                "decision": req.status,
                "actor_source": src,
                "ts": req.decided_at,
            }
        )
        return req

    def revalidate_and_consume(
        self,
        authorization_id: str,
        *,
        requested_action: str,
        target_resources: Sequence[str],
        execution_node: str,
        authorization_scope: str,
    ) -> AuthorizationRequest:
        """Revalidate action hash, scope, node, TTL, and single-use status IMMEDIATELY before execution."""
        req = self._requests.get(authorization_id)
        if req is None:
            raise AuthorizationError(f"Unknown authorization_id: {authorization_id!r}")
        now_m = time.monotonic()
        if now_m > req.expires_monotonic:
            req.status = "EXPIRED"
            raise AuthorizationError(f"Stale/expired authorization {authorization_id} refused before execution")
        if req.status == "CONSUMED":
            raise AuthorizationError(f"Replay/duplicate execution blocked: authorization {authorization_id} already consumed")
        if req.status not in {"APPROVED_ONCE", "APPROVED_SCOPED"}:
            raise AuthorizationError(
                f"Execution denied: authorization {authorization_id} has status={req.status!r}"
            )

        expected_sha = _compute_action_sha256(
            requested_action,
            tuple(str(t) for t in target_resources),
            execution_node,
            authorization_scope,
        )
        if expected_sha != req.action_sha256:
            raise AuthorizationError(
                "Authorization escalation/mismatch blocked: proposed action or target resources differ from approved grant"
            )

        req.status = "CONSUMED"
        self._audit_trail.append(
            {
                "event": "consumed",
                "authorization_id": authorization_id,
                "action_sha256": expected_sha,
                "ts": utc_now_iso(),
            }
        )
        return req


def render_approval_dialog(req: AuthorizationRequest, profile: RenderProfile) -> str:
    """Render structured governance approval prompt scaling down to 40-column terminals."""
    cols = profile.columns
    act = sanitize_terminal_output(req.requested_action)
    targets = ", ".join(sanitize_terminal_output(t) for t in req.target_resources) or "(workspace)"
    fx = sanitize_terminal_output(req.expected_side_effects)
    lines = [
        profile.style("state_amber", clip_to_width(f"AUTHORIZATION REQUIRED [{req.authorization_id}]", cols)),
        clip_to_width(f"  Action   : {act}", cols),
        clip_to_width(f"  Worker   : {req.originating_worker} @ {req.execution_node}", cols),
        clip_to_width(f"  Targets  : {targets}", cols),
        clip_to_width(f"  Scope    : {req.authorization_scope} | Risk: {req.risk_classification}", cols),
        clip_to_width(f"  Effects  : {fx} | TTL: {int(req.ttl_s)}s", cols),
        profile.style(
            "gold_accent",
            clip_to_width("  /approve <id> [once|scoped]  or  /deny <id>", cols),
        ),
    ]
    return "\n".join(lines)
