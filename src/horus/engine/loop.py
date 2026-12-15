# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""HORUS agent execution loop.

Mechanism: single authoritative loop modeled on pi's agent-loop (stream of
assistant/tool messages, one LLM call per turn, tool results appended) and
mistral-vibe v2.25.5's legacy loop (max-turns bound, tool-call dispatch).
HORUS additions: repo-map context injection, SEARCH/REPLACE text fallback for
models with weak tool calling, JSONL session recording, failure classification.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .edits import parse_search_replace_blocks
from .ollama_chat import OllamaChat
from .repomap import build_repo_map, read_relevant_files
from .session import Session
from .tools import Toolbox, safe_json, tool_result_message

SYSTEM_PROMPT = """You are HORUS, a local coding engine running on a small on-device model.
Work autonomously on the user's engineering objective inside the repository.

Rules:
- Inspect files with read_file/grep/list_files before editing.
- Edit code with apply_edit (exact SEARCH text from the file) or write_file for new/small files.
- NEVER modify files under tests/ or any test files; the grader uses them.
- Run tests with run_command (e.g. `python3 -m pytest tests -q`; use `python3`, not `python`). If tests fail, read the
  output, fix the code, and re-run. Do not claim success without a passing test run.
- Make the smallest change that satisfies the objective. Do not refactor unrelated code.
- If no source change is needed, say so explicitly and run the tests to prove it.
- When done, briefly summarize the changes and the test result.
If apply_edit fails, re-read the file and retry with the exact current text."""


@dataclass
class LoopStats:
    turns: int = 0
    tool_calls: int = 0
    invalid_tool_calls: int = 0
    edits_applied: int = 0
    edits_failed: int = 0
    llm_errors: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    wall_s: float = 0.0
    failure_class: str = ""
    errors: list[str] = field(default_factory=list)


def _user_message(objective: str, repo: Path, with_files: bool) -> str:
    parts = [f"# Objective\n{objective}\n"]
    rmap = build_repo_map(repo, objective)
    parts.append("# Repository map (ranked by relevance)\n```\n" + (rmap or "(empty)") + "\n```\n")
    if with_files:
        files = read_relevant_files(repo, objective)
        if files:
            parts.append("# Most relevant file contents\n")
            for rel, content in files.items():
                parts.append(f"## {rel}\n```\n{content}\n```\n")
    parts.append(
        "# Instructions\nExplore as needed, make the required changes, run the tests, "
        "and iterate until they pass. Do not modify tests."
    )
    return "\n".join(parts)


def run_loop(
    *,
    repo: Path,
    objective: str,
    model: str,
    client: OllamaChat | None = None,
    session: Session | None = None,
    max_turns: int = 25,
    num_ctx: int = 16384,
    temperature: float = 0.1,
    num_predict: int = 4096,
    think: bool = False,
    with_files: bool = False,
    protect_tests: bool = True,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
) -> tuple[list[dict[str, Any]], LoopStats]:
    """Run the agent loop. Returns (messages, stats). `chat_fn` allows fixture injection."""
    repo = Path(repo).resolve()
    client = client or OllamaChat()
    chat_fn = chat_fn or (lambda **kw: client.chat(model, kw["messages"], tools=kw.get("tools"),
                                                   temperature=kw.get("temperature", temperature),
                                                   num_ctx=kw.get("num_ctx", num_ctx),
                                                   num_predict=kw.get("num_predict", num_predict),
                                                   think=kw.get("think", think)))
    session = session or Session(Path("/tmp/horus-engine-session.jsonl"), task=objective, model=model)
    box = Toolbox(repo, protect_tests=protect_tests)
    tools = box.schemas()

    messages: list[dict[str, Any]] = session.messages()
    if not any(m.get("role") == "system" for m in messages):
        messages.insert(0, {"role": "system", "content": SYSTEM_PROMPT})
        session.event("system_message", content=SYSTEM_PROMPT)
    if not any(m.get("role") == "user" for m in messages):
        um = _user_message(objective, repo, with_files)
        messages.append({"role": "user", "content": um})
        session.event("user_message", content=um)

    stats = LoopStats()
    started = time.monotonic()
    consecutive_failures = 0
    stall_nudges = 0
    PROMISSORY_RE = re.compile(r"\b(I'll|I will|Next,|Let me|Now I|I'm going to)\b", re.I)
    while stats.turns < max_turns:
        stats.turns += 1
        try:
            resp = chat_fn(messages=messages, tools=tools, temperature=temperature,
                           num_ctx=num_ctx, num_predict=num_predict)
        except Exception as exc:  # inference error
            stats.llm_errors += 1
            stats.errors.append(f"llm_error: {exc}")
            session.event("llm_error", error=str(exc))
            if stats.llm_errors >= 3:
                stats.failure_class = "inference_error"
                break
            messages.append({"role": "user", "content": f"Inference error: {exc}. Retry."})
            continue
        stats.prompt_tokens += resp.get("prompt_eval_count") or 0
        stats.completion_tokens += resp.get("eval_count") or 0

        assistant: dict[str, Any] = {"role": "assistant", "content": resp.get("content", "")}
        tool_calls = resp.get("tool_calls") or []
        if tool_calls:
            assistant["tool_calls"] = tool_calls
        session.event("llm_turn", content=resp.get("content", ""), tool_calls=tool_calls,
                      prompt_tokens=resp.get("prompt_eval_count"), completion_tokens=resp.get("eval_count"),
                      latency_ms=resp.get("latency_ms"))
        messages.append(assistant)

        if not tool_calls:
            content = resp.get("content", "")
            stalled = not content.strip() or (not parse_search_replace_blocks(content)
                                              and PROMISSORY_RE.search(content))
            if stalled and stall_nudges < 3:
                # reasoning models can burn the budget thinking and emit nothing; models also
                # stop on promissory text ("I'll now ...") without acting — nudge, don't accept
                stall_nudges += 1
                nudge = ("Stop planning and ACT: make the actual tool call now (read_file, "
                         "apply_edit, write_file or run_command). Do not describe what you will "
                         "do — do it, then run the tests.")
                session.event("user_message", content=nudge)
                messages.append({"role": "user", "content": nudge})
                continue
            # fallback: parse SEARCH/REPLACE blocks from text
            edits = parse_search_replace_blocks(content)
            applied = 0
            for path, search, replace in edits:
                if path is None:
                    continue
                try:
                    out = box.apply_edit(path, search, replace)
                    stats.edits_applied += 1
                    applied += 1
                    session.event("tool_result", name="apply_edit", call_id=f"text-{uuid.uuid4().hex[:8]}",
                                  ok=True, content=out)
                    messages.append(tool_result_message("apply_edit", f"text-{uuid.uuid4().hex[:8]}", True, out))
                except Exception as exc:
                    stats.edits_failed += 1
                    session.event("tool_result", name="apply_edit", call_id="text", ok=False, content=str(exc))
                    messages.append(tool_result_message("apply_edit", "text", False, str(exc)))
            if not edits:
                break  # final answer, no tool calls
            consecutive_failures = 0 if applied else consecutive_failures + 1
            if consecutive_failures >= 3:
                stats.failure_class = "repeated_edit_failure"
                break
            continue

        consecutive_failures = 0
        for call in tool_calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            call_id = call.get("id") or f"call-{uuid.uuid4().hex[:8]}"
            stats.tool_calls += 1
            try:
                args = safe_json(fn.get("arguments", {}))
                if "_raw" in args and name in ("apply_edit", "write_file", "run_command"):
                    raise ValueError(f"arguments not valid JSON object: {args['_raw'][:200]}")
                output = box.dispatch(name, args)
                ok = True
                if name == "apply_edit":
                    stats.edits_applied += 1
            except Exception as exc:
                output = str(exc)
                ok = False
                stats.invalid_tool_calls += 1
                if name == "apply_edit":
                    stats.edits_failed += 1
                stats.errors.append(f"{name}: {exc}")
            session.event("tool_result", name=name, call_id=call_id, ok=ok, content=output[:4000])
            messages.append(tool_result_message(name, call_id, ok, output))

        if stats.invalid_tool_calls >= 8:
            stats.failure_class = "invalid_tool_call_storm"
            break
        if stats.edits_failed >= 5 and stats.edits_applied == 0:
            stats.failure_class = "all_edits_failed"
            break

    stats.wall_s = round(time.monotonic() - started, 1)
    if not stats.failure_class:
        stats.failure_class = "completed" if stats.turns < max_turns else "max_turns"
    session.event("session_end", failure_class=stats.failure_class, stats=stats.__dict__)
    return messages, stats
