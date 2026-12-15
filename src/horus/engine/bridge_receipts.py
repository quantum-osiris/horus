# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Shared verifier-receipt contract for S1 engine / S2 browser / S3 Windows bridge.

One receipt schema (`horus.verifier-receipt.v1`) across all workstreams, per the
S2/S3 alignment directive. Zero-dependency: includes a minimal RFC 8785 (JCS)
canonicalizer for the I-JSON subset used by receipts (keys sorted by UTF-16 code
units, shortest-form number serialization for integers in the 2^53-1 safe range,
mandatory escaping of control chars and U+0085/U+2028/U+2029). Timestamps/nonces are
decimal strings, never raw floats, for I-JSON safety above 2^53-1.

Release-gate invariants enforced here:
- G-RCPT-01: RFC 8785 event_hash chain (prev_hash linkage + recomputed hash)
- G-RCPT-02: non-vacuous collected_count (PASS requires collected >= 1 and passed == collected)
- G-RCPT-03: PASS requires non-empty SHA-256 source_digests
- G-RCPT-04: attestation_class limited to honest labels (endpoint_observed_heuristic);
  hardware/kernel claims require a separate verifier, not self-report
- S3 may not execute on UNTRUSTED_EXTERNAL surfaces
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

SCHEMA = "horus.verifier-receipt.v1"
ALLOWED_WORKSTREAMS = {"S1_ENGINE", "S2_BROWSER", "S3_WINBRIDGE"}
ALLOWED_ATTESTATION = {"endpoint_observed_heuristic"}
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ReceiptVerificationError(ValueError):
    """Raised when a verifier receipt fails release-gate invariants."""


# --- minimal RFC 8785 JCS canonicalization (I-JSON subset) ---

_ESC = {
    0x08: "\\b", 0x09: "\\t", 0x0A: "\\n", 0x0C: "\\f", 0x0D: "\\r",
    0x22: '\\"', 0x5C: "\\\\",
}


def _jcs_string(s: str) -> str:
    out = ['"']
    for ch in s:
        o = ord(ch)
        if ch in _ESC:
            out.append(_ESC[o])
        elif o < 0x20 or o in (0x85, 0x2028, 0x2029):
            out.append(f"\\u{o:04x}")
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def _jcs_number(n: Any) -> str:
    if isinstance(n, bool):
        raise ReceiptVerificationError("bool is not a JCS number")
    if isinstance(n, int):
        if abs(n) > 2**53 - 1:
            raise ReceiptVerificationError("integer outside RFC 8785 I-JSON 53-bit safe range; use string")
        return str(n)
    if isinstance(n, float):
        if math.isnan(n) or math.isinf(n):
            raise ReceiptVerificationError("NaN/Inf not allowed in I-JSON")
        if n == 0.0:
            return "0"  # RFC 8785: -0.0 serializes as "0"
        if n.is_integer() and abs(n) <= 2**53 - 1:
            return str(int(n))
        # Normalize Python scientific notation toward ECMA-262 Number::toString
        raw = repr(n)
        if "e" in raw or "E" in raw:
            mant, exp = raw.lower().split("e")
            exp_int = int(exp)
            sign = "+" if exp_int >= 0 else "-"
            return f"{mant}e{sign}{abs(exp_int)}"
        return raw
    raise ReceiptVerificationError(f"not a number: {n!r}")


def _jcs(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return _jcs_number(value)
    if isinstance(value, str):
        return _jcs_string(value)
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_jcs(v) for v in value) + "]"
    if isinstance(value, dict):
        # RFC 8785 sorts object keys by UTF-16 code units
        keys = sorted(value.keys(), key=lambda k: k.encode("utf-16-be"))
        return "{" + ",".join(_jcs_string(k) + ":" + _jcs(value[k]) for k in keys) + "}"
    raise ReceiptVerificationError(f"non-JCS type: {type(value)}")


def jcs_dumps(value: Any) -> bytes:
    """RFC 8785 JCS canonical serialization (I-JSON subset used by receipts)."""
    return _jcs(value).encode("utf-8")


def receipt_event_hash(preimage: dict[str, Any]) -> str:
    return hashlib.sha256(jcs_dumps(preimage)).hexdigest()


def verify_horus_bridge_receipt(receipt: dict[str, Any], expected_prev_hash: str) -> str:
    """Verify one receipt against the release gates; returns the computed event_hash."""
    if not isinstance(receipt, dict):
        raise ReceiptVerificationError("receipt must be an object")
    if receipt.get("schema") != SCHEMA:
        raise ReceiptVerificationError("unsupported receipt schema")

    workstream = receipt.get("workstream")
    if workstream not in ALLOWED_WORKSTREAMS:
        raise ReceiptVerificationError(f"unknown workstream: {workstream!r}")

    # G-RCPT-04: honest attestation only
    if receipt.get("attestation_class") not in ALLOWED_ATTESTATION:
        raise ReceiptVerificationError(
            f"disallowed attestation_class: {receipt.get('attestation_class')!r}"
        )

    # S3 must never run on untrusted external surfaces
    if workstream == "S3_WINBRIDGE" and receipt.get("surface_trust") == "UNTRUSTED_EXTERNAL":
        raise ReceiptVerificationError("S3_WINBRIDGE rejects UNTRUSTED_EXTERNAL surface trust")

    # G-RCPT-02: block vacuous green runs
    try:
        collected = int(receipt.get("collected_count", 0))
        passed = int(receipt.get("passed_count", 0))
    except (TypeError, ValueError) as exc:
        raise ReceiptVerificationError(f"non-integer counts: {exc}") from exc
    if receipt.get("verdict") == "PASS" and (collected < 1 or passed != collected):
        raise ReceiptVerificationError(
            f"vacuous or partial PASS forbidden (collected={collected}, passed={passed})"
        )

    # G-RCPT-03: PASS requires non-empty, well-formed SHA-256 source_digests
    digests = receipt.get("source_digests")
    if receipt.get("verdict") == "PASS":
        if not isinstance(digests, dict) or not digests:
            raise ReceiptVerificationError("PASS receipt requires non-empty source_digests")
        for key, sha in digests.items():
            if not isinstance(sha, str) or not SHA256_RE.match(sha):
                raise ReceiptVerificationError(f"invalid SHA-256 digest for {key!r}")

    # G-RCPT-01: hash-chain link + recomputed RFC 8785 event hash
    if receipt.get("prev_hash") != expected_prev_hash:
        raise ReceiptVerificationError("broken prev_hash chain link")
    for field in ("monotonic_nonce", "payload_sha256", "timestamp_ns"):
        v = receipt.get(field)
        if not isinstance(v, str) or not v:
            raise ReceiptVerificationError(f"{field} must be a non-empty decimal string")
    if not isinstance(receipt.get("surface_trust"), str):
        raise ReceiptVerificationError("surface_trust missing")
    preimage = {
        "attestation_class": receipt["attestation_class"],
        "collected_count": collected,
        "cursor_or_target": str(receipt.get("cursor_or_target", "")),
        "monotonic_nonce": str(receipt["monotonic_nonce"]),
        "passed_count": passed,
        "payload_sha256": str(receipt["payload_sha256"]),
        "prev_hash": expected_prev_hash,
        "source_digests": digests if isinstance(digests, dict) else {},
        "surface_trust": str(receipt["surface_trust"]),
        "timestamp_ns": str(receipt["timestamp_ns"]),
        "verdict": str(receipt.get("verdict", "")),
        "workstream": workstream,
    }
    computed = receipt_event_hash(preimage)
    if computed != receipt.get("event_hash"):
        raise ReceiptVerificationError(
            f"RFC 8785 event_hash mismatch: computed {computed}, got {receipt.get('event_hash')!r}"
        )
    return computed


def make_receipt(
    *,
    workstream: str,
    verdict: str,
    collected_count: int,
    passed_count: int,
    cursor_or_target: str,
    payload_sha256: str,
    source_digests: dict[str, str],
    prev_hash: str,
    monotonic_nonce: str,
    timestamp_ns: str,
    surface_trust: str = "SOVEREIGN_LOCAL",
    attestation_class: str = "endpoint_observed_heuristic",
    containment_profile: str = "bwrap_minimal_ro_v1",
    engine_guards: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a receipt and compute its event_hash (chain tip)."""
    receipt: dict[str, Any] = {
        "schema": SCHEMA,
        "workstream": workstream,
        "verdict": verdict,
        "attestation_class": attestation_class,
        "containment_profile": containment_profile,
        "collected_count": collected_count,
        "passed_count": passed_count,
        "cursor_or_target": cursor_or_target,
        "payload_sha256": payload_sha256,
        "source_digests": source_digests,
        "prev_hash": prev_hash,
        "monotonic_nonce": monotonic_nonce,
        "timestamp_ns": timestamp_ns,
        "surface_trust": surface_trust,
        "engine_guards": engine_guards or {},
    }
    preimage = {
        "attestation_class": attestation_class,
        "collected_count": collected_count,
        "cursor_or_target": cursor_or_target,
        "monotonic_nonce": monotonic_nonce,
        "passed_count": passed_count,
        "payload_sha256": payload_sha256,
        "prev_hash": prev_hash,
        "source_digests": source_digests,
        "surface_trust": surface_trust,
        "timestamp_ns": timestamp_ns,
        "verdict": verdict,
        "workstream": workstream,
    }
    receipt["event_hash"] = receipt_event_hash(preimage)
    return receipt
