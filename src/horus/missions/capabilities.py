# SPDX-License-Identifier: Apache-2.0
"""The single HORUS capability-enforcement boundary (S11 §7).

Every mutating operation — from any engine adapter or the operator CLI —
passes through authorize_action(). It never prompts; it checks the activated
mission and returns ALLOW or a structured denial. Explicitly denied
capabilities always lose, regardless of mission scope.
"""

from __future__ import annotations

import fnmatch
import hashlib
import math
import time
from dataclasses import dataclass, field
from typing import Any

from horus.missions.authorization import MissionStore, is_expired
from horus.missions.lifecycle import MissionState
from horus.missions.manifest import validate_manifest

CAPABILITY_DENIED = "CAPABILITY_DENIED"
NO_QUALIFIED_ENGINE = "NO_QUALIFIED_ENGINE"
BRANCH_REQUIRED_REPO_ACTIONS = frozenset({"commit", "push", "pr_open", "pr_merge", "revert_commit"})

ACTIVE_STATES = {MissionState.AUTHORIZED, MissionState.EXECUTING,
                 MissionState.VERIFYING, MissionState.DELIVERING}


@dataclass(frozen=True)
class ActionRequest:
    mission_id: str
    action_id: str
    idempotency_key: str
    op: str                      # repo action or device action, e.g. "push"
    repo: str | None = None      # org/name when op is a repo action
    branch: str | None = None
    device: str | None = None
    cost_usd: float = 0.0
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ActionResult:
    allowed: bool
    reason: str
    code: str = ""
    replayed: bool = False
    recorded_result: dict[str, Any] | None = None
    # ACT-07 deadlock elimination: every denial names the rule, whether an
    # existing authorization covers the op, and the authorized remediation.
    rule: str = ""
    covered_by: str = ""
    remediation: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "allowed": self.allowed,
            "reason": self.reason,
            "code": self.code,
            "replayed": self.replayed,
            "recorded_result": self.recorded_result,
            "rule": self.rule,
            "covered_by": self.covered_by,
            "remediation": self.remediation,
        }


def _deny(reason: str, code: str, rule: str, covered_by: str, remediation: str) -> ActionResult:
    return ActionResult(False, reason, code, rule=rule, covered_by=covered_by, remediation=remediation)


def _replay_request_matches(
    prior: dict[str, Any] | None, req: ActionRequest, binding_json: str | None = None
) -> bool:
    """Require an exact request binding; legacy unbound rows fail closed."""
    if prior is not None and (prior["mission_id"] != req.mission_id or prior["op"] != req.op):
        return False
    raw = binding_json or (prior or {}).get("request_json")
    if not raw:
        return False
    try:
        import json
        expected = json.loads(raw)
        if not isinstance(expected, dict) or not isinstance(expected.get("action_id"), str) or not expected["action_id"]:
            return False
        # Missing binding fields are not wildcards. A retry may use a new
        # action_id but must present the same target, scope, cost and payload.
        for field in ("mission_id", "idempotency_key", "op", "repo", "branch", "device"):
            if expected[field] != getattr(req, field):
                return False
        if float(expected["cost_usd"]) != float(req.cost_usd):
            return False
        detail_json = json.dumps(req.detail, sort_keys=True, separators=(",", ":"))
        if expected["detail_sha256"] != hashlib.sha256(detail_json.encode("utf-8")).hexdigest():
            return False
    except (KeyError, TypeError, ValueError, OverflowError):
        return False
    return True


_RECOVERY_STATES = {MissionState.CANCELLED, MissionState.RECOVERING,
                    MissionState.RECOVERY_REQUIRED, MissionState.BLOCKED}

_RECOVERY_RULE = "only ops in manifest rollback_policy.allowed_actions may run after cancellation"
_RECOVERY_COVERED = "mission {mid} cancelled/recovering; recovery ops remain authorized"
_RECOVERY_REMEDIATION = "add the op to rollback_policy.allowed_actions and re-authorize, or escalate via the TUI approval broker"


class EnforcementError(ValueError):
    pass


def _scope_allows(manifest: dict[str, Any], req: ActionRequest) -> tuple[bool, str]:
    scope = manifest["scope"]
    denied = set(scope.get("explicitly_denied", []))
    if req.op in denied or (req.detail.get("capability") in denied):
        return False, f"op {req.op!r} is explicitly denied by the mission"
    if req.repo is not None:
        if req.op in BRANCH_REQUIRED_REPO_ACTIONS and not req.branch:
            return False, f"branch is required for op {req.op!r}"
        for r in scope.get("repositories", []):
            if r["repo"] != req.repo:
                continue
            if req.branch and not any(fnmatch.fnmatchcase(req.branch, b) for b in r["branches"]):
                return False, f"branch {req.branch!r} not in scope for {req.repo}"
            if req.op not in r["actions"]:
                return False, f"action {req.op!r} not granted for {req.repo}"
            return True, ""
        return False, f"repo {req.repo!r} not in mission scope"
    if req.device is not None:
        for d in scope.get("devices", []):
            if d["node"] == req.device and req.op in d.get("actions", []):
                return True, ""
        return False, f"device op {req.op!r} on {req.device!r} not in scope"
    return False, "request names neither repo nor device"


def authorize_action(store: MissionStore, req: ActionRequest,
                     now: float | None = None) -> ActionResult:
    """The enforcement boundary. Fail-closed: any inconsistency denies."""
    row = store.get(req.mission_id)
    if row is None:
        return _deny("no such mission", "NO_MISSION",
                     "an active mission is required for every mutating op",
                     "none",
                     "operator: horus mission create ... && horus mission authorize --manifest ...")
    if row["revoked"]:
        return _deny("mission revoked by operator", "REVOKED",
                     "revoked missions permit no forward execution",
                     f"mission {req.mission_id} revoked",
                     "operator: horus mission resume only if a recovery grant re-authorizes; otherwise escalate via approval broker")
    state = MissionState(row["status"])
    if state not in ACTIVE_STATES:
        return _deny(f"mission not active (state={state.value})", "NOT_ACTIVE",
                     "only AUTHORIZED/EXECUTING/VERIFYING/DELIVERING missions execute",
                     f"mission {req.mission_id} is {state.value}",
                     "operator: horus mission start/resume, or horus mission cancel for recovery ops")
    if is_expired(row["expires_at"], now):
        return _deny("mission expired", "EXPIRED",
                     "expires_at has passed",
                     f"mission {req.mission_id} expired at {row['expires_at']}",
                     "operator: re-authorize with a fresh manifest (new nonce + expiry)")

    manifest = validate_manifest(_load_manifest_json(row["manifest_json"]))
    prior = store.action_by_idempotency(req.idempotency_key)
    registered = store.action_request_by_idempotency(req.idempotency_key)
    binding_json = registered["request_json"] if registered is not None else None
    if (prior is not None or registered is not None) and not _replay_request_matches(
        prior, req, binding_json
    ):
        return _deny(
            "idempotency key is bound to a different or unbound request",
            "IDEMPOTENCY_CONFLICT",
            "an idempotency key may replay only the identical bound mission request",
            f"key={req.idempotency_key} mission={req.mission_id} op={req.op}",
            "operator: use a fresh idempotency key for a new repo/branch/op/spend request",
        )

    ok, why = _scope_allows(manifest.raw, req)
    if not ok:
        return _deny(why, CAPABILITY_DENIED,
                     "op must be inside scope.repositories/devices and not explicitly_denied",
                     f"mission {req.mission_id} does not cover op={req.op} repo={req.repo} branch={req.branch} device={req.device}",
                     "operator: create + authorize a manifest whose scope includes this op, or escalate via the TUI approval broker")

    limits = manifest.limits
    try:
        request_cost = float(req.cost_usd)
        if not math.isfinite(request_cost) or request_cost < 0:
            raise ValueError("cost must be finite and non-negative")
        recorded_spend = store.recorded_spend(req.mission_id)
        total_spend = recorded_spend if prior is not None else recorded_spend + request_cost
    except (TypeError, ValueError) as exc:
        return _deny(f"invalid spend request: {exc}", "SPEND_LIMIT",
                     "request and recorded costs must be finite and non-negative",
                     f"mission {req.mission_id}", "operator: correct the spend request")
    except Exception as exc:
        return _deny(f"spend ledger could not be verified: {exc}", "SPEND_LEDGER_ERROR",
                     "spend must be durably accounted before authorization",
                     f"mission {req.mission_id}",
                     "operator: inspect the mission action ledger and re-authorize")
    max_spend = float(limits.get("max_spend_usd", 0))
    if not math.isfinite(max_spend) or max_spend < 0:
        return _deny("mission spend cap is invalid", "SPEND_LIMIT",
                     "max_spend_usd must be finite and non-negative",
                     f"mission {req.mission_id}", "operator: re-authorize with a valid spend cap")
    if total_spend > max_spend:
        return _deny(f"spend {total_spend} exceeds max_spend_usd", "SPEND_LIMIT",
                     "max_spend_usd is a hard cap",
                     f"mission {req.mission_id} allows max_spend_usd={max_spend}; recorded_spend={recorded_spend}",
                     "operator: re-authorize with a higher limit or $0 scope")

    if prior is not None:
        return ActionResult(True, "idempotent replay of recorded action", "REPLAY",
                            replayed=True, recorded_result={"status": prior["status"],
                                                             "result": prior["result_json"]})
    if registered is None:
        try:
            store.remember_action_request(req)
        except Exception as exc:
            return _deny(f"request binding failed: {exc}", "IDEMPOTENCY_CONFLICT",
                         "every new action requires a persistent request binding",
                         f"key={req.idempotency_key}", "operator: use a fresh idempotency key")
    return ActionResult(True, "authorized by active mission", "ALLOW")


def authorize_recovery_action(store: MissionStore, req: ActionRequest,
                              now: float | None = None) -> ActionResult:
    """Post-cancellation boundary: only rollback_policy.allowed_actions may run.

    Cancellation stops forward execution; it must not disable explicitly
    authorized recovery (directive correction: rollback stays authorized).
    """
    row = store.get(req.mission_id)
    if row is None:
        return _deny("no such mission", "NO_MISSION", "mission must exist", "none",
                     "operator: horus mission authorize --manifest ...")
    if row["revoked"]:
        return _deny("mission revoked by operator", "REVOKED",
                     "revocation is the emergency kill switch; no recovery ops either",
                     f"mission {req.mission_id} revoked", "operator: new mission or explicit recovery grant")
    state = MissionState(row["status"])
    if state not in _RECOVERY_STATES:
        return _deny(f"mission state {state.value} is not a recovery state", "NOT_RECOVERY",
                     _RECOVERY_RULE, f"mission {req.mission_id} is {state.value}",
                     "use authorize_action for forward execution")
    if is_expired(row["expires_at"], now):
        return _deny("mission expired", "EXPIRED", "expires_at has passed",
                     f"mission {req.mission_id} expired", "operator: recovery grant with fresh expiry")
    manifest = validate_manifest(_load_manifest_json(row["manifest_json"]))
    prior = store.action_by_idempotency(req.idempotency_key)
    registered = store.action_request_by_idempotency(req.idempotency_key)
    binding_json = registered["request_json"] if registered is not None else None
    if (prior is not None or registered is not None) and not _replay_request_matches(
        prior, req, binding_json
    ):
        return _deny(
            "idempotency key is bound to a different or unbound recovery request",
            "IDEMPOTENCY_CONFLICT",
            "an idempotency key may replay only the identical bound recovery request",
            f"key={req.idempotency_key} mission={req.mission_id} op={req.op}",
            "operator: use a fresh idempotency key for a new recovery request",
        )
    allowed = set(manifest.raw.get("rollback_policy", {}).get("allowed_actions", []))
    denied = manifest.explicitly_denied
    if req.op in denied:
        return _deny(f"op {req.op!r} is explicitly denied", CAPABILITY_DENIED,
                     "explicitly_denied always loses", "none", "not remediable inside this mission")
    if req.op not in allowed:
        return _deny(f"op {req.op!r} not in rollback_policy.allowed_actions", "RECOVERY_NOT_AUTHORIZED",
                     _RECOVERY_RULE, _RECOVERY_COVERED.format(mid=req.mission_id), _RECOVERY_REMEDIATION)
    in_scope, why = _target_in_scope(manifest.raw, req)
    if not in_scope:
        return _deny(why, "RECOVERY_TARGET_OUT_OF_SCOPE",
                     "recovery targets must stay inside manifest scope.repositories/devices",
                     f"mission {req.mission_id} scope does not cover repo={req.repo} branch={req.branch} device={req.device}",
                     "operator: widen mission scope and re-authorize, or escalate via the TUI approval broker")
    try:
        request_cost = float(req.cost_usd)
        if not math.isfinite(request_cost) or request_cost < 0:
            raise ValueError("cost must be finite and non-negative")
        recorded_spend = store.recorded_spend(req.mission_id)
        total_spend = recorded_spend if prior is not None else recorded_spend + request_cost
        max_spend = float(manifest.limits.get("max_spend_usd", 0))
        if not math.isfinite(max_spend) or max_spend < 0 or total_spend > max_spend:
            raise ValueError(f"spend {total_spend} exceeds max_spend_usd={max_spend}")
    except Exception as exc:
        return _deny(f"recovery spend denied: {exc}", "SPEND_LIMIT",
                     "recovery actions must obey the mission spend cap",
                     f"mission {req.mission_id}",
                     "operator: re-authorize recovery with a valid spend budget")
    if prior is not None:
        return ActionResult(True, "idempotent replay of recorded recovery action", "REPLAY",
                            replayed=True, recorded_result={"status": prior["status"],
                                                             "result": prior["result_json"]})
    if registered is None:
        try:
            store.remember_action_request(req)
        except Exception as exc:
            return _deny(f"recovery request binding failed: {exc}", "IDEMPOTENCY_CONFLICT",
                         "every recovery action requires a persistent request binding",
                         f"key={req.idempotency_key}", "operator: use a fresh idempotency key")
    return ActionResult(True, "recovery action authorized by manifest rollback_policy", "ALLOW_RECOVERY")


def _target_in_scope(manifest: dict[str, Any], req: ActionRequest) -> tuple[bool, str]:
    """Recovery targets must name a repo/branch or device inside the mission scope."""
    scope = manifest["scope"]
    if req.repo is not None:
        if req.op in BRANCH_REQUIRED_REPO_ACTIONS and not req.branch:
            return False, f"branch is required for op {req.op!r}"
        for r in scope.get("repositories", []):
            if r["repo"] != req.repo:
                continue
            if req.branch and not any(fnmatch.fnmatchcase(req.branch, b) for b in r["branches"]):
                return False, f"branch {req.branch!r} not in scope for {req.repo}"
            return True, ""
        return False, f"repo {req.repo!r} not in mission scope"
    if req.device is not None:
        for d in scope.get("devices", []):
            if d["node"] == req.device:
                return True, ""
        return False, f"device {req.device!r} not in mission scope"
    return False, "request names neither repo nor device"


def _load_manifest_json(s: str) -> dict[str, Any]:
    import json
    return json.loads(s)
