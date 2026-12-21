"""W4 context budgeting, deduplication, checkpoint and capacity regressions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from horus.engine.context import (
    ContextBudgetExceeded,
    detect_context_capacity,
    deduplicate_tool_results,
    enforce_context_budget,
    measure_context,
    tool_result_fingerprint,
)
from horus.engine.loop import run_loop
from horus.engine.ollama_chat import OllamaChat, extract_context_length
from horus.engine.session import Session


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    return repo


def _say(text: str = "done") -> dict[str, Any]:
    return {"content": text, "tool_calls": []}


def _tool(call_id: str, content: str, *, name: str = "read_file") -> dict[str, Any]:
    return {
        "role": "tool",
        "name": name,
        "tool_call_id": call_id,
        "content": content,
        "content_sha256": tool_result_fingerprint(name, content),
    }


def test_measurement_includes_tool_arguments_and_overhead() -> None:
    plain = {"role": "assistant", "content": "x"}
    with_args = {
        "role": "assistant",
        "content": "x",
        "tool_calls": [{"function": {"name": "write_file", "arguments": {"content": "z" * 5000}}}],
    }
    assert measure_context([with_args])["chars"] > 5000
    assert measure_context([with_args])["chars"] > measure_context([plain])["chars"]
    assert measure_context(iter([plain, plain]))["messages"] == 2


def test_duplicate_tool_results_become_references_without_breaking_adjacency() -> None:
    payload = "same payload\n" * 1000
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "objective"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "a"}]},
        _tool("a", payload),
        {"role": "assistant", "content": "", "tool_calls": [{"id": "b"}]},
        _tool("b", payload),
    ]
    compacted, duplicates = deduplicate_tool_results(messages)
    assert duplicates == 1
    assert len(compacted) == len(messages)
    assert compacted[3]["content"] == payload
    assert compacted[5]["deduplicated"] is True
    assert compacted[5]["reference_call_id"] == "a"
    assert compacted[5]["tool_call_id"] == "b"
    assert "sha256=" in compacted[5]["content"]
    assert measure_context(compacted)["chars"] < measure_context(messages)["chars"]


def test_budget_drops_old_tool_rounds_without_user_nudges() -> None:
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "objective and acceptance criteria"},
    ]
    for index in range(6):
        call_id = f"call-{index}"
        messages.append({
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": call_id,
                "function": {"name": "read_file", "arguments": {"path": f"f{index}.py"}},
            }],
        })
        messages.append(_tool(call_id, f"unique-{index}-" + "x" * 4000))
    compacted, stats = enforce_context_budget(messages, 2500, hard_max_chars=4000)
    assert stats["dropped_rounds"] >= 1
    assert stats["compactions"] >= 1
    assert measure_context(compacted)["chars"] <= 2500
    assert compacted[0]["content"] == "system"
    assert compacted[1]["content"] == "objective and acceptance criteria"
    roles = [message["role"] for message in compacted[2:]]
    assert roles == ["assistant", "tool"] * (len(roles) // 2)
    assert not any("nudge" in str(message.get("content", "")).lower() for message in compacted)


def test_run_loop_enforces_hard_budget_before_every_small_read_dispatch(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "large.txt").write_text(
        "".join(f"{index:04d}=" + "x" * 110 + "\n" for index in range(120)),
        encoding="utf-8",
    )
    hard_limit = 12_000
    observed: list[int] = []
    turn = {"n": 0}

    def chat(messages, tools, temperature, num_ctx, num_predict):
        observed.append(measure_context(messages)["chars"])
        assert observed[-1] <= hard_limit
        turn["n"] += 1
        if turn["n"] <= 6:
            return {
                "content": "",
                "tool_calls": [{
                    "id": f"read-{turn['n']}",
                    "function": {
                        "name": "read_file",
                        "arguments": {"path": "large.txt", "offset": (turn["n"] - 1) * 10},
                    },
                }],
            }
        return _say()

    _messages, stats = run_loop(
        repo=repo,
        objective="inspect bounded reads",
        model="fixture",
        session=Session(tmp_path / "hard.jsonl", task="hard", model="fixture"),
        max_turns=8,
        chat_fn=chat,
        compact_max_chars=4_000,
        context_max_chars=hard_limit,
        use_os_sandbox=False,
        enable_structured_tools=False,
    )
    assert len(observed) == 7
    assert max(observed) <= hard_limit
    assert stats.compactions >= 1
    assert stats.context_checkpoints == len(observed)


def test_run_loop_records_each_tool_result_exactly_once(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = Session(tmp_path / "single-recording.jsonl", task="single", model="fixture")
    turns = 0

    def chat(messages, tools, temperature, num_ctx, num_predict):
        nonlocal turns
        turns += 1
        if turns == 1:
            return {
                "content": "",
                "tool_calls": [{
                    "id": "read-once",
                    "function": {"name": "read_file", "arguments": {"path": "calc.py"}},
                }],
            }
        return _say()

    messages, stats = run_loop(
        repo=repo,
        objective="record one result",
        model="fixture",
        session=session,
        max_turns=3,
        chat_fn=chat,
        use_os_sandbox=False,
        enable_structured_tools=False,
    )
    tool_messages = [
        message for message in messages
        if message.get("role") == "tool" and message.get("tool_call_id") == "read-once"
    ]
    journal_records = [
        record for record in session._iter_records()
        if record.get("event") == "tool_result" and record.get("call_id") == "read-once"
    ]
    assert stats.failure_class == "completed"
    assert (len(tool_messages), len(journal_records)) == (1, 1)
    assert journal_records[0]["content_sha256"] == tool_messages[0]["content_sha256"]


def test_session_deduplicates_and_selectively_retrieves_journal_payloads(tmp_path: Path) -> None:
    session = Session(tmp_path / "dedup.jsonl", task="dedup", model="fixture")
    payload = "unique payload\n" * 1000
    first = session.record_tool_result("read_file", "a", True, payload)
    duplicate = session.record_tool_result("read_file", "b", True, payload)
    unique = session.record_tool_result("run_command", "c", False, "ERROR: different failure")
    assert first["content"] == payload
    assert duplicate["deduplicated"] is True
    assert duplicate["reference_call_id"] == "a"
    assert unique["content"] == "ERROR: different failure"
    retrieved = session.tool_result_payload(first["content_sha256"])
    assert retrieved is not None
    assert retrieved["call_id"] == "a"
    assert retrieved["content"] == payload

    large = session.record_tool_result("run_command", "large", True, "z" * 70_000)
    assert large["content_truncated"] is True
    assert large["original_content_chars"] == 70_000
    assert len(large["content"]) <= 65_536
    assert "truncated" in large["content"]
    records = [rec for rec in session._iter_records() if rec.get("event") == "tool_result"]
    assert len(records) == 4
    assert sum(bool(rec.get("deduplicated")) for rec in records) == 1


def test_checkpoint_replay_uses_latest_checkpoint_plus_only_later_events(tmp_path: Path) -> None:
    path = tmp_path / "checkpoint.jsonl"
    session = Session(path, task="checkpoint", model="fixture")
    session.event("llm_turn", content="before checkpoint", tool_calls=[])
    pinned = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "objective"},
        {"role": "assistant", "content": "checkpointed answer"},
    ]
    session.record_context_checkpoint(pinned, {"objective": "objective", "unresolved_errors": []})
    session.event("llm_turn", content="after checkpoint", tool_calls=[])
    session.record_tool_result("read_file", "later", True, "later payload")
    messages = session.messages()
    assert [message.get("content") for message in messages] == [
        "system", "objective", "checkpointed answer", "after checkpoint", "later payload",
    ]
    assert "before checkpoint" not in [message.get("content") for message in messages]

    session.record_context_checkpoint(pinned[:2], {"objective": "objective"})
    session.event("user_message", content="latest user", context_error_summary=True)
    latest = session.messages()
    assert [message.get("content") for message in latest] == ["system", "objective", "latest user"]
    assert latest[-1]["context_error_summary"] is True
    assert session.latest_checkpoint_state() == {"objective": "objective"}


def test_legacy_replay_and_truncated_trailing_line_remain_supported(tmp_path: Path) -> None:
    path = tmp_path / "legacy.jsonl"
    session = Session(path, task="legacy", model="fixture")
    session.event("system_message", content="system")
    session.event("user_message", content="objective")
    session.event("llm_turn", content="legacy answer", tool_calls=[])
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"event":"llm_turn","content":')
    assert [message["content"] for message in session.messages()] == [
        "system", "objective", "legacy answer",
    ]


def test_context_exhaustion_checkpoints_and_resume_preserves_acceptance(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = Session(tmp_path / "resume.jsonl", task="resume", model="fixture")
    calls: list[list[dict[str, Any]]] = []

    def must_not_dispatch(**kwargs):
        calls.append(kwargs["messages"])
        return _say()

    _messages, exhausted = run_loop(
        repo=repo,
        objective="preserve acceptance",
        model="fixture",
        session=session,
        max_turns=2,
        chat_fn=must_not_dispatch,
        context_max_chars=1,
        required_new_tests=["tests/test_new.py"],
        protected_tests=["tests/test_keep.py"],
        use_os_sandbox=False,
        enable_structured_tools=False,
    )
    assert exhausted.failure_class == "context_exhausted"
    assert calls == []
    state = session.latest_checkpoint_state()
    assert state["objective"] == "preserve acceptance"
    assert state["acceptance_criteria"]["required_new_tests"] == ["tests/test_new.py"]
    assert state["acceptance_criteria"]["protected_tests"] == ["tests/test_keep.py"]
    assert state["unresolved_errors"][-1]["fingerprint"] == "context"
    assert state["repository_coverage"]["complete"] is True
    assert state["capacity"]["capacity_tokens"] > 0

    resumed_calls: list[list[dict[str, Any]]] = []

    def resume_chat(messages, tools, temperature, num_ctx, num_predict):
        resumed_calls.append(messages)
        assert any(message.get("context_error_summary") for message in messages)
        return _say("resumed")

    _messages, resumed = run_loop(
        repo=repo,
        objective="preserve acceptance",
        model="fixture",
        session=session,
        max_turns=1,
        chat_fn=resume_chat,
        context_max_chars=50_000,
        use_os_sandbox=False,
        enable_structured_tools=False,
    )
    assert len(resumed_calls) == 1
    assert resumed.context_checkpoints >= 1
    resumed_state = session.latest_checkpoint_state()
    assert resumed_state["acceptance_criteria"]["required_new_tests"] == ["tests/test_new.py"]
    assert resumed_state["acceptance_criteria"]["protected_tests"] == ["tests/test_keep.py"]
    assert any(
        error.get("fingerprint") == "context"
        for error in resumed_state["unresolved_errors"]
    )


def test_capacity_priority_output_reserve_and_probe_parsing() -> None:
    profile = {"context": {"num_ctx": 8192}, "num_ctx": 4096}
    probed = detect_context_capacity(
        "m", num_ctx=16_384, num_predict=4096,
        probed_context_length=32_768, profile=profile,
    )
    assert probed.source == "ollama_show"
    assert probed.capacity_tokens == 32_768
    assert probed.output_budget_tokens == 4096
    assert probed.prompt_budget_tokens == 28_672

    configured = detect_context_capacity(
        "m", num_ctx=16_384, num_predict=4096, max_context_length=65_536,
        auto_compact_threshold=1000, probed_context_length=32_768, profile=profile,
    )
    assert configured.source == "configuration"
    assert configured.capacity_tokens == 65_536
    assert configured.compact_threshold_tokens == 1000

    runtime = detect_context_capacity("m", num_ctx=16_384, profile=profile)
    assert runtime.source == "runtime_num_ctx"
    from_profile = detect_context_capacity("m", profile=profile)
    assert from_profile.source == "profile"
    assert from_profile.capacity_tokens == 8192
    default = detect_context_capacity("m", profile={})
    assert default.source == "default"
    assert default.capacity_tokens == 16_384
    reserved = detect_context_capacity("m", num_ctx=8192, num_predict=99_999, profile={})
    assert reserved.output_budget_tokens == 4096
    assert reserved.prompt_budget_tokens == 4096

    assert extract_context_length({"model_info": {"llama.context_length": 4096}}) == 4096
    assert extract_context_length({
        "model_info": {"llama.context_length": 4096}, "nested": [{"context_length": 4096}],
    }) == 4096
    assert extract_context_length({
        "model_info": {"one.context_length": 4096, "two.context_length": 8192},
    }) is None
    assert extract_context_length({"model_info": {"context_length": -1}}) is None


def test_optional_probe_uses_existing_client_and_no_network_fixture(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = OllamaChat(base_url="http://127.0.0.1:9", timeout_s=2.0)
    monkeypatch.setattr(client, "probe_tags_detailed", lambda: ({}, {}))
    captured: dict[str, Any] = {}

    def fake_request(method, path, payload=None, *, timeout_s=None):
        captured.update(method=method, path=path, payload=payload, timeout_s=timeout_s)
        return {"model_info": {"fixture.context_length": 12_288}}, {}

    monkeypatch.setattr(client, "_request_with_headers", fake_request)
    assert client.probe_context_capacity("fixture") == 12_288
    assert captured == {
        "method": "POST", "path": "/api/show", "payload": {"name": "fixture"}, "timeout_s": 2.0,
    }


def test_pinned_overflow_raises_checkpointable_error() -> None:
    with pytest.raises(ContextBudgetExceeded) as caught:
        enforce_context_budget(
            [{"role": "system", "content": "s" * 100}, {"role": "user", "content": "o" * 100}],
            10,
        )
    assert caught.value.usage["chars"] > 10
    assert len(caught.value.messages) == 2


def test_replayed_failed_result_keeps_error_semantics(tmp_path: Path) -> None:
    session = Session(tmp_path / "error-replay.jsonl", task="errors", model="fixture")
    session.record_tool_result("run_command", "failed", False, "exit=1\nassertion mismatch")
    replayed = session.messages()
    assert replayed[0]["ok"] is False
    compacted, _stats = enforce_context_budget(
        [{"role": "system", "content": "s"}, {"role": "user", "content": "objective"}, *replayed],
        100,
        hard_max_chars=10_000,
    )
    summaries = [message for message in compacted if message.get("context_error_summary")]
    assert summaries
    assert "assertion mismatch" in summaries[-1]["content"]


def test_mid_turn_crash_replay_repairs_dangling_tool_calls_before_dispatch(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = Session(tmp_path / "dangling.jsonl", task="objective", model="fixture")
    session.event("system_message", content="system")
    session.event("user_message", content="objective")
    session.event("llm_turn", content="", tool_calls=[
        {"id": "c1", "function": {"name": "read_file", "arguments": {"path": "calc.py"}}},
        {"id": "c2", "function": {"name": "read_file", "arguments": {"path": "calc.py"}}},
    ])
    session.record_tool_result("read_file", "c1", True, "first result")
    session.event("user_message", content="resume")
    dispatched: list[list[dict[str, Any]]] = []

    def chat(messages, tools, temperature, num_ctx, num_predict):
        dispatched.append(messages)
        for index, message in enumerate(messages):
            if message.get("role") != "assistant":
                continue
            calls = message.get("tool_calls") or []
            for offset, call in enumerate(calls, start=1):
                following = messages[index + offset]
                assert following["role"] == "tool"
                assert following["tool_call_id"] == call["id"]
        return _say()

    run_loop(
        repo=repo,
        objective="objective",
        model="fixture",
        session=session,
        max_turns=1,
        chat_fn=chat,
        use_os_sandbox=False,
        enable_structured_tools=False,
    )
    assert len(dispatched) == 1
    interrupted = [message for message in dispatched[0] if message.get("interrupted")]
    assert len(interrupted) == 1
    assert interrupted[0]["tool_call_id"] == "c2"
    assert interrupted[0]["ok"] is False


def test_tool_schemas_count_toward_hard_dispatch_budget(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = Session(tmp_path / "schemas.jsonl", task="schemas", model="fixture")
    huge_schema = {
        "type": "function",
        "function": {
            "name": "huge_schema",
            "description": "x" * 20_000,
            "parameters": {"type": "object", "properties": {}},
        },
    }
    calls: list[Any] = []
    _messages, stats = run_loop(
        repo=repo,
        objective="schema budget",
        model="fixture",
        session=session,
        max_turns=1,
        chat_fn=lambda **kwargs: calls.append(kwargs) or _say(),
        extra_tools=[(huge_schema, lambda arguments: "unused")],
        context_max_chars=22_000,
        use_os_sandbox=False,
        enable_structured_tools=False,
    )
    assert stats.failure_class == "context_exhausted"
    assert calls == []
    usage = session.latest_checkpoint_state()["context_usage"]
    assert usage["tool_schema_chars"] >= 20_000
    assert usage["chars"] == usage["message_chars"] + usage["tool_schema_chars"]


def test_newest_round_overflow_is_checkpointable_not_amnesia_dispatch() -> None:
    messages = [
        {"role": "system", "content": "system"},
        {"role": "user", "content": "objective"},
        {
            "role": "assistant",
            "content": "",
            "tool_calls": [{
                "id": "large",
                "function": {"name": "write_file", "arguments": {"content": "z" * 5000}},
            }],
        },
        _tool("large", "result"),
    ]
    with pytest.raises(ContextBudgetExceeded, match="Newest-round state was not dispatched"):
        enforce_context_budget(messages, 100, hard_max_chars=2000)


def test_dedup_reference_chain_points_to_original_payload() -> None:
    payload = "payload"
    original = _tool("a", payload)
    reference = dict(original)
    reference.update({
        "tool_call_id": "b",
        "content": "[deduplicated reference]",
        "deduplicated": True,
        "reference_call_id": "a",
    })
    third = _tool("c", payload)
    compacted, duplicates = deduplicate_tool_results([reference, third])
    assert duplicates == 1
    assert compacted[1]["reference_call_id"] == "a"


def test_id_less_legacy_tool_call_gets_interruption_result_and_identity(tmp_path: Path) -> None:
    session = Session(tmp_path / "id-less.jsonl", task="legacy", model="fixture")
    session.event("llm_turn", content="", tool_calls=[
        {"function": {"name": "read_file", "arguments": {"path": "calc.py"}}},
    ])
    messages = session.messages()
    call = messages[0]["tool_calls"][0]
    assert call["id"]
    assert messages[1]["role"] == "tool"
    assert messages[1]["tool_call_id"] == call["id"]
    assert messages[1]["interrupted"] is True


def test_id_less_legacy_call_pairs_existing_result_by_order(tmp_path: Path) -> None:
    session = Session(tmp_path / "id-less-result.jsonl", task="legacy", model="fixture")
    session.event("llm_turn", content="", tool_calls=[
        {"function": {"name": "read_file", "arguments": {"path": "calc.py"}}},
    ])
    session.record_tool_result("read_file", "generated-result-id", True, "payload")
    messages = session.messages()
    assert messages[0]["tool_calls"][0]["id"] == "generated-result-id"
    assert messages[1]["tool_call_id"] == "generated-result-id"
    assert not messages[1].get("interrupted")
