# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""LiteRT-LM capability probe and adapter contract for Node Alpha (Android/ARM64)."""

from __future__ import annotations

import importlib
import importlib.util
import os
import platform
import time
from enum import StrEnum
from pathlib import Path
from typing import Any

from horus.inference.base import (
    InferenceProvider,
    InferenceRequest,
    InferenceResponse,
    ProviderHealth,
    ProviderUnavailableError,
)


class LiteRTBackend(StrEnum):
    """Execution backend descriptors modeled on google-ai-edge/LiteRT-LM."""

    CPU = "CPU"
    GPU = "GPU"
    NPU = "NPU"


class LiteRTLMProvider(InferenceProvider):
    """Probes litert_lm runtime and .litertlm/.task bundle availability cleanly."""

    name = "litert_lm"

    def __init__(
        self,
        model_path: str | Path | None = None,
        *,
        backend: LiteRTBackend | str = LiteRTBackend.CPU,
    ) -> None:
        raw_path = str(model_path) if model_path is not None else os.environ.get("HORUS_LITERT_MODEL_PATH", "")
        self.model_path = Path(raw_path).expanduser() if raw_path.strip() else None
        self.backend = backend if isinstance(backend, LiteRTBackend) else LiteRTBackend(backend.upper())

    def _find_litert_module(self) -> Any | None:
        try:
            spec = importlib.util.find_spec("litert_lm")
        except (ImportError, ValueError):
            spec = None
        if spec is None:
            return None
        return importlib.import_module("litert_lm")

    def health(self) -> ProviderHealth:
        """Report LiteRT-LM runtime & bundle availability without fabricating execution."""
        mod = self._find_litert_module()
        model_exists = bool(self.model_path and self.model_path.is_file())
        meta = {
            "arch": platform.machine(),
            "system": platform.system(),
            "backend": self.backend.value,
            "module_found": mod is not None,
            "model_path": str(self.model_path) if self.model_path else None,
            "model_exists": model_exists,
        }

        if mod is None or not model_exists:
            return ProviderHealth(
                provider=self.name,
                available=False,
                capability_class="unverified",
                reason="litert_lm native runtime/model bundle not present on host",
                models=[],
                metadata=meta,
            )

        assert self.model_path is not None
        return ProviderHealth(
            provider=self.name,
            available=True,
            capability_class="live_inference",
            reason="LiteRT-LM runtime and model bundle available",
            models=[self.model_path.name],
            metadata=meta,
        )

    def infer(self, request: InferenceRequest) -> InferenceResponse:
        """Execute inference via litert_lm when available, else fail closed."""
        status = self.health()
        if not status.available:
            raise ProviderUnavailableError(status.reason)

        mod = self._find_litert_module()
        assert mod is not None and self.model_path is not None

        start = time.monotonic()
        # Support Google Antigravity SDK's real litert_lm.Engine.create_conversation()
        # contract (litert_server.py) as well as simpler .generate() stubs.
        if hasattr(mod, "Engine"):
            engine = mod.Engine(str(self.model_path), backend=self.backend.value)
            if hasattr(engine, "create_conversation"):
                with engine.create_conversation() as conv:
                    reply = conv.send_message(request.prompt)
                if isinstance(reply, dict):
                    text = str(reply.get("content") or reply.get("text") or "")
                elif hasattr(reply, "content"):
                    text = str(getattr(reply, "content") or "")
                else:
                    text = str(reply)
            elif hasattr(engine, "generate"):
                text = str(engine.generate(request.prompt, max_tokens=request.max_tokens))
            else:
                raise ProviderUnavailableError(
                    "litert_lm.Engine does not expose create_conversation() or generate()"
                )
        elif hasattr(mod, "generate"):
            text = str(mod.generate(str(self.model_path), request.prompt))
        else:
            raise ProviderUnavailableError("litert_lm module does not expose Engine or generate()")
        latency_ms = int((time.monotonic() - start) * 1000)

        return InferenceResponse(
            text=text,
            provider=self.name,
            model=request.model or self.model_path.name,
            capability_class="live_inference",
            is_fixture=False,
            latency_ms=latency_ms,
            metadata={"backend": self.backend.value, "model_path": str(self.model_path)},
        )
