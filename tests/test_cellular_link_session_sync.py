# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for Sprint 07 Section 8: authenticated Alpha–Beta session sync, Tailscale guard & ordered replay."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from horus.db import connect, record_verification_receipt
from horus.link import LinkServer, new_code, validate_link_bind_host
from horus.link.client import (
    HorusLinkClient,
    LinkPinMismatchError,
    LinkTransportError,
    pair_with_code,
)
from horus.protocol.events import SessionEventJournal
from horus.verifier import run_independent_verification


def test_validate_link_bind_host_allows_only_loopback_and_tailscale_cgnat() -> None:
    assert validate_link_bind_host("127.0.0.1") == "127.0.0.1"
    assert validate_link_bind_host("localhost") == "localhost"
    assert validate_link_bind_host("100.88.179.24") == "100.88.179.24"
    assert validate_link_bind_host("100.116.225.71") == "100.116.225.71"
    for forbidden in ("0.0.0.0", "::", "192.168.1.42", "10.0.0.8", "8.8.8.8"):
        with pytest.raises(ValueError, match="Refusing"):
            validate_link_bind_host(forbidden)


def test_authenticated_alpha_beta_session_sync_interrupt_reconnect_and_receipts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    horus_home = tmp_path / "horus_home"
    monkeypatch.setenv("HORUS_HOME", str(horus_home))
    db_path = horus_home / "horus.db"

    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "module.py").write_text("LANG = 'dna::}{::lang'\n", encoding="utf-8")
    (repo / "tests" / "test_module.py").write_text(
        "from module import LANG\n\ndef test_lang() -> None:\n    assert LANG == 'dna::}{::lang'\n",
        encoding="utf-8",
    )
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "init"],
    ):
        subprocess.run(["git", *args], cwd=repo, check=True)

    srv = LinkServer([repo], db_path=db_path, port=0, host="127.0.0.1").start()
    try:
        port = srv.server_address[1]
        base_url = f"https://127.0.0.1:{port}"

        # 1. Wrong TLS pin is rejected immediately before token exchange
        code = new_code()
        with pytest.raises(LinkPinMismatchError):
            pair_with_code(base_url, code=code, pinned_cert_sha256="0" * 64)

        # 2. Valid one-time pairing over pinned TLS issues device token; unpaired token is rejected
        token = pair_with_code(base_url, code=code, pinned_cert_sha256=srv.fingerprint, device_name="Galaxy Z Fold 8")
        bad_client = HorusLinkClient(
            base_url,
            device_token="unpaired_token",
            pinned_cert_sha256=srv.fingerprint,
            cursor_path=tmp_path / "bad_cursors.json",
        )
        with pytest.raises(LinkTransportError) as exc_info:
            bad_client.list_sessions()
        assert exc_info.value.status == 401

        # 3. Node Alpha creates a persistent HORUS conversation
        cursor_file = tmp_path / "alpha_cursors.json"
        alpha = HorusLinkClient(
            base_url,
            device_token=token,
            pinned_cert_sha256=srv.fingerprint,
            cursor_path=cursor_file,
        )
        ident = alpha.runtime_identity()
        assert ident["schema"] == "horus.runtime-identity.v1"
        assert ident["available_capabilities"]["canonical_language"] == "dna::}{::lang"

        created = alpha.create_session(repo=str(repo))
        sid = str(created["session_id"])
        assert sid.startswith("hsess_")

        # 4. Node Beta inspects/resumes the conversation and emits bounded mission events + QCA receipt
        assert srv.sessions is not None
        beta_view = srv.sessions.get_session(sid)
        assert beta_view["session_id"] == sid

        conn = connect(db_path)
        srow = conn.execute(
            "SELECT journal_path FROM tui_engineering_sessions WHERE session_id = ?", (sid,)
        ).fetchone()
        assert srow is not None
        journal = SessionEventJournal(session_id=sid, journal_path=Path(str(srow["journal_path"])))
        journal.emit(
            "message.submitted",
            producer="horus.alpha",
            correlation_id="req_cell_01",
            payload={"text": "Verify dna::}{::lang module invariants", "kind": "task"},
            execution_node="node_alpha",
        )
        journal.emit(
            "task.updated",
            producer="horus.eqd",
            task_id="task_cell_01",
            correlation_id="req_cell_01",
            payload={"task_id": "task_cell_01", "status": "EXECUTING"},
            execution_node="node_beta",
        )

        # Alpha streams the first batch before connectivity drops
        batch1 = alpha.sync_events(sid)
        seqs1 = [int(e["seq"]) for e in batch1]
        assert seqs1 == sorted(seqs1) and len(seqs1) >= 2
        saved_cursor = alpha.cursor_for(sid)
        assert saved_cursor == seqs1[-1]

        # 5. Simulate cellular connectivity drop + Android app backgrounding while Beta runs real verifier & writes receipt
        del alpha
        rcpt = run_independent_verification(
            repo,
            task_id="task_cell_01",
            use_os_sandbox=False,
            timeout_s=30,
        )
        rcpt_id = record_verification_receipt(conn, rcpt)
        conn.close()

        journal.emit(
            "tool.completed",
            producer="horus.engine",
            correlation_id="req_cell_01",
            payload={"tool_name": "read_file", "target": "module.py", "ok": True},
            execution_node="node_beta",
        )
        journal.emit(
            "verification.completed",
            producer="horus.qca",
            task_id="task_cell_01",
            evidence_id=rcpt_id,
            correlation_id="req_cell_01",
            payload={"qca_verdict": "accepted", "verification_receipt_id": rcpt_id},
            execution_node="node_beta",
        )
        journal.emit(
            "task.updated",
            producer="horus.runtime",
            correlation_id="req_cell_01",
            payload={"request_id": "req_cell_01", "kind": "task", "status": "done", "ok": True, "outcome": "VERIFIED_SUCCESS"},
            execution_node="node_beta",
        )

        # 6. App resumes from background & reconnects with persisted cursor -> ordered replay with ZERO duplicates
        alpha_resumed = HorusLinkClient(
            base_url,
            device_token=token,
            pinned_cert_sha256=srv.fingerprint,
            cursor_path=cursor_file,
        )
        assert alpha_resumed.cursor_for(sid) == saved_cursor
        batch2 = alpha_resumed.sync_events(sid)
        seqs2 = [int(e["seq"]) for e in batch2]
        assert len(seqs2) == 3
        assert seqs2 == sorted(seqs2)
        assert set(seqs1).isdisjoint(set(seqs2))
        assert [e["event_type"] for e in batch2] == [
            "tool.completed",
            "verification.completed",
            "task.updated",
        ]
        # Polling again immediately yields 0 duplicate events
        assert alpha_resumed.sync_events(sid) == []

        # 7. Verify persistent session history and execution receipt visibility over the authenticated link
        wf = alpha_resumed.workforce_overview()
        rcpt_ids = [r["receipt_id"] for r in wf["verification_receipts"]]
        assert rcpt_id in rcpt_ids
    finally:
        srv.stop()
