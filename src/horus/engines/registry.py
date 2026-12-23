# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Engine registry & runtime capability discovery across HORUS and upstream adapters."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import threading
import time
from typing import Any

from horus.engines.aider_adapter import AiderEngine
from horus.engines.antigravity_adapter import AntigravityEngine
from horus.engines.base import EngineCapabilities, EngineProvider
from horus.engines.codex_adapter import CodexEngine
from horus.engines.goose_adapter import GooseEngine
from horus.engines.native_horus import NativeHorusEngine
from horus.engines.opencode_adapter import OpenCodeEngine
from horus.engines.pi_adapter import PiEngine
from horus.engines.vibe_adapter import MistralVibeEngine

_ENGINE_FACTORIES: dict[str, type[EngineProvider]] = {
    "native_horus": NativeHorusEngine,
    "antigravity": AntigravityEngine,
    "aider": AiderEngine,
    "opencode": OpenCodeEngine,
    "vibe": MistralVibeEngine,
    "pi": PiEngine,
    "codex": CodexEngine,
    "goose": GooseEngine,
}


def list_engines() -> list[str]:
    return list(_ENGINE_FACTORIES.keys())


def get_engine(engine_id: str) -> EngineProvider:
    clean = str(engine_id or "").strip().lower()
    cls = _ENGINE_FACTORIES.get(clean)
    if cls is None:
        raise ValueError(f"Unknown engine {engine_id!r}; expected one of {list_engines()}")
    return cls()


_CACHE_LOCK = threading.Lock()
_ENGINES_CACHE: tuple[float, list[dict[str, Any]]] | None = None


def discover_all_engines(*, refresh: bool = False, cache_ttl_s: float = 120.0) -> list[dict[str, Any]]:
    """Probe capabilities of every registered engineering engine without throwing on missing tools."""
    global _ENGINES_CACHE
    now = time.monotonic()
    with _CACHE_LOCK:
        if not refresh and _ENGINES_CACHE is not None and (now - _ENGINES_CACHE[0]) < cache_ttl_s:
            return [dict(item) for item in _ENGINES_CACHE[1]]
    ordered_eids = list(_ENGINE_FACTORIES.keys())
    with ThreadPoolExecutor(max_workers=max(1, len(ordered_eids))) as pool:
        results = list(pool.map(lambda eid: asdict(get_engine(eid).probe_capabilities()), ordered_eids))
    with _CACHE_LOCK:
        _ENGINES_CACHE = (time.monotonic(), results)
    return [dict(item) for item in results]
