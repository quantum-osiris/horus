# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Stdlib Ollama /api/chat client with native tool calling.

Reuses HORUS loopback/redirect-refusal URL validation. Non-streaming for
reliability with small local models; supports tool calls, num_ctx, temperature,
num_predict, cancellation via timeout, and token-usage capture.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from horus.inference.ollama import _validate_ollama_url  # reused guard (same package family)
from horus.inference.base import ProviderUnavailableError

DEFAULT_HOST = "http://127.0.0.1:11434"


class OllamaChatError(ProviderUnavailableError):
    pass


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise OllamaChatError(f"Refused HTTP {code} redirect to {newurl!r}")


class OllamaChat:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout_s: float = 300.0,
        allow_non_loopback: bool = False,
    ) -> None:
        raw = base_url or DEFAULT_HOST
        self.base_url = _validate_ollama_url(raw, allow_non_loopback=allow_non_loopback)
        self.timeout_s = timeout_s
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirectHandler()
        )

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.timeout_s) as resp:
                return json.loads(resp.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as exc:
            raise OllamaChatError(f"Ollama HTTP {exc.code} on {path}: {exc.reason}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise OllamaChatError(f"Ollama unreachable at {url}: {exc}") from exc

    def list_models(self) -> list[str]:
        req = urllib.request.Request(
            f"{self.base_url}/api/tags", headers={"Accept": "application/json"}, method="GET"
        )
        try:
            with self._opener.open(req, timeout=10.0) as resp:
                data = json.loads(resp.read().decode("utf-8") or "{}")
        except (urllib.error.URLError, OSError, json.JSONDecodeError) as exc:
            raise OllamaChatError(f"Ollama /api/tags failed: {exc}") from exc
        return [m["name"] for m in data.get("models", []) if m.get("name")]

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.1,
        num_ctx: int = 16384,
        num_predict: int = 4096,
        think: bool = False,
    ) -> dict[str, Any]:
        """One non-streaming chat turn. Returns the raw /api/chat response dict."""
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            "think": think,
            "options": {
                "temperature": temperature,
                "num_ctx": num_ctx,
                "num_predict": num_predict,
            },
        }
        if tools:
            payload["tools"] = tools
        start = time.monotonic()
        resp = self._post("/api/chat", payload)
        latency_ms = int((time.monotonic() - start) * 1000)
        message = resp.get("message") or {}
        return {
            "content": message.get("content", ""),
            "thinking": message.get("thinking", ""),
            "tool_calls": message.get("tool_calls") or [],
            "role": message.get("role", "assistant"),
            "done": resp.get("done", True),
            "latency_ms": latency_ms,
            "prompt_eval_count": resp.get("prompt_eval_count"),
            "eval_count": resp.get("eval_count"),
            "total_duration_ns": resp.get("total_duration"),
            "model": resp.get("model", model),
        }
