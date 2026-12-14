# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Abstract base types and capability classification for HORUS inference."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Literal

CapabilityClass = Literal[
    "live_inference",
    "deterministic_verification",
    "fixture_driven",
    "unverified",
]

VALID_CAPABILITY_CLASSES: frozenset[str] = frozenset(
    {
        "live_inference",
        "deterministic_verification",
        "fixture_driven",
        "unverified",
    }
)


class ProviderUnavailableError(RuntimeError):
    """Raised when an inference provider cannot execute safely or is unavailable."""


@dataclass(frozen=True)
class ProviderHealth:
    """Health and capability status reported by an inference provider."""

    provider: str
    available: bool
    capability_class: CapabilityClass
    reason: str = ""
    models: list[str] = field(default_factory=list)
    resident_models: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class InferenceRequest:
    """Provider-neutral inference request."""

    prompt: str
    model: str | None = None
    system_prompt: str | None = None
    temperature: float = 0.0
    max_tokens: int = 512
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class InferenceResponse:
    """Provider-neutral inference response carrying explicit provenance."""

    text: str
    provider: str
    model: str
    capability_class: CapabilityClass
    is_fixture: bool
    latency_ms: int
    receipt_id: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


class InferenceProvider(ABC):
    """Abstract base class implemented by all HORUS inference providers."""

    name: str

    @abstractmethod
    def health(self) -> ProviderHealth:
        """Probe provider availability and provenance without mutating model state."""

    @abstractmethod
    def infer(self, request: InferenceRequest) -> InferenceResponse:
        """Execute inference and return response with capability provenance."""
