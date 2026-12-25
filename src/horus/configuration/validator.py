# SPDX-License-Identifier: Apache-2.0
"""Three-stage configuration validation (HORUS-CONFIG-001 §5).

Stage A — syntax: strict ``tomllib`` parsing plus schema checks
(``horus.configuration.schema.validate_schema``).

Stage B — semantics: model references, uniqueness, provider references,
context/compaction coherence (via :class:`VibeProfileAdapter.adapt`).

Stage C — runtime: provider availability, model availability, device
resources, mission authorization presence, tool restriction consistency and
required execution containment. Stage C takes probe results as *inputs*
(injected by the caller), so validation is deterministic and offline in
tests. **A profile that passes Stage A never becomes active by itself.**
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from horus.configuration.loader import load_toml_file
from horus.configuration.models import EffectiveConfiguration
from horus.configuration.schema import ConfigError, require_valid_schema
from horus.configuration.vibe_adapter import ModelRegistryReport, VibeProfileAdapter


@dataclass(frozen=True)
class RuntimeValidationReport:
    """Stage C result: blocked reasons, never silent passes."""

    provider_available: bool
    active_model_available: bool
    mission_authorized: bool
    containment_ok: bool
    blocked: tuple[str, ...] = ()
    registry: ModelRegistryReport | None = None

    @property
    def ok(self) -> bool:
        return not self.blocked


@dataclass(frozen=True)
class ConfigurationPreview:
    """Phase 1 (read-only) preview output. No runtime state is touched."""

    valid: bool
    config: EffectiveConfiguration | None = None
    stage_a_error: str | None = None
    stage_b_errors: list[str] = field(default_factory=list)
    unsupported: list[str] = field(default_factory=list)
    normalized: dict[str, Any] | None = None
    supplied_keys: frozenset[str] = frozenset()


def validate_syntax(path: str | Any) -> dict[str, Any]:
    """Stage A: parse and schema-check the profile file."""
    raw = load_toml_file(path)
    require_valid_schema(raw)
    return raw


def validate_semantics(raw: dict[str, Any]) -> EffectiveConfiguration:
    """Stage B: adapt the parsed profile into an effective configuration."""
    return VibeProfileAdapter().adapt(raw)


def validate_runtime(
    config: EffectiveConfiguration,
    *,
    ollama_available: bool,
    ollama_tags: list[str] | None,
    mission_authorized: bool,
    containment_available: bool,
    containment_required: bool = True,
    device_context_limit: int | None = None,
) -> RuntimeValidationReport:
    """Stage C: check the *runtime* preconditions for activation.

    All inputs are probe results supplied by the caller (in tests they are
    fakes; in production they come from ``OllamaInferenceProvider.health()``
    / ``probe_tags()`` and ``horus.sandbox_os.probe_bwrap_sandbox``). A
    failed precondition is a blocked reason, never a silent skip.
    """
    from horus.configuration.settings import REGISTRY, SettingError, validate_value

    adapter = VibeProfileAdapter()
    blocked: list[str] = []

    if not ollama_available:
        blocked.append(
            "provider unavailable: the active model's provider (ollama) is not "
            "reachable on its loopback endpoint; activation is blocked"
        )

    registry = adapter.check_model_registry(config, ollama_tags=ollama_tags)
    active = registry.active_model
    if not registry.active_model_available:
        blocked.append(
            f"active model unavailable: {active.name if active else config.active_model!r} is not installed "
            "locally; HORUS does not download models"
        )
    # Non-active unavailable models are reported by the registry (explicit,
    # never silently substituted) but do not block activation: only the
    # active model is required at runtime.

    if active:
        for key, value in (("models.context_tokens", active.max_context_length),
                           ("models.temperature", active.temperature)):
            if value is not None:
                try:
                    validate_value(REGISTRY[key], value)
                except SettingError as exc:
                    blocked.append(str(exc))
        if device_context_limit is not None:
            if type(device_context_limit) is not int or device_context_limit <= 0:
                blocked.append("device context limit must be a positive token count")
            elif active.max_context_length and active.max_context_length > device_context_limit:
                blocked.append(
                    f"requested context {active.max_context_length} exceeds the device "
                    f"context limit of {device_context_limit} tokens"
                )

    if not mission_authorized:
        blocked.append(
            "no active mission: a profile may express preferences and restrictions, "
            "but an active authorized mission is required for governed execution"
        )

    if containment_required and not containment_available:
        blocked.append(
            "execution containment missing: the profile requires a sandbox for "
            "mutating operations and none is available"
        )

    return RuntimeValidationReport(
        provider_available=ollama_available,
        active_model_available=registry.active_model_available,
        mission_authorized=mission_authorized,
        containment_ok=not containment_required or containment_available,
        blocked=tuple(blocked),
        registry=registry,
    )


def preview(path: str | Any) -> ConfigurationPreview:
    """Phase 1 deployment: parse + validate + report. Makes no runtime changes."""
    try:
        # The adapter checks the schema as part of validate_semantics below.
        raw = load_toml_file(path)
    except ConfigError as exc:
        return ConfigurationPreview(
            valid=False,
            stage_a_error=f"{exc}",
            stage_b_errors=list(getattr(exc, "errors", [])) or [str(exc)],
        )
    try:
        config = validate_semantics(raw)
    except ConfigError as exc:
        return ConfigurationPreview(
            valid=False,
            stage_b_errors=list(getattr(exc, "errors", [])) or [str(exc)],
        )
    unsupported = [u.key for u in config.unsupported]
    prefs = VibeProfileAdapter().resolve_tui_preferences(config)
    unsupported.extend(u.key for u in prefs.unsupported if u.key in raw)
    unsupported.extend(key for key in prefs.deferred if key in raw)
    return ConfigurationPreview(
        valid=True,
        config=config,
        unsupported=unsupported,
        normalized=config.normalized_dict(),
        supplied_keys=frozenset(raw),
    )
