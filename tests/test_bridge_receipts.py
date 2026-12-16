# SPDX-License-Identifier: Apache-2.0
"""Contract tests for the shared S1/S2/S3 verifier-receipt schema (horus.verifier-receipt.v1)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from horus.engine.bridge_receipts import (
    ReceiptVerificationError,
    jcs_dumps,
    make_receipt,
    receipt_event_hash,
    verify_horus_bridge_receipt,
)

PREV = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"  # sha256 of empty


def _good_receipt(**over):
    r = make_receipt(
        workstream="S2_BROWSER",
        verdict="PASS",
        collected_count=4,
        passed_count=4,
        cursor_or_target="https://localhost:3000/login#submit",
        payload_sha256="4b227777d4dd1fc61c6f884f48641d02b4d121d3fd328cb08b5531fcacdabf8a",
        source_digests={"dom_snapshot_sha256": "7c4a8d09ca3762af61e59520943dc26494f8941b000000000000000000000000"},
        prev_hash=PREV,
        monotonic_nonce="42",
        timestamp_ns="1765803660123456789",
        surface_trust="UNTRUSTED_EXTERNAL",
    )
    r.update(over)
    return r


def test_jcs_key_order_and_escapes():
    # RFC 8785: keys sorted by UTF-16 code units; control chars escaped
    out = jcs_dumps({"b": 1, "a": "x\u2028y\u0001"}).decode()
    assert out == '{"a":"x\\u2028y\\u0001","b":1}'


def test_valid_receipt_passes():
    r = _good_receipt()
    assert verify_horus_bridge_receipt(r, PREV) == r["event_hash"]


def test_vacuous_pass_rejected():
    r = _good_receipt(collected_count=0, passed_count=0)
    with pytest.raises(ReceiptVerificationError, match="vacuous"):
        verify_horus_bridge_receipt(r, PREV)


def test_partial_pass_rejected():
    r = _good_receipt(collected_count=4, passed_count=3)
    with pytest.raises(ReceiptVerificationError, match="partial PASS"):
        verify_horus_bridge_receipt(r, PREV)


def test_missing_digests_rejected():
    r = _good_receipt(source_digests={})
    with pytest.raises(ReceiptVerificationError, match="source_digests"):
        verify_horus_bridge_receipt(r, PREV)


def test_bad_digest_format_rejected():
    r = _good_receipt(source_digests={"dom": "xyz"})
    with pytest.raises(ReceiptVerificationError, match="SHA-256"):
        verify_horus_bridge_receipt(r, PREV)


def test_dishonest_attestation_rejected():
    r = _good_receipt(attestation_class="hardware_attested")
    with pytest.raises(ReceiptVerificationError, match="attestation_class"):
        verify_horus_bridge_receipt(r, PREV)


def test_s3_untrusted_surface_rejected():
    r = _good_receipt(workstream="S3_WINBRIDGE", surface_trust="UNTRUSTED_EXTERNAL")
    # event_hash won't match after tampering anyway; the surface rule fires first
    with pytest.raises(ReceiptVerificationError, match="UNTRUSTED_EXTERNAL"):
        verify_horus_bridge_receipt(r, PREV)


def test_broken_chain_rejected():
    r = _good_receipt()
    with pytest.raises(ReceiptVerificationError, match="prev_hash"):
        verify_horus_bridge_receipt(r, "0" * 64)


def test_tampered_hash_rejected():
    r = _good_receipt()
    r["cursor_or_target"] = "https://evil.example/"  # tamper without recomputing hash
    with pytest.raises(ReceiptVerificationError, match="event_hash mismatch"):
        verify_horus_bridge_receipt(r, PREV)


def test_unknown_workstream_rejected():
    r = _good_receipt(workstream="S9_QUANTUM")
    with pytest.raises(ReceiptVerificationError, match="workstream"):
        verify_horus_bridge_receipt(r, PREV)


def test_nonce_must_be_string():
    r = _good_receipt(monotonic_nonce=42)
    with pytest.raises(ReceiptVerificationError, match="monotonic_nonce"):
        verify_horus_bridge_receipt(r, PREV)


def test_jcs_negative_zero_and_exponent_parity():
    from horus.engine.bridge_receipts import jcs_dumps

    assert jcs_dumps(-0.0) == b"0"
    assert jcs_dumps(0.0) == b"0"
    # ECMA-262 style exponent normalization: no leading zeros, explicit sign
    assert jcs_dumps(1e-07) == b"1e-7"
    assert jcs_dumps(1.5e21) == b"1.5e+21"


def test_jcs_rejects_unsafe_int():
    from horus.engine.bridge_receipts import jcs_dumps

    with pytest.raises(Exception):
        jcs_dumps(2**53)
