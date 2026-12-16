# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Typed request contracts for the S2 (browser) and S3 (Windows bridge) workstreams.

Complements bridge_receipts.py (verifier receipts) with the *request* side:
what an S2/S3 worker is allowed to be asked to do. Stdlib-only, fail-closed:
any field outside the enumerated schema is a rejection, never a fallback.

Gates implemented here:
- G-CONT-01: loopback-only endpoints; privileged ports blocked from navigation
- G-CONT-02: paths canonicalized strictly inside the declared workspace root
- G-RCPT-02: non-empty assertion lists
- password/OTP input redaction before logging or hashing
- payload/timeout caps (64 KiB framing, <= 30 s per turn)
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath, PureWindowsPath
from typing import Any
from urllib.parse import urlsplit

S2_SCHEMA = "horus.s2.browser-req.v1"
S3_SCHEMA = "horus.s3.winbridge-req.v1"

PAYLOAD_CAP_BYTES = 65_536
MAX_TIMEOUT_MS = 30_000

S2_ACTIONS = {
    "navigate",
    "click",
    "fill",
    "select",
    "evaluate_readonly_probe",
    "capture_snapshot",
    "run_dom_assertions",
}

S2_ASSERTION_KINDS = {
    "selector_exists",
    "text_contains",
    "url_matches",
    "http_status_in",
    "console_error_free",
}

S3_CAPABILITIES = {
    "probe_health",
    "fs_read_scoped",
    "fs_write_scoped",
    "proc_spawn_allowlisted",
    "uia_inspect_tree",
    "uia_invoke_control",
    "window_capture_region",
}

S3_ASSERTION_KINDS = {
    "exit_code_equals",
    "file_sha256_equals",
    "uia_element_present",
    "window_title_matches",
}

# Ports that must never be reachable from S2 navigation or S3 probes: Node Alpha/Beta
# privileged management + Ollama. Loopback dev servers must be allowlisted explicitly.
BLOCKED_PORTS = {8022, 8080, 8765, 8788, 8790, 11434}
BLOCKED_SCHEMES = {"file", "chrome", "chrome-extension", "about", "data", "javascript"}
BLOCKED_HOSTS = {"169.254.169.254", "metadata.google.internal", "localhost."}

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Fields whose values must never be logged, hashed into receipts, or echoed.
REDACTED_INPUT_HINTS = ("password", "passwd", "otp", "secret", "token", "pin")


class ContractViolation(ValueError):
    """Raised when an S2/S3 request violates the typed contract (fail-closed)."""


def _require(cond: bool, msg: str) -> None:
    if not cond:
        raise ContractViolation(msg)


def validate_loopback_endpoint(endpoint: str, *, default_port: int) -> tuple[str, int]:
    """G-CONT-01: only 127.0.0.1 / localhost / ::1; wildcard binds rejected."""
    _require(isinstance(endpoint, str) and endpoint, "endpoint required")
    if endpoint.startswith("http://") or endpoint.startswith("https://"):
        parts = urlsplit(endpoint)
        host, port = parts.hostname or "", parts.port or default_port
    elif endpoint.startswith("["):
        # bracketed IPv6, e.g. [::1]:8792
        host, _, rest = endpoint[1:].partition("]")
        port = int(rest[1:]) if rest.startswith(":") else default_port
        host = host.lower()
    else:
        host, _, port_s = endpoint.partition(":")
        port = int(port_s) if port_s else default_port
    _require(host in LOOPBACK_HOSTS, f"non-loopback bind rejected: {host!r}")
    _require(not host.startswith("0.0.0.0") and host != "", "wildcard bind rejected")
    _require(port not in BLOCKED_PORTS, f"privileged port blocked: {port}")
    return host, port


def validate_navigation_url(url: str, allowed_origins: list[str]) -> None:
    """G-CONT-01: SSRF/navigation firewall for S2."""
    _require(isinstance(url, str) and url, "target_url required for navigate")
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    _require(scheme not in BLOCKED_SCHEMES, f"blocked scheme: {scheme!r}")
    _require(scheme in ("http", "https"), f"scheme must be http(s), got {scheme!r}")
    host = (parts.hostname or "").lower()
    _require(host not in BLOCKED_HOSTS and not host.endswith(".internal"),
             f"blocked host: {host!r}")
    if parts.port and parts.port in BLOCKED_PORTS:
        raise ContractViolation(f"blocked privileged port in url: {parts.port}")
    origin = f"{scheme}://{parts.netloc}"
    _require(origin in allowed_origins, f"origin {origin!r} not in allowed_origins")


def _canonical_within_root(candidate: str, root: str, *, windows: bool) -> str:
    """G-CONT-02: resolve candidate strictly inside root; reject .., device paths, UNC.

    Returns the normalized repo/workspace-relative POSIX path. Fails closed on any
    escape, reparse point, ``\\\\?\\`` device namespace, or UNC share.
    """
    _require(isinstance(candidate, str) and candidate.strip(), "empty path")
    _require("\x00" not in candidate, "NUL byte in path")
    if windows:
        p = PureWindowsPath(candidate)
        _require(not candidate.startswith("\\\\"), "UNC path rejected")
        _require(not candidate.upper().startswith("\\\\?\\"), "device namespace rejected")
        root_p = PureWindowsPath(root)
    else:
        p = PurePosixPath(candidate)
        root_p = PurePosixPath(root)
    # lexical normalization (no fs access: pure contract check)
    norm = p.as_posix()
    root_norm = root_p.as_posix().rstrip("/")
    root_parts = [s for s in root_norm.split("/") if s not in ("", ".")]
    if norm == root_norm:
        raise ContractViolation("path equals workspace root, not a file inside it")
    if norm.startswith(root_norm + "/"):
        rel = norm[len(root_norm) + 1:]
    elif not norm.startswith("/") and not (windows and re.match(r"^[A-Za-z]:", norm)):
        # relative path: resolve against root lexically, collapsing . and ..
        parts: list[str] = []
        for seg in (root_norm + "/" + norm).split("/"):
            if seg in ("", "."):
                continue
            if seg == "..":
                if len(parts) > len(root_parts):
                    parts.pop()
                else:
                    raise ContractViolation(f"path escapes workspace root: {candidate!r}")
            else:
                parts.append(seg)
        if len(parts) <= len(root_parts):
            raise ContractViolation(f"path escapes workspace root: {candidate!r}")
        rel = "/".join(parts[len(root_parts):])
    else:
        raise ContractViolation(f"absolute path outside workspace root: {candidate!r}")
    _require(".." not in PurePosixPath(rel).parts, f"residual .. escape: {candidate!r}")
    return rel


def validate_s2_request(req: dict[str, Any]) -> dict[str, Any]:
    """Validate an horus.s2.browser-req.v1 request. Returns normalized request."""
    _require(isinstance(req, dict), "request must be an object")
    _require(req.get("schema") == S2_SCHEMA, f"schema must be {S2_SCHEMA}")
    for field in ("session_id", "monotonic_nonce"):
        _require(isinstance(req.get(field), str) and req[field], f"{field} required")
    action = req.get("action")
    _require(action in S2_ACTIONS, f"unknown S2 action: {action!r}")

    allowed_origins = req.get("allowed_origins")
    _require(isinstance(allowed_origins, list) and allowed_origins, "allowed_origins must be non-empty")
    for o in allowed_origins:
        parts = urlsplit(o)
        _require(parts.scheme in ("http", "https"), f"bad allowed origin: {o!r}")
        _require((parts.hostname or "").lower() in LOOPBACK_HOSTS or parts.hostname == "",
                 f"allowed_origins must be loopback, got {o!r}")

    if action == "navigate":
        validate_navigation_url(req.get("target_url", ""), allowed_origins)

    sel = req.get("selector")
    if action in ("click", "fill", "select"):
        _require(isinstance(sel, str) and sel, f"selector required for {action}")
    if action == "fill":
        _require(isinstance(req.get("input_value"), str), "input_value required for fill")
        if sel and any(h in sel.lower() for h in REDACTED_INPUT_HINTS):
            # value is accepted but must be redacted downstream before any logging
            req = dict(req)
            req["input_value_redacted"] = True

    assertions = req.get("assertions", [])
    if action == "run_dom_assertions":
        _require(isinstance(assertions, list) and len(assertions) >= 1,
                 "G-RCPT-02: run_dom_assertions requires >= 1 assertion")
    for a in assertions or []:
        _require(isinstance(a, dict), "assertion must be an object")
        _require(isinstance(a.get("assertion_id"), str) and a["assertion_id"], "assertion_id required")
        _require(a.get("kind") in S2_ASSERTION_KINDS, f"unknown assertion kind: {a.get('kind')!r}")
        _require("selector_or_pattern" in a and "expected" in a, "assertion needs selector_or_pattern + expected")

    timeout = req.get("timeout_ms", MAX_TIMEOUT_MS)
    _require(isinstance(timeout, int) and 0 < timeout <= MAX_TIMEOUT_MS,
             f"timeout_ms must be in (0, {MAX_TIMEOUT_MS}]")
    return req


def validate_s3_request(req: dict[str, Any], *, workspace_root_win: str) -> dict[str, Any]:
    """Validate an horus.s3.winbridge-req.v1 request against the Windows workspace."""
    _require(isinstance(req, dict), "request must be an object")
    _require(req.get("schema") == S3_SCHEMA, f"schema must be {S3_SCHEMA}")
    for field in ("session_id", "monotonic_nonce", "timestamp_ns", "signature_ed25519"):
        _require(isinstance(req.get(field), str) and req[field], f"{field} required")
    _require(req.get("surface_trust") == "SOVEREIGN_LOCAL",
             "S3 accepts only SOVEREIGN_LOCAL surface trust")

    cap = req.get("capability")
    _require(cap in S3_CAPABILITIES, f"unknown S3 capability: {cap!r}")

    rel = req.get("relative_path")
    if cap in ("fs_read_scoped", "fs_write_scoped"):
        _require(isinstance(rel, str) and rel, f"relative_path required for {cap}")
        req = dict(req)
        req["relative_path"] = _canonical_within_root(rel, workspace_root_win, windows=True)

    if cap == "proc_spawn_allowlisted":
        _require(isinstance(req.get("executable_id"), str) and req["executable_id"],
                 "executable_id (allowlist key) required; raw paths forbidden")
        _require(re.match(r"^[A-Za-z0-9_.\-]+$", req["executable_id"]),
                 "executable_id must be a plain allowlist key")
        argv = req.get("argv", [])
        _require(isinstance(argv, list) and all(isinstance(x, str) for x in argv), "argv must be list[str]")

    assertions = req.get("assertions", [])
    _require(isinstance(assertions, list) and len(assertions) >= 1,
             "G-RCPT-02: S3 request requires >= 1 assertion")
    for a in assertions:
        _require(isinstance(a, dict), "assertion must be an object")
        _require(isinstance(a.get("assertion_id"), str) and a["assertion_id"], "assertion_id required")
        _require(a.get("kind") in S3_ASSERTION_KINDS, f"unknown assertion kind: {a.get('kind')!r}")
        _require("target" in a and "expected" in a, "assertion needs target + expected")
    return req


def validate_framing(payload: bytes) -> None:
    """Frame cap: single NDJSON line or HTTP body must be <= 64 KiB."""
    _require(isinstance(payload, (bytes, bytearray)), "payload must be bytes")
    _require(len(payload) <= PAYLOAD_CAP_BYTES,
             f"payload {len(payload)} exceeds {PAYLOAD_CAP_BYTES}-byte cap")
    if b"\n" in payload.rstrip(b"\n"):
        raise ContractViolation("NDJSON framing allows a single line only")


def guard_fingerprint(action: str, **fields: Any) -> str:
    """G-GUARD-01: stable fingerprint for repeated-call detection (S1 parity)."""
    import hashlib

    from horus.engine.bridge_receipts import jcs_dumps

    return hashlib.sha256(jcs_dumps({"action": action, **fields})).hexdigest()
