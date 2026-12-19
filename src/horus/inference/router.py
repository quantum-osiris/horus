# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unified inference router with fail-closed --provider auto and receipt persistence."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import replace
from typing import Any, Sequence

from horus.config import retrieve_pre_work_context
from horus.db import record_inference_receipt
from horus.inference.base import (
    InferenceProvider,
    InferenceRequest,
    InferenceResponse,
    ProviderUnavailableError,
)
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.litert import LiteRTLMProvider
from horus.inference.ollama import OllamaInferenceProvider


class InferenceRouter:
    """Routes requests across configured providers and persists receipts."""

    def __init__(
        self,
        conn: sqlite3.Connection | None = None,
        *,
        ollama_provider: OllamaInferenceProvider | None = None,
        litert_provider: LiteRTLMProvider | None = None,
        fixture_provider: FixtureInferenceProvider | None = None,
        allow_gpu_contend: bool | None = None,
    ) -> None:
        self.conn = conn
        self.ollama = ollama_provider or OllamaInferenceProvider(allow_gpu_contend=allow_gpu_contend)
        self.litert = litert_provider or LiteRTLMProvider()
        self.fixture = fixture_provider or FixtureInferenceProvider()

    def select_provider(self, provider: str = "auto") -> InferenceProvider:
        """Select a provider using fail-closed rules; auto never falls back to fixture."""
        choice = provider.strip().lower()
        if choice == "auto":
            litert_env_set = bool(os.environ.get("HORUS_LITERT_MODEL_PATH", "").strip()) or (
                self.litert.model_path is not None
            )
            if litert_env_set:
                litert_health = self.litert.health()
                if litert_health.available:
                    return self.litert

            ollama_health = self.ollama.health()
            if ollama_health.available:
                return self.ollama

            resident_info = (
                f" Active /api/ps resident model(s): {ollama_health.resident_models}."
                if ollama_health.resident_models
                else ""
            )
            raise ProviderUnavailableError(
                "No live local inference provider available under '--provider auto'. "
                f"LiteRT-LM: {self.litert.health().reason}. "
                f"Ollama: {ollama_health.reason}.{resident_info} "
                "Pass '--provider fixture' explicitly for non-credentialed test-fixture runs."
            )

        if choice == "ollama":
            return self.ollama
        if choice in ("litert", "litert_lm"):
            return self.litert
        if choice == "fixture":
            return self.fixture
        raise ValueError(f"Unsupported inference provider: {provider!r}")

    def infer(
        self,
        request: InferenceRequest,
        *,
        provider: str = "auto",
        with_memory: bool = False,
        memory_categories: Sequence[str] | None = None,
        memory_limit: int = 5,
    ) -> InferenceResponse:
        """Run inference, optionally inject pre-work memory, and persist receipt."""
        memory_hits: list[dict[str, Any]] = []
        effective_request = request

        if with_memory and self.conn is not None:
            memory_hits = retrieve_pre_work_context(
                self.conn,
                request.prompt,
                categories=memory_categories,
                limit=memory_limit,
            )
            if memory_hits:
                lines = [
                    f"- [{h['category']}{' STALE' if h.get('is_stale') else ''}] "
                    f"{h['title']}: {h['content']}"
                    for h in memory_hits
                ]
                mem_block = "[PRE-WORK MEMORY]\n" + "\n".join(lines)
                sys_prompt = (
                    f"{request.system_prompt}\n\n{mem_block}"
                    if request.system_prompt
                    else mem_block
                )
                effective_request = replace(request, system_prompt=sys_prompt)

        selected = self.select_provider(provider)
        response = selected.infer(effective_request)

        memory_hit_ids = [str(h["id"]) for h in memory_hits]
        merged_meta = dict(response.metadata)
        if memory_hit_ids:
            merged_meta["memory_hit_ids"] = memory_hit_ids
        response.metadata = merged_meta

        if self.conn is not None:
            receipt_id = record_inference_receipt(
                self.conn,
                provider=response.provider,
                model=response.model,
                capability_class=response.capability_class,
                is_fixture=response.is_fixture,
                request_payload={
                    "prompt": request.prompt,
                    "model": request.model,
                    "system_prompt": effective_request.system_prompt,
                    "temperature": request.temperature,
                    "max_tokens": request.max_tokens,
                    "with_memory": with_memory,
                },
                response_text=response.text,
                latency_ms=response.latency_ms,
                metadata=merged_meta,
            )
            response.receipt_id = receipt_id

        return response
