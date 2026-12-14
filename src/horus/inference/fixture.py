# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Explicit CPU-only test fixture inference provider (strictly fixture_driven)."""

from __future__ import annotations

import time

from horus.inference.base import (
    InferenceProvider,
    InferenceRequest,
    InferenceResponse,
    ProviderHealth,
)


class FixtureInferenceProvider(InferenceProvider):
    """Deterministic CPU-only test fixture responder; never emits live_inference."""

    name = "fixture"
    default_model = "fixture-echo-v1"

    def __init__(
        self,
        *,
        responses: dict[str, str] | None = None,
        default_response: str | None = None,
    ) -> None:
        self.responses = dict(responses or {})
        self.default_response = default_response

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider=self.name,
            available=True,
            capability_class="fixture_driven",
            reason="Deterministic CPU-only test fixture provider (non-credentialed)",
            models=[self.default_model],
            metadata={"is_fixture": True},
        )

    def infer(self, request: InferenceRequest) -> InferenceResponse:
        start = time.monotonic()
        fixture_key = str(request.metadata.get("fixture_key", "")).strip()
        if fixture_key and fixture_key in self.responses:
            text = self.responses[fixture_key]
        else:
            matched: str | None = None
            prompt_lower = request.prompt.lower()
            for pattern, reply in self.responses.items():
                if pattern.lower() in prompt_lower:
                    matched = reply
                    break
            if matched is not None:
                text = matched
            elif self.default_response is not None:
                text = self.default_response
            else:
                text = f"[FIXTURE:{self.default_model}] {request.prompt.strip()}"

        latency_ms = int((time.monotonic() - start) * 1000)
        return InferenceResponse(
            text=text,
            provider=self.name,
            model=request.model or self.default_model,
            capability_class="fixture_driven",
            is_fixture=True,
            latency_ms=latency_ms,
            metadata={"is_fixture": True, "fixture_key": fixture_key or None},
        )
