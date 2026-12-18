# SPDX-License-Identifier: Apache-2.0
"""Session configuration identity (HORUS-CFG-006).

The effective configuration identity is persisted with each session record:
configuration version, configuration digest, selected model, provider
identity, relevant resource limits, mission identifier and runtime source
revision. Credentials and sensitive configuration contents are never
persisted: the record is built from a strict field whitelist.
"""

from __future__ import annotations

import hashlib
from typing import Any

from horus.configuration.models import EffectiveConfiguration

# Fields recorded in the identity; anything else in the profile is excluded.
IDENTITY_FIELDS = (
    "config_version",
    "config_digest",
    "active_model",
    "provider",
    "max_context_length",
    "auto_compact_threshold",
    "max_concurrent_subagents",
    "mission_id",
    "source_revision",
)


def config_digest(config: EffectiveConfiguration) -> str:
    """RFC 8785 (JCS) digest of the normalized configuration (I9).

    Uses the repository's existing canonical serializer so digests match
    every other HORUS artifact. Falls back is not provided: if JCS is
    unavailable the identity fails closed rather than hashing
    non-canonical bytes.
    """
    from horus.engine.bridge_receipts import jcs_dumps

    return hashlib.sha256(jcs_dumps(config.normalized_dict())).hexdigest()


def configuration_identity(
    config: EffectiveConfiguration,
    *,
    mission_id: str | None = None,
    source_revision: str | None = None,
) -> dict[str, Any]:
    """Build the persistable configuration-identity record (whitelist only)."""
    active = config.active_model_def()
    record: dict[str, Any] = {
        "config_version": config.version,
        "config_digest": config_digest(config),
        "active_model": config.active_model,
        "provider": active.provider if active else None,
        "max_context_length": active.max_context_length if active else None,
        "auto_compact_threshold": active.auto_compact_threshold if active else None,
        "max_concurrent_subagents": config.tui.max_concurrent_subagents,
        "mission_id": mission_id,
        "source_revision": source_revision,
    }
    # Fail closed on whitelist drift: never persist unlisted fields.
    assert set(record) == set(IDENTITY_FIELDS), "session identity field whitelist violated"
    return record


def attach_to_session_record(session_record: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    """Attach the identity to a session record additively.

    Existing session records remain readable: nothing is renamed or removed;
    the identity is stored under a single new ``configuration`` key.
    """
    out = dict(session_record)
    out["configuration"] = {k: identity[k] for k in IDENTITY_FIELDS}
    return out


def read_session_identity(session_record: dict[str, Any]) -> dict[str, Any] | None:
    """Read back a previously attached identity (older records -> None)."""
    attached = session_record.get("configuration")
    if not isinstance(attached, dict):
        return None
    return {k: attached.get(k) for k in IDENTITY_FIELDS}


def verify_session_config_consistency(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> tuple[bool, bool]:
    """Check that a resumed session's configuration is consistent.

    Returns ``(consistent, expanded)``:

    * ``consistent`` — the digest matches the recorded one (a resume with
      the same effective configuration).
    * ``expanded`` — the configuration identity changed in a way that could
      widen permissions (different digest while permission-relevant limits
      changed). A change is reported, never silently applied.
    """
    if previous is None:
        return True, False
    prev_digest = previous.get("config_digest")
    curr_digest = current.get("config_digest")
    if prev_digest == curr_digest:
        return True, False
    expanded = any(
        previous.get(k) != current.get(k)
        for k in ("config_version", "active_model", "provider", "mission_id")
    )
    return False, expanded
