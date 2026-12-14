# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Loopback-safe stdlib Ollama inference provider with VRAM residency guard."""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from horus.inference.base import (
    InferenceProvider,
    InferenceRequest,
    InferenceResponse,
    ProviderHealth,
    ProviderUnavailableError,
)

DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class _RedirectRefusedError(ProviderUnavailableError):
    """Raised when an Ollama endpoint responds with an HTTP redirect."""


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all HTTP 3xx redirects to prevent SSRF/non-loopback escapes."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise _RedirectRefusedError(
            f"Refused HTTP {code} redirect from Ollama endpoint to {newurl!r}"
        )


def _validate_ollama_url(base_url: str, *, allow_non_loopback: bool) -> str:
    parsed = urllib.parse.urlsplit(base_url.strip())
    if parsed.scheme not in ("http", "https"):
        raise ProviderUnavailableError(f"Unsupported Ollama URL scheme: {parsed.scheme!r}")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ProviderUnavailableError(f"Missing hostname in Ollama URL: {base_url!r}")
    if not allow_non_loopback and host not in LOOPBACK_HOSTS:
        raise ProviderUnavailableError(
            f"Non-loopback Ollama host {host!r} rejected; only {sorted(LOOPBACK_HOSTS)} allowed"
        )
    return base_url.rstrip("/")


class OllamaInferenceProvider(InferenceProvider):
    """Stdlib urllib Ollama client enforcing loopback isolation and GPU residency guard."""

    name = "ollama"

    def __init__(
        self,
        base_url: str | None = None,
        *,
        default_model: str | None = None,
        allow_gpu_contend: bool | None = None,
        allow_non_loopback: bool = False,
        timeout_s: float = 10.0,
    ) -> None:
        raw_url = base_url or os.environ.get("HORUS_OLLAMA_HOST") or DEFAULT_OLLAMA_HOST
        self.allow_non_loopback = allow_non_loopback
        self.base_url = _validate_ollama_url(raw_url, allow_non_loopback=allow_non_loopback)
        self.default_model = default_model or os.environ.get("HORUS_OLLAMA_MODEL") or None
        if allow_gpu_contend is None:
            self.allow_gpu_contend = os.environ.get("HORUS_ALLOW_GPU_CONTEND", "").strip() == "1"
        else:
            self.allow_gpu_contend = bool(allow_gpu_contend)
        self.timeout_s = timeout_s
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirectHandler(),
        )

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        data: bytes | None = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with self._opener.open(req, timeout=self.timeout_s) as resp:
                raw = resp.read().decode("utf-8")
                parsed = json.loads(raw) if raw else {}
                return parsed if isinstance(parsed, dict) else {"data": parsed}
        except _RedirectRefusedError:
            raise
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                raise ProviderUnavailableError(
                    f"Refused HTTP {exc.code} redirect from {url}"
                ) from exc
            raise ProviderUnavailableError(
                f"Ollama HTTP {exc.code} on {path}: {exc.reason}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise ProviderUnavailableError(
                f"Ollama unreachable at {self.base_url}{path}: {exc}"
            ) from exc

    def probe_tags(self) -> list[str]:
        """Query GET /api/tags and return installed model names (never pulls)."""
        data = self._request_json("GET", "/api/tags")
        models = data.get("models") or []
        names: list[str] = []
        for entry in models:
            if isinstance(entry, dict) and entry.get("name"):
                names.append(str(entry["name"]))
        return names

    def probe_ps(self) -> list[str]:
        """Query GET /api/ps and return active GPU-resident model names."""
        data = self._request_json("GET", "/api/ps")
        models = data.get("models") or []
        names: list[str] = []
        for entry in models:
            if isinstance(entry, dict) and entry.get("name"):
                names.append(str(entry["name"]))
        return names

    def health(self) -> ProviderHealth:
        """Inspect Ollama reachability, installed tags, and single-slot GPU contention."""
        try:
            tags = self.probe_tags()
            resident = self.probe_ps()
        except ProviderUnavailableError as exc:
            return ProviderHealth(
                provider=self.name,
                available=False,
                capability_class="unverified",
                reason=str(exc),
                metadata={"base_url": self.base_url, "reachable": False},
            )

        if resident and not self.allow_gpu_contend:
            return ProviderHealth(
                provider=self.name,
                available=False,
                capability_class="unverified",
                reason=(
                    f"Single-slot GPU contention guard: active resident model(s) "
                    f"{resident} in /api/ps; pass --allow-gpu-contend or "
                    f"HORUS_ALLOW_GPU_CONTEND=1 to override"
                ),
                models=tags,
                resident_models=resident,
                metadata={
                    "base_url": self.base_url,
                    "reachable": True,
                    "gpu_contended": True,
                },
            )

        if not tags:
            return ProviderHealth(
                provider=self.name,
                available=False,
                capability_class="unverified",
                reason="Ollama reachable but no models installed in /api/tags (never pulls)",
                models=[],
                resident_models=resident,
                metadata={"base_url": self.base_url, "reachable": True},
            )

        return ProviderHealth(
            provider=self.name,
            available=True,
            capability_class="live_inference",
            reason="Ollama loopback endpoint ready",
            models=tags,
            resident_models=resident,
            metadata={
                "base_url": self.base_url,
                "reachable": True,
                "gpu_contended": bool(resident),
                "allow_gpu_contend": self.allow_gpu_contend,
            },
        )

    def infer(self, request: InferenceRequest) -> InferenceResponse:
        """Execute non-streaming /api/generate respecting GPU residency guard."""
        tags = self.probe_tags()
        resident = self.probe_ps()
        if resident and not self.allow_gpu_contend:
            raise ProviderUnavailableError(
                f"Single-slot GPU contention guard: active resident model(s) {resident} "
                f"in /api/ps; refusing to contend unless --allow-gpu-contend is set"
            )

        model = request.model or self.default_model or (tags[0] if tags else None)
        if not model:
            raise ProviderUnavailableError(
                "No Ollama model specified and /api/tags returned no installed models"
            )
        if tags and model not in tags:
            raise ProviderUnavailableError(
                f"Requested Ollama model {model!r} is not installed in /api/tags "
                f"(available: {tags}); /api/pull is forbidden"
            )

        payload: dict[str, Any] = {
            "model": model,
            "prompt": request.prompt,
            "stream": False,
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }
        if request.system_prompt:
            payload["system"] = request.system_prompt

        start = time.monotonic()
        resp = self._request_json("POST", "/api/generate", payload=payload)
        latency_ms = int((time.monotonic() - start) * 1000)

        text = str(resp.get("response", ""))
        return InferenceResponse(
            text=text,
            provider=self.name,
            model=model,
            capability_class="live_inference",
            is_fixture=False,
            latency_ms=latency_ms,
            metadata={
                "base_url": self.base_url,
                "resident_models_before": resident,
                "eval_count": resp.get("eval_count"),
            },
        )
