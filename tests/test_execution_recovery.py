# SPDX-License-Identifier: Apache-2.0
"""Behavioral regressions for deterministic tool recovery and transient retry."""

from __future__ import annotations

import hashlib
import http.client
import io
import json
import urllib.error
from pathlib import Path
from typing import Any

import pytest

from horus.assimilated.pi_resilience import is_context_overflow_error
from horus.engine.loop import _compute_action_key, run_loop
from horus.engine.ollama_chat import OllamaChat, OllamaChatError
from horus.engine.session import Session
from horus.engine.tools import Toolbox


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8"
    )
    return repo


def _call(name: str, arguments: dict[str, Any], call_id: str = "call") -> dict[str, Any]:
    return {
        "content": "",
        "tool_calls": [
            {"id": call_id, "function": {"name": name, "arguments": arguments}}
        ],
    }


def _say(text: str = "done") -> dict[str, Any]:
    return {"content": text, "tool_calls": []}


def _bad_edit() -> dict[str, Any]:
    return _call(
        "apply_edit",
        {"path": "calc.py", "search": "return a * b", "replace": "return a + b"},
    )


def test_identical_deterministic_failed_edit_is_never_dispatched_twice(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    real_dispatch = Toolbox.dispatch
    dispatches = {"apply_edit": 0}

    def counting_dispatch(self: Toolbox, name: str, arguments: dict[str, Any]) -> str:
        if name == "apply_edit":
            dispatches[name] += 1
        return real_dispatch(self, name, arguments)

    monkeypatch.setattr(Toolbox, "dispatch", counting_dispatch)
    script = iter([_bad_edit() for _ in range(8)])
    messages, stats = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=Session(tmp_path / "repeat.jsonl", task="repeat", model="fixture"),
        max_turns=8,
        chat_fn=lambda **_: next(script, _say()),
        use_os_sandbox=False,
        enable_structured_tools=False,
    )

    assert dispatches["apply_edit"] == 1
    assert stats.failure_class == "repeated_identical_calls"
    assert any(
        "SUPPRESSED" in str(message.get("content") or "")
        for message in messages
        if message.get("role") == "tool"
    )


def test_changed_file_state_requires_a_read_before_identical_retry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    real_dispatch = Toolbox.dispatch
    dispatches = {"apply_edit": 0}

    def counting_dispatch(self: Toolbox, name: str, arguments: dict[str, Any]) -> str:
        if name == "apply_edit":
            dispatches[name] += 1
        return real_dispatch(self, name, arguments)

    monkeypatch.setattr(Toolbox, "dispatch", counting_dispatch)
    turns = {"count": 0}

    def chat(**_: Any) -> dict[str, Any]:
        turns["count"] += 1
        if turns["count"] == 2:
            (repo / "calc.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a * b\n", encoding="utf-8"
            )
        return _bad_edit()

    messages, _ = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=Session(tmp_path / "changed.jsonl", task="changed", model="fixture"),
        max_turns=2,
        chat_fn=chat,
        use_os_sandbox=False,
        enable_structured_tools=False,
    )

    assert dispatches["apply_edit"] == 1
    assert any(
        "read_file" in str(message.get("content") or "")
        and "changed" in str(message.get("content") or "").lower()
        for message in messages
        if message.get("role") == "tool"
    )


def test_edit_mismatch_emits_corrective_action_and_allows_corrected_edit(
    tmp_path: Path,
) -> None:
    repo = _repo(tmp_path)
    script = iter(
        [
            _bad_edit(),
            _call("read_file", {"path": "calc.py", "offset": 0, "limit": 40}, "read"),
            _call(
                "apply_edit",
                {"path": "calc.py", "search": "return a - b", "replace": "return a + b"},
                "corrected",
            ),
            _say(),
        ]
    )
    messages, stats = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=Session(tmp_path / "corrective.jsonl", task="corrective", model="fixture"),
        max_turns=5,
        chat_fn=lambda **_: next(script, _say()),
        use_os_sandbox=False,
        enable_structured_tools=False,
        completion_gate=False,
    )

    assert "return a + b" in (repo / "calc.py").read_text(encoding="utf-8")
    assert stats.edits_applied == 1
    assert any(
        "RECOVERY ACTION: read_file" in str(message.get("content") or "")
        for message in messages
        if message.get("role") == "tool"
    )


def test_action_fingerprint_is_canonical_and_full_length() -> None:
    first = _compute_action_key(
        "apply_edit", {"path": "calc.py", "search": "a", "replace": "b"}
    )
    reordered = _compute_action_key(
        "apply_edit", {"replace": "b", "search": "a", "path": "calc.py"}
    )
    different = _compute_action_key(
        "apply_edit", {"path": "calc.py", "search": "a", "replace": "c"}
    )

    assert first == reordered
    assert len(first) == 64
    assert first != different


def _client(monkeypatch: pytest.MonkeyPatch, retries: int = 2) -> OllamaChat:
    client = OllamaChat(
        "http://127.0.0.1:11434",
        cold_load_retries=retries,
        cold_load_retry_delay_s=0.25,
    )
    monkeypatch.setattr(client, "probe_tags_detailed", lambda: ({}, {}))
    monkeypatch.setattr(client, "probe_version", lambda: (None, {}))
    monkeypatch.setattr(
        "horus.engine.ollama_chat.build_ollama_attestation", lambda **_: {}
    )
    return client


def test_transient_timeout_backoff_is_bounded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(monkeypatch)
    calls = {"count": 0}
    sleeps: list[float] = []

    def always_timeout(*_: Any, **__: Any) -> tuple[dict[str, Any], dict[str, str]]:
        calls["count"] += 1
        raise OllamaChatError("Ollama unreachable at http://127.0.0.1:11434: timed out")

    monkeypatch.setattr(client, "_request_with_headers", always_timeout)
    monkeypatch.setattr("horus.engine.ollama_chat.time.sleep", sleeps.append)
    try:
        client.chat("fixture", [])
    except OllamaChatError:
        pass

    assert calls["count"] == 3
    assert sleeps == [0.25, 0.375]


def test_permanent_http_failure_is_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(monkeypatch, retries=3)
    calls = {"count": 0}
    sleeps: list[float] = []

    def permanent(*_: Any, **__: Any) -> tuple[dict[str, Any], dict[str, str]]:
        calls["count"] += 1
        raise OllamaChatError("Ollama HTTP 400 on /api/chat: bad request")

    monkeypatch.setattr(client, "_request_with_headers", permanent)
    monkeypatch.setattr("horus.engine.ollama_chat.time.sleep", sleeps.append)
    try:
        client.chat("fixture", [])
    except OllamaChatError:
        pass

    assert calls["count"] == 1
    assert sleeps == []


def test_legacy_applied_action_resume_key_remains_valid(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    (repo / "calc.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8"
    )
    arguments = {"path": "calc.py", "search": "return a - b", "replace": "return a + b"}
    legacy_payload = json.dumps(
        {"tool": "apply_edit", "args": arguments}, sort_keys=True, ensure_ascii=False
    )
    legacy_key = hashlib.sha256(legacy_payload.encode("utf-8")).hexdigest()[:24]
    session = Session(tmp_path / "legacy.jsonl", task="legacy", model="fixture")
    session.record_applied_action(legacy_key, "apply_edit", "calc.py")
    real_dispatch = Toolbox.dispatch
    dispatches = {"apply_edit": 0}

    def counting_dispatch(self: Toolbox, name: str, arguments: dict[str, Any]) -> str:
        if name == "apply_edit":
            dispatches[name] += 1
        return real_dispatch(self, name, arguments)

    monkeypatch.setattr(Toolbox, "dispatch", counting_dispatch)
    script = iter([_call("apply_edit", arguments), _say()])
    _, stats = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=session,
        max_turns=3,
        chat_fn=lambda **_: next(script, _say()),
        use_os_sandbox=False,
        enable_structured_tools=False,
        completion_gate=False,
    )

    assert stats.replayed_actions_skipped == 1
    assert dispatches["apply_edit"] == 0


def _flaky_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "flaky",
            "description": "fixture tool",
            "parameters": {"type": "object", "properties": {}},
        },
    }


def test_transient_tool_retry_uses_backoff_and_clears_on_success(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    attempts = {"count": 0}
    sleeps: list[float] = []

    def flaky(_: dict[str, Any]) -> str:
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise TimeoutError("timed out")
        return "ok"

    monkeypatch.setattr("horus.engine.loop.time.sleep", sleeps.append)
    script = iter([_call("flaky", {}), _call("flaky", {}), _call("flaky", {}), _say()])
    _, stats = run_loop(
        repo=repo,
        objective="exercise recovery",
        model="fixture",
        session=Session(tmp_path / "transient.jsonl", task="transient", model="fixture"),
        max_turns=5,
        chat_fn=lambda **_: next(script, _say()),
        extra_tools=[(_flaky_schema(), flaky)],
        use_os_sandbox=False,
        enable_structured_tools=False,
        protect_tests=False,
        completion_gate=False,
    )

    assert attempts["count"] == 3
    assert sleeps == [0.25, 0.5]
    assert stats.recovery_retries == 2
    assert stats.failure_class == "completed"


def test_transient_tool_retry_exhaustion_is_terminal_and_precise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    attempts = {"count": 0}
    sleeps: list[float] = []

    def always_timeout(_: dict[str, Any]) -> str:
        attempts["count"] += 1
        raise TimeoutError("timed out")

    monkeypatch.setattr("horus.engine.loop.time.sleep", sleeps.append)
    script = iter([_call("flaky", {}) for _ in range(5)])
    _, stats = run_loop(
        repo=repo,
        objective="exercise recovery",
        model="fixture",
        session=Session(tmp_path / "exhausted.jsonl", task="exhausted", model="fixture"),
        max_turns=5,
        chat_fn=lambda **_: next(script, _say()),
        extra_tools=[(_flaky_schema(), always_timeout)],
        use_os_sandbox=False,
        enable_structured_tools=False,
        protect_tests=False,
        completion_gate=False,
    )

    assert attempts["count"] == 3
    assert sleeps == [0.25, 0.5]
    assert stats.failure_class == "recovery_exhausted"
    assert "RECOVERY EXHAUSTED" in stats.terminal_failure
    assert "no further retry will be dispatched" in stats.terminal_failure


def test_invalid_timeout_argument_is_not_classified_as_transient(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    attempts = {"count": 0}
    sleeps: list[float] = []

    def invalid(_: dict[str, Any]) -> str:
        attempts["count"] += 1
        raise ValueError("invalid timeout value")

    monkeypatch.setattr("horus.engine.loop.time.sleep", sleeps.append)
    script = iter([_call("flaky", {}), _call("flaky", {})])
    _, stats = run_loop(
        repo=repo,
        objective="exercise recovery",
        model="fixture",
        session=Session(tmp_path / "invalid.jsonl", task="invalid", model="fixture"),
        max_turns=2,
        chat_fn=lambda **_: next(script, _say()),
        extra_tools=[(_flaky_schema(), invalid)],
        use_os_sandbox=False,
        enable_structured_tools=False,
        protect_tests=False,
        completion_gate=False,
    )

    assert attempts["count"] == 1
    assert sleeps == []
    assert stats.deterministic_failures_suppressed == 1


def test_changed_state_allows_identical_retry_only_after_current_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    real_dispatch = Toolbox.dispatch
    dispatches = {"apply_edit": 0}

    def counting_dispatch(self: Toolbox, name: str, arguments: dict[str, Any]) -> str:
        if name == "apply_edit":
            dispatches[name] += 1
        return real_dispatch(self, name, arguments)

    monkeypatch.setattr(Toolbox, "dispatch", counting_dispatch)
    turns = {"count": 0}

    def chat(**_: Any) -> dict[str, Any]:
        turns["count"] += 1
        if turns["count"] == 1:
            return _bad_edit()
        if turns["count"] == 2:
            (repo / "calc.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a * b\n", encoding="utf-8"
            )
            return _bad_edit()
        if turns["count"] == 3:
            return _call("read_file", {"path": "calc.py", "offset": 0, "limit": 40}, "read")
        if turns["count"] == 4:
            return _bad_edit()
        return _say()

    _, stats = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=Session(tmp_path / "changed-read.jsonl", task="changed-read", model="fixture"),
        max_turns=5,
        chat_fn=chat,
        use_os_sandbox=False,
        enable_structured_tools=False,
        completion_gate=False,
    )

    assert dispatches["apply_edit"] == 2
    assert stats.deterministic_failures_suppressed == 1
    assert stats.edits_applied == 1
    assert "return a + b" in (repo / "calc.py").read_text(encoding="utf-8")


def test_rereading_unchanged_state_does_not_enable_identical_failed_edit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path)
    real_dispatch = Toolbox.dispatch
    dispatches = {"apply_edit": 0}

    def counting_dispatch(self: Toolbox, name: str, arguments: dict[str, Any]) -> str:
        if name == "apply_edit":
            dispatches[name] += 1
        return real_dispatch(self, name, arguments)

    monkeypatch.setattr(Toolbox, "dispatch", counting_dispatch)
    script = iter(
        [
            _bad_edit(),
            _call("read_file", {"path": "calc.py", "offset": 0, "limit": 40}, "read"),
            _bad_edit(),
        ]
    )
    _, stats = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=Session(tmp_path / "unchanged-read.jsonl", task="unchanged-read", model="fixture"),
        max_turns=3,
        chat_fn=lambda **_: next(script, _say()),
        use_os_sandbox=False,
        enable_structured_tools=False,
        completion_gate=False,
    )

    assert dispatches["apply_edit"] == 1
    assert stats.deterministic_failures_suppressed == 1


def test_http_error_body_reaches_context_overflow_classifier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(monkeypatch, retries=3)
    body = b'{"error":"prompt exceeds max context length, please reduce it"}'

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise urllib.error.HTTPError(
            "http://127.0.0.1:9/api/chat", 400, "Bad Request", None, io.BytesIO(body),
        )

    monkeypatch.setattr(client._opener, "open", refuse)
    with pytest.raises(OllamaChatError) as caught:
        client._request_with_headers("POST", "/api/chat", payload={})
    assert "prompt exceeds max context length" in str(caught.value)
    assert is_context_overflow_error(str(caught.value)) is True


def test_incomplete_http_error_body_still_raises_ollama_chat_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client(monkeypatch, retries=1)

    class BrokenBody:
        def read(self, *args: Any) -> bytes:
            raise http.client.IncompleteRead(b"partial", 20)

        def close(self) -> None:
            return None

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise urllib.error.HTTPError(
            "http://127.0.0.1:9/api/chat", 500, "Server Error", None, BrokenBody(),
        )

    monkeypatch.setattr(client._opener, "open", refuse)
    with pytest.raises(OllamaChatError, match="HTTP 500"):
        client._request_with_headers("POST", "/api/chat", payload={})
