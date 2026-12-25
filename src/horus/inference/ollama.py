# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Loopback-safe stdlib Ollama inference provider with VRAM residency guard."""

from __future__ import annotations

import json
import os
import pwd
import re
import socket
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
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


def is_remote_ollama_model(name: str, metadata: dict[str, Any] | None = None) -> bool:
    """A loopback Ollama server may also advertise cloud-backed aliases."""
    if normalize_model_name(name.lower()).endswith((":cloud", "-cloud")):
        return True
    metadata = metadata or {}
    return any(
        isinstance(record, dict) and (record.get("remote_model") or record.get("remote_host"))
        for record in (metadata, metadata.get("details"))
    )


def resolve_model_tag(model: str, tags_map: dict[str, dict[str, Any]]) -> str:
    """Resolve requested model name against installed /api/tags names (handling ':latest')."""
    if model in tags_map:
        return model
    if ":" not in model and f"{model}:latest" in tags_map:
        return f"{model}:latest"
    if model.endswith(":latest") and model[:-7] in tags_map:
        return model[:-7]
    return model


def _find_local_listening_socket(port: int) -> tuple[str, int] | None:
    """Return (inode, uid) for a loopback/wildcard TCP listening socket on port, if any."""
    proc_files = (
        (Path("/proc/net/tcp"), socket.AF_INET, 8),
        (Path("/proc/net/tcp6"), socket.AF_INET6, 32),
    )
    for proc_file, family, hex_len in proc_files:
        if not proc_file.is_file():
            continue
        try:
            lines = proc_file.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines[1:]:
            parts = line.split()
            if len(parts) < 10:
                continue
            local_addr, st_hex = parts[1], parts[3]
            if st_hex.upper() != "0A":  # TCP_LISTEN
                continue
            if ":" not in local_addr:
                continue
            ip_hex, port_hex = local_addr.split(":", 1)
            if len(ip_hex) != hex_len:
                continue
            try:
                sock_port = int(port_hex, 16)
            except ValueError:
                continue
            if sock_port != port:
                continue
            try:
                if family == socket.AF_INET:
                    ip_bytes = struct.pack("<I", int(ip_hex, 16))
                else:
                    ip_bytes = b"".join(
                        struct.pack("<I", int(ip_hex[i : i + 8], 16))
                        for i in range(0, 32, 8)
                    )
                ip_str = socket.inet_ntop(family, ip_bytes)
            except (ValueError, OSError):
                continue
            if not (
                ip_str in ("127.0.0.1", "0.0.0.0", "::1", "::", "::ffff:127.0.0.1")
                or ip_str.startswith("127.")
            ):
                continue
            try:
                uid = int(parts[7])
            except ValueError:
                continue
            inode = parts[9]
            return inode, uid
    return None


def _find_pid_by_socket_inode(inode: str) -> tuple[int, str, list[str]] | None:
    target = f"socket:[{inode}]"
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return None
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        fd_dir = entry / "fd"
        try:
            for fd_entry in fd_dir.iterdir():
                try:
                    if os.readlink(fd_entry) == target:
                        pid = int(entry.name)
                        comm = (entry / "comm").read_text(
                            encoding="utf-8", errors="replace"
                        ).strip()
                        raw_cmd = (entry / "cmdline").read_bytes()
                        argv = [
                            part.decode("utf-8", errors="replace")
                            for part in raw_cmd.split(b"\x00")
                            if part
                        ]
                        return pid, comm, argv
                except OSError:
                    continue
        except OSError:
            continue
    return None


def _find_active_ollama_serve_pid() -> int | None:
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return None
    for entry in proc_root.iterdir():
        if not entry.name.isdigit():
            continue
        try:
            comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
            raw_cmd = (entry / "cmdline").read_bytes()
            argv = [
                part.decode("utf-8", errors="replace")
                for part in raw_cmd.split(b"\x00")
                if part
            ]
        except OSError:
            continue
        if (comm == "ollama" or (argv and Path(argv[0]).name == "ollama")) and (
            "serve" in argv[1:] or len(argv) == 1
        ):
            return int(entry.name)
    return None


def verify_local_ollama_process(base_url: str) -> dict[str, Any]:
    """Inspect Linux /proc sockets & processes to verify what listens on base_url's port."""
    parsed = urllib.parse.urlsplit(base_url.strip())
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme == "https" else 80

    found = _find_local_listening_socket(port)
    if found is None:
        return {
            "verified": False,
            "trust_level": "endpoint_observed_local",
            "pid": None,
            "uid": None,
            "comm": None,
            "reason": "no_local_listener_found",
        }

    inode, uid = found
    pid_info = _find_pid_by_socket_inode(inode)
    if pid_info is not None:
        pid, comm, argv = pid_info
        argv0_name = Path(argv[0]).name if argv else ""
        if comm == "ollama" or argv0_name == "ollama":
            return {
                "verified": True,
                "trust_level": "process_verified_local",
                "pid": pid,
                "uid": uid,
                "comm": comm,
                "reason": "listener_socket_verified_ollama",
            }
        return {
            "verified": False,
            "trust_level": "unverified_non_ollama_listener",
            "pid": pid,
            "uid": uid,
            "comm": comm,
            "reason": f"listener_pid_is_not_ollama:{comm}",
        }

    try:
        uid_name = pwd.getpwuid(uid).pw_name
    except KeyError:
        uid_name = str(uid)
    ollama_pid = _find_active_ollama_serve_pid()
    if port == DEFAULT_OLLAMA_PORT and uid_name in ("root", "ollama") and ollama_pid is not None:
        return {
            "verified": True,
            "trust_level": "service_uid_observed_local",
            "pid": ollama_pid,
            "uid": uid,
            "comm": "ollama",
            "reason": "service_uid_listener_with_active_ollama_serve",
        }
    return {
        "verified": False,
        "trust_level": "endpoint_observed_local",
        "pid": None,
        "uid": uid,
        "comm": None,
        "reason": "listener_owner_unverifiable_or_non_default_port",
    }


def build_ollama_attestation(
    *,
    base_url: str,
    headers: dict[str, str],
    ollama_version: str | None,
    requested_model: str,
    tag_info: dict[str, Any] | None,
    generate_resp: dict[str, Any],
    require_process_verification: bool = False,
    process_verification: dict[str, Any] | None = None,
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

    if process_verification is not None:
        proc_info = dict(process_verification)
    elif mock_header_detected:
        proc_info = {
            "verified": False,
            "trust_level": "mock_server",
            "pid": None,
            "uid": None,
            "comm": None,
            "reason": "mock_server_header_detected",
        }
    else:
        try:
            proc_info = verify_local_ollama_process(base_url)
        except OSError as exc:
            proc_info = {
                "verified": False,
                "trust_level": "endpoint_observed_local",
                "pid": None,
                "uid": None,
                "comm": None,
                "reason": f"process_probe_error:{exc}",
            }

    if require_process_verification and not proc_info.get("verified"):
        failure_reasons.append(f"process_verification_failed:{proc_info.get('reason')}")

    attested = len(failure_reasons) == 0
    if attested:
        tier = "attested_local_runtime"
        trust_level = str(proc_info.get("trust_level") or "endpoint_observed_local")
    elif mock_header_detected:
        tier = "mock_server"
        trust_level = "mock_server"
    else:
        tier = "unattested_endpoint"
        trust_level = "unverified_endpoint"

    return {
        "attested": attested,
        "attestation_tier": tier,
        "trust_level": trust_level,
        "cryptographic_attestation": False,
        "process_verification": proc_info,
        "threat_model_note": (
            "Loopback HTTP runtime observation (not cryptographic/TEE attestation); "
            "distinguishes verified local Ollama listeners from non-Ollama processes on the same host."
        ),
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
    # Profiles commonly declare the OpenAI-compatible base. Native routes start at /api.
    return base_url.strip().rstrip("/").removesuffix("/v1")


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
        require_process_verification: bool = False,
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
        self.require_process_verification = bool(require_process_verification)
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
        models = data.get("models")
        if not isinstance(models, list):
            raise ProviderUnavailableError("Invalid Ollama inventory response from /api/tags")
        out: dict[str, dict[str, Any]] = {}
        for entry in models:
            if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"].strip():
                name = entry["name"]
                if is_remote_ollama_model(name, entry):
                    continue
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
        models = data.get("models")
        if not isinstance(models, list):
            raise ProviderUnavailableError("Invalid Ollama residency response from /api/ps")
        names = [
            entry["name"] for entry in models
            if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"].strip()
        ]
        if models and not names:
            raise ProviderUnavailableError("Invalid Ollama residency entries in /api/ps")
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
            proc_info: dict[str, Any] = {
                "verified": False,
                "trust_level": "mock_server",
                "pid": None,
                "uid": None,
                "comm": None,
                "reason": "mock_server_header_detected",
            }
        else:
            try:
                proc_info = verify_local_ollama_process(self.base_url)
            except OSError as exc:
                proc_info = {
                    "verified": False,
                    "trust_level": "endpoint_observed_local",
                    "pid": None,
                    "uid": None,
                    "comm": None,
                    "reason": f"process_probe_error:{exc}",
                }
            if (
                is_default_port
                and valid_version
                and (not self.require_process_verification or proc_info.get("verified"))
            ):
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
                    "cryptographic_attestation": False,
                    "process_verification": proc_info,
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
                    "cryptographic_attestation": False,
                    "process_verification": proc_info,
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
                "cryptographic_attestation": False,
                "process_verification": proc_info,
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
        if model not in tags_map:
            raise ProviderUnavailableError(
                f"Requested Ollama model {raw_model!r} is not installed locally in /api/tags "
                f"(available: {tags}); /api/pull is forbidden"
            )

        # Ollama aliases may only reveal their remote backing in /api/show.
        try:
            info = self._request_json(
                "POST", "/api/show", payload={"name": model}, timeout_s=self.probe_timeout_s
            )
        except ProviderUnavailableError as exc:
            if not isinstance(exc.__cause__, urllib.error.HTTPError) or exc.__cause__.code != 404:
                raise
        else:
            if is_remote_ollama_model(model, info):
                raise ProviderUnavailableError(f"Ollama model {model!r} is remote, local inference required")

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
            require_process_verification=self.require_process_verification,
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
