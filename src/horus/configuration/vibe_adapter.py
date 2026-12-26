# SPDX-License-Identifier: Apache-2.0
"""Vibe TOML -> HORUS configuration adapter (HORUS-CFG-003 / CFG-005).

The adapter *translates*; it never invents authority:

* Model definitions map onto the existing ``horus.inference`` interfaces
  (``InferenceRouter.select_provider``, ``OllamaInferenceProvider``). The
  adapter checks locally installed Ollama models through the provider's
  tag probe results and **never downloads, substitutes, or silently
  activates** a model that is not installed.
* TUI preferences map onto existing TUI surfaces where they exist
  (``horus.tui.input.completion`` provides file autocomplete). Requested
  features with no existing surface are reported explicitly as
  unsupported and current behavior is preserved.
* Tool permission sections become restriction sets consumed by
  :mod:`horus.configuration.policy`; they can only narrow what an active
  mission allows.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from horus.configuration.models import (
    CONFIG_SCHEMA_VERSION,
    SUPPORTED_TOOL_NAMES,
    EffectiveConfiguration,
    ModelAvailability,
    ModelDef,
    ProviderDef,
    SessionLoggingPrefs,
    ToolPermissionDef,
    TuiPreferences,
    UnsupportedSetting,
    UtilityModelSlots,
)
from horus.configuration.schema import (
    ConfigSemanticError,
    require_valid_schema,
)


@dataclass(frozen=True)
class TuiPreferenceResolution:
    """Which TUI preferences the current TUI can honour (CFG-005)."""

    applied: dict[str, Any] = field(default_factory=dict)
    deferred: dict[str, Any] = field(default_factory=dict)
    unsupported: tuple[UnsupportedSetting, ...] = ()


@dataclass(frozen=True)
class ModelRegistryReport:
    """Availability of every configured model against the local Ollama tags."""

    checked: tuple[ModelAvailability, ...]
    active_model_available: bool
    active_model: ModelDef | None

    def unavailable(self) -> tuple[ModelAvailability, ...]:
        return tuple(m for m in self.checked if not m.available)


def _build_providers(raw_providers: list[Any]) -> tuple[ProviderDef, ...]:
    out: list[ProviderDef] = []
    for p in raw_providers:
        if not isinstance(p, dict):
            continue
        out.append(
            ProviderDef(
                name=str(p["name"]),
                api_base=str(p["api_base"]),
                api_style=str(p.get("api_style", "openai")),
                backend=str(p.get("backend", "generic")),
            )
        )
    return tuple(out)


def _build_models(raw_models: list[Any]) -> tuple[ModelDef, ...]:
    out: list[ModelDef] = []
    for m in raw_models:
        if not isinstance(m, dict):
            continue
        out.append(
            ModelDef(
                name=str(m["name"]),
                provider=str(m["provider"]),
                alias=m.get("alias"),
                display_name=m.get("display_name"),
                temperature=float(m.get("temperature", 0.1)),
                input_price=float(m.get("input_price", 0.0)),
                output_price=float(m.get("output_price", 0.0)),
                max_context_length=m.get("max_context_length"),
                auto_compact_threshold=m.get("auto_compact_threshold"),
            )
        )
    return tuple(out)


def _build_tool_permissions(raw_tools: dict[str, Any], default: str) -> dict[str, ToolPermissionDef]:
    # Session snapshots store tool entries, so materialize every inherited denial.
    out = {
        name: ToolPermissionDef(tool=name, permission="deny")
        for name in SUPPORTED_TOOL_NAMES if default == "deny"
    }
    for tool, tdef in raw_tools.items():
        if not isinstance(tdef, dict):
            continue
        out[str(tool)] = ToolPermissionDef(
            tool=str(tool),
            permission=str(tdef.get("permission", default)),
            allowlist=tuple(tdef.get("allowlist", ())),
            allowlist_extra=tuple(tdef.get("allowlist_extra", ())),
            sensitive_patterns=tuple(tdef.get("sensitive_patterns", ())),
            sensitive_file_patterns=tuple(tdef.get("sensitive_file_patterns", ())),
        )
    return out


class VibeProfileAdapter:
    """Translate a schema-valid Vibe profile into an ``EffectiveConfiguration``."""

    def adapt(self, raw: dict[str, Any]) -> EffectiveConfiguration:
        unsupported_keys = require_valid_schema(raw)

        providers = _build_providers(raw.get("providers", []))
        models = _build_models(raw.get("models", []))
        provider_names = {p.name for p in providers}

        semantic: list[str] = []
        active_model = raw.get("active_model", "")
        if not active_model:
            semantic.append("active_model: a profile must name the active model")
        else:
            if not any(m.name == active_model or m.alias == active_model for m in models):
                semantic.append(
                    f"active_model: {active_model!r} does not reference any declared model"
                )
        for i, m in enumerate(models):
            if m.provider not in provider_names:
                semantic.append(
                    f"models[{i}].provider: {m.provider!r} does not reference any "
                    "declared [[providers]] entry"
                )
        if semantic:
            raise ConfigSemanticError(
                f"profile rejected by semantic validation ({len(semantic)} error(s))", semantic
            )

        tui = TuiPreferences(
            theme=raw.get("theme"),
            enable_mouse_capture=bool(raw.get("enable_mouse_capture", False)),
            enable_file_autocomplete=bool(raw.get("enable_file_autocomplete", True)),
            enable_sticky_prompt=bool(raw.get("enable_sticky_prompt", True)),
            enable_notifications=bool(raw.get("enable_notifications", True)),
            max_concurrent_subagents=int(raw.get("max_concurrent_subagents", 1)),
        )
        session_logging_raw = raw.get("session_logging", {})
        session_logging = SessionLoggingPrefs(
            enabled=bool(session_logging_raw.get("enabled", True)),
            generate_titles=bool(session_logging_raw.get("generate_titles", False)),
        )
        utility_raw = raw.get("utility_models", {})
        utility_models = UtilityModelSlots(
            title=str(utility_raw.get("title", "active")),
            smart_approve=str(utility_raw.get("smart_approve", "active")),
            prompt_suggestion=str(utility_raw.get("prompt_suggestion", "active")),
        )

        default_policy = raw.get("default_approval_policy", "ask")
        return EffectiveConfiguration(
            version=int(raw.get("version", CONFIG_SCHEMA_VERSION)),
            active_model=str(active_model),
            providers=providers,
            models=models,
            tui=tui,
            session_logging=session_logging,
            utility_models=utility_models,
            tool_permissions=_build_tool_permissions(raw.get("tools", {}), default_policy),
            default_approval_policy=default_policy,
            outside_workdir=str(raw.get("outside_workdir", "ask")),
            enable_telemetry=bool(raw.get("enable_telemetry", False)),
            unsupported=tuple(
                UnsupportedSetting(key=k, value_type="unknown", reason=(
                    "setting is recognized as Vibe syntax but has no HORUS mapping yet"
                ))
                for k in unsupported_keys
            ),
        )

    # -- CFG-003: model registry ------------------------------------------
    def check_model_registry(
        self,
        config: EffectiveConfiguration,
        *,
        ollama_tags: list[str] | None,
    ) -> ModelRegistryReport:
        """Check every configured model against the locally installed tags.

        ``ollama_tags`` is the probe result of the existing
        ``OllamaInferenceProvider.probe_tags()`` (injected by callers so this
        function stays offline and deterministic in tests). A missing model
        is reported as unavailable with an explicit reason; the adapter never
        downloads a model and never substitutes a different one.
        """
        from horus.inference.ollama import is_remote_ollama_model, resolve_model_tag

        # Preserve actual /api/tags names. The resolver handles only an optional
        # :latest and returns its input on a miss, so require membership too.
        tags_map = {tag: {} for tag in ollama_tags or () if not is_remote_ollama_model(tag)}

        checked: list[ModelAvailability] = []
        for m in config.models:
            resolved = resolve_model_tag(m.name, tags_map)
            if resolved in tags_map:
                checked.append(
                    ModelAvailability(name=m.name, resolved_tag=resolved, available=True)
                )
            else:
                checked.append(
                    ModelAvailability(
                        name=m.name,
                        resolved_tag=None,
                        available=False,
                        reason=(
                            f"model {m.name!r} is not installed in the local Ollama "
                            "registry; HORUS does not download models and does not "
                            "substitute an unavailable model — install it explicitly "
                            "(ollama pull) or remove it from the profile"
                        ),
                    )
                )

        active_def = config.active_model_def()
        active_avail = next(
            (c for c in checked if active_def is not None and c.name == active_def.name),
            None,
        )
        return ModelRegistryReport(
            checked=tuple(checked),
            active_model_available=bool(active_avail and active_avail.available),
            active_model=active_def,
        )

    # -- CFG-003: runtime mapping onto existing inference interfaces ---------
    def provider_selection(self, config: EffectiveConfiguration) -> str:
        """The provider name to pass to ``InferenceRouter.select_provider``."""
        active = config.active_model_def()
        if active is None or active.provider not in ("ollama",):
            raise ConfigSemanticError(
                f"active_model {config.active_model!r} does not select a supported provider"
            )
        return "ollama"

    def ollama_provider_kwargs(self, config: EffectiveConfiguration) -> dict[str, Any]:
        """Keyword arguments for ``OllamaInferenceProvider`` construction.

        The ``api_base`` from the profile is re-validated by the provider's
        own loopback guard; a non-loopback URL can never reach construction.
        ``default_model`` is the configured active model — the provider never
        auto-downloads it, and inference on a missing model fails explicitly.
        """
        active = config.active_model_def()
        provider = config.provider_by_name(active.provider if active else "")
        if provider is None:
            raise ConfigSemanticError(
                f"provider for active model {config.active_model!r} is not declared"
            )
        return {
            "base_url": provider.api_base,
            "default_model": active.name if active else None,
        }

    def inference_request_defaults(self, config: EffectiveConfiguration) -> dict[str, Any]:
        """Defaults for ``horus.inference.base.InferenceRequest``."""
        active = config.active_model_def()
        if active is None:
            raise ConfigSemanticError(
                f"active_model {config.active_model!r} is not declared in [[models]]"
            )
        return {
            "model": active.name,
            "temperature": active.temperature,
        }

    # -- CFG-005: TUI preference resolution -----------------------------------
    def resolve_tui_preferences(self, config: EffectiveConfiguration) -> TuiPreferenceResolution:
        """Map preferences onto existing TUI surfaces; report the unmappable.

        Supported today: file autocomplete (``horus.tui.input.completion``).
        Deferred (recorded, enforcement pending runtime wiring):
        ``max_concurrent_subagents``. Unsupported (no existing TUI surface,
        current behavior preserved): mouse capture, sticky prompt and
        notifications. Theme selection requires the console settings importer.
        """
        applied: dict[str, Any] = {}
        deferred: dict[str, Any] = {}
        unsupported: list[UnsupportedSetting] = []

        applied["enable_file_autocomplete"] = config.tui.enable_file_autocomplete
        deferred["max_concurrent_subagents"] = config.tui.max_concurrent_subagents

        if config.tui.theme:
            unsupported.append(
                UnsupportedSetting(
                    key="theme",
                    value_type="str",
                    reason=(
                        f"theme {config.tui.theme!r} requires the console settings importer "
                        "(`horus config import-vibe`); standalone previews preserve rendering"
                    ),
                )
            )
        unsupported.append(
            UnsupportedSetting(
                key="enable_mouse_capture",
                value_type="bool",
                reason="the HORUS workspace always takes the mouse and the inline console never does; there is no setting for it",
            )
        )
        unsupported.append(
            UnsupportedSetting(
                key="enable_sticky_prompt",
                value_type="bool",
                reason="the HORUS TUI has no sticky-prompt surface; current behavior preserved",
            )
        )
        unsupported.append(
            UnsupportedSetting(
                key="enable_notifications",
                value_type="bool",
                reason="the HORUS TUI has no notification surface; current behavior preserved",
            )
        )
        return TuiPreferenceResolution(
            applied=applied, deferred=deferred, unsupported=tuple(unsupported)
        )
