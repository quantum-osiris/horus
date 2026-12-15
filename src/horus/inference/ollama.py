# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Loopback-safe stdlib Ollama inference provider with VRAM residency guard."""

from __future__ import annotations

import json
import os
import re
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
DEFAULT_OLLAMA_PORT = 11434
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
_VERSION_RE = re.compile(r"^\d+\.\d+")


def normalize_model_name(name: str) -> str:
    """Normalize an Ollama model tag by stripping an optional ':latest' suffix."""
    clean = (name or "").strip()
    if clean.endswith(":latest"):
        return clean[:-7]
    return clean


def resolve_model_tag(model: str, tags_map: dict[str, dict[str, Any]]) -> str:
    """Resolve requested model name against installed /api/tags names (handling ':latest')."""
    if model in tags_map:
        return model
    if ":" not in model and f"{model}:latest" in tags_map:
        return f"{model}:latest"
    if model.endswith(":latest") and model[:-7] in tags_map:
        return model[:-7]
    return model


def build_ollama_attestation(
    *,
    base_url: str,
    headers: dict[str, str],
    ollama_version: str | None,
    requested_model: str,
    tag_info: dict[str, Any] | None,
    generate_resp: dict[str, Any],
) -> dict[str, Any]:
    """Evaluate runtime attestation for an Ollama /api/generate or /api/chat response."""
    lower_headers = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    parsed = urllib.parse.urlsplit(base_url)
    is_default_port = parsed.port == DEFAULT_OLLAMA_PORT
    mock_header_detected = (
        "x-horus-mock-server" in lower_headers
        or "mock" in lower_headers.get("server", "").lower()
    )

    version_str = (ollama_version or "").strip()
    valid_version = bool(_VERSION_RE.match(version_str))

    digest = str((tag_info or {}).get("digest") or "").strip().lower()
    valid_digest = bool(_HEX64_RE.match(digest))

    resp_model = str(generate_resp.get("model") or "").strip()
    model_matches = bool(
        resp_model and normalize_model_name(resp_model) == normalize_model_name(requested_model)
    )
    done_flag = generate_resp.get("done") is True
    try:
        total_duration_ns = int(generate_resp.get("total_duration") or 0)
    except (TypeError, ValueError):
        total_duration_ns = 0

    failure_reasons: list[str] = []
    if mock_header_detected:
        failure_reasons.append("mock_server_header_detected")
    if not is_default_port:
        failure_reasons.append(f"non_default_ollama_port:{parsed.port}")
    if not valid_version:
        failure_reasons.append("missing_or_invalid_ollama_version")
    if not valid_digest:
        failure_reasons.append("missing_or_invalid_model_digest")
    if not model_matches:
        failure_reasons.append(
            f"response_model_mismatch:expected={requested_model!r},got={resp_model!r}"
        )
    if not done_flag:
        failure_reasons.append("response_done_not_true")
    if total_duration_ns <= 0:
        failure_reasons.append("missing_positive_total_duration")

    attested = len(failure_reasons) == 0
    if attested:
        tier = "attested_local_runtime"
    elif mock_header_detected:
        tier = "mock_server"
    else:
        tier = "unattested_endpoint"

    return {
        "attested": attested,
        "attestation_tier": tier,
        "endpoint": base_url,
        "is_default_port": is_default_port,
        "ollama_version": version_str or None,
        "model_digest": digest or None,
        "response_model": resp_model or None,
        "done": done_flag,
        "total_duration_ns": total_duration_ns,
        "mock_header_detected": mock_header_detected,
        "failure_reasons": failure_reasons,
    }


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
    """Stdlib urllib Ollama client enforcing loopback isolation, attestation, and GPU guard."""

    name = "ollama"

    def __init__(
        self,
        base_url: str | None = None,
        *,
        default_model: str | None = None,
        allow_gpu_contend: bool | None = None,
        allow_non_loopback: bool = False,
        timeout_s: float = 120.0,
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
        self.probe_timeout_s = min(float(timeout_s), 5.0)
        self._opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            _NoRedirectHandler(),
        )

    def _request_json_with_headers(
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
                raw = resp.read().decode("utf-8")
                resp_headers = {str(k).lower(): str(v) for k, v in resp.headers.items()}
                parsed = json.loads(raw) if raw else {}
                body = parsed if isinstance(parsed, dict) else {"data": parsed}
                return body, resp_headers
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

    def _request_json(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        body, _ = self._request_json_with_headers(method, path, payload=payload, timeout_s=timeout_s)
        return body

    def probe_version(self) -> tuple[str | None, dict[str, str]]:
        """Query GET /api/version and return (version_str_or_None, headers)."""
        try:
            data, hdrs = self._request_json_with_headers(
                "GET", "/api/version", timeout_s=self.probe_timeout_s
            )
            ver = data.get("version")
            return (str(ver).strip() if ver else None), hdrs
        except _RedirectRefusedError:
            raise
        except ProviderUnavailableError:
            return None, {}

    def probe_tags_detailed(self) -> tuple[dict[str, dict[str, Any]], dict[str, str]]:
        """Query GET /api/tags and return (tag_name -> metadata dict, headers)."""
        data, hdrs = self._request_json_with_headers(
            "GET", "/api/tags", timeout_s=self.probe_timeout_s
        )
        models = data.get("models") or []
        out: dict[str, dict[str, Any]] = {}
        for entry in models:
            if isinstance(entry, dict) and entry.get("name"):
                name = str(entry["name"])
                out[name] = {
                    "digest": entry.get("digest"),
                    "size": entry.get("size"),
                    "details": entry.get("details") or {},
                    "capabilities": entry.get("capabilities") or [],
                }
        return out, hdrs

    def probe_tags(self) -> list[str]:
        """Query GET /api/tags and return installed model names (never pulls)."""
        tags_map, _ = self.probe_tags_detailed()
        return list(tags_map.keys())

    def probe_ps(self) -> list[str]:
        """Query GET /api/ps and return active GPU-resident model names."""
        data = self._request_json("GET", "/api/ps", timeout_s=self.probe_timeout_s)
        models = data.get("models") or []
        names: list[str] = []
        for entry in models:
            if isinstance(entry, dict) and entry.get("name"):
                names.append(str(entry["name"]))
        return names

    def health(self) -> ProviderHealth:
        """Inspect Ollama reachability, runtime attestation, tags, and GPU contention."""
        try:
            tags_map, tags_hdrs = self.probe_tags_detailed()
            tags = list(tags_map.keys())
            resident = self.probe_ps()
            version_str, ver_hdrs = self.probe_version()
        except ProviderUnavailableError as exc:
            return ProviderHealth(
                provider=self.name,
                available=False,
                capability_class="unverified",
                reason=str(exc),
                metadata={"base_url": self.base_url, "reachable": False},
            )

        merged_hdrs = {**tags_hdrs, **ver_hdrs}
        parsed_url = urllib.parse.urlsplit(self.base_url)
        is_default_port = parsed_url.port == DEFAULT_OLLAMA_PORT
        mock_detected = (
            "x-horus-mock-server" in merged_hdrs
            or "mock" in merged_hdrs.get("server", "").lower()
        )
        valid_version = bool(version_str and _VERSION_RE.match(version_str))

        if mock_detected:
            attestation_tier = "mock_server"
            health_cap = "fixture_driven"
        elif is_default_port and valid_version:
            attestation_tier = "attested_local_runtime"
            health_cap = "live_inference"
        else:
            attestation_tier = "unattested_endpoint"
            health_cap = "unverified"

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
                    "attestation_tier": attestation_tier,
                    "ollama_version": version_str,
                    "is_default_port": is_default_port,
                    "mock_header_detected": mock_detected,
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
                metadata={
                    "base_url": self.base_url,
                    "reachable": True,
                    "attestation_tier": attestation_tier,
                    "ollama_version": version_str,
                    "is_default_port": is_default_port,
                    "mock_header_detected": mock_detected,
                },
            )

        reason = (
            "Ollama mock server detected (fixture_driven; never attested)"
            if mock_detected
            else (
                "Ollama loopback endpoint attested"
                if health_cap == "live_inference"
                else f"Ollama endpoint unattested (port={parsed_url.port}, version={version_str!r})"
            )
        )
        return ProviderHealth(
            provider=self.name,
            available=True,
            capability_class=health_cap,
            reason=reason,
            models=tags,
            resident_models=resident,
            metadata={
                "base_url": self.base_url,
                "reachable": True,
                "gpu_contended": bool(resident),
                "allow_gpu_contend": self.allow_gpu_contend,
                "attestation_tier": attestation_tier,
                "ollama_version": version_str,
                "is_default_port": is_default_port,
                "mock_header_detected": mock_detected,
            },
        )

    def infer(self, request: InferenceRequest) -> InferenceResponse:
        """Execute non-streaming /api/generate with runtime attestation & GPU guard."""
        tags_map, tags_hdrs = self.probe_tags_detailed()
        tags = list(tags_map.keys())
        resident = self.probe_ps()
        if resident and not self.allow_gpu_contend:
            raise ProviderUnavailableError(
                f"Single-slot GPU contention guard: active resident model(s) {resident} "
                f"in /api/ps; refusing to contend unless --allow-gpu-contend is set"
            )

        raw_model = request.model or self.default_model or (tags[0] if tags else None)
        if not raw_model:
            raise ProviderUnavailableError(
                "No Ollama model specified and /api/tags returned no installed models"
            )
        model = resolve_model_tag(raw_model, tags_map)
        if tags_map and model not in tags_map:
            raise ProviderUnavailableError(
                f"Requested Ollama model {raw_model!r} is not installed in /api/tags "
                f"(available: {tags}); /api/pull is forbidden"
            )

        version_str, ver_hdrs = self.probe_version()

        payload: dict[str, Any] = {
            "model": model,
            "prompt": request.prompt,
            "stream": False,
            "think": bool(request.metadata.get("think", False)),
            "options": {
                "temperature": request.temperature,
                "num_predict": request.max_tokens,
            },
        }
        if request.system_prompt:
            payload["system"] = request.system_prompt

        start = time.monotonic()
        resp, gen_hdrs = self._request_json_with_headers(
            "POST", "/api/generate", payload=payload, timeout_s=self.timeout_s
        )
        latency_ms = int((time.monotonic() - start) * 1000)

        merged_hdrs = {**tags_hdrs, **ver_hdrs, **gen_hdrs}
        attestation = build_ollama_attestation(
            base_url=self.base_url,
            headers=merged_hdrs,
            ollama_version=version_str,
            requested_model=model,
            tag_info=tags_map.get(model),
            generate_resp=resp,
        )
        if attestation["mock_header_detected"]:
            cap_class = "fixture_driven"
            is_fixture = True
        elif attestation["attested"]:
            cap_class = "live_inference"
            is_fixture = False
        else:
            cap_class = "unverified"
            is_fixture = False

        text = str(resp.get("response", ""))
        return InferenceResponse(
            text=text,
            provider=self.name,
            model=model,
            capability_class=cap_class,
            is_fixture=is_fixture,
            latency_ms=latency_ms,
            metadata={
                "base_url": self.base_url,
                "resident_models_before": resident,
                "eval_count": resp.get("eval_count"),
                "prompt_eval_count": resp.get("prompt_eval_count"),
                "total_duration_ns": resp.get("total_duration"),
                "model_digest": attestation.get("model_digest"),
                "runtime_attestation": attestation,
                **{
                    k: v
                    for k, v in request.metadata.items()
                    if k in ("subject_id", "agent_id", "exam_slug", "lab_slug")
                },
            },
        )
