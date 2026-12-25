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
import json
import os
from pathlib import Path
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
    * ``expanded`` — a change that needs revalidation. The identity alone
      cannot establish whether changes to the profile narrowed permissions.
    """
    if previous is None:
        return True, False
    # Mission IDs are deliberately outside the profile digest.
    consistent = bool(previous.get("config_digest")) and all(
        previous.get(k) == current.get(k) for k in IDENTITY_FIELDS if k != "source_revision"
    )
    return consistent, not consistent


# -- HORUS's own sessions (console, `horus run`, service, browser, phone) ------------------------

SESSION_IDENTITY_SCHEMA = "horus.session-configuration.v1"
_SOURCE_REVISION: str | None = None


def source_revision() -> str:
    """The revision of the HORUS source this process runs (`+dirty` with local edits), once per process."""
    global _SOURCE_REVISION
    if _SOURCE_REVISION is None:
        import subprocess

        import horus

        root = Path(horus.__file__).resolve().parents[2]
        revision = f"horus {getattr(horus, '__version__', 'unknown')}"
        try:
            head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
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
    """Keep the origin only. Paths, query parameters and userinfo may carry credentials."""
    if not url:
        return url
    from urllib.parse import urlsplit, urlunsplit

    try:
        parts = urlsplit(str(url))
        host, port = parts.hostname, parts.port
    except ValueError:
        return "[unparseable URL withheld]"
    if not host or parts.scheme not in ("http", "https"):
        return "[unparseable URL withheld]"
    if ":" in host:
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port else host
    return urlunsplit((parts.scheme, netloc, "/" if parts.path == "/" else "", "", ""))


def _mission_store_digest() -> str | None:
    """Bind the mission to the same store on resume without storing its location."""
    db = os.environ.get("HORUS_MISSION_DB", "").strip()
    return hashlib.sha256(os.fsencode(Path(db).resolve())).hexdigest() if db else None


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
    from horus.configuration.settings import REGISTRY, SCHEMA_VERSION

    values = {
        key: (_without_credentials(value) if getattr(REGISTRY.get(key), "kind", "") == "url" else
              list(value) if isinstance(value, tuple) else value)
        for key, value in sorted(settings.values.items()) if key in REGISTRY
    }
    return {
        "schema": SESSION_IDENTITY_SCHEMA,
        "config_version": SCHEMA_VERSION,
        "recorded_at": utc_now_iso(),
        "settings_digest": settings.digest(),
        "settings": values,
        "model": model,
        "provider": provider,
        "inference_host": _without_credentials(host),
        "context_tokens": int(context_tokens),
        "auto_compact_threshold": values.get("models.auto_compact_threshold") or None,
        "temperature": float(temperature),
        "max_output_tokens": int(max_output_tokens),
        "mission_id": mission_id,
        "mission_store_sha256": _mission_store_digest() if mission_id else None,
        "source_revision": source_revision(),
        "restrictions": restricted,
    }


def read_runtime_identity(raw: str | None) -> dict[str, Any] | None:
    """Only a SQL NULL belongs to the pre-configuration schema. Never drop a damaged floor."""
    from horus.configuration.enforcement import SETTING_KEY, snapshot_digest
    from horus.configuration.settings import SCHEMA_VERSION

    if raw is None:
        return None
    invalid = "Stored session configuration is invalid. Restore its backup or start a new session."
    try:
        recorded = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(invalid) from exc
    if not isinstance(recorded, dict):
        raise ValueError(invalid)
    version = recorded.get("config_version", 1)
    if (recorded.get("schema") != SESSION_IDENTITY_SCHEMA
            or type(version) is not int or version != SCHEMA_VERSION
            or not isinstance(recorded.get("settings"), dict)
            or not isinstance(recorded.get("settings_digest"), str) or len(recorded["settings_digest"]) != 64
            or "restrictions" not in recorded or "mission_id" not in recorded):
        raise ValueError(invalid)
    restricted = recorded["restrictions"]
    if bool(recorded["settings"].get(SETTING_KEY)) != (restricted is not None):
        raise ValueError(invalid)
    if restricted is not None:
        if not isinstance(restricted, dict) or restricted.get("usable") is not True:
            raise ValueError(invalid)
        tools = restricted.get("tools")
        if (not isinstance(tools, dict) or not all(isinstance(spec, dict) for spec in tools.values())
                or snapshot_digest(tools) != restricted.get("tools_sha256")):
            raise ValueError(invalid)
    return recorded


def check_session_mission(recorded: dict[str, Any] | None) -> None:
    """An explicit mission can narrow an ordinary session. Once bound, keep that boundary."""
    if not recorded or not recorded.get("mission_id"):
        return
    store = _mission_store_digest()
    # Older v1 records lacked a store binding. Their first valid resume records one.
    expected = recorded.get("mission_store_sha256", store if "config_version" not in recorded else None)
    if (recorded["mission_id"] != os.environ.get("HORUS_MISSION_ID", "").strip()
            or not store or expected != store):
        raise ValueError("This session requires its original mission and store. Revalidate in a new session.")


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
    names = {"model": "model", "provider": "provider", "inference_host": "inference host",
             "context_tokens": "context window", "temperature": "temperature",
             "max_output_tokens": "output limit", "mission_id": "mission"}
    for key, label in names.items():
        if recorded.get(key) != current.get(key):
            out.append(f"{label}: {recorded.get(key)!s} -> {current.get(key)!s}")
    return out
