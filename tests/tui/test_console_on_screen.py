# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""What the operator sees and types in the console, checked on a modelled screen."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from screen import Console, FakeOllama  # noqa: E402

from horus.tui.commands.registry import execute_slash_command  # noqa: E402
from horus.tui.input.completion import expand_safe_file_references  # noqa: E402
from horus.tui.input.composer import ComposerState, TerminalInput, parse_input_chunk  # noqa: E402
from horus.tui.rendering.ansi import graphemes  # noqa: E402
from horus.tui.rendering.prompt import lay_out  # noqa: E402
from horus.tui.rendering.theme import detect_render_profile  # noqa: E402
from horus.tui.runtime import HorusRuntimeController  # noqa: E402

FAMILY = "👨‍👩‍👧"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "math_util.py").write_text("X = 1\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "i"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


# Editing


@pytest.mark.parametrize(
    ("keys", "text", "col"),
    [
        ("abc\x1b[D\x1b[3~", "ab", 2),  # Delete
        ("one two\x1b[1;5Dx", "one xtwo", 5),  # Ctrl+Left
        ("one two\x1b[H\x1bfx", "onex two", 4),  # Home, Alt+f
        ("one two\x01x\x05y", "xone twoy", 9),  # Ctrl+A, Ctrl+E
        ("one two\x1b[1;5D\x0b", "one ", 4),  # Ctrl+K
        ("one two\x1b[1;5D\x15", "two", 0),  # Ctrl+U
        (f"a{FAMILY}\x7f", "a", 1),  # Backspace removes the whole emoji
        (f"a{FAMILY}b\x1b[D\x1b[Dx", f"ax{FAMILY}b", 2),
        ("é\x7f", "", 0),
        ("🇩🇪🇫🇷\x7f", "🇩🇪", 2),
    ],
)
def test_editing_keys(keys: str, text: str, col: int) -> None:
    composer = ComposerState()
    assert parse_input_chunk(composer, keys) == []
    assert (composer.current_text(), composer.col) == (text, col)


def test_input_cut_anywhere_gives_the_same_text() -> None:
    data = f"é日{FAMILY}\x1b[D\x1b[200~/rm\nx\x1b[201~z".encode()
    results = set()
    for cut in range(len(data) + 1):
        composer, keys = ComposerState(), TerminalInput()
        for part in (data[:cut], data[cut:]):
            assert parse_input_chunk(composer, keys.feed(part)) == []
        results.add((composer.current_text(), composer.row, composer.col))
    assert results == {(f"é日/rm\nxz{FAMILY}", 1, 2)}


def test_keys_after_ctrl_c_are_not_joined_to_the_cleared_text(repo: Path, tmp_path: Path) -> None:
    with Console(repo, tmp_path) as con:
        con.wait("❯")
        con.keys("!rm -rf src \x03/exit\r")
        assert con.proc.wait(timeout=20) == 0
    assert (repo / "src" / "math_util.py").is_file()


def test_going_back_through_history_keeps_the_draft() -> None:
    composer = ComposerState(history=["earlier"])
    parse_input_chunk(composer, "draft\x1b[A")
    assert composer.current_text() == "earlier"
    parse_input_chunk(composer, "\x1b[B")
    assert composer.current_text() == "draft"


def test_rows_never_reach_the_last_column_or_split_a_character() -> None:
    line = f"日本{FAMILY}x" * 9
    rows, cursor = lay_out("> ", [line], 0, len(line), 20)
    assert all(width <= 19 for _, width in rows)
    assert "".join(text for text, _ in rows) == "> " + line
    assert [g for text, _ in rows for g in graphemes(text)] == ["> "[0], " ", *graphemes(line)]
    assert cursor == (len(rows) - 1, rows[-1][1])


def test_the_screen_follows_the_editor(repo: Path, tmp_path: Path) -> None:
    with Console(repo, tmp_path, cols=70) as con:
        con.wait("❯")
        con.type("hello world", "❯ hello world")
        con.type("\x1b[D" * 5 + "X", "❯ hello Xworld")
        con.wait(lambda: con.screen.x == 9)
        con.keys("\x03")
        con.wait("input cleared")

        con.type("one\x1b\rtwo\x1b\rthree", "... three")
        assert con.screen.text().endswith("❯ one\n... two\n... three")
        con.type("\x1b[A\x1b[A!", "❯ one!")
        assert con.screen.text().endswith("❯ one!\n... two\n... three")
        con.keys("\x03")
        con.wait(lambda: con.screen.everything().count("input cleared") == 2)

        long = "".join(chr(97 + n % 26) for n in range(150))
        con.keys(long)
        con.wait(lambda: long in con.screen.text().replace("\n", ""))
        for cols in (44, 60):
            con.resize(cols)
            con.read(0.6)
            con.keys("z")
            long += "z"
            con.wait(lambda: long in con.screen.text().replace("\n", ""))
        assert con.screen.text().count("❯ abc") == 1
        con.keys("\x03")
        con.keys("/exit\r")
        assert con.proc.wait(timeout=10) == 0


def test_tab_completes_files_commands_and_arguments(repo: Path, tmp_path: Path) -> None:
    ollama = FakeOllama()
    with Console(repo, tmp_path, "--engine", "native_horus", ollama=ollama.url) as con:
        con.wait("❯")
        con.keys("explain @src/ma\t")
        con.wait(lambda: con.screen.line() == "❯ explain @src/math_util.py")
        con.keys("\x03/mod\t")  # /mode and /model both fit
        con.wait("Completions: /mode, /model")
        con.keys("l\t")
        con.wait(lambda: con.screen.line() == "❯ /model")
        con.keys("be\t")
        con.wait(lambda: con.screen.line() == "❯ /model beta:1")
        con.keys("\r")
        con.wait("Active model switched to `beta:1`")


# A running job


def test_waiting_streaming_tools_errors_and_ctrl_c(repo: Path, tmp_path: Path) -> None:
    ollama = FakeOllama(
        [2.5, "Looking.", {"name": "read_file", "arguments": {"path": "src/math_util.py"}}],
        ["X is", 0.3, " one."],
        ["Starting", 60],
        ["Second answer."],
        *[404] * 8,
    )
    with Console(repo, tmp_path, ollama=ollama.url, cols=90) as con:
        con.wait("❯")
        con.keys("what is X?\r")
        con.wait("is working · 1s · Ctrl+C stops")
        con.wait("X is one.")
        con.wait(lambda: con.screen.line() == "❯")
        assert "proposal recorded" not in con.screen.everything()  # a question is not a proposal
        shown = con.screen.everything()
        # read-only answers are shown whole (no streamed retries), after the tool card
        assert shown.index("read_file") < shown.index("X is one.")
        assert "Ctrl+C stops" not in shown  # the waiting line is gone again
        assert shown.count("read_file") == 1

        con.wait(lambda: con.screen.line() == "❯")
        con.keys("again\r")
        con.wait("Starting")
        con.keys("\x03")
        con.wait("Interrupted active operation")
        con.keys("once more\r")
        con.wait("Second answer.")
        con.wait(lambda: con.screen.line() == "❯")
        con.keys("and now\r")
        con.wait("[UNAVAILABLE] Ollama HTTP 404")
        con.keys("\x04")
        assert con.proc.wait(timeout=10) == 0


def test_text_typed_during_a_job_is_kept_for_the_next_prompt(repo: Path, tmp_path: Path) -> None:
    ollama = FakeOllama(["first", 1.5, " answer"], ["second answer"])
    with Console(repo, tmp_path, ollama=ollama.url) as con:
        con.wait("❯")
        con.keys("one\r")
        con.wait("first")
        con.keys("two\r")
        con.wait("second answer")
    assert "two" in str(ollama.chats[-1]["messages"][-1]["content"])


def test_dashboard_shows_command_output_and_scrolls(repo: Path, tmp_path: Path) -> None:
    with Console(repo, tmp_path, "--dashboard", cols=100, rows=24) as con:
        con.wait("HORUS SOVEREIGN")
        con.keys("/help\r")
        con.wait("Keybindings")
        assert "[Engineering]" not in con.screen.text()
        con.keys("\x1b[5~" * 8)
        con.wait(lambda: "[Engineering]" in con.screen.text())
        con.type("hi", "❯ hi")


# Sessions


def test_a_restarted_console_shows_where_the_session_stopped(repo: Path, tmp_path: Path) -> None:
    ollama = FakeOllama(["The answer is 41."], ["Now 42."])
    with Console(repo, tmp_path, ollama=ollama.url) as con:
        con.wait("❯")
        con.keys("remember 41\r")
        con.wait("proposal recorded")
        con.proc.kill()  # not a clean exit
    with Console(repo, tmp_path, "--resume", ollama=ollama.url) as con:
        con.wait("resumed · last 2 messages")
        con.wait("> remember 41")
        con.wait("The answer is 41.")
        con.type("\x1b[A", "❯ remember 41")
        con.keys(" again\r")
        con.wait("Now 42.")
    assert "The answer is 41." in str(ollama.chats[-1]["messages"])


def _controller(repo: Path, tmp_path: Path, **kw: Any) -> HorusRuntimeController:
    def chat(*_a: Any, **_kw: Any) -> dict[str, Any]:
        return {"content": "done", "prompt_eval_count": 1, "eval_count": 1, "done": True}

    return HorusRuntimeController(repo=repo, db_path=tmp_path / "h.db", use_os_sandbox=False, chat_fn=chat, **kw)


def test_resume_switches_to_the_other_session(repo: Path, tmp_path: Path) -> None:
    plain = detect_render_profile(force_plain=True)
    first = _controller(repo, tmp_path, model="first:1")
    first.run_conversational_objective("from the first session")
    sid = first.state.session_id
    first.close()
    con = _controller(repo, tmp_path, model="second:1")
    try:
        result = execute_slash_command(f"/resume {sid}", con, plain)
        assert result.ok and result.data["switched_session"]
        assert (con.state.session_id, con.model) == (sid, "first:1")
        assert con.prompt_history() == ["from the first session"]
        con.run_conversational_objective("continued")
        assert [m["content"] for m in con.loop_session.messages() if m["role"] == "user"][-1] == "continued"
        assert len([m for m in con.loop_session.messages() if m["role"] == "user"]) == 2

        con.conn.execute("UPDATE tui_engineering_sessions SET workspace_path = '/elsewhere'")
        other = execute_slash_command(f"/resume {sid}", con, plain)
        assert not other.ok and "--repo /elsewhere" in other.text
    finally:
        con.close()


def test_compact_really_shortens_what_the_next_message_sends(repo: Path, tmp_path: Path) -> None:
    plain = detect_render_profile(force_plain=True)
    con = _controller(repo, tmp_path)
    try:
        session = con.loop_session
        session.event("system_message", content="s")
        session.event("user_message", content="u")
        for n in range(10):
            session.event("llm_turn", content=f"step {n}", tool_calls=[])
            session.event("tool_result", name="run_command", call_id=str(n), content="x" * 2500)
        before = con.context_tokens()
        result = execute_slash_command("/compact", con, plain)
        assert result.data["after_tokens"] < before
        assert con.context_tokens() == result.data["after_tokens"]
        sent: list[int] = []

        def chat(*_a: Any, **kw: Any) -> dict[str, Any]:
            sent.append(sum(len(str(m.get("content") or "")) for m in kw["messages"]))
            return {"content": "done", "prompt_eval_count": 1, "eval_count": 1, "done": True}

        con.chat_fn = chat
        con.run_conversational_objective("go on")
        assert sent[0] < 20_000  # 25 000 characters of tool output alone before
    finally:
        con.close()


def test_diff_includes_new_files_but_no_secrets(repo: Path, tmp_path: Path) -> None:
    plain = detect_render_profile(force_plain=True)
    con = _controller(repo, tmp_path)
    try:
        assert execute_slash_command("/diff", con, plain).text == "No changes."
        (repo / "src" / "new.py").write_text("BRAND_NEW = 1\n")
        (repo / ".env").write_text("KEY=canary\n")
        shown = execute_slash_command("/diff", con, plain).text
        assert "BRAND_NEW" in shown and "canary" not in shown
        assert "BRAND_NEW" not in execute_slash_command("/diff src/math_util.py", con, plain).text
        status = subprocess.run(["git", "status", "--short"], cwd=repo, capture_output=True, text=True, check=True).stdout
        assert "?? src/new.py" in status
    finally:
        con.close()


def test_file_references_at_the_end_of_a_sentence_and_with_spaces(repo: Path) -> None:
    (repo / "my notes.md").write_text("n\n")
    _, attached, blocked = expand_safe_file_references('Read @src/math_util.py. Then @"my notes.md", not @"../x y".', repo)
    assert attached == ["src/math_util.py", "my notes.md"]
    assert len(blocked) == 1
