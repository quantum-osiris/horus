# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unified HORUS Capture Broker (`/api/inbox/captures` & `/api/inbox/captures/<id>/qualify`).

Enforces:
- SYS-021 sanitization: strips Trojan Source bidi controls, zero-width characters, and C0/C1
  controls (preserving TAB and LF); normalizes Unicode line separators (U+0085, U+2028, U+2029)
  so JSONL `splitlines()` never fractures a ledger entry.
- Surface trust separation: `SOVEREIGN_LOCAL` vs `UNTRUSTED_EXTERNAL` (rejecting `advance` or
  `mutates_governance` from untrusted surfaces with HTTP 403), while stamping captured text
  as `UNTRUSTED_SOURCE_TEXT`.
- RFC 8785 JCS SHA-256 hash-chaining (`prev_entry_sha256` -> `entry_sha256`) with base-10
  decimal string `timestamp_ns` and `monotonic_nonce`, separated `stable_device_id` vs
  `device_class_id`, and `fcntl.LOCK_EX` replay-resistant nonce persistence across restarts.
- Out-of-model qualification: strips `<think>` / reasoning blocks prior to compiler/AST sinks,
  checks SYS-024 retracted constants and SYS-025 forbidden Python AST calls, and qualifies
  `.dna` candidates via `dnalang-core` (`COMPILER_VERIFIED_DNA` vs `PROPOSED_UNVERIFIED_DRAFT`).
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sqlite3
import time
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover
    _fcntl = None  # type: ignore[assignment]

from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.config import get_horus_home
from horus.db import sha256_text, utc_now_iso

MAX_CAPTURE_BYTES = 65_536

_BIDI_AND_ZW_CHARS = frozenset(
    [
        *(chr(c) for c in range(0x202A, 0x202F)),  # U+202A..U+202E
        *(chr(c) for c in range(0x2066, 0x206A)),  # U+2066..U+2069
        *(chr(c) for c in range(0x200B, 0x2010)),  # U+200B..U+200F
        "\ufeff",
    ]
)

_SYS024_RETRACTED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("51.843", re.compile(r"\b51\.843\b")),
    ("0.97871", re.compile(r"\b0\.97871\b")),
    ("2.176435e-8", re.compile(r"\b2\.176435[eE]-0?8\b")),
    ("negentropy_gap", re.compile(r"negentropy\s+gap", re.IGNORECASE)),
)

_SYS025_FORBIDDEN_CALLS = frozenset({"eval", "exec", "compile", "__import__"})

_LOCAL_SURFACES = frozenset({
    "nexus_keyboard",
    "android_process_text",
    "android_share",
    "horus_android",
    "horus_android_lab",
    "horus_cli",
    "horus_tui",
    "quantum_ide_local",
})


class InboxReplayError(PermissionError):
    """Raised when a client nonce is replayed (mapped to HTTP 401)."""


class InboxForbiddenError(PermissionError):
    """Raised when an untrusted external surface requests privileged modes (mapped to HTTP 403)."""


def canonical_jcs(payload: Mapping[str, Any]) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def jcs_digest(payload: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_jcs(payload)).hexdigest()


def sanitize_sys021_text(raw: str) -> tuple[str, dict[str, int]]:
    """Strip bidi/zero-width/C0/C1 controls (keeping TAB & LF) and normalize Unicode line breaks."""
    s = (raw or "").replace("\r\n", "\n").replace("\r", "\n")
    stripped_bidi_zw = 0
    stripped_ctrl = 0
    normalized_ls = 0
    out: list[str] = []
    for ch in s:
        if ch in ("\u0085", "\u2028", "\u2029"):
            out.append("\n")
            normalized_ls += 1
            continue
        if ch in _BIDI_AND_ZW_CHARS:
            stripped_bidi_zw += 1
            continue
        code = ord(ch)
        if ch not in ("\t", "\n") and (code < 0x20 or (0x7F <= code <= 0x9F)):
            stripped_ctrl += 1
            continue
        out.append(ch)
    return "".join(out), {
        "stripped_bidi_or_zw": stripped_bidi_zw,
        "stripped_c0_c1": stripped_ctrl,
        "normalized_line_separators": normalized_ls,
    }


def check_sys024_claims(text: str) -> list[str]:
    hits: list[str] = []
    for label, pat in _SYS024_RETRACTED_PATTERNS:
        if pat.search(text or ""):
            hits.append(label)
    return hits


def check_sys025_python_ast(code_text: str) -> dict[str, Any]:
    try:
        tree = ast.parse(code_text)
    except SyntaxError as exc:
        return {"syntax_ok": False, "forbidden_calls": [], "error": f"{type(exc).__name__}: {exc.msg}"}
    forbidden: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            fn = node.func
            name = fn.id if isinstance(fn, ast.Name) else (fn.attr if isinstance(fn, ast.Attribute) else "")
            if name in _SYS025_FORBIDDEN_CALLS:
                forbidden.append(name)
    return {
        "syntax_ok": True,
        "forbidden_calls": sorted(set(forbidden)),
        "clean": len(forbidden) == 0,
    }


def _inbox_dir() -> Path:
    d = get_horus_home() / "inbox"
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    return d


def _ledger_path() -> Path:
    return _inbox_dir() / "captures.jsonl"


def ingest_inbox_capture(body: Mapping[str, Any]) -> dict[str, Any]:
    """Sanitize, trust-stamp, and append an immutable JCS hash-chained capture record."""
    raw_text = str(body.get("text") or "")
    sanitized_text, hygiene = sanitize_sys021_text(raw_text)
    if not sanitized_text.strip():
        raise ValueError("'text' must contain non-empty content after SYS-021 sanitization")

    source_surface = str(body.get("source_surface") or "horus_android").strip() or "horus_android"
    explicit_trust = str(body.get("surface_trust") or "").strip().upper()
    if explicit_trust == "UNTRUSTED_EXTERNAL" or source_surface.startswith(("webhook", "external")):
        surface_trust = "UNTRUSTED_EXTERNAL"
    elif source_surface in _LOCAL_SURFACES or explicit_trust == "SOVEREIGN_LOCAL":
        surface_trust = "SOVEREIGN_LOCAL"
    else:
        surface_trust = "UNTRUSTED_EXTERNAL"

    mode = str(body.get("mode") or body.get("target_mode") or "auto").strip().lower()
    mutates_gov = bool(body.get("mutates_governance", False))
    if surface_trust == "UNTRUSTED_EXTERNAL" and (mode == "advance" or mutates_gov):
        raise InboxForbiddenError("UNTRUSTED_EXTERNAL surface cannot invoke advance mode or mutate governance")

    stable_device_id = str(body.get("stable_device_id") or "local:node_beta").strip()
    device_class_id = str(body.get("device_class_id") or (
        "node_alpha_fold8" if stable_device_id.startswith("android:") else "node_beta_workstation"
    )).strip()
    if stable_device_id == device_class_id:
        stable_device_id = f"device:{stable_device_id}"

    client_nonce = str(body.get("client_nonce") or "").strip()
    ts_ns_str = str(time.time_ns())
    capture_id = f"incap_{uuid.uuid4().hex[:16]}"
    ledger = _ledger_path()

    with ledger.open("a+b") as fh:
        if _fcntl is not None:
            _fcntl.flock(fh.fileno(), _fcntl.LOCK_EX)
        try:
            fh.seek(0)
            prev_hash = "0" * 64
            max_seq = 0
            seen_client_nonces: set[tuple[str, str]] = set()
            for raw_line in fh.read().decode("utf-8", errors="replace").splitlines():
                if not raw_line.strip():
                    continue
                row = json.loads(raw_line)
                prev_hash = str(row.get("entry_sha256") or prev_hash)
                try:
                    max_seq = max(max_seq, int(str(row.get("monotonic_nonce") or "0")))
                except ValueError:
                    pass
                cn = str(row.get("client_nonce") or "")
                dev = str(row.get("stable_device_id") or "")
                if cn:
                    seen_client_nonces.add((dev, cn))

            if client_nonce and (stable_device_id, client_nonce) in seen_client_nonces:
                raise InboxReplayError(f"Replayed client_nonce {client_nonce!r} for {stable_device_id}")

            monotonic_str = str(max_seq + 1)
            core_payload: dict[str, Any] = {
                "capture_id": capture_id,
                "client_nonce": client_nonce or None,
                "content_trust": "UNTRUSTED_SOURCE_TEXT",
                "created_at": utc_now_iso(),
                "device_class_id": device_class_id,
                "hygiene": hygiene,
                "mode": mode,
                "monotonic_nonce": monotonic_str,
                "prev_entry_sha256": prev_hash,
                "sanitized_sha256": sha256_text(sanitized_text),
                "sanitized_text": sanitized_text,
                "schema": "horus.inbox.capture.v1",
                "source_surface": source_surface,
                "stable_device_id": stable_device_id,
                "surface_trust": surface_trust,
                "timestamp_ns": ts_ns_str,
            }
            entry_sha256 = jcs_digest(core_payload)
            record = {**core_payload, "entry_sha256": entry_sha256}
            fh.seek(0, os.SEEK_END)
            fh.write(canonical_jcs(record) + b"\n")
            fh.flush()
            os.fsync(fh.fileno())
        finally:
            if _fcntl is not None:
                _fcntl.flock(fh.fileno(), _fcntl.LOCK_UN)

    return record


def list_inbox_captures(limit: int = 30) -> dict[str, Any]:
    ledger = _ledger_path()
    if not ledger.is_file():
        return {"schema": "horus.inbox.capture-list.v1", "captures": [], "count": 0, "chain_valid": True}
    rows: list[dict[str, Any]] = []
    prev_hash = "0" * 64
    chain_valid = True
    for raw_line in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
        if not raw_line.strip():
            continue
        row = json.loads(raw_line)
        claimed_sha = str(row.get("entry_sha256") or "")
        core = {k: v for k, v in row.items() if k != "entry_sha256"}
        if row.get("prev_entry_sha256") != prev_hash or jcs_digest(core) != claimed_sha:
            chain_valid = False
        prev_hash = claimed_sha
        rows.append(row)
    qual_dir = _inbox_dir() / "qualifications"
    enriched: list[dict[str, Any]] = []
    for row in reversed(rows[-max(1, min(limit, 100)) :]):
        cid = str(row.get("capture_id") or "")
        qfile = qual_dir / f"{cid}.json"
        qual = None
        if qfile.is_file():
            try:
                qual = json.loads(qfile.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                qual = None
        enriched.append({**row, "qualification": qual})
    return {
        "schema": "horus.inbox.capture-list.v1",
        "captures": enriched,
        "count": len(enriched),
        "chain_tip_sha256": prev_hash,
        "chain_valid": chain_valid,
    }


def get_inbox_capture(capture_id: str) -> dict[str, Any]:
    ledger = _ledger_path()
    if ledger.is_file():
        for raw_line in ledger.read_text(encoding="utf-8", errors="replace").splitlines():
            if not raw_line.strip():
                continue
            row = json.loads(raw_line)
            if row.get("capture_id") == capture_id:
                return row
    raise FileNotFoundError(f"Unknown capture_id: {capture_id}")


def qualify_inbox_capture(
    conn: sqlite3.Connection,
    *,
    capture_id: str,
    repos: Sequence[Path],
    body: Mapping[str, Any],
    ollama_provider: Any = None,
    litert_provider: Any = None,
) -> dict[str, Any]:
    """Qualify an immutable inbox capture out-of-model through SYS-024, SYS-025, and dnalang-core."""
    from horus import workbench_api as wb

    capture = get_inbox_capture(capture_id)
    # Strip any <think> / reasoning blocks BEFORE compiler or AST intake
    clean_input = strip_all_reasoning_blocks(str(capture["sanitized_text"]), preserve_code_spans=True).strip()
    target = str(body.get("target") or capture.get("mode") or "dna_circuit").strip().lower()
    candidate_dna = strip_all_reasoning_blocks(str(body.get("candidate_dna") or ""), preserve_code_spans=True).strip()
    candidate_py = strip_all_reasoning_blocks(str(body.get("candidate_python") or ""), preserve_code_spans=True).strip()

    sys024_source_hits = check_sys024_claims(clean_input)
    sys025_report: dict[str, Any] | None = None
    if candidate_py:
        sys025_report = check_sys025_python_ast(candidate_py)

    classification = "PROPOSED_UNVERIFIED_DRAFT"
    lcid_sha256: str | None = None
    pcid_sha256: str | None = None
    source_dna = ""
    compile_report: dict[str, Any] = {}

    if candidate_dna:
        source_dna = candidate_dna
        compile_report = wb.compile_dna_circuit(repos, {"circuit": f"qual_{capture_id[-8:]}", "source_dna": candidate_dna})
    elif target in ("auto", "dna_circuit", "dna", "circuit", "research"):
        resolved = wb.resolve_capture(
            conn,
            repos=repos,
            body={
                "text": clean_input,
                "target_mode": "dna_circuit",
                "source_surface": capture["source_surface"],
                "use_llm": bool(body.get("use_llm", False)),
                "simulate": False,
            },
            ollama_provider=ollama_provider,
            litert_provider=litert_provider,
        )
        source_dna = str(resolved.get("source_dna") or "")
        compile_report = dict(resolved.get("compile") or {})

    proposal_sys024_hits = check_sys024_claims(source_dna + "\n" + candidate_py)
    sys025_clean = True if sys025_report is None else bool(sys025_report.get("clean"))

    if compile_report.get("ok") and not proposal_sys024_hits and sys025_clean:
        classification = "COMPILER_VERIFIED_DNA"
        lcid_sha256 = sha256_text(source_dna)
        pcid_sha256 = sha256_text(str(compile_report.get("openqasm3") or ""))

    qual_record = {
        "schema": "horus.inbox.qualification.v1",
        "capture_id": capture_id,
        "source_entry_sha256": capture["entry_sha256"],
        "qualified_at": utc_now_iso(),
        "classification": classification,
        "lcid_sha256": lcid_sha256,
        "pcid_sha256": pcid_sha256,
        "source_dna": source_dna,
        "compile": compile_report,
        "sys024": {
            "clean": len(proposal_sys024_hits) == 0,
            "proposal_retracted_hits": proposal_sys024_hits,
            "source_retracted_hits": sys024_source_hits,
        },
        "sys025": sys025_report,
    }
    qual_dir = _inbox_dir() / "qualifications"
    qual_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    (qual_dir / f"{capture_id}.json").write_text(json.dumps(qual_record, indent=2), encoding="utf-8")
    return qual_record
