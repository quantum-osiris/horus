# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Offline verification of the unified HORUS Mobile & Workbench APIs, HA-01/HA-02, and LinkServer gates."""

from __future__ import annotations

import json
import ssl
import subprocess
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from horus import link
from horus.inference.base import InferenceRequest, InferenceResponse, ProviderHealth
from horus.server import create_server


class _FakeLocalOllama:
    def __init__(self) -> None:
        self.calls: list[tuple[str | None, str]] = []

    def health(self) -> ProviderHealth:
        return ProviderHealth(
            provider="ollama",
            available=True,
            capability_class="live_inference",
            models=["qwen2.5-coder:7b", "qwen3:8b"],
            resident_models=["qwen2.5-coder:7b"],
            reason="ok",
        )

    def infer(self, req: InferenceRequest) -> InferenceResponse:
        self.calls.append((req.model, req.prompt))
        if req.model == "qwen3:8b":
            text = (
                "- Validate input schema strictly at the service boundary before writing.\n"
                "- Reject concurrent lease collisions using monotonic generation fencing.\n"
            )
        else:
            text = (
                "- Validate input schema strictly at the service boundary before writing.\n"
                "- Cache the parsed repository tree in memory for 30 seconds.\n"
            )
        return InferenceResponse(
            text=text,
            provider="ollama",
            model=req.model or "qwen2.5-coder:7b",
            capability_class="live_inference",
            is_fixture=False,
            receipt_id=f"rcpt_{len(self.calls)}",
            latency_ms=12.5,
            metadata={},
        )


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "src").mkdir()
    (repo / "src/app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    (repo / ".env.local").write_text("SECRET_KEY=never_read_me\n", encoding="utf-8")
    (repo / "TASKS.md").write_text(
        "# Tasks\n- VERIFIED_LOCAL · dev · src/app.py · initial baseline.\n- OPEN · unassigned · src/app.py · add subtraction.\n",
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "test@horus.local"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "Horus Test"], cwd=repo, check=True)
    subprocess.run(["git", "add", "src/app.py", "TASKS.md"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=repo, check=True)


def _http_json(
    url: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    ssl_ctx: ssl.SSLContext | None = None,
) -> tuple[int, dict[str, Any]]:
    headers: dict[str, str] = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=15, context=ssl_ctx) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        return exc.code, json.loads(raw) if raw.startswith("{") else {"raw": raw}


def test_unified_workbench_brief_dual_missions_repo_and_checkpoint(tmp_path: Path, monkeypatch: Any) -> None:
    horus_home = tmp_path / "horus_home"
    horus_home.mkdir()
    monkeypatch.setenv("HORUS_HOME", str(horus_home))

    repo = tmp_path / "sample_repo"
    _init_git_repo(repo)
    fake_ollama = _FakeLocalOllama()

    srv = create_server(
        host="127.0.0.1",
        port=0,
        db_path=horus_home / "horus.db",
        ollama_provider=fake_ollama,  # type: ignore[arg-type]
        repos=[repo],
    )
    assert srv.sessions is not None
    token = srv.sessions.token
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"

    import threading

    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        # 1. Unauthenticated access to workspace brief must fail closed with 401
        code, _ = _http_json(f"{base}/api/brief")
        assert code == 401

        # 2. Daily Brief deterministic aggregation + operator note + local model summary
        code, note_res = _http_json(
            f"{base}/api/brief/notes",
            token=token,
            body={"title": "Review Fold 8 DreamService burn-in shift", "kind": "priority", "due": "Today"},
        )
        assert code == 200 and note_res["note"]["title"].startswith("Review Fold 8")

        code, brief = _http_json(f"{base}/api/brief?period=morning", token=token)
        assert code == 200
        assert brief["schema"] == "horus.daily-brief.v1"
        assert brief["period"] == "morning"
        assert brief["tasks_ledger"]["counts"]["open"] == 1
        assert brief["git_repos"]["repos"][0]["name"] == "sample_repo"
        assert any("DreamService" in p["title"] for p in brief["priorities"]["items"])

        code, summary = _http_json(f"{base}/api/brief/summarize", token=token, body={"period": "morning"})
        assert code == 200
        assert summary["provider"] == "ollama" and summary["is_fixture"] is False

        # 3. Dual Intelligence preserves disagreements explicitly
        code, dual = _http_json(
            f"{base}/api/dual-infer",
            token=token,
            body={
                "prompt": "Design task admission and caching for HORUS.",
                "model_a": "qwen2.5-coder:7b",
                "model_b": "qwen3:8b",
            },
        )
        assert code == 200
        assert dual["schema"] == "horus.dual-intelligence.v1"
        assert dual["same_model_shared_weights"] is False
        assert len(dual["agreements"]) >= 1
        assert len(dual["disagreements"]) >= 2
        analysts = {d["analyst"] for d in dual["disagreements"]}
        assert "A (qwen2.5-coder:7b)" in analysts and "B (qwen3:8b)" in analysts

        # 4. Promote conversation/proposal into persistent Mission + idempotent dedup + conflict check
        mission_payload = {
            "title": "Harden task admission fencing",
            "objective": dual["consolidated_proposal"],
            "source_surface": "android_dual_intelligence",
            "constraints": ["Preserve user edits", "Offline verification"],
            "acceptance_criteria": [
                "Duplicate submission returns identical task_id",
                "Changed requirement resets verified receipt",
            ],
            "write_targets": ["src/app.py"],
            "dedup_key": "mission-key-001",
            "execute_now": False,
        }
        code, m1 = _http_json(f"{base}/api/missions/promote", token=token, body=mission_payload)
        assert code == 200 and m1["deduplicated"] is False
        tid = m1["mission"]["task_id"]
        sid = m1["mission"]["session_id"]
        assert tid.startswith("task_") and sid
        assert len(m1["mission"]["requirements"]) == 2

        code, m2 = _http_json(f"{base}/api/missions/promote", token=token, body=mission_payload)
        assert code == 200 and m2["deduplicated"] is True and m2["mission"]["task_id"] == tid

        # Conflicting objective under same dedup_key must return 400 (HA-02)
        bad_payload = {**mission_payload, "objective": "Completely different objective"}
        code, _ = _http_json(f"{base}/api/missions/promote", token=token, body=bad_payload)
        assert code == 400

        code, mlist = _http_json(f"{base}/api/missions", token=token)
        assert code == 200 and any(m["task_id"] == tid for m in mlist["missions"])

        code, wf = _http_json(f"{base}/api/workforce/overview", token=token)
        assert code == 200 and "agents" in wf and "thoth" in wf and "eqd" in wf and "validated_lessons" in wf

        # 4b. Poisoned multi-line clipboard paste in model parameter heals automatically (Screenshot 1 regression)
        poisoned_model = "Two local-model updates worth flagging for Node Beta:\n\n• Loyal 6GB (fits 12 GB VRAM)"
        code, healed_inf = _http_json(
            f"{base}/api/infer",
            token=token,
            body={"prompt": "Say ready.", "model": poisoned_model, "allow_gpu_contend": True},
        )
        assert code == 200 and healed_inf["model"] == "qwen2.5-coder:7b"

        code, healed_dual = _http_json(
            f"{base}/api/dual-infer",
            token=token,
            body={"prompt": "Check lease safety.", "model_a": poisoned_model, "model_b": "qwen3:8b"},
        )
        assert code == 200 and healed_dual["requested_models_healed"] is True
        assert healed_dual["analyst_a"]["model"] == "qwen2.5-coder:7b"

        # 4c. Workforce bootstrap, mission assignment, EQD deterministic check, mission lifecycle, and read-only terminal
        code, wf_boot = _http_json(f"{base}/api/workforce/action", token=token, body={"action": "bootstrap"})
        assert code == 200 and len(wf_boot["overview"]["agents"]) >= 4 and len(wf_boot["overview"]["courses"]) >= 2
        first_agent = wf_boot["overview"]["agents"][0]["agent_id"]

        code, wf_asgn = _http_json(
            f"{base}/api/workforce/action",
            token=token,
            body={"action": "assign_mission", "agent_id": first_agent, "task_id": tid},
        )
        assert code == 200 and len(wf_asgn["overview"]["assignments"]) == 1

        code, wf_eqd = _http_json(
            f"{base}/api/workforce/action",
            token=token,
            body={"action": "eqd_check", "repo": "sample_repo", "task_id": tid},
        )
        assert code == 200 and wf_eqd["verdict"] in ("accepted", "needs_evidence", "rejected")
        assert len(wf_eqd["overview"]["eqd_reviews"]) >= 1

        code, m_done = _http_json(
            f"{base}/api/missions/action",
            token=token,
            body={"mission_id": tid, "action": "complete"},
        )
        assert code == 200 and m_done["status"] == "completed"

        code, term_ok = _http_json(
            f"{base}/api/terminal/exec",
            token=token,
            body={"command": "horus status", "repo": "sample_repo"},
        )
        assert code == 200 and term_ok["ok"] is True and "sample_repo" in term_ok["output"]

        code, term_deny = _http_json(
            f"{base}/api/terminal/exec",
            token=token,
            body={"command": "echo hacked > pwn.txt", "repo": "sample_repo"},
        )
        assert code == 200 and term_deny["ok"] is False and not (repo / "pwn.txt").exists()

        # 5. Repo tree & file reader serve allowed source and block .env.local / traversal
        code, tree = _http_json(f"{base}/api/repos/tree", token=token)
        assert code == 200
        names = {e["name"] for e in tree["entries"]}
        assert "src" in names and ".env.local" not in names

        code, fdata = _http_json(f"{base}/api/repos/file?path=src/app.py", token=token)
        assert code == 200 and "def add" in fdata["content"]

        code, _ = _http_json(f"{base}/api/repos/file?path=.env.local", token=token)
        assert code == 403
        code, _ = _http_json(f"{base}/api/repos/file?path=../outside.txt", token=token)
        assert code == 403

        # 6. Outside edit + /checkpoint via both POST /checkpoint and "/checkpoint" chat message (Screenshot 4 fix)
        (repo / "src/app.py").write_text("def add(a: int, b: int) -> int:\n    return a + b + 0\n", encoding="utf-8")
        code, cp1 = _http_json(f"{base}/api/sessions/{sid}/checkpoint", token=token, body={"label": "fold8_edit"})
        assert code == 200 and cp1["checkpointed"] is True

        code, cp2 = _http_json(
            f"{base}/api/sessions/{sid}/messages",
            token=token,
            body={"text": "/checkpoint", "kind": "chat"},
        )
        assert code == 200 and cp2["checkpointed"] is True

        # 7. System-wide Capture Broker -> verified dna::}{::lang circuit + OpenQASM 3 + Capture Inbox
        code, cap_res = _http_json(
            f"{base}/api/capture/resolve",
            token=token,
            body={
                "text": "Create a 4-qubit GHZ entanglement chain in dna::}{::lang and verify parity.",
                "target_mode": "dna_circuit",
                "source_surface": "nexus_keyboard",
                "use_llm": False,
            },
        )
        assert code == 200 and cap_res["schema"] == "horus.capture.v1"
        assert "organism CaptureGHZ4" in cap_res["source_dna"]
        assert "dna::}{::lang" in cap_res["source_dna"]
        if cap_res["compile"].get("code") != "UNAVAILABLE":
            assert cap_res["compile"]["ok"] is True
            assert "OPENQASM 3" in cap_res["compile"]["openqasm3"]

        code, cap_list = _http_json(f"{base}/api/capture/list?limit=5", token=token)
        assert code == 200 and cap_list["count"] >= 1
        assert cap_list["captures"][0]["capture_id"] == cap_res["capture_id"]
    finally:
        srv.shutdown()
        srv.server_close()


def test_link_server_admits_paired_phone_for_brief_and_missions(tmp_path: Path, monkeypatch: Any) -> None:
    horus_home = tmp_path / "horus_link_home"
    horus_home.mkdir()
    monkeypatch.setenv("HORUS_HOME", str(horus_home))

    repo = tmp_path / "link_repo"
    _init_git_repo(repo)

    ls = link.LinkServer([repo], db_path=horus_home / "horus.db", port=0)
    ls.start()
    port = ls.server_address[1]
    ctx = ssl._create_unverified_context()
    try:
        # Unpaired device gets 401
        code, _ = _http_json(f"https://127.0.0.1:{port}/api/brief", ssl_ctx=ctx)
        assert code == 401

        # Pair a simulated Fold 8 device
        raw_code = link.new_code()
        nonce = "a1b2c3d4e5f60718"
        c_proof = link.proof(raw_code, "client", nonce, ls.fingerprint)
        code, paired = _http_json(
            f"https://127.0.0.1:{port}/pair",
            body={"nonce": nonce, "name": "SM-F971U1", "proof": c_proof},
            ssl_ctx=ctx,
        )
        assert code == 200 and "token" in paired
        dev_token = paired["token"]

        code, brief = _http_json(f"https://127.0.0.1:{port}/api/brief", token=dev_token, ssl_ctx=ctx)
        assert code == 200 and brief["schema"] == "horus.daily-brief.v1"

        code, promoted = _http_json(
            f"https://127.0.0.1:{port}/api/missions/promote",
            token=dev_token,
            body={"title": "Mobile promoted task", "objective": "Verify paired TLS promotion", "source_surface": "fold8"},
            ssl_ctx=ctx,
        )
        assert code == 200 and promoted["mission"]["source_surface"] == "fold8"
        mid = promoted["mission"]["mission_id"]

        code, m_act = _http_json(
            f"https://127.0.0.1:{port}/api/missions/action",
            token=dev_token,
            body={"mission_id": mid, "action": "complete"},
            ssl_ctx=ctx,
        )
        assert code == 200 and m_act["status"] == "completed"

        code, term_res = _http_json(
            f"https://127.0.0.1:{port}/api/terminal/exec",
            token=dev_token,
            body={"command": "horus status", "repo": "link_repo"},
            ssl_ctx=ctx,
        )
        assert code == 200 and term_res["ok"] is True

        code, inbox_res = _http_json(
            f"https://127.0.0.1:{port}/api/inbox/captures",
            token=dev_token,
            body={"text": "Create a 2-qubit Bell pair in dna::}{::lang", "source_surface": "nexus_keyboard"},
            ssl_ctx=ctx,
        )
        assert code == 200 and inbox_res["schema"] == "horus.inbox.capture.v1"
    finally:
        ls.stop()
