# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""horus.mission-manifest.v1 — schema validation and RFC 8785 canonical binding.

A manifest is a plain dict; the cryptographic binding is
sha256(JCS(manifest_without_signature)), reusing the zero-dependency RFC 8785
canonicalizer from horus.engine.bridge_receipts so manifests and verifier
receipts share one canonical serialization.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Any

from horus.engine.bridge_receipts import jcs_dumps

MANIFEST_SCHEMA = "horus.mission-manifest.v1"

REPO_ACTIONS = {
    "read", "edit", "test", "commit", "push", "pr_open", "pr_merge",
}
DEVICE_ACTIONS = {"local_inference", "build", "test", "install", "run"}
DENIABLE_CAPABILITIES = {
    "force_push", "history_rewrite", "secret_export", "paid_api", "qpu_submit",
    "protected_test_modify", "evidence_tamper", "qualification_threshold_modify",
}
UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
)
BRANCH_GLOB_RE = re.compile(r"^[A-Za-z0-9._/*-]+$")
ISO_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$")


class ManifestError(ValueError):
    """Raised when a manifest fails schema/validation rules."""


@dataclass(frozen=True)
class MissionManifest:
    mission_id: str
    operator_id: str
    objective: str
    raw: dict[str, Any]

    @property
    def scope(self) -> dict[str, Any]:
        return self.raw["scope"]

    @property
    def limits(self) -> dict[str, Any]:
        return self.raw["limits"]

    @property
    def explicitly_denied(self) -> frozenset[str]:
        return frozenset(self.raw["scope"].get("explicitly_denied", []))

    @property
    def expires_at(self) -> str:
        return self.raw["expires_at"]

    @property
    def required_competencies(self) -> list[str]:
        """THOTH tags required for every dispatched worker (empty means unrestricted)."""
        return list(_routing_field(self.raw, "required_competencies"))

    @property
    def allowed_engines(self) -> list[str]:
        """Engine allow-list; an empty list means every registered available engine."""
        return list(_routing_field(self.raw, "allowed_engines"))


def _routing_field(raw: dict[str, Any], field: str) -> list[str]:
    """Read routing policy from scope, top-level policy, or a legacy top-level field.

    All supplied locations are validated to agree; scope is the canonical
    representation used when reading the validated manifest.
    """
    scope = raw.get("scope")
    if isinstance(scope, dict) and field in scope:
        return scope[field]
    if isinstance(scope, dict) and isinstance(scope.get("policy"), dict):
        if field in scope["policy"]:
            return scope["policy"][field]
    policy = raw.get("policy")
    if isinstance(policy, dict) and field in policy:
        return policy[field]
    return raw.get(field, [])


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise ManifestError(msg)


def validate_manifest(m: dict[str, Any]) -> MissionManifest:
    _require(isinstance(m, dict), "manifest must be an object")
    _require(m.get("schema") == MANIFEST_SCHEMA, f"schema must be {MANIFEST_SCHEMA}")
    mission_id = m.get("mission_id")
    _require(isinstance(mission_id, str) and UUID_RE.match(mission_id),
             "mission_id must be a lowercase UUID")
    operator_id = m.get("operator_id")
    _require(isinstance(operator_id, str) and operator_id.startswith("horus:operator:"),
             "operator_id must be horus:operator:<id>")
    _require(isinstance(m.get("objective"), str) and m["objective"].strip(),
             "objective required")
    _require(isinstance(m.get("deliverables"), list) and m["deliverables"],
             "deliverables must be a non-empty list")
    for d in m["deliverables"]:
        _require(isinstance(d, dict) and isinstance(d.get("id"), str) and d["id"],
                 "deliverable needs id")
        _require(isinstance(d.get("description"), str), "deliverable needs description")

    scope = m.get("scope")
    _require(isinstance(scope, dict), "scope required")
    repos = scope.get("repositories", [])
    _require(isinstance(repos, list), "scope.repositories must be a list")
    for r in repos:
        _require(isinstance(r, dict), "repo entry must be an object")
        _require(isinstance(r.get("repo"), str) and "/" in r["repo"],
                 "repo must be org/name")
        branches = r.get("branches", [])
        _require(isinstance(branches, list) and branches, "branches non-empty")
        for b in branches:
            _require(isinstance(b, str) and BRANCH_GLOB_RE.match(b) and ".." not in b,
                     f"bad branch pattern: {b!r}")
        actions = r.get("actions", [])
        _require(isinstance(actions, list) and actions, "actions non-empty")
        for a in actions:
            _require(a in REPO_ACTIONS, f"unknown repo action: {a!r}")
    devices = scope.get("devices", [])
    for d in devices:
        _require(isinstance(d, dict) and isinstance(d.get("node"), str), "device needs node")
        for a in d.get("actions", []):
            _require(a in DEVICE_ACTIONS, f"unknown device action: {a!r}")
    denied = scope.get("explicitly_denied", [])
    _require(isinstance(denied, list), "explicitly_denied must be a list")
    for x in denied:
        _require(x in DENIABLE_CAPABILITIES, f"unknown deniable capability: {x!r}")

    # Routing fields are optional.  Validate all supported locations without
    # rewriting the manifest, so existing signed S11 manifests retain their
    # exact canonical digest and default to an empty allow-list/requirement set.
    policy = m.get("policy")
    scope_policy = scope.get("policy") if isinstance(scope.get("policy"), dict) else None
    for field in ("required_competencies", "allowed_engines"):
        containers = [("scope", scope), ("top-level", m)]
        if scope_policy is not None:
            containers.append(("scope.policy", scope_policy))
        if isinstance(policy, dict):
            containers.append(("policy", policy))
        supplied = []
        for label, container in containers:
            if field not in container:
                continue
            value = container[field]
            _require(isinstance(value, list), f"{label}.{field} must be a list")
            for item in value:
                _require(
                    isinstance(item, str) and bool(item.strip()),
                    f"{label}.{field} entries must be non-empty strings",
                )
            supplied.append((label, value))
        if supplied:
            canonical = sorted(supplied[0][1])
            for label, value in supplied[1:]:
                _require(
                    sorted(value) == canonical,
                    f"conflicting {field} policies in scope and {label}",
                )

    limits = m.get("limits", {})
    _require(isinstance(limits, dict), "limits must be an object")
    max_spend = limits.get("max_spend_usd", 0)
    _require(isinstance(max_spend, (int, float)) and math.isfinite(float(max_spend)) and max_spend >= 0,
             "max_spend_usd must be finite and >= 0")
    max_runtime = limits.get("max_runtime_s")
    _require(max_runtime is None or (isinstance(max_runtime, int) and max_runtime > 0),
             "max_runtime_s must be positive")
    max_par = limits.get("max_parallel_jobs", 1)
    _require(isinstance(max_par, int) and max_par >= 1, "max_parallel_jobs must be >= 1")

    for ts_field in ("created_at", "expires_at"):
        ts = m.get(ts_field)
        _require(isinstance(ts, str) and ISO_TS_RE.match(ts), f"{ts_field} must be ISO-8601")
    _require(m["expires_at"] > m["created_at"], "expires_at must be after created_at")

    nonce = m.get("nonce")
    _require(isinstance(nonce, str) and len(nonce) >= 16, "nonce must be >= 16 chars")

    return MissionManifest(mission_id=mission_id, operator_id=operator_id,
                           objective=m["objective"], raw=m)


def canonical_manifest_digest(m: dict[str, Any]) -> str:
    """RFC 8785 canonical digest of the manifest minus the signature block."""
    unsigned = {k: v for k, v in m.items() if k != "signature"}
    return hashlib.sha256(jcs_dumps(unsigned)).hexdigest()
