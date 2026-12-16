# SPDX-License-Identifier: Apache-2.0
"""Contract tests for S2 (browser) / S3 (Windows bridge) request schemas.

Maps 1:1 to the release gates in docs/sprints/S2-S3-CONTRACTS.md:
G-CONT-01 loopback-only, G-CONT-02 workspace containment, G-RCPT-02 non-vacuous
assertions, redaction, framing caps, G-GUARD-01 fingerprints, plus receipt-chain
parity with bridge_receipts.py.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from horus.engine.bridge_contracts import (
    MAX_TIMEOUT_MS,
    PAYLOAD_CAP_BYTES,
    ContractViolation,
    guard_fingerprint,
    validate_framing,
    validate_loopback_endpoint,
    validate_navigation_url,
    validate_s2_request,
    validate_s3_request,
    _canonical_within_root,
)
from horus.engine.bridge_receipts import (
    ReceiptVerificationError,
    make_receipt,
    verify_horus_bridge_receipt,
)

PREV = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
WS = "C:\\Users\\osiri\\horus-sandbox\\run-01"


def _s2(**over):
    req = {
        "schema": "horus.s2.browser-req.v1",
        "session_id": "s2-1",
        "monotonic_nonce": "1",
        "action": "navigate",
        "target_url": "http://127.0.0.1:3000/login",
        "selector": None,
        "input_value": None,
        "allowed_origins": ["http://127.0.0.1:3000"],
        "assertions": [],
        "timeout_ms": 5000,
    }
    req.update(over)
    return req


def _s3(**over):
    req = {
        "schema": "horus.s3.winbridge-req.v1",
        "session_id": "s3-1",
        "monotonic_nonce": "1",
        "timestamp_ns": "1765803660123456789",
        "surface_trust": "SOVEREIGN_LOCAL",
        "capability": "probe_health",
        "relative_path": None,
        "executable_id": None,
        "argv": [],
        "uia_selector": None,
        "assertions": [
            {"assertion_id": "a1", "kind": "exit_code_equals", "target": "health", "expected": 0}
        ],
        "signature_ed25519": "ab" * 64,
    }
    req.update(over)
    return req


# --- G-CONT-01: loopback-only endpoints ---

@pytest.mark.parametrize("ep", ["127.0.0.1:8792", "localhost:8792", "[::1]:8792", "http://127.0.0.1:8792"])
def test_loopback_endpoints_accepted(ep):
    host, port = validate_loopback_endpoint(ep, default_port=8792)
    assert port == 8792


@pytest.mark.parametrize("ep", ["0.0.0.0:8792", "192.168.1.10:8794", "example.com:8792", "127.0.0.1:11434", "127.0.0.1:8022"])
def test_non_loopback_or_privileged_rejected(ep):
    with pytest.raises(ContractViolation):
        validate_loopback_endpoint(ep, default_port=8792)


def test_navigation_ssrf_blocked():
    origins = ["http://127.0.0.1:3000"]
    for bad in ("file:///etc/passwd", "http://169.254.169.254/latest/meta-data",
                "http://127.0.0.1:11434/api/chat", "http://127.0.0.1:8022/",
                "https://evil.example.com/"):
        with pytest.raises(ContractViolation):
            validate_navigation_url(bad, origins)
    validate_navigation_url("http://127.0.0.1:3000/login#x", origins)  # ok


# --- G-CONT-02: workspace path containment ---

def test_in_root_paths_normalize():
    assert _canonical_within_root("src/horus/x.py", WS, windows=True) == "src/horus/x.py"
    assert _canonical_within_root("./src/x.py", WS, windows=True) == "src/x.py"
    assert _canonical_within_root("src/../src/x.py", WS, windows=True) == "src/x.py"
    assert _canonical_within_root(
        "C:\\Users\\osiri\\horus-sandbox\\run-01\\src\\x.py", WS, windows=True
    ) == "src/x.py"


@pytest.mark.parametrize("bad", [
    "../secrets.txt",
    "src/../../outside.py",
    "C:\\Users\\osiri\\other\\x.py",
    "\\\\server\\share\\x.py",
    "\\\\?\\C:\\x.py",
    "",
])
def test_escapes_fail_closed(bad):
    with pytest.raises(ContractViolation):
        _canonical_within_root(bad, WS, windows=True)


def test_s3_fs_capability_canonicalizes_relative_path():
    req = validate_s3_request(
        _s3(capability="fs_read_scoped", relative_path="notes/../notes/a.txt"),
        workspace_root_win=WS,
    )
    assert req["relative_path"] == "notes/a.txt"
    with pytest.raises(ContractViolation):
        validate_s3_request(
            _s3(capability="fs_write_scoped", relative_path="..\\..\\evil.txt"),
            workspace_root_win=WS,
        )


# --- request schema validation ---

def test_s2_valid_navigate():
    validate_s2_request(_s2())


def test_s2_unknown_action_rejected():
    with pytest.raises(ContractViolation):
        validate_s2_request(_s2(action="shell"))


def test_s2_dom_assertions_non_vacuous():
    with pytest.raises(ContractViolation):
        validate_s2_request(_s2(action="run_dom_assertions", assertions=[]))
    ok = _s2(action="run_dom_assertions", assertions=[
        {"assertion_id": "a", "kind": "selector_exists", "selector_or_pattern": "#submit", "expected": "1"}
    ])
    validate_s2_request(ok)


def test_s2_password_fill_flagged_for_redaction():
    req = validate_s2_request(_s2(action="fill", selector="#password", input_value="hunter2"))
    assert req.get("input_value_redacted") is True


def test_s2_timeout_cap():
    with pytest.raises(ContractViolation):
        validate_s2_request(_s2(timeout_ms=MAX_TIMEOUT_MS + 1))
    validate_s2_request(_s2(timeout_ms=MAX_TIMEOUT_MS))


def test_s3_rejects_untrusted_surface():
    with pytest.raises(ContractViolation):
        validate_s3_request(_s3(surface_trust="UNTRUSTED_EXTERNAL"), workspace_root_win=WS)


def test_s3_requires_signature_and_nonce():
    with pytest.raises(ContractViolation):
        validate_s3_request(_s3(signature_ed25519=""), workspace_root_win=WS)
    with pytest.raises(ContractViolation):
        validate_s3_request(_s3(monotonic_nonce=""), workspace_root_win=WS)


def test_s3_proc_spawn_needs_allowlist_key_not_raw_command():
    with pytest.raises(ContractViolation):
        validate_s3_request(
            _s3(capability="proc_spawn_allowlisted", executable_id="powershell -Command x"),
            workspace_root_win=WS,
        )
    req = validate_s3_request(
        _s3(capability="proc_spawn_allowlisted", executable_id="git", argv=["status", "--porcelain"]),
        workspace_root_win=WS,
    )
    assert req["executable_id"] == "git"


def test_s3_assertions_non_vacuous():
    with pytest.raises(ContractViolation):
        validate_s3_request(_s3(assertions=[]), workspace_root_win=WS)


def test_s3_unknown_capability_rejected():
    with pytest.raises(ContractViolation):
        validate_s3_request(_s3(capability="reg_add"), workspace_root_win=WS)


# --- framing caps ---

def test_framing_cap():
    validate_framing(b'{"ok": true}\n')
    with pytest.raises(ContractViolation):
        validate_framing(b"x" * (PAYLOAD_CAP_BYTES + 1))
    with pytest.raises(ContractViolation):
        validate_framing(b'{"a":1}\n{"b":2}\n')


# --- G-GUARD-01: repeated-call fingerprint ---

def test_guard_fingerprint_stable_and_sensitive():
    f1 = guard_fingerprint("click", target_url="http://127.0.0.1:3000/a", selector="#x", input_value=None)
    f2 = guard_fingerprint("click", target_url="http://127.0.0.1:3000/a", selector="#x", input_value=None)
    f3 = guard_fingerprint("click", target_url="http://127.0.0.1:3000/b", selector="#x", input_value=None)
    assert f1 == f2 and len(f1) == 64
    assert f1 != f3


# --- receipt parity: S2/S3 receipts flow through the shared verifier ---

def _receipt(workstream, surface_trust):
    return make_receipt(
        workstream=workstream,
        verdict="PASS",
        collected_count=2,
        passed_count=2,
        cursor_or_target="http://127.0.0.1:3000/login#submit" if workstream == "S2_BROWSER" else "uia://notepad",
        payload_sha256="4b227777d4dd1fc61c6f884f48641d02b4d121d3fd328cb08b5531fcacdabf8a",
        source_digests={"dom_snapshot_sha256": "7c" + "0" * 62} if workstream == "S2_BROWSER"
        else {"uia_tree_sha256": "8d" + "0" * 62},
        prev_hash=PREV,
        monotonic_nonce="7",
        timestamp_ns="1765803660123456789",
        surface_trust=surface_trust,
    )


def test_s2_receipt_passes_on_untrusted_external():
    r = _receipt("S2_BROWSER", "UNTRUSTED_EXTERNAL")
    assert verify_horus_bridge_receipt(r, PREV) == r["event_hash"]


def test_s3_receipt_rejected_on_untrusted_external():
    r = _receipt("S3_WINBRIDGE", "UNTRUSTED_EXTERNAL")
    with pytest.raises(ReceiptVerificationError):
        verify_horus_bridge_receipt(r, PREV)


def test_s3_receipt_passes_on_sovereign_local():
    r = _receipt("S3_WINBRIDGE", "SOVEREIGN_LOCAL")
    assert verify_horus_bridge_receipt(r, PREV) == r["event_hash"]


def test_vacuous_pass_rejected():
    r = make_receipt(
        workstream="S2_BROWSER", verdict="PASS", collected_count=0, passed_count=0,
        cursor_or_target="x", payload_sha256="4b" + "0" * 62,
        source_digests={"dom_snapshot_sha256": "7c" + "0" * 62},
        prev_hash=PREV, monotonic_nonce="8", timestamp_ns="1765803660123456790",
        surface_trust="UNTRUSTED_EXTERNAL",
    )
    with pytest.raises(ReceiptVerificationError):
        verify_horus_bridge_receipt(r, PREV)
