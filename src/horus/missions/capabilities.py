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
        return ActionResult(False, "no such mission", "NO_MISSION")
    if row["revoked"]:
        return ActionResult(False, "mission revoked by operator", "REVOKED")
    state = MissionState(row["status"])
    if state not in ACTIVE_STATES:
        return ActionResult(False, f"mission not active (state={state.value})", "NOT_ACTIVE")
    if is_expired(row["expires_at"], now):
        return ActionResult(False, "mission expired", "EXPIRED")

    # idempotent replay: same idempotency key returns the recorded outcome
    prior = store.action_by_idempotency(req.idempotency_key)
    if prior is not None:
        return ActionResult(True, "idempotent replay of recorded action", "REPLAY",
                            replayed=True, recorded_result={"status": prior["status"],
                                                             "result": prior["result_json"]})

    manifest = validate_manifest(_load_manifest_json(row["manifest_json"]))
    ok, why = _scope_allows(manifest.raw, req)
    if not ok:
        return ActionResult(False, why, CAPABILITY_DENIED)

    limits = manifest.limits
    if req.cost_usd > 0:
        if req.cost_usd > float(limits.get("max_spend_usd", 0)):
            return ActionResult(False, f"spend {req.cost_usd} exceeds max_spend_usd", "SPEND_LIMIT")

    return ActionResult(True, "authorized by active mission", "ALLOW")


def _load_manifest_json(s: str) -> dict[str, Any]:
    import json
    return json.loads(s)
