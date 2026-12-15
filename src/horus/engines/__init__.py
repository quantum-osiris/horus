# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unified heterogeneous engineering engine provider package."""

from horus.engines.aider_adapter import AiderEngine
from horus.engines.base import (
    EngineCapabilities,
    EngineEvent,
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
)
from horus.engines.codex_adapter import CodexEngine
from horus.engines.goose_adapter import GooseEngine
from horus.engines.native_horus import NativeHorusEngine
from horus.engines.opencode_adapter import OpenCodeEngine
from horus.engines.pi_adapter import PiEngine
from horus.engines.registry import discover_all_engines, get_engine, list_engines
from horus.engines.vibe_adapter import MistralVibeEngine

__all__ = [
    "AiderEngine",
    "CodexEngine",
    "EngineCapabilities",
    "EngineEvent",
    "EngineOutcome",
    "EngineProvider",
    "EngineRunResult",
    "EngineTaskSpec",
    "GooseEngine",
    "MistralVibeEngine",
    "NativeHorusEngine",
    "OpenCodeEngine",
    "PiEngine",
    "discover_all_engines",
    "get_engine",
    "list_engines",
]
