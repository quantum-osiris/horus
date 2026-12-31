# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS settings: one authoritative, layered configuration with provenance.

Layers, later wins:

1. built-in defaults (the registry below),
2. the user file ``$HORUS_HOME/config.toml``,
3. the project file ``<repo>/.horus/config.toml`` (only settings marked project-safe),
4. environment variables the runtime already honours (``HORUS_OLLAMA_HOST``),
5. explicit command-line flags.

Every setting names the code that reads it (``consumer``); a test fails when a setting has
no reader, so nothing listed here silently does nothing. Settings are preferences. None of
them grants execution authority: the mission boundary still decides every action, and
containment switches such as the OS sandbox are deliberately not settings.
"""

from __future__ import annotations

import difflib
import hashlib
import math
import os
import re
import tomllib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from horus.config import get_horus_home

SCHEMA_VERSION = 1
USER_FILE = "config.toml"
PROJECT_DIR = ".horus"
PROJECT_FILE = "config.toml"
PROFILES_DIR = "profiles"

CATEGORIES = ("General", "Appearance", "Models", "Engineering", "Security", "Research", "Service")
THEMES = ("horus-dark", "horus-light", "high-contrast", "oled-black", "gruvbox")
ACCENTS = ("gold", "blue", "green", "violet", "cyan")
ENGINES = ("native_horus", "aider", "opencode", "vibe", "pi", "codex", "antigravity", "goose")
POLICIES = ("single", "heterogeneous", "team")
_LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


class SettingError(ValueError):
    """A setting value, key or file that cannot be used, with a message for the operator."""


@dataclass(frozen=True)
class Setting:
    key: str
    kind: str  # str | int | float | bool | enum | path | paths | url
    default: Any
    category: str
    description: str
    consumer: str  # "module:qualname" that reads the value
    applies: str = "next start"
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    project: bool = False  # may a repository's .horus/config.toml set it?
    env: str | None = None  # environment variable that overrides the files
    auto_zero: bool = False  # 0 is allowed and means "decide automatically"

    @property
    def section(self) -> str:
        return self.key.split(".", 1)[0]

    @property
    def name(self) -> str:
        return self.key.split(".", 1)[1]


_REGISTRY: tuple[Setting, ...] = (
    Setting(
        "general.default_repo", "path", "", "General",
        "Repository bare `horus` opens when the current directory is not inside a Git repository.",
        "horus.cli:_console_defaults",
    ),
    Setting(
        "general.resume_last_session", "bool", False, "General",
        "Bare `horus` continues the newest session of the repository instead of starting a new one.",
        "horus.cli:_console_defaults",
    ),
    Setting(
        "appearance.theme", "enum", "horus-dark", "Appearance",
        "Colour theme for the console.",
        "horus.tui.rendering.theme:detect_render_profile", choices=THEMES,
    ),
    Setting(
        "appearance.accent", "enum", "gold", "Appearance",
        "Accent colour for the prompt, headings and highlights.",
        "horus.tui.rendering.theme:detect_render_profile", choices=ACCENTS,
    ),
    Setting(
        "appearance.plain_text", "bool", False, "Appearance",
        "Accessible plain-text output: no colour and no box drawing.",
        "horus.tui.rendering.theme:detect_render_profile",
    ),
    Setting(
        "appearance.file_autocomplete", "bool", True, "Appearance",
        "Suggest repository files and symbols when pressing Tab on an @ reference.",
        "horus.tui.input.completion:complete_at_cursor", applies="next Tab",
    ),
    Setting(
        "appearance.tool_details", "bool", False, "Appearance",
        "Show tool activity expanded instead of collapsed.",
        "horus.tui:launch_horus_tui", applies="next start (or now with /settings details=on)",
    ),
    Setting(
        "models.default", "str", "agy-bonsai-2-27b:4k", "Models",
        "Local Ollama model that does engineering work.",
        "horus.cli:_console_worker", project=True,
    ),
    Setting(
        "models.temperature", "float", 0.1, "Models",
        "Sampling temperature; 0 is the most repeatable.",
        "horus.tui:launch_horus_tui", minimum=0.0, maximum=1.0, project=True,
    ),
    Setting(
        "models.context_tokens", "int", 0, "Models",
        "Context window requested from Ollama (num_ctx); 0 uses the model's measured profile.",
        "horus.tui:launch_horus_tui", minimum=2048, maximum=262144, project=True, auto_zero=True,
    ),
    Setting(
        "models.auto_compact_threshold", "int", 0, "Models",
        "Start compacting at this many prompt tokens. Zero uses the engine budget.",
        "horus.tui.runtime:HorusRuntimeController", minimum=1, maximum=262143, project=True, auto_zero=True,
    ),
    Setting(
        "models.max_output_tokens", "int", 2048, "Models",
        "Longest reply per model call (num_predict).",
        "horus.tui:launch_horus_tui", minimum=128, maximum=32768, project=True,
    ),
    Setting(
        "models.ollama_url", "url", "http://127.0.0.1:11434", "Models",
        "Loopback address of the local Ollama server.",
        "horus.tui:launch_horus_tui", env="HORUS_OLLAMA_HOST",
    ),
    Setting(
        "models.start_ollama", "bool", True, "Models",
        "Start `ollama serve` when the Ollama address is loopback and nothing answers there "
        "(never a second server, never a remote one).",
        "horus.cli:_start_local_ollama",
    ),
    Setting(
        "engineering.engine", "enum", "native_horus", "Engineering",
        "Engine that carries out engineering tasks.",
        "horus.cli:_console_worker", choices=ENGINES, project=True,
    ),
    Setting(
        "engineering.policy", "enum", "single", "Engineering",
        "Execution policy for engineering tasks (single worker, heterogeneous fallback, or collaborative team).",
        "horus.cli:_console_policy", choices=POLICIES, project=True, applies="next turn",
    ),
    Setting(
        "engineering.task_timeout_s", "int", 180, "Engineering",
        "Time limit for one engineering task, in seconds.",
        "horus.tui.runtime:HorusRuntimeController", minimum=30, maximum=7200, project=True,
    ),
    Setting(
        "engineering.auto_approve", "bool", True, "Engineering",
        "Auto-execute workspace shell commands and apply patches in AGENT mode without confirmation prompts.",
        "horus.cli:_generation_settings", applies="next start",
    ),
    Setting(
        "service.port", "int", 8775, "Service",
        "Loopback port of the HORUS service used by the web IDE, phone and keyboard.",
        "horus.service:ServicePlan", minimum=1024, maximum=65535, applies="service restart",
    ),
    Setting(
        "service.repos", "paths", (), "Service",
        "Repositories the service may run sessions in.",
        "horus.service:ServicePlan", applies="service restart",
    ),
    Setting(
        "link.enabled", "bool", False, "Service",
        "Whether `horus up` also serves your paired phone over the encrypted link.",
        "horus.service:ServicePlan", applies="service restart",
    ),
    Setting(
        "link.usb", "bool", True, "Service",
        "Keep the phone link open over the USB cable, using the adb server already running.",
        "horus.service:ServicePlan", applies="service restart",
    ),
    Setting(
        "link.usb_ports", "str", "", "Service",
        "Other local ports a plugged-in phone may reach, comma separated (only services that authenticate).",
        "horus.service:ServicePlan", applies="service restart",
    ),
    Setting(
        "ide.path", "path", "", "Service",
        "Quantum Agent Lab checkout that `horus up` starts (empty: do not start the web IDE).",
        "horus.service:ServicePlan", applies="service restart",
    ),
    Setting(
        "ide.port", "int", 3000, "Service",
        "Loopback port of the web IDE.",
        "horus.service:ServicePlan", minimum=1024, maximum=65535, applies="service restart",
    ),
    Setting(
        "ide.mode", "enum", "dev", "Service",
        "Run the web IDE as a development server (dev) or from a production build (start).",
        "horus.service:ServicePlan", choices=("dev", "start"), applies="service restart",
    ),
    Setting(
        "security.restrictions_profile", "path", "", "Security",
        "A Vibe-format profile whose tool restrictions HORUS enforces on its own tools: denied tools, "
        "command allowlists, sensitive commands and files (empty: none). It only takes permissions away; "
        "a profile that cannot be read or validated blocks file and command tools until it is fixed.",
        "horus.configuration.enforcement:current_restrictions",
        applies="next tool call",
    ),
    Setting(
        "research.dnalang_env", "path", "", "Research",
        "Python environment (a venv folder) with DNA-Lang installed, for /circuit and /simulate "
        "(empty: try ~/.venvs/osiris, then HORUS's own environment).",
        "horus.research.toolchain:discover",
    ),
)

REGISTRY: dict[str, Setting] = {s.key: s for s in _REGISTRY}


def registry() -> tuple[Setting, ...]:
    return _REGISTRY


def resolve_key(name: str) -> Setting:
    """`theme` or `appearance.theme`: a full key, or a short name that matches exactly one setting."""
    clean = str(name or "").strip().lower()
    if clean in REGISTRY:
        return REGISTRY[clean]
    matches = [s for s in _REGISTRY if s.name == clean or s.key.endswith("." + clean)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise SettingError(f"`{name}` could mean {', '.join(s.key for s in matches)}; use the full name.")
    close = difflib.get_close_matches(clean, [*REGISTRY, *(s.name for s in _REGISTRY)], n=3, cutoff=0.6)
    hint = f" Did you mean {', '.join(sorted(set(close)))}?" if close else " See `horus config list`."
    raise SettingError(f"Unknown setting `{name}`.{hint}")


# -- values


def _check_range(setting: Setting, number: float) -> None:
    if setting.auto_zero and number == 0:
        return
    if setting.minimum is not None and number < setting.minimum:
        raise SettingError(f"{setting.key} must be at least {setting.minimum:g} (got {number:g}).")
    if setting.maximum is not None and number > setting.maximum:
        raise SettingError(f"{setting.key} must be at most {setting.maximum:g} (got {number:g}).")


def _clean_path(setting: Setting, raw: Any) -> str:
    if not isinstance(raw, str):
        raise SettingError(f"{setting.key} must be a path.")
    text = raw.strip()
    if not text:
        return ""
    try:
        path = Path(text).expanduser()
        resolved = path.resolve() if path.is_absolute() else None
    except (RuntimeError, OSError, ValueError) as exc:
        raise SettingError(f"{setting.key} must be a valid absolute path.") from exc
    if resolved is None:
        raise SettingError(f"{setting.key} must be an absolute path (got {raw!r}).")
    return str(resolved)


def validate_value(setting: Setting, value: Any) -> Any:
    """The value in its normal form, or SettingError. Accepts TOML-typed values."""
    kind = setting.kind
    if kind == "bool":
        if not isinstance(value, bool):
            raise SettingError(f"{setting.key} must be true or false.")
        return value
    if kind == "int":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SettingError(f"{setting.key} must be a whole number.")
        _check_range(setting, value)
        return value
    if kind == "float":
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise SettingError(f"{setting.key} must be a number.")
        if isinstance(value, float) and not math.isfinite(value):
            raise SettingError(f"{setting.key} must be finite.")
        _check_range(setting, float(value))
        return float(value)
    if kind == "enum":
        text = str(value).strip().lower() if isinstance(value, str) else None
        if text not in setting.choices:
            raise SettingError(f"{setting.key} must be one of: {', '.join(setting.choices)} (got {value!r}).")
        return text
    if kind == "str":
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise SettingError(f"{setting.key} must be a non-empty line of text.")
        return value.strip()
    if kind == "path":
        return _clean_path(setting, value)
    if kind == "paths":
        if not isinstance(value, list | tuple):
            raise SettingError(f"{setting.key} must be a list of absolute paths.")
        cleaned = [_clean_path(setting, item) for item in value]
        return tuple(dict.fromkeys(p for p in cleaned if p))
    if kind == "url":
        if not isinstance(value, str):
            raise SettingError(f"{setting.key} must be a URL.")
        try:
            parts = urlsplit(value.strip())
            parts.port  # noqa: B018 - raises on a malformed port
        except ValueError:
            raise SettingError(f"{setting.key} has a malformed address or port.") from None
        if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in _LOOPBACK:
            raise SettingError(f"{setting.key} must be an http address on this machine (127.0.0.1, localhost or ::1).")
        return value.strip().rstrip("/")
    raise SettingError(f"{setting.key} has an unknown kind {kind!r}.")  # pragma: no cover - registry bug


def parse_value(setting: Setting, raw: str) -> Any:
    """Turn what the operator typed into a value of the right type, then validate it."""
    text = str(raw).strip()
    kind = setting.kind
    try:
        if kind == "bool":
            lowered = text.lower()
            if lowered in ("1", "true", "yes", "on"):
                return True
            if lowered in ("0", "false", "no", "off"):
                return False
            raise SettingError(f"{setting.key} must be on or off (got {raw!r}).")
        if kind == "int":
            return validate_value(setting, int(text))
        if kind == "float":
            return validate_value(setting, float(text))
        if kind == "paths":
            items = [p for p in re.split(r"[,\n]", text) if p.strip()]
            return validate_value(setting, [p.strip() for p in items])
    except ValueError as exc:
        if isinstance(exc, SettingError):
            raise
        raise SettingError(f"{setting.key}: {raw!r} is not a valid {kind}.") from exc
    return validate_value(setting, text)


def format_value(value: Any, setting: Setting | None = None) -> str:
    if setting is not None and setting.auto_zero and value == 0:
        return "auto"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, list | tuple):
        return ", ".join(str(v) for v in value) if value else "(none)"
    if value == "":
        return "(not set)"
    return str(value)


# -- files


def user_config_path(home: Path | None = None) -> Path:
    return (home or get_horus_home()) / USER_FILE


def project_config_path(repo: str | Path) -> Path:
    return Path(repo).expanduser().resolve() / PROJECT_DIR / PROJECT_FILE


def is_user_file(path: Path, home: Path | None = None) -> bool:
    """True when `path` is the user settings file: the home folder's project file is the user file.

    Read as a project file it would be applied twice, and its user-only keys reported as ignored.
    """
    user = user_config_path(home)
    try:
        if path.expanduser().resolve() == user.expanduser().resolve():
            return True
        return path.exists() and user.exists() and os.path.samefile(path, user)
    except OSError:
        return False


def _flatten(raw: Mapping[str, Any], origin: str, problems: list[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for section, body in raw.items():
        if section == "schema_version":
            if type(body) is not int or body != SCHEMA_VERSION:
                problems.append(f"{origin}: schema_version {body!r} is not supported (expected {SCHEMA_VERSION}).")
            continue
        if not isinstance(body, dict):
            problems.append(f"{origin}: `{section}` should be a [section] table.")
            continue
        for name, value in body.items():
            out[f"{section}.{name}"] = value
    return out


def _read_toml(path: Path, problems: list[str], *, required: bool = False) -> dict[str, Any]:
    try:
        try:
            path.lstat()
        except FileNotFoundError:
            if required:
                raise
            return {}
        if not path.is_file():
            raise OSError("expected a regular settings file")
        with path.open("rb") as fh:
            return tomllib.load(fh)
    except (OSError, ValueError, RecursionError) as exc:
        problems.append(f"{path}: cannot be read ({exc}); its settings are ignored.")
        return {}


@dataclass
class Settings:
    """Effective values with where each came from."""

    values: dict[str, Any]
    sources: dict[str, str]
    problems: list[str] = field(default_factory=list)
    user_path: Path | None = None
    project_path: Path | None = None
    security_invalid: bool = False

    def get(self, key: str) -> Any:
        return self.values[resolve_key(key).key]

    def source(self, key: str) -> str:
        return self.sources[resolve_key(key).key]

    def is_default(self, key: str) -> bool:
        return self.source(key) == "default"

    def digest(self) -> str:
        """SHA-256 over the canonical JSON of the effective values (recorded with sessions)."""
        from horus.engine.bridge_receipts import jcs_dumps

        plain = {k: list(v) if isinstance(v, tuple) else v for k, v in sorted(self.values.items())}
        return hashlib.sha256(jcs_dumps(plain)).hexdigest()

    def rows(self, *, category: str | None = None, search: str | None = None) -> list[dict[str, Any]]:
        needle = (search or "").strip().lower()
        out = []
        for s in _REGISTRY:
            if category and s.category.lower() != category.strip().lower():
                continue
            if needle and needle not in f"{s.key} {s.description} {s.category}".lower():
                continue
            value = self.values[s.key]
            out.append(
                {
                    "key": s.key,
                    "category": s.category,
                    "value": list(value) if isinstance(value, tuple) else value,
                    "display": format_value(value, s),
                    "default": list(s.default) if isinstance(s.default, tuple) else s.default,
                    "source": self.sources[s.key],
                    "description": s.description,
                    "applies": s.applies,
                    "choices": list(s.choices),
                    "project_safe": s.project,
                }
            )
        return out


def load_settings(
    repo: str | Path | None = None,
    *,
    home: Path | None = None,
    flags: Mapping[str, Any] | None = None,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """Effective settings for `repo`. Bad files or values are reported in `.problems`, never fatal.

    A bad value falls back to the layer below it, so a typo can make HORUS ignore a preference
    but can never stop the console from starting.
    """
    env = os.environ if environ is None else environ
    problems: list[str] = []
    values: dict[str, Any] = {s.key: s.default for s in _REGISTRY}
    sources: dict[str, str] = {s.key: "default" for s in _REGISTRY}

    def apply(layer: Mapping[str, Any], label: str, *, project: bool) -> None:
        for key, raw in layer.items():
            setting = REGISTRY.get(key)
            if setting is None:
                close = difflib.get_close_matches(key, list(REGISTRY), n=1, cutoff=0.6)
                hint = f" (did you mean {close[0]}?)" if close else ""
                problems.append(f"{label}: unknown setting `{key}`{hint}; ignored.")
                continue
            if project and not setting.project:
                problems.append(f"{label}: `{key}` can only be set in your user settings; ignored.")
                continue
            try:
                values[key] = validate_value(setting, raw)
            except SettingError as exc:
                problems.append(f"{label}: {exc} Ignored.")
                continue
            sources[key] = label

    user_path = user_config_path(home)
    # A damaged user file can hide an active restrictions profile. A project
    # cannot control this flag, and an invalid appearance preference is benign.
    user_raw = _read_toml(user_path, problems)
    version = user_raw.get("schema_version", SCHEMA_VERSION)
    security_invalid = (bool(problems) or type(version) is not int or version != SCHEMA_VERSION
                        or not isinstance(user_raw.get("security", {}), dict))
    user_layer = _flatten(user_raw, str(user_path), problems)
    apply(user_layer, f"user ({user_path})", project=False)
    security_invalid |= any(key.casefold().startswith("security.") and sources.get(key, "default") == "default"
                            for key in user_layer)
    project_path = project_config_path(repo) if repo is not None else None
    if project_path is not None and not is_user_file(project_path, home):
        layer = _flatten(_read_toml(project_path, problems), str(project_path), problems)
        apply(layer, f"project ({project_path})", project=True)
    for setting in _REGISTRY:
        if setting.env and env.get(setting.env):
            try:
                values[setting.key] = validate_value(setting, env[setting.env])
                sources[setting.key] = f"environment ({setting.env})"
            except SettingError as exc:
                problems.append(f"environment {setting.env}: {exc} Ignored.")
    for key, value in (flags or {}).items():
        if value is None:
            continue
        setting = resolve_key(key)
        values[setting.key] = validate_value(setting, value)
        sources[setting.key] = "command line"
    return Settings(values, sources, problems, user_path=user_path, project_path=project_path,
                    security_invalid=security_invalid)


# -- writing


def _toml_scalar(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, list | tuple):
        return "[" + ", ".join(_toml_scalar(v) for v in value) + "]"
    text = str(value)
    escaped = text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n").replace("\t", "\\t")
    return f'"{escaped}"'


def dump_toml(sections: Mapping[str, Mapping[str, Any]]) -> str:
    """Serialize `{section: {name: value}}` with scalars and lists of scalars."""
    lines = [
        "# HORUS settings. Change them with `horus config set <name> <value>` or /settings in the console.",
        "# Comments in this file are not preserved when HORUS rewrites it.",
        f"schema_version = {SCHEMA_VERSION}",
    ]
    for section in sorted(sections):
        body = sections[section]
        if not body:
            continue
        lines += ["", f"[{section}]"]
        for name in sorted(body):
            lines.append(f"{name} = {_toml_scalar(body[name])}")
    return "\n".join(lines) + "\n"


def _atomic_write(path: Path, text: str) -> None:
    from horus.configuration.activation import _replace_private

    if path.is_symlink():
        raise SettingError(f"Refusing to replace a symlink at {path}.")
    backup = path.with_name(path.name + ".bak")
    previous = path.read_bytes() if path.exists() else dump_toml({}).encode("utf-8")
    _replace_private(backup, previous)
    _replace_private(path, text.encode("utf-8"))


def _sections_of(path: Path, *, required: bool = False) -> dict[str, dict[str, Any]]:
    problems: list[str] = []
    raw = _read_toml(path, problems, required=required)
    _flatten(raw, str(path), problems)  # check version and table types before discarding metadata
    if problems:
        raise SettingError(f"{problems[0]} Fix or remove the file first (a copy may be in {path.name}.bak).")
    return {k: dict(v) for k, v in raw.items() if isinstance(v, dict)}


def update_settings(
    changes: Mapping[str, Any],
    *,
    scope: str = "user",
    repo: str | Path | None = None,
    home: Path | None = None,
) -> Path:
    """Validate and store `changes` ({key: value or None to reset}) in one atomic write.

    Nothing is written unless every change is valid. Keys already in the file that this call
    does not name are kept as they are.
    """
    if scope not in ("user", "project"):
        raise SettingError("scope must be 'user' or 'project'.")
    if scope == "project" and repo is None:
        raise SettingError("a project setting needs the repository.")
    path = user_config_path(home) if scope == "user" else project_config_path(repo)  # type: ignore[arg-type]
    if scope == "project" and is_user_file(path, home):
        raise SettingError(
            f"this folder's project settings file is your user settings file ({path}); "
            "save it as a user setting instead."
        )
    checked: dict[str, Any] = {}
    for key, value in changes.items():
        setting = resolve_key(key)
        if scope == "project" and not setting.project:
            raise SettingError(f"`{setting.key}` can only be set in your user settings.")
        checked[setting.key] = None if value is None else validate_value(setting, value)
    sections = _sections_of(path)
    for key, value in checked.items():
        section, name = key.split(".", 1)
        body = sections.setdefault(section, {})
        if value is None:
            body.pop(name, None)
        else:
            body[name] = list(value) if isinstance(value, tuple) else value
    _atomic_write(path, dump_toml(sections))
    return path


def reset_settings(
    keys: Iterable[str] = (),
    *,
    category: str | None = None,
    everything: bool = False,
    scope: str = "user",
    repo: str | Path | None = None,
    home: Path | None = None,
) -> list[str]:
    """Return named settings (or a category, or all) to the layer below. Returns the keys reset."""
    if everything:
        targets = [s.key for s in _REGISTRY]
    elif category:
        targets = [s.key for s in _REGISTRY if s.category.lower() == category.strip().lower()]
        if not targets:
            raise SettingError(f"Unknown category `{category}`; categories: {', '.join(CATEGORIES)}.")
    else:
        targets = [resolve_key(k).key for k in keys]
    if scope == "project":
        targets = [k for k in targets if REGISTRY[k].project]
    update_settings({k: None for k in targets}, scope=scope, repo=repo, home=home)
    return targets


def restore_previous(*, home: Path | None = None) -> Path:
    """Undo the last write of the user file (one step), keeping the replaced version as the new backup."""
    path = user_config_path(home)
    backup = path.with_name(path.name + ".bak")
    if backup.is_symlink() or not backup.is_file():
        raise SettingError("There is no earlier version to restore.")
    _sections_of(backup)  # refuse to restore a file that does not parse
    text = backup.read_bytes().decode("utf-8")  # Preserve CRLF and mixed line endings.
    _atomic_write(path, text)
    return path


# -- profiles, export, import


def profiles_dir(home: Path | None = None) -> Path:
    return (home or get_horus_home()) / PROFILES_DIR


def list_profiles(home: Path | None = None) -> list[str]:
    folder = profiles_dir(home)
    return sorted(p.stem for p in folder.glob("*.toml")) if folder.is_dir() else []


def save_profile(name: str, *, home: Path | None = None) -> Path:
    if not _NAME_RE.match(name or ""):
        raise SettingError("A profile name is letters, digits, '.', '_' or '-' (up to 64).")
    sections = _sections_of(user_config_path(home))
    target = profiles_dir(home) / f"{name}.toml"
    _atomic_write(target, dump_toml(sections))
    return target


def _validated_sections(path: Path) -> dict[str, dict[str, Any]]:
    sections = _sections_of(path, required=True)
    problems: list[str] = []
    flat = _flatten(sections, str(path), problems)
    for key, value in flat.items():
        setting = REGISTRY.get(key)
        if setting is None:
            problems.append(f"unknown setting `{key}`")
            continue
        try:
            validate_value(setting, value)
        except SettingError as exc:
            problems.append(str(exc))
    if problems:
        raise SettingError(f"{path} is not valid: " + "; ".join(problems))
    return sections


def apply_profile(name: str, *, home: Path | None = None) -> Path:
    """Make a saved profile the user settings (the replaced settings stay restorable)."""
    if not _NAME_RE.fullmatch(name or ""):
        raise SettingError("A profile name is letters, digits, '.', '_' or '-' (up to 64).")
    source = profiles_dir(home) / f"{name}.toml"
    if source.is_symlink() or not source.is_file():
        known = ", ".join(list_profiles(home)) or "none yet"
        raise SettingError(f"No profile `{name}` (saved profiles: {known}).")
    sections = _validated_sections(source)
    path = user_config_path(home)
    _atomic_write(path, dump_toml(sections))
    return path


def import_settings_file(source: str | Path, *, home: Path | None = None) -> Path:
    """Replace the user settings with a validated HORUS settings file (e.g. from another machine)."""
    sections = _validated_sections(Path(source).expanduser())
    path = user_config_path(home)
    _atomic_write(path, dump_toml(sections))
    return path


def export_settings(settings: Settings, *, effective: bool = False) -> str:
    """TOML of the user file's settings, or of every effective value when `effective`."""
    sections: dict[str, dict[str, Any]] = {}
    for s in _REGISTRY:
        if not effective and not settings.sources[s.key].startswith("user"):
            continue
        value = settings.values[s.key]
        sections.setdefault(s.section, {})[s.name] = list(value) if isinstance(value, tuple) else value
    return dump_toml(sections)


@dataclass(frozen=True)
class VibeImport:
    changes: dict[str, Any]
    notes: list[str]
    unsupported: list[str]


def settings_from_vibe(profile: str | Path, *, installed_models: Iterable[str] | None = None) -> VibeImport:
    """Map a validated Vibe profile onto HORUS settings; report what has no HORUS equivalent.

    The profile passes the existing strict Vibe schema first. Tool permissions are restrictions
    that belong to the mission boundary, so they are reported, not turned into settings.
    """
    from horus.configuration.validator import preview

    result = preview(str(Path(profile).expanduser()))
    if not result.valid or result.normalized is None:
        errors = [e for e in [result.stage_a_error, *result.stage_b_errors] if e]
        raise SettingError("The Vibe profile was rejected: " + "; ".join(errors))
    norm = result.normalized
    changes: dict[str, Any] = {}
    notes: list[str] = []
    # A standalone adapter preview has no theme setter. The console does.
    unsupported = [f"{key} (not applied)" for key in result.unsupported
                   if key not in ("theme", "max_concurrent_subagents")]

    from horus.inference.ollama import resolve_model_tag

    config = result.config
    model = config.active_model_def() if config else None
    provider = config.provider_by_name(model.provider) if config and model else None
    if not model or not provider or provider.name != "ollama":
        raise SettingError("An active model with a declared local Ollama provider is required.")
    changes.update({
        "models.default": model.name,
        "models.temperature": model.temperature,
        "models.context_tokens": model.max_context_length or 0,
        "models.auto_compact_threshold": model.auto_compact_threshold or 0,
        "models.ollama_url": provider.api_base.rstrip("/").removesuffix("/v1"),
    })
    if installed_models is not None:
        tags = {name: {} for name in installed_models}
        if resolve_model_tag(model.name, tags) not in tags:
            notes.append(f"{model.name} is not installed in Ollama. Import cannot be applied.")
    tui = norm.get("tui", {})
    theme = str(tui.get("theme") or "").strip().lower()
    if theme:
        if theme in THEMES:
            changes["appearance.theme"] = theme
        else:
            unsupported.append(f"theme {theme!r} (HORUS themes: {', '.join(THEMES)})")
    if "enable_file_autocomplete" in result.supplied_keys:
        changes["appearance.file_autocomplete"] = tui["enable_file_autocomplete"]
    if "max_concurrent_subagents" in result.supplied_keys:
        unsupported.append("max_concurrent_subagents (the console cannot enforce a subagent cap)")
    if norm.get("tool_permissions") or norm.get("tools"):
        unsupported.append("tool permissions (separate operator setting security.restrictions_profile, unchanged)")
    for key, value in changes.items():
        validate_value(REGISTRY[key], value)
    return VibeImport(changes=changes, notes=notes, unsupported=unsupported)
