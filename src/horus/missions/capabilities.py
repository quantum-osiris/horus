# SPDX-License-Identifier: Apache-2.0
"""The single HORUS capability-enforcement boundary (S11 §7).

Every mutating operation — from any engine adapter or the operator CLI —
passes through authorize_action(). It never prompts; it checks the activated
mission and returns ALLOW or a structured denial. Explicitly denied
capabilities always lose, regardless of mission scope.
"""

from __future__ import annotations

import fnmatch
import time
from dataclasses import dataclass, field
from typing import Any

from horus.missions.authorization import MissionStore, is_expired
from horus.missions.lifecycle import MissionState
from horus.missions.manifest import validate_manifest

CAPABILITY_DENIED = "CAPABILITY_DENIED"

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

    # idempotent replay: same idempotency key returns the recorded outcome
    prior = store.action_by_idempotency(req.idempotency_key)
    if prior is not None:
        return ActionResult(True, "idempotent replay of recorded action", "REPLAY",
                            replayed=True, recorded_result={"status": prior["status"],
                                                             "result": prior["result_json"]})

    manifest = validate_manifest(_load_manifest_json(row["manifest_json"]))
    ok, why = _scope_allows(manifest.raw, req)
    if not ok:
        return _deny(why, CAPABILITY_DENIED,
                     "op must be inside scope.repositories/devices and not explicitly_denied",
                     f"mission {req.mission_id} does not cover op={req.op} repo={req.repo} branch={req.branch} device={req.device}",
                     "operator: create + authorize a manifest whose scope includes this op, or escalate via the TUI approval broker")

    limits = manifest.limits
    if req.cost_usd > 0:
        if req.cost_usd > float(limits.get("max_spend_usd", 0)):
            return _deny(f"spend {req.cost_usd} exceeds max_spend_usd", "SPEND_LIMIT",
                         "max_spend_usd is a hard cap",
                         f"mission {req.mission_id} allows max_spend_usd={limits.get('max_spend_usd', 0)}",
                         "operator: re-authorize with a higher limit or $0 scope")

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
    prior = store.action_by_idempotency(req.idempotency_key)
    if prior is not None:
        return ActionResult(True, "idempotent replay of recorded recovery action", "REPLAY",
                            replayed=True, recorded_result={"status": prior["status"],
                                                             "result": prior["result_json"]})
    manifest = validate_manifest(_load_manifest_json(row["manifest_json"]))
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
    return ActionResult(True, "recovery action authorized by manifest rollback_policy", "ALLOW_RECOVERY")


def _target_in_scope(manifest: dict[str, Any], req: ActionRequest) -> tuple[bool, str]:
    """Recovery targets must name a repo/branch or device inside the mission scope."""
    scope = manifest["scope"]
    if req.repo is not None:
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
