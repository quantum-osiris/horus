# SPDX-License-Identifier: Apache-2.0
"""Shared fixtures for the configuration adapter tests (HORUS-CONFIG-001).

Every test is offline: Ollama tags, provider health, and mission state are
injected fakes. No live service is contacted.
"""

from __future__ import annotations

import textwrap
from typing import Any

BASE_PROFILE = """
version = 1
active_model = "qwen25c-7b-16k:latest"
theme = "gruvbox"
default_approval_policy = "ask"
bypass_tool_permissions = false
outside_workdir = "ask"
enable_telemetry = false
enable_mouse_capture = false
enable_file_autocomplete = true
enable_sticky_prompt = true
enable_notifications = true
max_concurrent_subagents = 1

[session_logging]
enabled = true
generate_titles = false

[utility_models]
title = "active"
smart_approve = "active"
prompt_suggestion = "active"

[[providers]]
name = "ollama"
api_base = "http://127.0.0.1:11434/v1"
api_style = "openai"
backend = "generic"

[[models]]
name = "qwen25c-7b-16k:latest"
provider = "ollama"
alias = "qwen25c-7b-16k:latest"
display_name = "Edge | qwen25c-7b-16k"
temperature = 0.1
input_price = 0.0
output_price = 0.0
max_context_length = 16384
auto_compact_threshold = 12288

[[models]]
name = "mistral:7b"
provider = "ollama"
alias = "mistral:7b"
temperature = 0.1
max_context_length = 8192
auto_compact_threshold = 6144

[tools.bash]
permission = "ask"
allowlist = [
    "pwd",
    "ls",
    "git status",
    "ollama list",
]
allowlist_extra = [
    "echo",
]
sensitive_patterns = [
    "sudo",
    "env",
    "curl",
]
sensitive_file_patterns = [
    "**/.env",
    "**/.ssh/**",
    "**/*.key",
]

[tools.read_file]
permission = "ask"
sensitive_file_patterns = [
    "**/.env",
    "**/.ssh/**",
    "**/*.key",
]

[tools.write_file]
permission = "deny"
sensitive_file_patterns = [
    "**/.env",
    "**/*.key",
]

[tools.web_search]
permission = "ask"
"""


def profile_text(**overrides: str) -> str:
    """The base profile with whole-line overrides appended (last wins in TOML is invalid,
    so overrides are used only for append-safe extra keys by callers)."""
    return BASE_PROFILE + textwrap.dedent(overrides.get("extra", ""))


def raw_profile() -> dict[str, Any]:
    from horus.configuration.loader import parse_toml_bytes

    return parse_toml_bytes(BASE_PROFILE.encode("utf-8"), source="fixture")


def effective_profile():
    from horus.configuration.vibe_adapter import VibeProfileAdapter

    return VibeProfileAdapter().adapt(raw_profile())


def write_profile(tmp_path, text: str = BASE_PROFILE, name: str = "profile.toml"):
    p = tmp_path / name
    p.write_text(textwrap.dedent(text), encoding="utf-8")
    return p
