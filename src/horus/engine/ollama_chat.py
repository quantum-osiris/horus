# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Stdlib Ollama /api/chat client with native tool calling.

Reuses HORUS loopback/redirect-refusal URL validation. Non-streaming for
reliability with small local models; supports tool calls, num_ctx, temperature,
num_predict, cancellation via timeout, and token-usage capture.
"""

from __future__ import annotations

import hashlib
import http.client
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import weakref
from typing import Any, Callable

from horus.assimilated.aider_reasoning import (
    ReasoningStreamFilter,
    strip_all_reasoning_blocks,
)
from horus.engine.profiles import select_qualified_models
from horus.engine.recovery import backoff_delay, classify_tool_failure
from horus.inference.base import ProviderUnavailableError
from horus.inference.ollama import (
    _validate_ollama_url,
    build_ollama_attestation,
    is_remote_ollama_model,
    normalize_model_name,
    resolve_model_tag,
)

DEFAULT_HOST = "http://127.0.0.1:11434"

_FENCED_BLOCK_RE = re.compile(r"```(?:[A-Za-z0-9_+-]+)?\s*\n(.*?)```", re.DOTALL)
_XML_TOOL_CALL_RE = re.compile(r"<tool_call>\s*(.*?)\s*</tool_call>", re.DOTALL)


def _strip_trailing_commas_outside_strings(text: str) -> str:
    """Remove trailing commas before `}` or `]` only when outside JSON string literals."""
    out: list[str] = []
    in_str = False
    escaped = False
    n = len(text)
    i = 0
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == ",":
            j = i + 1
            while j < n and text[j] in " \t\r\n":
                j += 1
            if j < n and text[j] in ("}", "]"):
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def _repair_json_candidate_with_log(raw: str) -> tuple[str, list[str]]:
    """Repair common small-model JSON glitches and return `(repaired, repair_ops)`."""
    out: list[str] = []
    in_str = False
    escaped = False
    control_fixed = False
    for ch in raw:
        if in_str:
            if escaped:
                out.append(ch)
                escaped = False
            elif ch == "\\":
                out.append(ch)
                escaped = True
            elif ch == '"':
                out.append(ch)
                in_str = False
            elif ch == "\n":
                out.append("\\n")
                control_fixed = True
            elif ch == "\r":
                out.append("\\r")
                control_fixed = True
            elif ch == "\t":
                out.append("\\t")
                control_fixed = True
            else:
                out.append(ch)
        else:
            if ch == '"':
                in_str = True
            out.append(ch)
    joined = "".join(out)
    repaired = _strip_trailing_commas_outside_strings(joined)
    ops: list[str] = []
    if control_fixed:
        ops.append("unescaped_control_char")
    if repaired != joined:
        ops.append("trailing_comma")
    return repaired, ops


def _repair_json_candidate(raw: str) -> str:
    """Repair common small-model JSON glitches (raw newlines inside strings, trailing commas)."""
    repaired, _ = _repair_json_candidate_with_log(raw)
    return repaired


def parse_text_tool_calls(content: str, allowed_names: set[str]) -> list[dict[str, Any]]:
    """Extract JSON tool calls from fenced markdown or <tool_call> XML blocks."""
    cleaned = strip_all_reasoning_blocks(content)
    if not cleaned or not allowed_names:
        return []
    blocks: list[tuple[int, str]] = []
    for m in _FENCED_BLOCK_RE.finditer(cleaned):
        blocks.append((m.start(), m.group(1)))
    for m in _XML_TOOL_CALL_RE.finditer(cleaned):
        blocks.append((m.start(), m.group(1)))
    if not blocks:
        whole = cleaned.strip()
        if whole.startswith(("{", "[")) and '"name"' in whole:
            blocks.append((0, whole))
        elif '"name"' in whole and '"arguments"' in whole:
            decoder = json.JSONDecoder()
            for m_obj in re.finditer(r'\{\s*"name"\s*:', whole):
                try:
                    _, end_idx = decoder.raw_decode(whole[m_obj.start() :])
                    blocks.append((m_obj.start(), whole[m_obj.start() : m_obj.start() + end_idx]))
                except json.JSONDecodeError:
                    continue
    blocks.sort(key=lambda item: item[0])

    calls: list[dict[str, Any]] = []
    for _, raw in blocks:
        stripped = raw.strip()
        if not stripped:
            continue
        parsed: Any = None
        parse_err: json.JSONDecodeError | None = None
        repairs_used: list[str] = []
        repaired_text, repairs_candidate = _repair_json_candidate_with_log(stripped)
        for idx_c, cand in enumerate((stripped, repaired_text)):
            try:
                parsed = json.loads(cand)
                parse_err = None
                if idx_c == 1:
                    repairs_used = repairs_candidate
                break
            except json.JSONDecodeError as exc:
                parse_err = exc
        if parse_err is not None:
            name_match = re.search(r'"name"\s*:\s*"([^"]+)"', stripped)
            if name_match and name_match.group(1) in allowed_names:
                calls.append(
                    {
                        "id": f"text-call-{len(calls) + 1}",
                        "function": {
                            "name": name_match.group(1),
                            "arguments": {
                                "_raw": (
                                    f"INVALID_JSON({parse_err.msg}): escape nested double quotes "
                                    f"inside JSON strings. Snippet: {stripped[:180]}"
                                )
                            },
                        },
                    }
                )
            continue
        candidates = parsed if isinstance(parsed, list) else [parsed]
        orig_sha = hashlib.sha256(stripped.encode("utf-8")).hexdigest()[:16]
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
                        rep_args, arg_ops = _repair_json_candidate_with_log(args)
                        try:
                            decoded = json.loads(rep_args)
                            if isinstance(decoded, dict):
                                dict_args = decoded
                                repairs_used = list(dict.fromkeys([*repairs_used, *arg_ops]))
                            else:
                                dict_args = {"_raw": args}
                        except json.JSONDecodeError:
                            dict_args = {"_raw": args}
                else:
                    dict_args = args
                call_entry: dict[str, Any] = {
                    "id": f"text-call-{len(calls) + 1}",
                    "function": {"name": name, "arguments": dict_args},
                }
                if repairs_used:
                    call_entry["_repair_record"] = {
                        "original_sha256": orig_sha,
                        "repairs": list(repairs_used),
                        "repaired": True,
                        "validated_dict": "_raw" not in dict_args,
                    }
                calls.append(call_entry)
    return calls


def extract_context_length(payload: dict[str, Any]) -> int | None:
    """Return an unambiguous positive context length from an /api/show body."""
    candidates: set[int] = set()
    stack: list[Any] = [payload]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            for key, value in current.items():
                normalized = str(key).lower().replace("-", "_")
                if normalized in ("context_length", "num_ctx") or normalized.endswith(".context_length"):
                    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                        candidates.add(value)
                if isinstance(value, (dict, list)):
                    stack.append(value)
        elif isinstance(current, list):
            stack.extend(item for item in current if isinstance(item, (dict, list)))
    return next(iter(candidates)) if len(candidates) == 1 else None


_PS_MAX_RESPONSE_BYTES = 64 * 1024
_CUDA_OOM_FALLBACK_STEPS: tuple[int, ...] = (56, 48, 40, 32, 24)
_ADAPTIVE_NUM_GPU_TTL_S = 600.0
_ADAPTIVE_NUM_GPU_CAP: dict[str, tuple[int, float]] = {}
_ADAPTIVE_NUM_GPU_LOCK = threading.Lock()


def _is_cuda_oom_error(exc: BaseException) -> bool:
    """Return True when Ollama / llama-server failed due to GPU VRAM exhaustion."""
    low = str(exc).lower()
    return (
        "cudamalloc failed" in low
        or "unable to allocate cuda" in low
        or "cuda error: out of memory" in low
        or ("llama-server" in low and "out of memory" in low)
    )


def clear_adaptive_num_gpu_cache() -> None:
    """Clear cached adaptive `num_gpu` caps (used by tests or after freeing GPU VRAM)."""
    with _ADAPTIVE_NUM_GPU_LOCK:
        _ADAPTIVE_NUM_GPU_CAP.clear()


def _get_cached_num_gpu(model: str) -> int | None:
    key = normalize_model_name(model)
    now = time.monotonic()
    with _ADAPTIVE_NUM_GPU_LOCK:
        entry = _ADAPTIVE_NUM_GPU_CAP.get(key)
        if entry is None:
            return None
        cap, ts = entry
        if now - ts > _ADAPTIVE_NUM_GPU_TTL_S:
            _ADAPTIVE_NUM_GPU_CAP.pop(key, None)
            return None
        return cap


def _set_cached_num_gpu(model: str, num_gpu: int) -> None:
    key = normalize_model_name(model)
    with _ADAPTIVE_NUM_GPU_LOCK:
        _ADAPTIVE_NUM_GPU_CAP[key] = (int(num_gpu), time.monotonic())


def _next_cuda_oom_num_gpu(current_num_gpu: int | None) -> int | None:
    for step in _CUDA_OOM_FALLBACK_STEPS:
        if current_num_gpu is None or step < current_num_gpu:
            return step
    return None


class OllamaChatError(ProviderUnavailableError):
    pass


def _http_error_message(exc: urllib.error.HTTPError, path: str) -> str:
    """Retain a bounded provider error body for failure classification."""
    try:
        detail = exc.read(4096).decode("utf-8", errors="replace").strip()
    except (OSError, ValueError, http.client.IncompleteRead):
        detail = ""
    message = f"Ollama HTTP {exc.code} on {path}: {exc.reason}"
    if detail:
        message += f": {detail}"
    return message


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[override]
        raise OllamaChatError(f"Refused HTTP {code} redirect to {newurl!r}")


_LIVE_CHATS: weakref.WeakSet[socket.socket] = weakref.WeakSet()
_LIVE_CHATS_LOCK = threading.Lock()
_aborts = 0  # so a call that was closed on purpose is not taken for a slow model and retried


class _ChatConnection(http.client.HTTPConnection):
    """Remembers its socket, so `abort_active_chats` can end a call another thread is waiting on."""

    def connect(self) -> None:
        super().connect()
        with _LIVE_CHATS_LOCK:
            _LIVE_CHATS.add(self.sock)


class _ChatHandler(urllib.request.HTTPHandler):
    def http_open(self, req: urllib.request.Request) -> Any:
        chat = req.selector.split("?", 1)[0].endswith("/api/chat")
        return self.do_open(_ChatConnection if chat else http.client.HTTPConnection, req)


def abort_active_chats() -> int:
    """Close every chat request this process is waiting on. Ollama stops generating when its client
    leaves. Returns how many were closed; the waiting call then fails or ends early, so the caller
    checks its own cancel flag."""
    global _aborts
    with _LIVE_CHATS_LOCK:
        _aborts += 1
        live = list(_LIVE_CHATS)
        _LIVE_CHATS.clear()
    closed = 0
    for sock in live:
        try:
            sock.shutdown(socket.SHUT_RDWR)
            closed += 1
        except OSError:
            pass  # already finished
    return closed


class OllamaChat:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        timeout_s: float = 300.0,
        allow_non_loopback: bool = False,
        guard_dispatch: bool = False,
        allow_gpu_contend: bool | None = None,
        cold_load_retries: int = 3,
        cold_load_retry_delay_s: float = 2.0,
    ) -> None:
        raw = base_url or os.environ.get("HORUS_OLLAMA_HOST") or DEFAULT_HOST
        self.base_url = _validate_ollama_url(raw, allow_non_loopback=allow_non_loopback)
        self.guard_dispatch = guard_dispatch
        self.allow_gpu_contend = (
            os.environ.get("HORUS_ALLOW_GPU_CONTEND", "").strip() == "1"
            if allow_gpu_contend is None else allow_gpu_contend
        )
        self.timeout_s = timeout_s
        self.cold_load_retries = max(0, int(cold_load_retries))
        self.cold_load_retry_delay_s = max(0.0, float(cold_load_retry_delay_s))
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirectHandler(), _ChatHandler()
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
        max_response_bytes: int | None = None,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        if max_response_bytes is None and method == "GET" and path == "/api/ps":
            max_response_bytes = _PS_MAX_RESPONSE_BYTES
        if max_response_bytes is not None and max_response_bytes < 0:
            raise ValueError("max_response_bytes must be non-negative")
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
                if max_response_bytes is None:
                    raw_bytes = resp.read()
                else:
                    raw_bytes = resp.read(max_response_bytes + 1)
                    if len(raw_bytes) > max_response_bytes:
                        raise OllamaChatError(
                            f"Ollama response on {path} exceeds {max_response_bytes} bytes"
                        )
                raw = raw_bytes.decode("utf-8") or "{}"
                resp_hdrs = {str(k).lower(): str(v) for k, v in resp.headers.items()}
                parsed = json.loads(raw)
                return (parsed if isinstance(parsed, dict) else {"data": parsed}), resp_hdrs
        except urllib.error.HTTPError as exc:
            raise OllamaChatError(_http_error_message(exc, path)) from exc
        except (OSError, http.client.HTTPException, ValueError, RecursionError) as exc:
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
        models = data.get("models")
        if not isinstance(models, list):
            return {}, {}
        for m in models:
            if isinstance(m, dict) and isinstance(m.get("name"), str) and m["name"]:
                if is_remote_ollama_model(m["name"], m):
                    continue
                out[str(m["name"])] = {
                    "digest": m.get("digest"),
                    "size": m.get("size"),
                    "details": m.get("details") or {},
                    "capabilities": m.get("capabilities") or [],
                }
        self._tags_cache = (out, hdrs)
        return self._tags_cache

    def probe_ps(self) -> list[dict[str, Any]]:
        """Return raw `/api/ps` model dictionaries for telemetry, or [] when unavailable."""
        try:
            data, _ = self._request_with_headers(
                "GET", "/api/ps", timeout_s=5.0, max_response_bytes=_PS_MAX_RESPONSE_BYTES
            )
        except OllamaChatError:
            return []
        return self._ps_rows(data) or []

    def probe_ps_live(self, *, strict: bool = False) -> list[dict[str, Any]] | None:
        """Fetch live residency. None means unavailable or unusable, [] means no loaded models."""
        try:
            data, _ = self._request_with_headers("GET", "/api/ps", timeout_s=5.0)
        except OllamaChatError:
            return None
        rows = self._ps_rows(data)
        # Telemetry may display partial data. Dispatch needs every occupant.
        if strict and rows is not None and len(rows) != len(data["models"]):
            return None
        return rows

    @staticmethod
    def _ps_rows(data: Any) -> list[dict[str, Any]] | None:
        if not isinstance(data, dict):
            return None
        models = data.get("models")
        if not isinstance(models, list):
            return None
        rows: list[dict[str, Any]] = []
        for entry in models:
            if not isinstance(entry, dict):
                continue
            name = entry.get("name") or entry.get("model")
            if isinstance(name, str) and name.strip():
                rows.append({**entry, "name": name})
        return rows if rows or not models else None

    def list_models(self) -> list[str]:
        data, _ = self._request_with_headers("GET", "/api/tags", timeout_s=10.0)
        return [
            m["name"] for m in data.get("models", [])
            if isinstance(m, dict) and isinstance(m.get("name"), str)
            and m["name"] and not is_remote_ollama_model(m["name"], m)
        ]

    def probe_context_capacity(self, model: str) -> int | None:
        """Probe optional model metadata; ambiguous or unavailable data returns None."""
        tags, _ = self.probe_tags_detailed()
        resolved_model = resolve_model_tag(model, tags) if tags else model
        try:
            data, _ = self._request_with_headers(
                "POST", "/api/show", payload={"name": resolved_model},
                timeout_s=min(5.0, max(0.1, self.timeout_s)),
            )
        except OllamaChatError as exc:
            if isinstance(exc.__cause__, urllib.error.HTTPError) and exc.__cause__.code == 404:
                return None
            raise
        if is_remote_ollama_model(resolved_model, data):
            raise OllamaChatError(f"Ollama model {resolved_model!r} is remote, local inference required")
        return extract_context_length(data)

    def check_dispatch(self, model: str, tags: dict[str, Any], num_ctx: int) -> None:
        """Check the selected local tag and device before sending any messages."""
        if not tags:
            raise OllamaChatError("Ollama inventory unavailable or empty at /api/tags")
        if model not in tags:
            raise OllamaChatError(f"Requested Ollama model {model!r} is not installed in /api/tags")
        if not select_qualified_models([model]):
            raise OllamaChatError(f"Model {model!r} exceeds the measured device resource budget")
        # /api/show is optional on older endpoints. Respect any unambiguous limit.
        capacity = self.probe_context_capacity(model)
        if capacity is not None and num_ctx > capacity:
            raise OllamaChatError(
                f"Requested context {num_ctx} exceeds {model!r} context limit {capacity}"
            )
        resident = self.probe_ps_live(strict=True)
        if resident is None:
            raise OllamaChatError("Cannot verify Ollama GPU residency at /api/ps")
        # Chat keeps its own model warm between turns. Never evict another model.
        if not self.allow_gpu_contend and any(
            normalize_model_name(row["name"]) != normalize_model_name(model) for row in resident
        ):
            raise OllamaChatError("GPU contention at /api/ps: another model is resident")

    def _stream_chat_with_headers(
        self,
        payload: dict[str, Any],
        on_token: Callable[[str], None],
        on_reasoning: Callable[[str], None] | None = None,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        url = f"{self.base_url}/api/chat"
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=data,
            headers={"Accept": "application/x-ndjson, application/json", "Content-Type": "application/json"},
            method="POST",
        )
        content_parts: list[str] = []
        thinking_parts: list[str] = []
        tool_calls: list[dict[str, Any]] = []
        last_chunk: dict[str, Any] = {}
        stream_filter = ReasoningStreamFilter()

        def think(text: str) -> None:
            thinking_parts.append(text)
            if on_reasoning is not None:
                on_reasoning(text)

        try:
            with self._opener.open(req, timeout=self.timeout_s) as resp:
                resp_hdrs = {str(k).lower(): str(v) for k, v in resp.headers.items()}
                for raw_line in resp:
                    text_line = raw_line.decode("utf-8", errors="replace").strip()
                    if not text_line:
                        continue
                    chunk = json.loads(text_line)
                    if not isinstance(chunk, dict):
                        continue
                    last_chunk = chunk
                    msg = chunk.get("message") or {}
                    delta = str(msg.get("content") or "")
                    if delta:
                        filtered = stream_filter.feed(delta)
                        if filtered.answer:
                            content_parts.append(filtered.answer)
                            on_token(filtered.answer)
                        if filtered.reasoning:
                            think(filtered.reasoning)
                    t_delta = str(msg.get("thinking") or "")
                    if t_delta:
                        think(t_delta)
                    if msg.get("tool_calls"):
                        tool_calls.extend(msg["tool_calls"])
        except urllib.error.HTTPError as exc:
            raise OllamaChatError(_http_error_message(exc, "/api/chat")) from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise OllamaChatError(f"Ollama unreachable at {url}: {exc}") from exc

        tail = stream_filter.flush()
        if tail.answer:
            content_parts.append(tail.answer)
            on_token(tail.answer)
        if tail.reasoning:
            think(tail.reasoning)

        assembled = dict(last_chunk)
        assembled["message"] = {
            "role": (last_chunk.get("message") or {}).get("role", "assistant"),
            "content": "".join(content_parts),
            "thinking": "".join(thinking_parts),
            "tool_calls": tool_calls,
        }
        return assembled, resp_hdrs

    def warm_preload(self, model: str, *, num_ctx: int | None = None) -> bool:
        """Pin `model` permanently in Ollama GPU VRAM (`keep_alive: -1`) without generating tokens."""
        if is_remote_ollama_model(model):
            return False
        tags_map, _ = self.probe_tags_detailed()
        resolved = resolve_model_tag(model, tags_map) if tags_map else model
        options: dict[str, Any] = {}
        if num_ctx:
            options["num_ctx"] = int(num_ctx)
        cached_gpu = _get_cached_num_gpu(resolved)
        if cached_gpu is not None:
            options["num_gpu"] = cached_gpu
        payload: dict[str, Any] = {"model": resolved, "messages": [], "keep_alive": -1, "stream": False}
        if options:
            payload["options"] = options
        aborts = _aborts
        while True:
            try:
                self._request_with_headers(
                    "POST",
                    "/api/chat",
                    payload=payload,
                    timeout_s=max(300.0, self.timeout_s),
                )
                return True
            except OllamaChatError as exc:
                if _aborts == aborts and _is_cuda_oom_error(exc):
                    cur_gpu = (payload.get("options") or {}).get("num_gpu")
                    next_gpu = _next_cuda_oom_num_gpu(cur_gpu if isinstance(cur_gpu, int) else None)
                    if next_gpu is not None:
                        opts = dict(payload.get("options") or {})
                        opts["num_gpu"] = next_gpu
                        payload["options"] = opts
                        _set_cached_num_gpu(resolved, next_gpu)
                        continue
                return False

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.1,
        num_ctx: int = 16384,
        num_predict: int = 4096,
        num_gpu: int | None = None,
        think: bool = False,
        on_token: Callable[[str], None] | None = None,
        on_reasoning: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """One chat turn (non-streaming by default, or streaming when `on_token` is supplied).

        `on_reasoning` gets the model's thinking while it streams, without its tags."""
        if is_remote_ollama_model(model):
            raise OllamaChatError(f"Ollama model {model!r} is remote, local inference required")
        if self.guard_dispatch:
            self._tags_cache = None
        tags_map, tags_hdrs = self.probe_tags_detailed()
        resolved_model = resolve_model_tag(model, tags_map) if tags_map else model
        version_str, ver_hdrs = self.probe_version()

        eff_messages = messages
        if not think and "qwen3" in resolved_model.lower() and messages:
            eff_messages = [dict(m) for m in messages]
            for idx_m in range(len(eff_messages) - 1, -1, -1):
                if eff_messages[idx_m].get("role") == "user" and isinstance(eff_messages[idx_m].get("content"), str):
                    if "/no_think" not in eff_messages[idx_m]["content"]:
                        eff_messages[idx_m]["content"] = eff_messages[idx_m]["content"] + "\n/no_think"
                    break

        options: dict[str, Any] = {
            "temperature": temperature,
            "num_ctx": num_ctx,
            "num_predict": num_predict,
        }
        if num_gpu is not None:
            options["num_gpu"] = int(num_gpu)
        else:
            cached_gpu = _get_cached_num_gpu(resolved_model)
            if cached_gpu is not None:
                options["num_gpu"] = cached_gpu

        payload: dict[str, Any] = {
            "model": resolved_model,
            "messages": eff_messages,
            "stream": bool(on_token is not None),
            "think": think,
            "keep_alive": -1,
            "options": options,
        }
        if tools:
            payload["tools"] = tools
        start = time.monotonic()
        # Goose-style transient 500/503 cold-load retry backoff for Ollama model loading,
        # plus immediate adaptive num_gpu step-down if CUDA0 runs short of VRAM.
        attempt = 0
        aborts = _aborts
        while True:
            if self.guard_dispatch:
                if attempt:
                    self._tags_cache = None
                    tags_map, tags_hdrs = self.probe_tags_detailed()
                self.check_dispatch(resolved_model, tags_map, num_ctx)
            try:
                if on_token is not None:
                    resp, chat_hdrs = self._stream_chat_with_headers(payload, on_token, on_reasoning)
                else:
                    resp, chat_hdrs = self._request_with_headers("POST", "/api/chat", payload=payload)
                break
            except OllamaChatError as exc:
                if num_gpu is None and _aborts == aborts and _is_cuda_oom_error(exc):
                    cur_gpu = payload["options"].get("num_gpu")
                    next_gpu = _next_cuda_oom_num_gpu(cur_gpu if isinstance(cur_gpu, int) else None)
                    if next_gpu is not None:
                        payload["options"] = {**payload["options"], "num_gpu": next_gpu}
                        _set_cached_num_gpu(resolved_model, next_gpu)
                        continue
                    raise
                classification = classify_tool_failure("ollama_chat", exc)
                if not classification.transient or attempt >= self.cold_load_retries or _aborts != aborts:
                    raise
                delay = backoff_delay(
                    attempt,
                    base_s=self.cold_load_retry_delay_s,
                    cap_s=15.0,
                    multiplier=1.5,
                )
                if delay > 0:
                    time.sleep(delay)
                attempt += 1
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
            "eval_duration_ns": resp.get("eval_duration"),
            "model": resp.get("model", resolved_model),
            "model_digest": attestation.get("model_digest"),
            "runtime_attestation": attestation,
        }
