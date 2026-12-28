# SPDX-License-Identifier: Apache-2.0
"""Short console questions must not spend the model context inspecting the repo."""
from types import SimpleNamespace

import pytest

from horus import cli
from horus.tui import runtime
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile

HEADER = """╭─ ◈ H O R U S ─────────────╮
│ Independent Agentic Workforce · Agile Defense Systems LLC │
│ Educated by THOTH · Qualified by Evidence · Governed by Design │
├───────────────────────────┤
│ node Node Beta · Linux x86_64 mode inline │
│ repo workspace (untracked) context 16k window │
│ model OLD_MODEL session hsess_old │
│ engine native_horus │
╰───────────────────────────╯
ℹ Text chat: no project tools or @files. For project work, attach one with /repo /path/to/project.
─ workspace (untracked) · OLD_MODEL · CHAT · no project
❯
❯
  / commands · @ files · ! shell · Tab complete · ^D exit?/"""


@pytest.fixture
def console(tmp_path, monkeypatch):
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "README.md").write_text("original")
    ctrl = runtime.HorusRuntimeController(repo=repo, num_ctx=4096)
    def unexpected(*args, **kwargs):
        pytest.fail("Help must not enter the model, workspace scan or engineering dispatcher")
    monkeypatch.setattr(runtime, "run_loop", unexpected)
    monkeypatch.setattr(runtime, "prompt_block", unexpected)
    monkeypatch.setattr(runtime, "expand_safe_file_references", unexpected)
    monkeypatch.setattr(ctrl, "_run_chat_task", unexpected)
    monkeypatch.setattr(runtime.terminal, "ask", unexpected)
    try:
        yield ctrl
        assert (repo / "README.md").read_text() == "original"
    finally:
        ctrl.close()


@pytest.mark.parametrize("question", [
    "alright horus. what can you do ?", "alright horus. what can you do ??",
    "what can you do?", "Hey, HORUS! How can you help me?", "? What are your capabilities?",
])
def test_what_can_you_do_needs_no_model_or_file_access(console, question):
    console.engine_id = "vibe"
    r = console.run_conversational_objective(question)
    assert r["ok"] and r["read_only"] and "/help" in r["content"] and "/diff" in r["content"]
    assert r["attached_files"] == [] and r["stats"]["edits_applied"] == 0
    assert not console.state.tool_cards and console.checkpointer.count == 0
    assert console.context_tokens() == 0
    assert r["acceptance_state"] != "VERIFIED_SUCCESS"


def test_banner_request_is_art_and_keeps_assignment_identity(console):
    request = "create enhanced ascii art banner for horus"
    reply = console.run_conversational_objective(request, request_id="req_banner")
    assert reply["read_only"] and reply["content"].isascii()
    assert len(reply["content"].splitlines()) >= 4
    assert console.checkpointer.count == 0
    assert console.run_conversational_objective(request, request_id="req_banner")["code"] == "DUPLICATE"
    events = console.journal.load_durable_events()
    completed = [e for e in events if e.event_type == "stream.completed"]
    assert len(completed) == 1 and completed[0].payload["provider"] == "builtin"


def test_pasted_console_is_diagnosed_without_replaying_it(console):
    assert console.proposal_route(HEADER, (HEADER,), "bracketed_paste") == ""
    result = console.run_conversational_objective(HEADER)
    assert result["ok"] and result["read_only"]
    assert "/repo" in result["content"] and "OLD_MODEL" not in result["content"]
    assert "/repo" in console.run_conversational_objective(HEADER + "\n[Stopped without a final answer: context_exhausted]")["content"]


def test_different_scopes_and_explicit_hosted_request(console, monkeypatch):
    console.chat_only = True
    text = console.run_conversational_objective("What can you do?")["content"]
    assert "/repo" in text and "/work" not in text
    console.chat_only = False
    console.provider = "qal"
    text = console.run_conversational_objective("What can you do?")["content"]
    assert "/assist" in text and "/work" not in text
    calls = []
    monkeypatch.setattr(runtime.terminal, "ask", lambda text, cancel: calls.append(text) or "reply")
    result = execute_slash_command("/assist What can you do?", console, detect_render_profile(force_plain=True))
    assert calls == ["What can you do?"] and result.text == "[ASSERTED] reply"


@pytest.mark.parametrize("other", [
    "What can you do about the failing tests?", "Create a HORUS banner in README.md",
    "create enhanced ascii art banner for horus and edit cli.py", "what can you do?\nfix the parser",
    HEADER + "\nExplain what this file does", HEADER + "\n❯ fix the parser", "explain @foo.py", "/work what can you do?",
])
def test_do_not_swallow_real_work(other):
    from horus.tui.intent import console_intent
    assert not console_intent(other)


def test_no_answer_context_error_includes_next_action(console, monkeypatch):
    def exhausted(**kw):
        return [{"role": "user", "content": "x"}], SimpleNamespace(
            failure_class="context_exhausted", llm_errors=0, edits_applied=0,
        )
    monkeypatch.setattr(runtime, "run_loop", exhausted)
    monkeypatch.setattr(runtime, "expand_safe_file_references", lambda text, repo: (text, [], []))
    monkeypatch.setattr(runtime, "prompt_block", lambda *_: "")
    result = console.run_conversational_objective("? Explain the current repo")
    assert not result["ok"] and result["code"] == "NO_ANSWER"
    assert "/compact" in result["error"] and "context" in result["error"].lower()


def test_headless_capability_does_not_start_ollama(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "_start_local_ollama", lambda *_: pytest.fail("started Ollama"))
    assert cli.main(["run", "--repo", str(tmp_path), "what can you do?"]) == 0
    assert "/help" in capsys.readouterr().out
