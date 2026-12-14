# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unified inference interface with explicit capability provenance."""

from horus.inference.base import (
    VALID_CAPABILITY_CLASSES,
    CapabilityClass,
    InferenceProvider,
    InferenceRequest,
    InferenceResponse,
    ProviderHealth,
    ProviderUnavailableError,
)
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.litert import LiteRTBackend, LiteRTLMProvider
from horus.inference.ollama import OllamaInferenceProvider
from horus.inference.router import InferenceRouter

__all__ = [
    "CapabilityClass",
    "FixtureInferenceProvider",
    "InferenceProvider",
    "InferenceRequest",
    "InferenceResponse",
    "InferenceRouter",
    "LiteRTBackend",
    "LiteRTLMProvider",
    "OllamaInferenceProvider",
    "ProviderHealth",
    "ProviderUnavailableError",
    "VALID_CAPABILITY_CLASSES",
]
