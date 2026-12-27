# SPDX-License-Identifier: Apache-2.0
"""Command pastes need a separate submit and retain the runtime's usual authorization gates."""
from pathlib import Path
import subprocess

import pytest

from horus.tui import launch_horus_tui
from horus.tui.commands.registry import execute_slash_command
from horus.tui.input.composer import ComposerState, control_input_refusal, parse_input_chunk
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.runtime import HorusRuntimeController

PYTEST = "pytest -v --tb=short tests/test_multityped_seq_ops.py tests/test_frontier_compiler.py tests/test_lcid_pcid.py tests/test_cloud_sim.py tests/test_pcid_adversarial.py"


def paste(text: str) -> str:
    return f"\x1b[200~{text}\x1b[201~"


@pytest.mark.parametrize("command", ["/execute " + PYTEST, "!git status", "/model agy-bonsai-2-27b:4k", "/help"])
def test_pasted_single_line_needs_a_separate_enter(command: str) -> None:
    state = ComposerState()
    assert parse_input_chunk(state, paste(command + "\r\n")) == []
    preview, = parse_input_chunk(state, "\r")
    assert preview.kind == "review" and preview.text == command
    submit, = parse_input_chunk(state, "\r")
    assert submit.kind == "submit" and submit.text.strip() == command
    assert submit.mode == ("shell" if command.startswith("!") else "slash")
    assert submit.transport_provenance == "reviewed_paste"
    assert not control_input_refusal(command, submit.mode, submit.transport_provenance)
    recall, = parse_input_chunk(state, "\x1b[A\r")
    assert recall.kind == "review"


def test_edited_command_requires_fresh_review_and_cancel_discards_it() -> None:
    state = ComposerState()
    assert parse_input_chunk(state, paste("!git status") + "\r")[0].kind == "review"
    changed, = parse_input_chunk(state, " -sb\r")
    assert changed.kind == "review" and changed.text == "!git status -sb"
    state.clear()
    assert parse_input_chunk(state, paste("!git status -sb") + "\r")[0].kind == "review"


def test_refused_approval_stays_inert_on_recall_but_can_be_typed() -> None:
    state = ComposerState()
    line = "/approve auth_abc"
    parse_input_chunk(state, paste(line + "\n") + "\r")
    recalled, = parse_input_chunk(state, "\x1b[A\r")
    assert control_input_refusal(recalled.text, recalled.mode, recalled.transport_provenance)
    typed, = parse_input_chunk(state, line + "\r")
    assert typed.transport_provenance == "typed"
    assert not control_input_refusal(typed.text, typed.mode, typed.transport_provenance)


def test_pasted_draft_stays_marked_after_history_navigation() -> None:
    state = ComposerState(history=["/status"])
    preview, = parse_input_chunk(state, paste("!git status") + "\x1b[A\x1b[B\r")
    assert preview.kind == "review" and preview.text == "!git status"


@pytest.mark.parametrize("command", [
    "/approve auth_abc", "/deny auth_abc", "/execute echo a\n!echo b",
    "!echo first\n/approve auth_xyz", "/execute echo \u202eabc",
])
def test_no_review_path_for_approval_batches_or_invisible_commands(command: str) -> None:
    event, = parse_input_chunk(ComposerState(), paste(command) + "\r")
    assert event.mode == "prompt"
    assert control_input_refusal(event.text, event.mode, event.transport_provenance)


def test_inline_console_reviews_then_submits_the_exact_pytest_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    calls: list[str] = []
    output: list[str] = []

    def run(self, command):
        calls.append(command)
        return {"ok": True, "returncode": 0, "output": "test command routed"}

    monkeypatch.setattr(HorusRuntimeController, "execute_governed_shell", run)
    launch_horus_tui(
        mode="inline", repo=repo, db_path=tmp_path / "db", use_os_sandbox=False,
        scripted_inputs=[paste("/execute " + PYTEST), "\r", "/exit"], output_fn=output.append,
        chat_fn=lambda *a, **kw: pytest.fail("pasted command reached chat"),
    )
    assert calls == [PYTEST]
    assert "Press Enter again" in "\n".join(output)
    assert "test command routed" in "\n".join(output)


def test_execute_requires_review_and_preserves_authorization(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    profile = detect_render_profile(force_plain=True)
    ctrl = HorusRuntimeController(repo=repo, db_path=tmp_path / "db", use_os_sandbox=False)
    try:
        assert execute_slash_command("/execute", ctrl, profile).code == "INVALID_ARGS"
        assert execute_slash_command("/execute echo a\necho b", ctrl, profile).code == "INVALID_ARGS"
        command = "/execute touch check.txt"
        assert execute_slash_command(command, ctrl, profile, transport_provenance="bracketed_paste").code == "DENIED"
        assert not ctrl.auth_broker.pending_requests()
        pending = execute_slash_command(command, ctrl, profile, transport_provenance="reviewed_paste")
        assert pending.data["requires_authorization"]
        req, = ctrl.auth_broker.pending_requests()
        assert req.requested_action == "!touch check.txt"
        approve = f"/approve {req.authorization_id}"
        assert not execute_slash_command(approve, ctrl, profile, transport_provenance="reviewed_paste").ok
        assert not (repo / "check.txt").exists()
        assert execute_slash_command(approve, ctrl, profile).ok
        assert (repo / "check.txt").exists()
        assert not execute_slash_command(approve, ctrl, profile).ok
    finally:
        ctrl.close()


def test_verbose_shell_preview_keeps_test_result_and_start(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    ctrl = HorusRuntimeController(repo=repo, db_path=tmp_path / "db", use_os_sandbox=False)
    try:
        profile = detect_render_profile(force_plain=True)
        command = '''/execute python -c "print('start'); print('x'*6000); print('final result')"'''
        response = execute_slash_command(command, ctrl, profile)
        if response.data.get("requires_authorization"):
            req, = ctrl.auth_broker.pending_requests()
            response = execute_slash_command(f"/approve {req.authorization_id}", ctrl, profile)
        assert response.ok and len(response.data["output"]) > 6000
        finished, = (event for event in ctrl.journal.load_durable_events() if event.event_type == "tool.completed")
        preview = finished.payload["output"]
        assert len(preview) <= 4000
        assert preview.startswith("start") and preview.endswith("final result")
        assert "omitted" in preview
    finally:
        ctrl.close()
