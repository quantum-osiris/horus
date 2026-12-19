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


# -- HORUS's own sessions (console, `horus run`, service, browser, phone) ------------------------

SESSION_IDENTITY_SCHEMA = "horus.session-configuration.v1"
_SOURCE_REVISION: str | None = None


def source_revision() -> str:
    """The revision of the HORUS source this process runs (`+dirty` with local edits), once per process."""
    global _SOURCE_REVISION
    if _SOURCE_REVISION is None:
        import subprocess
        from pathlib import Path

        import horus

        root = Path(horus.__file__).resolve().parents[2]
        revision = f"horus {getattr(horus, '__version__', 'unknown')}"
        try:
            head = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                                  capture_output=True, text=True, timeout=5, check=False)
            if head.returncode == 0 and head.stdout.strip():
                dirty = subprocess.run(["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
                                       capture_output=True, text=True, timeout=5, check=False)
                revision = head.stdout.strip() + ("+dirty" if dirty.stdout.strip() else "")
        except (OSError, subprocess.SubprocessError):
            pass
        _SOURCE_REVISION = revision
    return _SOURCE_REVISION


def _without_credentials(url: str | None) -> str | None:
    """A URL with any user:password@ and query string removed (audit records hold no secrets)."""
    if not url:
        return url
    from urllib.parse import urlsplit, urlunsplit

    try:
        parts = urlsplit(str(url))
    except ValueError:
        return "[unparseable URL withheld]"
    host = parts.hostname or ""
    netloc = f"{host}:{parts.port}" if parts.port else host
    return urlunsplit((parts.scheme, netloc, parts.path, "", ""))


def runtime_identity(
    *,
    settings: Any,
    restrictions: Any,
    model: str,
    provider: str,
    host: str | None,
    context_tokens: int,
    temperature: float,
    max_output_tokens: int,
    mission_id: str | None,
) -> dict[str, Any]:
    """What a session ran under: settings digest, model, limits, mission, source and restrictions.

    Built from named fields only. The restrictions part holds tool names, permissions and
    patterns; never file contents, tokens or environment values.
    """
    from horus.configuration.enforcement import snapshot_digest
    from horus.db import utc_now_iso

    restricted = None
    if restrictions is not None and restrictions.active:
        restricted = {
            "profile": restrictions.profile,
            "profile_sha256": restrictions.digest,
            "usable": restrictions.error is None,
            "tools": restrictions.snapshot,
            "tools_sha256": snapshot_digest(restrictions.snapshot),
        }
    from horus.configuration.settings import REGISTRY

    values = {
        key: (_without_credentials(value) if getattr(REGISTRY.get(key), "kind", "") == "url" else
              list(value) if isinstance(value, tuple) else value)
        for key, value in sorted(settings.values.items())
    }
    return {
        "schema": SESSION_IDENTITY_SCHEMA,
        "recorded_at": utc_now_iso(),
        "settings_digest": settings.digest(),
        "settings": values,
        "model": model,
        "provider": provider,
        "inference_host": _without_credentials(host),
        "context_tokens": int(context_tokens),
        "temperature": float(temperature),
        "max_output_tokens": int(max_output_tokens),
        "mission_id": mission_id,
        "source_revision": source_revision(),
        "restrictions": restricted,
    }


def identity_differences(recorded: dict[str, Any] | None, current: dict[str, Any]) -> list[str]:
    """Plain lines naming what differs between two identities (the HORUS source revision is left out:
    it is audited in every record, and an update should not be announced in every session)."""
    if not recorded:
        return []
    out = []
    old_settings, new_settings = recorded.get("settings"), current.get("settings")
    if isinstance(old_settings, dict) and isinstance(new_settings, dict):
        for key in sorted(set(old_settings) | set(new_settings)):
            if old_settings.get(key) != new_settings.get(key):
                out.append(f"{key}: {old_settings.get(key)!s} -> {new_settings.get(key)!s}")
    elif recorded.get("settings_digest") != current.get("settings_digest"):
        out.append("settings changed")
    names = {"model": "model", "inference_host": "inference host", "context_tokens": "context window",
             "mission_id": "mission"}
    for key, label in names.items():
        if recorded.get(key) != current.get(key):
            out.append(f"{label}: {recorded.get(key)!s} -> {current.get(key)!s}")
    return out
