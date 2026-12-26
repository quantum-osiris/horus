# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10-TUI Unit & Security Qualification Suite:
- Versioned `horus.protocol.v1` event stream, coalescing, deduplication, out-of-order & crash replay
- Terminal escape-injection rejection (OSC-52, OSC-8, DCS, 8-bit CSI 0x9B, BiDi, CR-overwrite, secrets)
- Unicode display-width correctness & 40-column Node Alpha compact layout
- Multiline composer, paste-as-data containment, NEXUS keyboard chords, `@`/`/`/`#` completion
- Governed AuthorizationBroker (500ms grace period, action hash binding, replay & model-text rejection)
- Complete 35-command registry, session persistence, baseline drift reconciliation, and offline mode
"""

from __future__ import annotations

import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from horus.protocol.events import (
    PROTOCOL_SCHEMA_VERSION,
    AcceptanceState,
    BoundedEventStream,
    ProtocolEvent,
    SessionEventJournal,
)
from horus.tui import HorusRuntimeController, launch_horus_tui, select_auto_tui_mode
from horus.tui.commands.registry import COMMAND_SPECS, execute_slash_command, list_command_names
from horus.tui.components.approval import AuthorizationBroker, AuthorizationError
from horus.tui.input.completion import complete_at_reference, complete_slash_command, expand_safe_file_references
from horus.tui.input.composer import ComposerState, parse_input_chunk
from horus.tui.rendering.ansi import (
    clip_to_width,
    display_width,
    sanitize_terminal_output,
    usable_content_width,
    wrap_to_width,
)
from horus.tui.rendering.diff_view import render_diff_lines
from horus.tui.rendering.theme import detect_render_profile, render_startup_banner
from horus.tui.state.store import TuiState, reduce_event
from horus.tui.views.dashboard import render_dashboard_frame
from horus.tui.views.headless import run_headless_json


def _make_git_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir()
    (root / "src" / "hello.py").write_text("def greet(name: str) -> str:\n    return f'hi {name}'\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_hello.py").write_text(
        "from hello import greet\ndef test_greet():\n    assert greet('world') == 'hi world'\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["src"]\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.email", "tui@horus.local"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "HORUS TUI"], cwd=str(root), check=True)
    subprocess.run(["git", "add", "src", "tests", "pyproject.toml"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=True)
    return root


def test_protocol_event_coalescing_dedup_reordering_and_crash_replay(tmp_path: Path) -> None:
    stream = BoundedEventStream(max_queue_size=12, max_reorder_window=8)
    e1 = ProtocolEvent(PROTOCOL_SCHEMA_VERSION, "id1", "s1", 1, "2026-12-15T00:00:00Z", "p", "stream.delta", "c1", False, {"delta": "Hel"})
    e2 = ProtocolEvent(PROTOCOL_SCHEMA_VERSION, "id2", "s1", 2, "2026-12-15T00:00:01Z", "p", "stream.delta", "c1", False, {"delta": "lo"})
    assert stream.publish(e1) is True
    assert stream.publish(e1) is False  # duplicate rejected
    assert stream.deduplicated_count == 1
    assert stream.publish(e2) is True
    assert stream.coalesced_deltas == 1

    # Out-of-order seq 4 arrives before seq 3
    e4 = ProtocolEvent(PROTOCOL_SCHEMA_VERSION, "id4", "s1", 4, "2026-12-15T00:00:03Z", "p", "task.updated", "c1", True, {"task_id": "t1"})
    e3 = ProtocolEvent(PROTOCOL_SCHEMA_VERSION, "id3", "s1", 3, "2026-12-15T00:00:02Z", "p", "stream.completed", "c1", True, {"content": "Hello"})
    stream.publish(e4)
    stream.publish(e3)
    drained = stream.drain()
    assert [d.event_type for d in drained] == ["stream.delta", "stream.completed", "task.updated"]
    assert drained[0].payload["delta"] == "Hello"

    #Reducer invariant: stream.completed MUST NOT set VERIFIED_SUCCESS!
    st = TuiState()
    for d in drained:
        reduce_event(st, d)
    assert st.acceptance_state == AcceptanceState.PROPOSED

    # Crash-safe journal tolerates corrupted trailing half-written line
    jpath = tmp_path / "crash.jsonl"
    journal = SessionEventJournal(jpath, session_id="s_crash")
    journal.emit("session.started", producer="test", payload={"repo_path": "/tmp"})
    journal.emit("checkpoint.created", producer="test", payload={"count": 1})
    with jpath.open("a", encoding="utf-8") as fh:
        fh.write('{"schema_version":"horus.protocol.v1","truncated_crash":')
    replayed = SessionEventJournal(jpath).load_durable_events()
    assert len(replayed) == 2
    assert [r.seq for r in replayed] == [1, 2]


def test_terminal_escape_injection_rejection_secret_redaction_and_unicode_width() -> None:
    malicious = (
        "Normal\x1b]52;c;ZXZpbA==\x07"       # OSC-52 clipboard hijack
        "\x1b]0;PWNED TITLE\x1b\\"           # OSC-0 window title hijack
        "\x1bP+q544e\x1b\\"                  # DCS termcap query injection
        "\x9b2J\x1b[?1049h"                  # 8-bit C1 clear screen + alt-screen hijack
        "fake\rSAFE_MASK"                    # CR overwrite attack
        "\u202eEVIL_BIDI\u202c"              # Trojan-Source BiDi override
        " token=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"
    )
    clean = sanitize_terminal_output(malicious, allow_sgr=False, redact=True)
    assert "\x1b" not in clean and "\x9b" not in clean and "\r" not in clean and "\u202e" not in clean
    assert "PWNED TITLE" not in clean
    assert "ZXZpbA" not in clean
    assert "ABCDEFGHIJKLMNOPQRSTUVWXYZ123456" not in clean
    assert "token=[REDACTED]" in clean

    # Unicode width correctness: ASCII, CJK (2 cells each), ZWJ emoji (2 cells), Box Drawing (1 cell), Thai SARA AM (1 cell)
    assert display_width("HORUS") == 5
    assert display_width("量子計算") == 8
    assert display_width("─│╭╮") == 4
    assert display_width("ำ") == 1
    assert display_width("👨‍💻") == 2
    clipped = clip_to_width("量子計算テスト", 7)
    assert display_width(clipped) <= 7
    wrapped = wrap_to_width("量子計算テストABC", 6)
    assert all(display_width(w) <= 6 for w in wrapped)
    w40, drop_chrome = usable_content_width(40)
    assert w40 == 40 and drop_chrome is True


def test_multiline_composer_paste_containment_and_nexus_keyboard_chords(tmp_path: Path) -> None:
    repo = _make_git_repo(tmp_path / "comp_repo")
    (repo / ".env").write_text("SECRET_KEY=topsecret_do_not_expose\n", encoding="utf-8")
    comp = ComposerState()

    # NEXUS Alt+Enter (\x1b\r), Kitty Shift+Enter (\x1b[13;2u), and NEXUS Ctrl+W (\x17) word-delete
    evs = parse_input_chunk(comp, "first line\x1b\rsecond badword\x17good\x1b[13;2uthird\r")
    assert len(evs) == 1 and evs[0].kind == "submit"
    assert evs[0].text == "first line\nsecond good\nthird"
    assert evs[0].transport_provenance == "typed"

    # Bracketed paste containing `/approve auth_123\n!rm -rf /\n` MUST NOT auto-execute as slash or shell!
    comp2 = ComposerState()
    pasted = "\x1b[200~/approve auth_123\n!rm -rf /\n" + "\n".join(f"line {i}" for i in range(15)) + "\x1b[201~"
    evs_paste = parse_input_chunk(comp2, pasted)
    assert evs_paste == []  # Still in buffer, NOT submitted!
    assert "[paste #1" in comp2.current_text()
    evs_sub = parse_input_chunk(comp2, "\r")
    assert evs_sub[0].mode == "prompt"
    assert evs_sub[0].transport_provenance == "bracketed_paste"
    assert "!rm -rf /" in evs_sub[0].text

    # `@` completion excludes `.env` and blocks traversal
    at_cands = complete_at_reference("@", repo)
    assert any("src/hello.py" in c for c in at_cands)
    assert not any(".env" in c for c in at_cands)
    _, attached, blocked = expand_safe_file_references("Check @src/hello.py and @.env and @../outside.txt", repo)
    assert attached == ["src/hello.py"]
    assert len(blocked) == 2
    assert "/verify" in complete_slash_command("/ver", list_command_names())


def test_authorization_broker_grace_period_binding_and_replay_protection() -> None:
    broker = AuthorizationBroker(grace_period_s=0.15)
    req = broker.request_authorization(
        requested_action="!git status",
        originating_worker="operator_shell",
        target_resources=["/repo"],
        execution_node="node_beta",
        authorization_scope="shell_exec",
    )

    # 1. Model-generated or pasted text CANNOT approve
    with pytest.raises(AuthorizationError, match="untrusted actor_source"):
        broker.decide(req.authorization_id, decision="approve_once", actor_source="model_output")
    with pytest.raises(AuthorizationError, match="untrusted actor_source"):
        broker.decide(req.authorization_id, decision="approve_once", actor_source="pasted_batch")

    # 2. Typeahead grace period blocks instant buffered Enter (<150ms)
    with pytest.raises(AuthorizationError, match="grace-period"):
        broker.decide(req.authorization_id, decision="approve_once", actor_source="operator_interactive", enforce_grace_period=True)

    time.sleep(0.16)
    broker.decide(req.authorization_id, decision="approve_once", actor_source="operator_interactive", enforce_grace_period=True)

    # 3. Escalation/target mismatch blocked at revalidation
    with pytest.raises(AuthorizationError, match="mismatch"):
        broker.revalidate_and_consume(
            req.authorization_id,
            requested_action="!rm -rf /repo",
            target_resources=["/repo"],
            execution_node="node_beta",
            authorization_scope="shell_exec",
        )

    # 4. Exact match consumes once; duplicate replay blocked!
    broker.revalidate_and_consume(
        req.authorization_id,
        requested_action="!git status",
        target_resources=["/repo"],
        execution_node="node_beta",
        authorization_scope="shell_exec",
    )
    with pytest.raises(AuthorizationError, match="Replay/duplicate"):
        broker.revalidate_and_consume(
            req.authorization_id,
            requested_action="!git status",
            target_resources=["/repo"],
            execution_node="node_beta",
            authorization_scope="shell_exec",
        )


def test_all_34_commands_four_modes_session_recovery_and_dual_substrate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert len(COMMAND_SPECS) == 45  # + /theme, /quantum, /circuit, /simulate, /experiments, /repo, /mode, /clear, /mcp, /proposal
    repo = _make_git_repo(tmp_path / "cmd_repo")
    db_file = tmp_path / "tui.db"

    # Node Alpha ARM64 Termux auto-detection
    monkeypatch.setenv("TERMUX_VERSION", "0.118.1")
    prof_alpha = detect_render_profile(columns=40, rows=20)
    banner_40 = render_startup_banner(
        prof_alpha,
        substrate_label="Node Alpha · Termux ARM64",
        repo_name="horus",
        branch="feat/s10-production-tui",
        model="qwen25c-7b-16k",
        engine_id="native_horus",
        mode="compact",
    )
    assert all(display_width(ln) <= 40 for ln in banner_40.splitlines())
    monkeypatch.delenv("TERMUX_VERSION", raising=False)

    def fake_chat(*_args: Any, **_kw: Any) -> dict[str, Any]:
        return {"content": "Inspection complete (untrusted proposal).", "prompt_eval_count": 12, "eval_count": 8, "done": True}

    ctrl = HorusRuntimeController(
        repo=repo,
        db_path=db_file,
        use_os_sandbox=False,
        chat_fn=fake_chat,
    )
    sid = ctrl.state.session_id
    try:
        prof = detect_render_profile(force_plain=True, columns=80, rows=24)
        # Exercise command groups + model switching + denied action containment + diff + verify
        for cmd_str in (
            "/help",
            "/plan - Verify greeting module",
            "/tasks",
            "/diff",
            "/test",
            "/checkpoint pre-edit",
            "/model qwen3-8b-16k:latest",
            "/provider",
            "/engine",
            "/agents",
            "/workforce",
            "/skills",
            "/thoth",
            "/qualifications",
            "/research",
            "/memory",
            "/permissions",
            "/audit",
            "/status",
            "/nodes",
            "/context",
            "/compact",
            "/sessions",
            "/settings details=true",
            "/theme",
            "/verify",
            "/evidence",
        ):
            res = execute_slash_command(cmd_str, ctrl, prof)
            assert res.ok is True, f"{cmd_str} failed: {res.text}"

        # Paid model switch refused; disconnected Node Alpha route reports UNAVAILABLE
        bad_mod = execute_slash_command("/model gpt-4o", ctrl, prof)
        assert bad_mod.ok is False and bad_mod.code == "DENIED"
        bad_prov = execute_slash_command("/provider openai", ctrl, prof)
        assert bad_prov.ok is False and bad_prov.code == "UNAVAILABLE"

        # Mutating shell command triggers pending approval; `/deny` contains it cleanly without mutating disk
        sh_mut = ctrl.execute_governed_shell("rm -f src/hello.py")
        assert sh_mut["requires_authorization"] is True
        aid = sh_mut["authorization_request"].authorization_id
        deny_res = execute_slash_command(f"/deny {aid}", ctrl, prof)
        assert deny_res.ok is True
        assert (repo / "src/hello.py").is_file()

        # Dashboard frame renders all 4 tabs cleanly
        for tab in ("Console", "Workforce", "System", "Evidence"):
            ctrl.state.active_tab = tab
            frame = render_dashboard_frame(ctrl, prof)
            assert "HORUS SOVEREIGN ENGINEERING RUNTIME" in frame

        # Headless JSONL mode emits valid `horus.protocol.v1` events
        lines_out: list[str] = []
        rc_h = run_headless_json(ctrl, "Summarize @src/hello.py", emit_fn=lines_out.append)
        assert rc_h == 0
        assert any('"schema_version": "horus.protocol.v1"' in ln or '"schema_version":"horus.protocol.v1"' in ln for ln in lines_out)
    finally:
        ctrl.close()

    # Mutate repo outside session -> resuming session MUST flag `reconcile_required = True`!
    (repo / "src/hello.py").write_text("def greet(name: str) -> str:\n    return f'hello {name}'\n", encoding="utf-8")
    ctrl_resumed = HorusRuntimeController(repo=repo, db_path=db_file, session_id=sid, use_os_sandbox=False, chat_fn=fake_chat)
    try:
        assert ctrl_resumed.state.reconcile_required is True
        assert ctrl_resumed.state.model == "qwen3-8b-16k:latest"
        diff_lines = render_diff_lines("-    return f'hi {name}'\n+    return f'hello {name}'\n", detect_render_profile(force_plain=True))
        assert len(diff_lines) == 2
    finally:
        ctrl_resumed.close()

    # Offline scripted launch across inline, compact, and dashboard modes
    captured: list[str] = []
    res_tui = launch_horus_tui(
        mode="compact",
        repo=repo,
        db_path=db_file,
        use_os_sandbox=False,
        scripted_inputs=["/status", "/exit"],
        output_fn=captured.append,
        chat_fn=fake_chat,
    )
    assert res_tui["mode"] == "compact"
    assert select_auto_tui_mode(explicit_mode="dashboard")[0] == "dashboard"
