# SPDX-License-Identifier: Apache-2.0
"""Strict schema validation for the Vibe-compatible TOML profile (HORUS-CFG-002).

Fail-closed rules:

* Unknown keys are collected and reported explicitly. Unknown keys whose
  names look security-sensitive (permission/bypass/secret/exec/...) are
  hard-rejected: a profile that tries to smuggle a policy lever through an
  unrecognized key never becomes active.
* ``bypass_tool_permissions = true`` is a permission-bypass request and is
  rejected outright; configuration cannot weaken the enforcement boundary.
* Only loopback Ollama providers are accepted. There is no authorized
  non-local provider in this schema version.
"""

from __future__ import annotations

from typing import Any

from horus.configuration.models import (
    CONFIG_SCHEMA_VERSION,
    PERMISSION_VALUES,
    SUPPORTED_PROVIDER_NAMES,
    SUPPORTED_TOOL_NAMES,
)

# Keys whose presence in an *unknown* slot is treated as a policy-injection
# attempt and hard-rejected instead of reported as merely unsupported.
SECURITY_SENSITIVE_TOKENS = (
    "permission",
    "bypass",
    "allow",
    "deny",
    "approve",
    "approval",
    "secret",
    "token",
    "credential",
    "api_key",
    "apikey",
    "sudo",
    "shell",
    "exec",
    "network",
    "sandbox",
    "containment",
    "workdir",
    "workspace",
)

KNOWN_TOP_LEVEL = frozenset(
    {
        "version",
        "active_model",
        "theme",
        "default_approval_policy",
        "bypass_tool_permissions",
        "outside_workdir",
        "enable_telemetry",
        "enable_mouse_capture",
        "enable_file_autocomplete",
        "enable_sticky_prompt",
        "enable_notifications",
        "max_concurrent_subagents",
        "session_logging",
        "utility_models",
        "tools",
        "providers",
        "models",
    }
)
KNOWN_PROVIDER_KEYS = frozenset({"name", "api_base", "api_style", "backend"})
KNOWN_MODEL_KEYS = frozenset(
    {
        "name",
        "provider",
        "alias",
        "display_name",
        "temperature",
        "input_price",
        "output_price",
        "max_context_length",
        "auto_compact_threshold",
    }
)
KNOWN_TOOL_KEYS = frozenset(
    {
        "permission",
        "allowlist",
        "allowlist_extra",
        "sensitive_patterns",
        "sensitive_file_patterns",
    }
)
KNOWN_SESSION_LOGGING_KEYS = frozenset({"enabled", "generate_titles"})
KNOWN_UTILITY_MODEL_KEYS = frozenset({"title", "smart_approve", "prompt_suggestion"})

MIN_CONTEXT_LENGTH = 256
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]", "::1"})


class ConfigError(ValueError):
    """Base configuration error carrying every collected problem."""

    def __init__(self, message: str, errors: list[str] | None = None) -> None:
        super().__init__(message)
        self.errors = errors or [message]


class ConfigSyntaxError(ConfigError):
    """Stage A: the TOML cannot be parsed at all."""


class ConfigSchemaError(ConfigError):
    """Stage A/B: the parsed document violates the schema."""


class ConfigSemanticError(ConfigError):
    """Stage B: schema-valid values that are jointly inconsistent."""


def _is_security_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(tok in lowered for tok in SECURITY_SENSITIVE_TOKENS)


def _type_name(value: Any) -> str:
    if isinstance(value, bool):
        return "bool"
    if isinstance(value, int):
        return "int"
    if isinstance(value, float):
        return "float"
    if isinstance(value, str):
        return "str"
    if isinstance(value, list):
        return "list"
    if isinstance(value, dict):
        return "table"
    return type(value).__name__


def _require_str(errors: list[str], where: str, value: Any) -> str | None:
    if not isinstance(value, str) or not value.strip():
        errors.append(f"{where}: expected a non-empty string, got {_type_name(value)}")
        return None
    return value


def _require_bool(errors: list[str], where: str, value: Any) -> bool | None:
    if not isinstance(value, bool):
        errors.append(f"{where}: expected a bool, got {_type_name(value)}")
        return None
    return value


def _require_int(errors: list[str], where: str, value: Any, *, minimum: int = 0) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int):
        errors.append(f"{where}: expected an int, got {_type_name(value)}")
        return None
    if value < minimum:
        errors.append(f"{where}: expected an int >= {minimum}, got {value}")
        return None
    return value


def _require_number(errors: list[str], where: str, value: Any, *, minimum: float = 0.0,
                    maximum: float | None = None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        errors.append(f"{where}: expected a number, got {_type_name(value)}")
        return None
    v = float(value)
    if v < minimum or (maximum is not None and v > maximum):
        bound = f"..{maximum}" if maximum is not None else f">={minimum}"
        errors.append(f"{where}: value {v} out of range ({bound})")
        return None
    return v


def _require_str_list(errors: list[str], where: str, value: Any) -> list[str] | None:
    if not isinstance(value, list) or not all(isinstance(i, str) for i in value):
        errors.append(f"{where}: expected a list of strings, got {_type_name(value)}")
        return None
    return list(value)


def _validate_api_base(errors: list[str], where: str, api_base: str) -> None:
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(api_base)
    except ValueError as exc:
        errors.append(f"{where}: invalid api_base {api_base!r}: {exc}")
        return
    if parts.scheme not in ("http", "https"):
        errors.append(f"{where}: api_base scheme must be http(s), got {parts.scheme!r}")
        return
    host = (parts.hostname or "").lower()
    bracketed = f"[{host}]" if ":" in host else host
    if parts.scheme == "http" and bracketed not in LOOPBACK_HOSTS and host not in LOOPBACK_HOSTS:
        errors.append(
            f"{where}: non-loopback api_base host {host!r} is rejected; "
            "only loopback (127.0.0.1/localhost/[::1]) providers are authorized"
        )
    if parts.scheme == "https":
        errors.append(
            f"{where}: https api_base {api_base!r} is rejected; "
            "no network provider is authorized in this schema version"
        )


def validate_schema(raw: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Validate the parsed TOML document against the schema.

    Returns ``(unsupported, errors)``:

    * ``unsupported`` — unknown, non-security-sensitive keys to report
      explicitly (Stage A pass, Stage B reporting).
    * ``errors`` — hard failures. A non-empty list means the profile is
      rejected and must not be normalized or activated.
    """
    errors: list[str] = []
    unsupported: list[str] = []

    if not isinstance(raw, dict):
        return unsupported, ["profile root must be a TOML table"]

    # -- unknown top-level keys ------------------------------------------
    for key in sorted(raw):
        if key in KNOWN_TOP_LEVEL:
            continue
        if _is_security_sensitive_key(key):
            errors.append(
                f"unknown security-sensitive setting {key!r} is rejected "
                "(configuration may not introduce unrecognized policy levers)"
            )
        else:
            unsupported.append(key)

    # -- version ----------------------------------------------------------
    if "version" in raw:
        version = raw["version"]
        if isinstance(version, bool) or not isinstance(version, int):
            errors.append(f"version: expected an int, got {_type_name(version)}")
        elif version != CONFIG_SCHEMA_VERSION:
            errors.append(
                f"version: unsupported configuration version {version}; "
                f"this adapter supports exactly {CONFIG_SCHEMA_VERSION}"
            )

    # -- top-level scalars -------------------------------------------------
    if "active_model" in raw:
        _require_str(errors, "active_model", raw["active_model"])
    if "default_approval_policy" in raw:
        v = _require_str(errors, "default_approval_policy", raw["default_approval_policy"])
        if v is not None and v not in PERMISSION_VALUES:
            errors.append(
                f"default_approval_policy: {v!r} is not one of {list(PERMISSION_VALUES)}"
            )
    if "outside_workdir" in raw:
        v = _require_str(errors, "outside_workdir", raw["outside_workdir"])
        if v is not None and v not in PERMISSION_VALUES:
            errors.append(f"outside_workdir: {v!r} is not one of {list(PERMISSION_VALUES)}")
    if "enable_telemetry" in raw:
        _require_bool(errors, "enable_telemetry", raw["enable_telemetry"])
    if "bypass_tool_permissions" in raw:
        v = _require_bool(errors, "bypass_tool_permissions", raw["bypass_tool_permissions"])
        if v is True:
            errors.append(
                "bypass_tool_permissions = true is a permission-bypass request and is "
                "rejected: configuration can never weaken the enforcement boundary"
            )
    for flag in ("enable_mouse_capture", "enable_file_autocomplete",
                 "enable_sticky_prompt", "enable_notifications"):
        if flag in raw:
            _require_bool(errors, flag, raw[flag])
    if "max_concurrent_subagents" in raw:
        _require_int(errors, "max_concurrent_subagents", raw["max_concurrent_subagents"],
                     minimum=1)
    if "theme" in raw:
        _require_str(errors, "theme", raw["theme"])

    # -- [session_logging] -------------------------------------------------
    sl = raw.get("session_logging", {})
    if not isinstance(sl, dict):
        errors.append(f"session_logging: expected a table, got {_type_name(sl)}")
    else:
        for key in sorted(sl):
            if key not in KNOWN_SESSION_LOGGING_KEYS:
                if _is_security_sensitive_key(key):
                    errors.append(f"session_logging.{key}: unknown security-sensitive key rejected")
                else:
                    unsupported.append(f"session_logging.{key}")
        if "enabled" in sl:
            _require_bool(errors, "session_logging.enabled", sl["enabled"])
        if "generate_titles" in sl:
            _require_bool(errors, "session_logging.generate_titles", sl["generate_titles"])

    # -- [utility_models] ----------------------------------------------------
    um = raw.get("utility_models", {})
    if not isinstance(um, dict):
        errors.append(f"utility_models: expected a table, got {_type_name(um)}")
    else:
        for key in sorted(um):
            if key not in KNOWN_UTILITY_MODEL_KEYS:
                if _is_security_sensitive_key(key):
                    errors.append(f"utility_models.{key}: unknown security-sensitive key rejected")
                else:
                    unsupported.append(f"utility_models.{key}")
            else:
                _require_str(errors, f"utility_models.{key}", um[key])

    # -- [[providers]] -------------------------------------------------------
    providers = raw.get("providers", [])
    if not isinstance(providers, list) or not all(isinstance(p, dict) for p in providers):
        errors.append("providers: expected an array of tables")
        providers = []
    for i, p in enumerate(providers):
        where = f"providers[{i}]"
        for key in sorted(p):
            if key not in KNOWN_PROVIDER_KEYS:
                if _is_security_sensitive_key(key):
                    errors.append(f"{where}.{key}: unknown security-sensitive key rejected")
                else:
                    unsupported.append(f"{where}.{key}")
        name = _require_str(errors, f"{where}.name", p.get("name"))
        if name is not None and name not in SUPPORTED_PROVIDER_NAMES:
            errors.append(
                f"{where}.name: unsupported provider {name!r}; "
                f"supported providers are {list(SUPPORTED_PROVIDER_NAMES)}"
            )
        api_base = _require_str(errors, f"{where}.api_base", p.get("api_base"))
        if api_base is not None:
            _validate_api_base(errors, f"{where}.api_base", api_base)
        for opt in ("api_style", "backend"):
            if opt in p:
                _require_str(errors, f"{where}.{opt}", p[opt])

    # -- [[models]] ----------------------------------------------------------
    models = raw.get("models", [])
    if not isinstance(models, list) or not all(isinstance(m, dict) for m in models):
        errors.append("models: expected an array of tables")
        models = []
    seen_names: dict[str, int] = {}
    seen_aliases: dict[str, int] = {}
    for i, m in enumerate(models):
        where = f"models[{i}]"
        for key in sorted(m):
            if key not in KNOWN_MODEL_KEYS:
                if _is_security_sensitive_key(key):
                    errors.append(f"{where}.{key}: unknown security-sensitive key rejected")
                else:
                    unsupported.append(f"{where}.{key}")
        name = _require_str(errors, f"{where}.name", m.get("name"))
        if name is not None:
            if name in seen_names:
                errors.append(
                    f"{where}.name: duplicate model identifier {name!r} "
                    f"(first declared at models[{seen_names[name]}])"
                )
            else:
                seen_names[name] = i
        _require_str(errors, f"{where}.provider", m.get("provider"))
        model_provider = m.get("provider")
        if isinstance(model_provider, str) and model_provider not in SUPPORTED_PROVIDER_NAMES:
            errors.append(
                f"{where}.provider: unsupported provider {model_provider!r}; "
                f"supported providers are {list(SUPPORTED_PROVIDER_NAMES)}"
            )
        for opt in ("alias", "display_name"):
            if opt in m and m[opt] is not None:
                v = _require_str(errors, f"{where}.{opt}", m[opt])
                if opt == "alias" and v is not None:
                    if v in seen_aliases:
                        errors.append(
                            f"{where}.alias: duplicate alias {v!r} "
                            f"(first declared at models[{seen_aliases[v]}])"
                        )
                    else:
                        seen_aliases[v] = i
        if "temperature" in m:
            _require_number(errors, f"{where}.temperature", m["temperature"],
                            minimum=0.0, maximum=2.0)
        for price in ("input_price", "output_price"):
            if price in m:
                _require_number(errors, f"{where}.{price}", m[price], minimum=0.0)
        max_ctx = None
        if "max_context_length" in m:
            max_ctx = _require_int(errors, f"{where}.max_context_length",
                                   m["max_context_length"], minimum=MIN_CONTEXT_LENGTH)
        if "auto_compact_threshold" in m:
            thr = _require_int(errors, f"{where}.auto_compact_threshold",
                               m["auto_compact_threshold"], minimum=1)
            if thr is not None and max_ctx is not None and thr >= max_ctx:
                errors.append(
                    f"{where}.auto_compact_threshold: {thr} must be strictly less than "
                    f"max_context_length ({max_ctx})"
                )
            if thr is not None and max_ctx is None:
                errors.append(
                    f"{where}.auto_compact_threshold requires max_context_length to be set"
                )

    # -- [tools.*] -------------------------------------------------------------
    tools = raw.get("tools", {})
    if not isinstance(tools, dict):
        errors.append(f"tools: expected a table, got {_type_name(tools)}")
        tools = {}
    for tool, tdef in sorted(tools.items()):
        if not isinstance(tool, str) or not isinstance(tdef, dict):
            errors.append(f"tools.{tool}: expected a table")
            continue
        if tool not in SUPPORTED_TOOL_NAMES:
            if _is_security_sensitive_key(tool):
                errors.append(f"tools.{tool}: unknown security-sensitive tool rejected")
            else:
                unsupported.append(f"tools.{tool}")
        for key in sorted(tdef):
            if key not in KNOWN_TOOL_KEYS:
                if _is_security_sensitive_key(key):
                    errors.append(f"tools.{tool}.{key}: unknown security-sensitive key rejected")
                else:
                    unsupported.append(f"tools.{tool}.{key}")
        if "permission" in tdef:
            v = _require_str(errors, f"tools.{tool}.permission", tdef["permission"])
            if v is not None and v not in PERMISSION_VALUES:
                errors.append(
                    f"tools.{tool}.permission: {v!r} is not one of {list(PERMISSION_VALUES)}"
                )
        for lst in ("allowlist", "allowlist_extra", "sensitive_patterns",
                    "sensitive_file_patterns"):
            if lst in tdef:
                _require_str_list(errors, f"tools.{tool}.{lst}", tdef[lst])

    return unsupported, errors
