# SPDX-License-Identifier: Apache-2.0
"""Typed configuration models for the Vibe-compatible HORUS profile (HORUS-CONFIG-001).

Configuration expresses preferences and restrictions only. It never
independently grants execution authority: every field here is either a
preference (models, TUI, sessions) or a restriction (tool permissions,
sensitive patterns). Nothing in this module talks to a mission store or
authorizes an action; :mod:`horus.configuration.policy` composes these
restrictions *under* the existing ``authorize_action`` boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

CONFIG_SCHEMA_VERSION = 1
PERMISSION_VALUES = ("allow", "ask", "deny")
SUPPORTED_PROVIDER_NAMES = ("ollama",)
SUPPORTED_TOOL_NAMES = ("bash", "read_file", "write_file", "edit", "web_search", "web_fetch")


@dataclass(frozen=True)
class ProviderDef:
    """A provider endpoint declaration from ``[[providers]]``."""

    name: str
    api_base: str
    api_style: str = "openai"
    backend: str = "generic"


@dataclass(frozen=True)
class ModelDef:
    """A model declaration from ``[[models]]``."""

    name: str
    provider: str
    alias: str | None = None
    display_name: str | None = None
    temperature: float = 0.1
    input_price: float = 0.0
    output_price: float = 0.0
    max_context_length: int | None = None
    auto_compact_threshold: int | None = None

    def requested_context_limit(self) -> int | None:
        return self.max_context_length


@dataclass(frozen=True)
class TuiPreferences:
    """Terminal interface preferences (advisory; applied by the TUI runtime)."""

    theme: str | None = None
    enable_mouse_capture: bool = False
    enable_file_autocomplete: bool = True
    enable_sticky_prompt: bool = True
    enable_notifications: bool = True
    max_concurrent_subagents: int = 1


@dataclass(frozen=True)
class SessionLoggingPrefs:
    enabled: bool = True
    generate_titles: bool = False


@dataclass(frozen=True)
class UtilityModelSlots:
    """Advisory utility-model slots. They never authorize anything."""

    title: str = "active"
    smart_approve: str = "active"
    prompt_suggestion: str = "active"


@dataclass(frozen=True)
class ToolPermissionDef:
    """Per-tool permission and restriction sets (restriction-only semantics)."""

    tool: str
    permission: str  # one of PERMISSION_VALUES; never an implicit grant
    allowlist: tuple[str, ...] = ()
    allowlist_extra: tuple[str, ...] = ()
    sensitive_patterns: tuple[str, ...] = ()
    sensitive_file_patterns: tuple[str, ...] = ()


@dataclass(frozen=True)
class UnsupportedSetting:
    """A recognized-but-unmappable setting, reported explicitly, never silent."""

    key: str
    value_type: str
    reason: str


@dataclass(frozen=True)
class ModelAvailability:
    """Result of checking one configured model against the local registry."""

    name: str
    resolved_tag: str | None
    available: bool
    reason: str = ""


@dataclass(frozen=True)
class EffectiveConfiguration:
    """The normalized, validated profile (Stage B output).

    A profile that reaches this state has passed syntax and semantic
    validation; it is NOT thereby activated. Runtime validation (Stage C)
    and mission authorization remain separate, mandatory gates.
    """

    version: int
    active_model: str
    providers: tuple[ProviderDef, ...]
    models: tuple[ModelDef, ...]
    tui: TuiPreferences
    session_logging: SessionLoggingPrefs
    utility_models: UtilityModelSlots
    tool_permissions: dict[str, ToolPermissionDef] = field(default_factory=dict)
    default_approval_policy: str = "ask"
    outside_workdir: str = "ask"
    enable_telemetry: bool = False
    unsupported: tuple[UnsupportedSetting, ...] = ()

    # -- lookups ---------------------------------------------------------
    def provider_by_name(self, name: str) -> ProviderDef | None:
        for p in self.providers:
            if p.name == name:
                return p
        return None

    def model_by_name(self, name: str) -> ModelDef | None:
        for m in self.models:
            if m.name == name or (m.alias and m.alias == name):
                return m
        return None

    def active_model_def(self) -> ModelDef | None:
        return self.model_by_name(self.active_model)

    # -- normalization ----------------------------------------------------
    def normalized_dict(self) -> dict[str, Any]:
        """A deterministic, credential-free summary used for previews/digests."""
        return {
            "version": self.version,
            "active_model": self.active_model,
            "default_approval_policy": self.default_approval_policy,
            "outside_workdir": self.outside_workdir,
            "enable_telemetry": self.enable_telemetry,
            "providers": [
                {
                    "name": p.name,
                    "api_base": p.api_base,
                    "api_style": p.api_style,
                    "backend": p.backend,
                }
                for p in self.providers
            ],
            "models": [
                {
                    "name": m.name,
                    "provider": m.provider,
                    "alias": m.alias,
                    "display_name": m.display_name,
                    "temperature": m.temperature,
                    "input_price": m.input_price,
                    "output_price": m.output_price,
                    "max_context_length": m.max_context_length,
                    "auto_compact_threshold": m.auto_compact_threshold,
                }
                for m in self.models
            ],
            "tui": {
                "theme": self.tui.theme,
                "enable_mouse_capture": self.tui.enable_mouse_capture,
                "enable_file_autocomplete": self.tui.enable_file_autocomplete,
                "enable_sticky_prompt": self.tui.enable_sticky_prompt,
                "enable_notifications": self.tui.enable_notifications,
                "max_concurrent_subagents": self.tui.max_concurrent_subagents,
            },
            "session_logging": {
                "enabled": self.session_logging.enabled,
                "generate_titles": self.session_logging.generate_titles,
            },
            "utility_models": {
                "title": self.utility_models.title,
                "smart_approve": self.utility_models.smart_approve,
                "prompt_suggestion": self.utility_models.prompt_suggestion,
            },
            "tool_permissions": {
                tool: {
                    "permission": d.permission,
                    "allowlist": list(d.allowlist),
                    "allowlist_extra": list(d.allowlist_extra),
                    "sensitive_patterns": list(d.sensitive_patterns),
                    "sensitive_file_patterns": list(d.sensitive_file_patterns),
                }
                for tool, d in sorted(self.tool_permissions.items())
            },
            "unsupported": [
                {"key": u.key, "value_type": u.value_type, "reason": u.reason}
                for u in self.unsupported
            ],
        }
