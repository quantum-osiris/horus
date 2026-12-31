"""OSIRIS-isolated loopback OpenAI-to-Mistral adapter for Google Antigravity SDK.

Binds strictly to `127.0.0.1:0` (ephemeral loopback port) so `MISTRAL_API_KEY`
never enters the Antigravity `localharness` subprocess environment, logs, or
evidence receipts. Translates OpenAI chat-completions payloads (including tool
calls, SSE streaming, and JSON schema response_format) to Mistral's exact
`/v1/chat/completions` contract (including 9-char alphanumeric `tool_call_id`
bijective mapping).
"""

from __future__ import annotations

import hashlib
import http.server
import json
import socketserver
import threading
import urllib.error
import urllib.request
from typing import Any


MISTRAL_CHAT_URL = "https://api.mistral.ai/v1/chat/completions"

# Fields accepted by Mistral /v1/chat/completions
_ALLOWED_TOP_KEYS = {
    "model",
    "messages",
    "temperature",
    "top_p",
    "max_tokens",
    "stream",
    "stop",
    "random_seed",
    "tools",
    "tool_choice",
    "presence_penalty",
    "frequency_penalty",
    "n",
    "response_format",
    "safe_prompt",
}


class _IdBijection:
    """Thread-safe bidirectional mapping between arbitrary OpenAI tool_call_ids
    and Mistral's required 9-char alphanumeric IDs (`[a-zA-Z0-9]{9}`)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._to_mistral: dict[str, str] = {}
        self._from_mistral: dict[str, str] = {}

    def to_mistral(self, orig_id: str) -> str:
        if len(orig_id) == 9 and orig_id.isalnum():
            return orig_id
        with self._lock:
            if orig_id in self._to_mistral:
                return self._to_mistral[orig_id]
            digest = hashlib.sha256(orig_id.encode("utf-8")).hexdigest()
            # Map hex chars to strictly 9-char alphanumeric
            mid = digest[:9]
            salt = 0
            while mid in self._from_mistral and self._from_mistral[mid] != orig_id:
                salt += 1
                mid = hashlib.sha256(f"{orig_id}:{salt}".encode("utf-8")).hexdigest()[:9]
            self._to_mistral[orig_id] = mid
            self._from_mistral[mid] = orig_id
            return mid

    def from_mistral(self, mid: str) -> str:
        with self._lock:
            return self._from_mistral.get(mid, mid)


def _normalize_tool_schema(tool: dict[str, Any]) -> dict[str, Any]:
    out = dict(tool)
    fn = out.get("function")
    if isinstance(fn, dict):
        fn2 = dict(fn)
        fn2.pop("strict", None)
        out["function"] = fn2
    return out


def _normalize_message(msg: dict[str, Any], ids: _IdBijection) -> dict[str, Any]:
    m = dict(msg)
    role = m.get("role")
    if role == "developer":
        m["role"] = "system"

    # Flatten list-of-text-parts content to string when purely text
    content = m.get("content")
    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, str):
                parts.append(item)
        if parts:
            m["content"] = "\n".join(parts)

    if role == "assistant" and isinstance(m.get("tool_calls"), list):
        new_tcs = []
        for tc in m["tool_calls"]:
            tc2 = dict(tc)
            if tc2.get("id"):
                tc2["id"] = ids.to_mistral(str(tc2["id"]))
            fn = tc2.get("function")
            if isinstance(fn, dict):
                fn2 = dict(fn)
                args = fn2.get("arguments")
                if isinstance(args, dict):
                    fn2["arguments"] = json.dumps(args)
                elif args is None or args == "":
                    fn2["arguments"] = "{}"
                tc2["function"] = fn2
            new_tcs.append(tc2)
        m["tool_calls"] = new_tcs
        if m.get("content") is None:
            m["content"] = ""

    if role == "tool":
        if m.get("tool_call_id"):
            m["tool_call_id"] = ids.to_mistral(str(m["tool_call_id"]))
        if m.get("content") is None:
            m["content"] = ""
        elif not isinstance(m["content"], str):
            m["content"] = json.dumps(m["content"])

    # Remove unsupported OpenAI fields
    for k in ("refusal", "annotations", "reasoning_content"):
        m.pop(k, None)
    return m


def _sanitize_request(payload: dict[str, Any], default_model: str, ids: _IdBijection) -> dict[str, Any]:
    clean: dict[str, Any] = {}
    for k, v in payload.items():
        if k in _ALLOWED_TOP_KEYS and v is not None:
            clean[k] = v
    if "max_completion_tokens" in payload and "max_tokens" not in clean and payload["max_completion_tokens"]:
        clean["max_tokens"] = payload["max_completion_tokens"]
    if not clean.get("model"):
        clean["model"] = default_model

    # Normalize messages
    if isinstance(clean.get("messages"), list):
        msgs = [_normalize_message(m, ids) for m in clean["messages"]]
        # Mistral requires assistant/user alternation nicely; merge consecutive leading system messages
        merged: list[dict[str, Any]] = []
        for m in msgs:
            if m.get("role") == "system" and merged and merged[-1].get("role") == "system":
                merged[-1]["content"] = f"{merged[-1].get('content', '')}\n\n{m.get('content', '')}"
            else:
                merged.append(m)
        # Mistral forbids trailing assistant message without prefix unless user follows; harmless if tool/user ends
        clean["messages"] = merged

    if isinstance(clean.get("tools"), list):
        clean["tools"] = [_normalize_tool_schema(t) for t in clean["tools"]]
        if not clean["tools"]:
            clean.pop("tools", None)
            clean.pop("tool_choice", None)

    # Normalize response_format if json_schema
    rf = clean.get("response_format")
    if isinstance(rf, dict) and rf.get("type") == "json_schema":
        js = dict(rf.get("json_schema") or {})
        js.pop("strict", None)
        clean["response_format"] = {"type": "json_schema", "json_schema": js}

    return clean


def _flatten_content_to_str(content: Any) -> tuple[str, str]:
    """Flatten Mistral structured content arrays into (text_str, reasoning_str)."""
    if isinstance(content, str):
        return content, ""
    if not isinstance(content, list):
        return "", ""
    text_parts: list[str] = []
    reason_parts: list[str] = []
    for item in content:
        if isinstance(item, str):
            text_parts.append(item)
        elif isinstance(item, dict):
            itype = item.get("type")
            if itype == "text" and item.get("text"):
                text_parts.append(str(item["text"]))
            elif itype == "thinking":
                inner = item.get("thinking")
                if isinstance(inner, list):
                    for sub in inner:
                        if isinstance(sub, dict) and sub.get("text"):
                            reason_parts.append(str(sub["text"]))
                        elif isinstance(sub, str):
                            reason_parts.append(sub)
                elif isinstance(inner, str):
                    reason_parts.append(inner)
    return "".join(text_parts), "".join(reason_parts)


def _restore_response_ids(obj: dict[str, Any], ids: _IdBijection) -> dict[str, Any]:
    choices = obj.get("choices")
    if not isinstance(choices, list):
        return obj
    for ch in choices:
        for container_key in ("message", "delta"):
            cont = ch.get(container_key)
            if not isinstance(cont, dict):
                continue
            # Flatten Mistral structured content arrays -> OpenAI string (+ optional reasoning_content)
            if isinstance(cont.get("content"), list):
                txt, rsn = _flatten_content_to_str(cont["content"])
                cont["content"] = txt
                if rsn and not cont.get("reasoning_content"):
                    cont["reasoning_content"] = rsn
            if isinstance(cont.get("tool_calls"), list):
                for tc in cont["tool_calls"]:
                    if isinstance(tc, dict):
                        if tc.get("id"):
                            tc["id"] = ids.from_mistral(str(tc["id"]))
                        fn = tc.get("function")
                        if isinstance(fn, dict) and isinstance(fn.get("arguments"), dict):
                            fn["arguments"] = json.dumps(fn["arguments"])
    return obj


class _ThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True


class LoopbackMistralBridge:
    """Context manager running an ephemeral 127.0.0.1 OpenAI-compatible bridge to Mistral."""

    def __init__(self, api_key: str, default_model: str = "mistral-large-latest") -> None:
        self._api_key = api_key
        self._default_model = default_model
        self._ids = _IdBijection()
        self._server: _ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self.base_url: str = ""

    def __enter__(self) -> "LoopbackMistralBridge":
        api_key = self._api_key
        default_model = self._default_model
        ids = self._ids

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                if self.path.rstrip("/").endswith("/models"):
                    body = json.dumps(
                        {
                            "object": "list",
                            "data": [{"id": default_model, "object": "model"}],
                        }
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self.send_response(404)
                self.end_headers()

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length)
                try:
                    payload = json.loads(raw_body.decode("utf-8"))
                except Exception as exc:
                    err = json.dumps({"error": {"message": f"Invalid JSON: {exc}"}}).encode("utf-8")
                    self.send_response(400)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err)))
                    self.end_headers()
                    self.wfile.write(err)
                    return

                clean = _sanitize_request(payload, default_model, ids)
                is_stream = bool(clean.get("stream", False))
                req = urllib.request.Request(
                    MISTRAL_CHAT_URL,
                    data=json.dumps(clean).encode("utf-8"),
                    headers={
                        "Authorization": f"Bearer {api_key}",
                        "Content-Type": "application/json",
                        "User-Agent": "horus-otoc-antigravity-bridge/1.0",
                    },
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=120) as resp:
                        if not is_stream:
                            data = json.loads(resp.read().decode("utf-8"))
                            data = _restore_response_ids(data, ids)
                            out = json.dumps(data).encode("utf-8")
                            self.send_response(resp.status)
                            self.send_header("Content-Type", "application/json")
                            self.send_header("Content-Length", str(len(out)))
                            self.end_headers()
                            self.wfile.write(out)
                        else:
                            self.send_response(resp.status)
                            self.send_header("Content-Type", "text/event-stream")
                            self.send_header("Cache-Control", "no-cache")
                            self.end_headers()
                            for raw_line in resp:
                                line = raw_line.decode("utf-8", errors="ignore")
                                if line.startswith("data: "):
                                    data_str = line[6:].strip()
                                    if data_str and data_str != "[DONE]":
                                        try:
                                            chunk = json.loads(data_str)
                                            chunk = _restore_response_ids(chunk, ids)
                                            line = f"data: {json.dumps(chunk)}\n"
                                        except Exception:
                                            pass
                                self.wfile.write(line.encode("utf-8"))
                                self.wfile.flush()
                except urllib.error.HTTPError as exc:
                    err_bytes = exc.read()
                    self.send_response(exc.code)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(err_bytes)))
                    self.end_headers()
                    self.wfile.write(err_bytes)
                except (BrokenPipeError, ConnectionResetError):
                    return
                except Exception as exc:
                    err = json.dumps({"error": {"message": f"Bridge error: {exc}"}}).encode("utf-8")
                    try:
                        self.send_response(502)
                        self.send_header("Content-Type", "application/json")
                        self.send_header("Content-Length", str(len(err)))
                        self.end_headers()
                        self.wfile.write(err)
                    except (BrokenPipeError, ConnectionResetError):
                        return

        self._server = _ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        port = self._server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}/v1"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
