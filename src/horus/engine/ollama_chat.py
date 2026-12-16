# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Stdlib Ollama /api/chat client with native tool calling.

Reuses HORUS loopback/redirect-refusal URL validation. Non-streaming for
reliability with small local models; supports tool calls, num_ctx, temperature,
num_predict, cancellation via timeout, and token-usage capture.
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from horus.inference.base import ProviderUnavailableError
from horus.inference.ollama import (
    _validate_ollama_url,
    build_ollama_attestation,
    resolve_model_tag,
)

DEFAULT_HOST = "http://127.0.0.1:11434"

_FENCED_BLOCK_RE = re.compile(r"```(?:json)?\s*\n(.*?)```", re.DOTALL)
_XML_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)


def parse_text_tool_calls(content: str, allowed_names: set[str]) -> list[dict[str, Any]]:
    """Extract JSON tool calls from fenced markdown or <tool_call> XML blocks."""
    if not content or not allowed_names:
        return []
    blocks: list[tuple[int, str]] = []
    for m in _FENCED_BLOCK_RE.finditer(content):
        blocks.append((m.start(), m.group(1)))
    for m in _XML_TOOL_CALL_RE.finditer(content):
        blocks.append((m.start(), m.group(1)))
    blocks.sort(key=lambda item: item[0])

    calls: list[dict[str, Any]] = []
    for _, raw in blocks:
        stripped = raw.strip()
        if not stripped:
            continue
        try:
            parsed = json.loads(stripped)
        except json.JSONDecodeError as exc:
            name_match = re.search(r'"name"\s*:\s*"([^"]+)"', stripped)
            if name_match and name_match.group(1) in allowed_names:
                calls.append(
                    {
                        "id": f"text-call-{len(calls) + 1}",
                        "function": {
                            "name": name_match.group(1),
                            "arguments": {
                                "_raw": (
                                    f"INVALID_JSON({exc.msg}): escape nested double quotes "
                                    f"inside JSON strings. Snippet: {stripped[:180]}"
                                )
                            },
                        },
                    }
                )
            continue
        candidates = parsed if isinstance(parsed, list) else [parsed]
        for obj in candidates:
            if not isinstance(obj, dict):
                continue
            name = obj.get("name")
            args = obj.get("arguments")
            if isinstance(name, str) and name in allowed_names and isinstance(args, (dict, str)):
                if isinstance(args, str):
                    try:
                        decoded = json.loads(args)
                        dict_args = decoded if isinstance(decoded, dict) else {"_raw": args}
                    except json.JSONDecodeError:
                        dict_args = {"_raw": args}
                else:
                    dict_args = args
                calls.append(
                    {
                        "id": f"text-call-{len(calls) + 1}",
                        "function": {"name": name, "arguments": dict_args},
                    }
                )
    return calls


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
        raw = base_url or os.environ.get("HORUS_OLLAMA_HOST") or DEFAULT_HOST
        self.base_url = _validate_ollama_url(raw, allow_non_loopback=allow_non_loopback)
        self.timeout_s = timeout_s
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirectHandler()
        )
        self._tags_cache: tuple[dict[str, dict[str, Any]], dict[str, str]] | None = None
        self._version_cache: tuple[str | None, dict[str, str]] | None = None

    def _request_with_headers(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        url = f"{self.base_url}{path}"
        data: bytes | None = None
        headers = {"Accept": "application/json"}
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        eff_timeout = self.timeout_s if timeout_s is None else timeout_s
        try:
            with self._opener.open(req, timeout=eff_timeout) as resp:
                raw = resp.read().decode("utf-8") or "{}"
                resp_hdrs = {str(k).lower(): str(v) for k, v in resp.headers.items()}
                parsed = json.loads(raw)
                return (parsed if isinstance(parsed, dict) else {"data": parsed}), resp_hdrs
        except urllib.error.HTTPError as exc:
            raise OllamaChatError(f"Ollama HTTP {exc.code} on {path}: {exc.reason}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise OllamaChatError(f"Ollama unreachable at {url}: {exc}") from exc

    def _post(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        body, _ = self._request_with_headers("POST", path, payload=payload)
        return body

    def probe_version(self) -> tuple[str | None, dict[str, str]]:
        if self._version_cache is not None:
            return self._version_cache
        try:
            data, hdrs = self._request_with_headers("GET", "/api/version", timeout_s=5.0)
            ver = data.get("version")
            res = (str(ver).strip() if ver else None), hdrs
        except OllamaChatError:
            res = (None, {})
        self._version_cache = res
        return res

    def probe_tags_detailed(self) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        if self._tags_cache is not None:
            return self._tags_cache
        try:
            data, hdrs = self._request_with_headers("GET", "/api/tags", timeout_s=5.0)
        except OllamaChatError:
            return {}, {}
        out: dict[str, dict[str, Any]] = {}
        for m in data.get("models", []):
            if isinstance(m, dict) and m.get("name"):
                out[str(m["name"])] = {
                    "digest": m.get("digest"),
                    "size": m.get("size"),
                    "details": m.get("details") or {},
                    "capabilities": m.get("capabilities") or [],
                }
        self._tags_cache = (out, hdrs)
        return self._tags_cache

    def list_models(self) -> list[str]:
        data, _ = self._request_with_headers("GET", "/api/tags", timeout_s=10.0)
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
        """One non-streaming chat turn. Returns raw /api/chat response + runtime_attestation."""
        tags_map, tags_hdrs = self.probe_tags_detailed()
        resolved_model = resolve_model_tag(model, tags_map) if tags_map else model
        version_str, ver_hdrs = self.probe_version()

        payload: dict[str, Any] = {
            "model": resolved_model,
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
        resp, chat_hdrs = self._request_with_headers("POST", "/api/chat", payload=payload)
        latency_ms = int((time.monotonic() - start) * 1000)

        attestation = build_ollama_attestation(
            base_url=self.base_url,
            headers={**tags_hdrs, **ver_hdrs, **chat_hdrs},
            ollama_version=version_str,
            requested_model=resolved_model,
            tag_info=tags_map.get(resolved_model),
            generate_resp=resp,
        )
        message = resp.get("message") or {}
        content = message.get("content", "")
        tool_calls = message.get("tool_calls") or []
        if not tool_calls and tools:
            allowed_names = {
                t["function"]["name"]
                for t in tools
                if isinstance(t, dict)
                and isinstance(t.get("function"), dict)
                and isinstance(t["function"].get("name"), str)
            }
            tool_calls = parse_text_tool_calls(content, allowed_names)
        return {
            "content": content,
            "thinking": message.get("thinking", ""),
            "tool_calls": tool_calls,
            "role": message.get("role", "assistant"),
            "done": resp.get("done", True),
            "done_reason": resp.get("done_reason"),
            "latency_ms": latency_ms,
            "prompt_eval_count": resp.get("prompt_eval_count"),
            "eval_count": resp.get("eval_count"),
            "total_duration_ns": resp.get("total_duration"),
            "model": resp.get("model", resolved_model),
            "model_digest": attestation.get("model_digest"),
            "runtime_attestation": attestation,
        }
