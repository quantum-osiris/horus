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

import hashlib
import json
import os
import re
import shlex
import tempfile
import threading
import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.assimilated.aider_patch import parse_patch_blocks
from horus.assimilated.aider_udiff import find_diffs
from horus.assimilated.gemini_guards import LoopDetector
from horus.assimilated.pi_resilience import is_context_overflow_error, is_truncated_turn
from horus.assimilated.vibe_compaction import (
    drop_oldest_intermediate_round,
    reorder_for_tool_adjacency,
)
from horus.repository import TraversalLimits, TraversalResult
from horus.sandbox_os import SandboxUnavailableError
from horus.task_fence import StaleAssignment, TaskFence
from horus.verifier import run_independent_verification

from .context import (
    ContextBudgetExceeded,
    detect_context_capacity,
    enforce_context_budget,
    initial_chars_per_token,
    measure_context,
    omit_repository_map,
    repository_map_chars,
    tool_schema_chars,
    REPOSITORY_MAP_HEADING,
    REPOSITORY_MAP_OMITTED,
    SMALL_CONTEXT_TOKENS,
)
from .edits import parse_search_replace_blocks
from .ollama_chat import OllamaChat, parse_text_tool_calls
from .recovery import (
    RecoveryDecision,
    ToolRecoveryController,
    canonical_tool_fingerprint,
    capture_file_entry,
    capture_file_state,
    classify_tool_failure,
)
from .repomap import build_repo_map_report, read_relevant_files_report, scan_repo_files
from .session import Session
from .tools import (
    READ_ONLY_REFUSAL,
    ToolError_,
    Toolbox,
    _is_test_runner_invocation,
    _split_shell_segments,
    safe_json,
    tool_result_message,
)
from .transaction import EditTransaction, TransactionError
from .verification import (
    CHECK_TIMEOUT_S,
    CHECK_TOOL_SCHEMA,
    FAILING_STATES,
    MISSING_REJECTION_CASE,
    NO_TESTS,
    OTHER,
    PASSING_STATES,
    SELF_CHECK_FAILED,
    SELF_CHECK_PASSED,
    UNVERIFIED,
    VerificationPlan,
    build_check_command,
    can_self_check,
    classify_run,
    errors_in_script,
    incomplete_work,
    plan_verification,
    python_stubs,
    read_check_report,
    requires_rejection,
    self_check_instruction,
    unchecked_errors,
)

SYSTEM_PROMPT = """You are HORUS, a local coding engine running on a small on-device model.
Work autonomously on the user's engineering objective inside the repository.

Workflow (follow this order):
1. Inspect: if the relevant source file contents are already provided in the prompt, do NOT waste turns re-reading them — edit directly. Otherwise use list_files / grep / read_file.
2. Implement: apply_edit (exact SEARCH text from the file) or write_file for new/small files.
   If the task asks for a new test file, create it with write_file early, not at the end.
3. Verify: run_command `python3 -m pytest tests -q` (use python3, not python) after every
   meaningful change. Read the output. If tests fail, fix the code and re-run.
4. Finish only when the test run passes. Then briefly summarize changes + test result.

Rules:
- NEVER modify existing test files (the grader uses them); creating NEW test files is allowed
  only when the task asks for them.
- Make the smallest change that satisfies the objective. Do not refactor unrelated code.
- Do not claim success without a passing test run.
- If no source change is needed, say so explicitly and run the tests to prove it.
- Before apply_edit on a file not yet in context, read_file the target region and copy SEARCH verbatim. For short files (<80 lines) needing a multi-line rewrite, write_file(path, content, overwrite=True) is also allowed.
- If apply_edit fails, re-read the file and retry with the exact current text.
- Act, don't plan: every reply should contain tool calls, not descriptions of future actions."""

_VERIFY_WITH_TESTS = SYSTEM_PROMPT[SYSTEM_PROMPT.index("3. Verify:"):SYSTEM_PROMPT.index("\nRules:")]
_VERIFY_WITHOUT_TESTS = """3. Verify: this repository has no test suite, so do not call pytest. After editing, call
   check_behavior with 3 to 8 short cases: the objective's examples and rules, and a `raises`
   case for input that must be rejected. Fix the code if a case shows it is wrong.
4. Finish only when that check passes. Then briefly summarize the changes and what you checked.
"""


READ_ONLY_SYSTEM_PROMPT = """You are HORUS, a local coding and engineering assistant running on an on-device model.
This request is READ-ONLY: inspect the repository and answer accurately from verified evidence without modifying any files.

Workflow:
1. Inspect: use list_files, grep, read_file, read_symbol, or locate_symbol to gather exact facts from the repository.
2. Verify facts: cite real file paths, symbols, and line numbers you actually read; never invent files or symbols.
3. Answer clearly and concisely once you have enough evidence. Do not propose or apply file edits."""


_TEXT_CHAT = ("You are HORUS in text chat. Answer directly from this conversation. "
              "No project, files or tools are attached. Never claim to have inspected or executed anything.")


def _defers_inspection(text: str) -> bool:
    """Catch short inspection promises and hand-backs, without rejecting substantive analysis."""
    return bool(re.fullmatch(
        r"(?is)\s*(?:understood[.!]\s*)?(?:i(?:['’]ll| will| can)|let me)\s+"
        r"(?:inspect|review|examine|analy[sz]e|explore|check)\b[^.!?\n]{0,240}[.!]?"
        r"(?:\s+please let me know (?:what|if) [^.!?\n]{1,160}[.!?]?)?\s*", text
    ) or re.fullmatch(
        r"(?is)\s*(?:sure[,!] )?(?:i can (?:answer|help) [^.!?\n]{1,180}\.\s*)?"
        r"please let me know what (?:specific )?(?:information|analysis|details) [^.!?\n]{1,130}[.!?]?\s*", text
    ))


_DEFERRAL_OPENERS = ("understood", "i'll", "i\u2019ll", "i will", "i can", "let me", "sure", "please let me know")
_DEFERRAL_MAX_CHARS = 480  # longer than anything `_defers_inspection` matches


class _AnswerGate:
    """Streams a read-only answer live, except text that may still be a hand-back the loop rejects.

    A reply that opens like "I will inspect ..." is held until it is long enough to be an answer or
    the loop has accepted the turn, so a rejected one never reaches the operator."""

    def __init__(self, sink: Callable[[str], None]) -> None:
        self.sink = sink
        self.drop()

    def drop(self) -> None:
        """Start of a turn, or a rejected one: forget what was held."""
        self.held, self.open = "", False

    def feed(self, token: str) -> None:
        if self.open:
            self.sink(token)
            return
        self.held += token
        text = self.held.lstrip().lower()
        if not text or (len(text) <= _DEFERRAL_MAX_CHARS
                        and any(text.startswith(o) or o.startswith(text) for o in _DEFERRAL_OPENERS)):
            return
        self.release()

    def release(self) -> None:
        self.open = True
        if self.held:
            held, self.held = self.held, ""
            self.sink(held)


def _call_target(args: dict[str, Any]) -> str:
    """What a tool call works on (a path, command or pattern), in one short line."""
    for key in ("path", "file", "file_path", "command", "pattern", "query", "target", "name"):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return " ".join(value.split())[:120]
    edits = args.get("edits")
    if isinstance(edits, list):
        paths = sorted({str(e.get("path")) for e in edits if isinstance(e, dict) and e.get("path")})
        return ", ".join(paths)[:120]
    return ""


def build_system_prompt(plan: VerificationPlan, *, read_only: bool = False) -> str:
    """System prompt whose verification step matches what the repository can actually run."""
    if read_only:
        return READ_ONLY_SYSTEM_PROMPT
    if not plan.has_tests:
        return SYSTEM_PROMPT.replace(_VERIFY_WITH_TESTS, _VERIFY_WITHOUT_TESTS).replace(
            "Do not claim success without a passing test run.",
            "Do not claim success without a passing check.",
        )
    return SYSTEM_PROMPT.replace("python3 -m pytest tests -q", plan.command)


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
    test_runs: int = 0
    first_pass_test_success: bool | None = None
    repeated_errors: int = 0
    deterministic_failures_suppressed: int = 0
    recovery_retries: int = 0
    corrective_actions: int = 0
    terminal_failure: str = ""
    model_digest: str = ""
    attestation_tier: str = ""
    trust_level: str = ""
    cryptographic_attestation: bool = False
    attested: bool = False
    failure_class: str = ""
    compactions: int = 0
    noop_calls_blocked: int = 0
    replayed_actions_skipped: int = 0
    completion_gate_nudges: int = 0
    repaired_json_calls: int = 0
    phase_transitions: list[str] = field(default_factory=list)
    verifier_receipt_id: str = ""
    verifier_outcome_class: str = ""
    source_diff_sha256: str = ""
    sandbox_mode: str = ""
    # What the last edit was checked against: tests_passed / tests_failed / self_check_passed /
    # self_check_failed / unverified. `failure_class="completed"` only means the loop ended normally.
    verification_state: str = UNVERIFIED
    completion_gate_nudges: int = 0
    truncated_turns: int = 0
    context_deduplicated: int = 0
    context_dropped_rounds: int = 0
    context_checkpoints: int = 0
    context_capacity_tokens: int = 0
    context_capacity_source: str = ""
    context_usage_chars: int = 0
    errors: list[str] = field(default_factory=list)


_READ_ONLY_TOOLS = frozenset({"read_file", "list_files", "grep", "read_symbol", "locate_symbol", "check_dead_code", "diff_baseline"})
_MUTATING_FILE_TOOLS = frozenset(
    {"apply_edit", "write_file", "replace_symbol", "insert_import", "add_symbol", "apply_multi_edit", "generate_regression_tests"}
)


def _compact_messages(messages: list[dict[str, Any]], max_chars: int = 28000) -> int:
    """Compact older verbose tool outputs while preserving objective, retrieval reads, and recent turns."""
    total_chars = sum(len(str(m.get("content") or "")) for m in messages)
    if total_chars <= max_chars or len(messages) <= 8:
        return 0
    tail_start = max(2, len(messages) - 6)
    compacted = 0

    # Pass 1 (Gemini-CLI pattern): collapse noisy shell/command/diagnostic tool outputs first,
    # keeping retrieval tool outputs (read_file, grep, list_files, read_symbol) intact.
    for idx in range(2, tail_start):
        msg = messages[idx]
        if msg.get("role") != "tool":
            continue
        tname = str(msg.get("name") or "tool")
        if tname in _READ_ONLY_TOOLS:
            continue
        orig = str(msg.get("content") or "")
        if len(orig) <= 800:
            continue
        msg["content"] = (
            f"[compacted tool output: {tname} ({len(orig)} chars)]\n"
            f"{orig[:350]}\n...\n{orig[-250:]}"
        )
        compacted += 1
        total_chars = sum(len(str(m.get("content") or "")) for m in messages)
        if total_chars <= max_chars:
            break

    # Pass 2: if still over budget, trim retrieval outputs (>800 chars)
    if total_chars > max_chars:
        for idx in range(2, tail_start):
            msg = messages[idx]
            if msg.get("role") != "tool":
                continue
            tname = str(msg.get("name") or "tool")
            if tname not in _READ_ONLY_TOOLS:
                continue
            orig = str(msg.get("content") or "")
            if len(orig) <= 800:
                continue
            msg["content"] = (
                f"[compacted tool output: {tname} ({len(orig)} chars)]\n"
                f"{orig[:350]}\n...\n{orig[-250:]}"
            )
            compacted += 1
            total_chars = sum(len(str(m.get("content") or "")) for m in messages)
            if total_chars <= max_chars:
                break

    # Pass 3: drop oldest intermediate exchange while pinning system + initial user objective
    while sum(len(str(m.get("content") or "")) for m in messages) > max_chars and len(messages) > 6:
        pruned = drop_oldest_intermediate_round(messages)
        if pruned is None or len(pruned) >= len(messages):
            break
        messages[:] = reorder_for_tool_adjacency(pruned)
        compacted += 1
    return compacted


def _is_test_command(cmd_str: str) -> bool:
    for seg in _split_shell_segments(cmd_str or ""):
        try:
            tokens = shlex.split(seg)
        except ValueError:
            tokens = seg.split()
        if _is_test_runner_invocation(tokens):
            return True
    return False


def _compute_action_key(name: str, args: dict[str, Any]) -> str:
    """Canonical fingerprint for new applied-action and recovery records."""
    return canonical_tool_fingerprint(name, args)


def _legacy_compute_action_key(name: str, args: dict[str, Any]) -> str:
    """Read-only compatibility for applied-action records written by older HORUS."""
    payload = json.dumps({"tool": name, "args": args}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def _disk_matches_applied_action(box: Toolbox, name: str, args: dict[str, Any]) -> bool:
    if name == "apply_multi_edit":
        edits = args.get("edits")
        if not isinstance(edits, list) or not edits:
            return False
        for item in edits:
            if not isinstance(item, dict):
                return False
            rel = str(item.get("path") or "").strip()
            if not rel:
                return False
            try:
                target = box._resolve(rel, allow_nonexistent=True)
                if not target.is_file():
                    return False
                cur = target.read_text(encoding="utf-8", errors="replace")
            except Exception:
                return False
            if "new_code" in item and str(item["new_code"]).strip():
                if str(item["new_code"]).strip() not in cur:
                    return False
            elif "replace" in item and str(item["replace"]):
                if str(item["replace"]) not in cur:
                    return False
        return True

    rel = str(args.get("path") or "").strip()
    if not rel:
        return False
    try:
        target = box._resolve(rel, allow_nonexistent=True)
    except Exception:
        return False
    if not target.is_file():
        return False
    try:
        current = target.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    if name == "write_file":
        return current == str(args.get("content") or "")
    if name == "apply_edit":
        replace = str(args.get("replace") or "")
        search = str(args.get("search") or "")
        if replace and replace in current:
            if not search or search == replace or search not in current:
                return True
    if name == "replace_symbol":
        new_code = str(args.get("new_code") or "").strip()
        return bool(new_code and new_code in current)
    if name == "insert_import":
        stmt = str(args.get("import_stmt") or "").strip()
        return bool(stmt and stmt in current)
    if name == "add_symbol":
        code = str(args.get("code") or "").strip()
        return bool(code and code in current)
    if name == "generate_regression_tests":
        return target.is_file() and bool(current.strip())
    return False


def _user_message(objective: str, repo: Path, with_files: bool, memory_context: str = "",
                  plan: VerificationPlan | None = None, *, read_only: bool = False,
                  limits: TraversalLimits | None = None, scan: TraversalResult | None = None,
                  map_chars: int = 6000) -> str:
    parts = [f"# Objective\n{objective}\n"]
    if memory_context.strip():
        parts.append(f"# Retrieved Verified Experience\n{memory_context.strip()}\n")
    result = scan or scan_repo_files(repo, limits=limits)
    if map_chars > 0:
        rmap, _map_coverage = build_repo_map_report(
            repo, objective, max_chars=map_chars, limits=limits, scan=result, include_notice=False
        )
    else:
        rmap = REPOSITORY_MAP_OMITTED
    parts.append(REPOSITORY_MAP_HEADING + (rmap or "(empty)") + "\n```\n")
    if with_files:
        files, _file_coverage = read_relevant_files_report(
            repo, objective, limits=limits, scan=result
        )
        if files:
            parts.append("# Most relevant file contents\n")
            for rel, content in files.items():
                parts.append(f"## {rel}\n```\n{content}\n```\n")
    notice = result.notice()
    if notice:
        parts.append("# Repository coverage\n" + notice)
    if read_only:
        parts.append(
            "# Instructions\nInspect the repository using read-only tools as needed and answer the "
            "objective directly from verified repository facts. Do not modify any files."
        )
    elif plan is not None and not plan.has_tests:
        parts.append(
            "# Instructions\nExplore as needed and make the required changes. There is no test suite: "
            "check your code against every statement in the objective with check_behavior, and iterate "
            "until every case passes."
        )
    else:
        parts.append(
            "# Instructions\nExplore as needed, make the required changes, run the tests, "
            "and iterate until they pass. Do not modify existing test files."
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
    num_ctx: int | None = None,
    temperature: float = 0.1,
    num_predict: int = 4096,
    think: bool = False,
    with_files: bool = False,
    protect_tests: bool = True,
    allow_new_tests: bool = False,
    memory_context: str = "",
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    verify_command: list[str] | None = None,
    protected_tests: list[str] | None = None,
    required_new_tests: list[str] | None = None,
    extra_tools: list[tuple[dict[str, Any], Callable[[dict[str, Any]], str]]] | None = None,
    tool_registrars: list[Callable[[Toolbox], None]] | None = None,
    compact_max_chars: int = 28000,
    context_max_chars: int | None = None,
    max_context_length: int | None = None,
    auto_compact_threshold: int | None = None,
    detect_model_context: bool = False,
    use_os_sandbox: bool = True,
    require_os_sandbox: bool = False,
    permitted_files: Sequence[str] | None = None,
    enable_structured_tools: bool = True,
    read_only: bool = False,
    text_only: bool = False,
    question_runs_tests: bool = True,
    dynamic_tool_exposure: bool = False,
    append_user_turn: bool = False,
    completion_gate: bool = False,
    deadline_s: float | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    on_token: Callable[[str], None] | None = None,
    repository_limits: TraversalLimits | None = None,
    task_fence: TaskFence | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[list[dict[str, Any]], LoopStats]:
    """Run the agent loop. Returns (messages, stats). `chat_fn` allows fixture injection.

    `cancel_event` stops the loop before the next model call or tool (failure class "cancelled").
    Whoever sets it also ends what is running: `ollama_chat.abort_active_chats()` for the model
    call and `sandbox_os.stop_active_processes()` for a command.

    `completion_gate` sends an unfinished or unchecked final answer back to the model (at most
    three times). Leave it off when the caller verifies independently and redispatches itself.
    """
    from horus.quality.procedures import not_a_project

    repo = Path(repo).resolve()
    # Text only: chat outside a project, or a request to draft a prompt (answered without tools).
    text_only = read_only and (bool(text_only) or bool(not_a_project(repo)))
    try:
        from .structured_tools import recover_incomplete_transactions

        with task_fence.guard() if task_fence else nullcontext():
            if not text_only:
                recover_incomplete_transactions(repo)
    except OSError:
        pass
    repository_scan = scan_repo_files(repo, limits=repository_limits)
    client = client or OllamaChat()
    probed_context_length: int | None = None
    probe_error = ""
    if detect_model_context and chat_fn is None:
        try:
            probed_context_length = client.probe_context_capacity(model)
        except Exception as exc:  # optional probe: static profile remains authoritative fallback
            probe_error = str(exc)
    capacity = detect_context_capacity(
        model,
        num_ctx=num_ctx,
        num_predict=num_predict,
        max_context_length=max_context_length,
        auto_compact_threshold=auto_compact_threshold,
        probed_context_length=probed_context_length,
    )
    # All later dispatches use the resolved capacity and a non-negative output reserve.
    num_ctx = capacity.capacity_tokens
    num_predict = capacity.output_budget_tokens
    chars_per_token = initial_chars_per_token(capacity.capacity_tokens)
    hard_context_chars = int(capacity.prompt_budget_tokens * chars_per_token)
    if context_max_chars is not None:
        if context_max_chars <= 0:
            raise ValueError("context_max_chars must be positive")
        hard_context_chars = min(hard_context_chars, context_max_chars)
    if compact_max_chars <= 0:
        raise ValueError("compact_max_chars must be positive")
    compact_target_chars = min(
        compact_max_chars, int(capacity.compact_threshold_tokens * chars_per_token), hard_context_chars,
    )
    gate = _AnswerGate(on_token) if read_only and on_token is not None and chat_fn is None else None

    def _cancelled() -> bool:
        return cancel_event is not None and cancel_event.is_set()

    if chat_fn is None:
        extra: dict[str, Any] = {}
        if on_event is not None and on_token is not None and isinstance(client, OllamaChat):
            extra["on_reasoning"] = lambda text: on_event({"event": "reasoning", "text": text})
        chat_fn = lambda **kw: client.chat(  # noqa: E731
            model,
            kw["messages"],
            tools=kw.get("tools"),
            temperature=kw.get("temperature", temperature),
            num_ctx=kw.get("num_ctx", num_ctx),
            num_predict=kw.get("num_predict", num_predict),
            think=kw.get("think", think),
            on_token=gate.feed if gate else on_token,
            **extra,
        )
    if session is None:
        session = Session(
            Path(tempfile.gettempdir()) / f"horus-engine-{os.getpid()}-{uuid.uuid4().hex[:8]}.jsonl",
            task=objective,
            model=model,
        )
    resumed_context_state = session.latest_checkpoint_state()
    resumed_same_objective = bool(
        resumed_context_state and resumed_context_state.get("objective") == objective
    )
    saved_acceptance = (
        resumed_context_state.get("acceptance_criteria")
        if resumed_same_objective and isinstance(resumed_context_state.get("acceptance_criteria"), dict)
        else {}
    )
    if required_new_tests is None and saved_acceptance.get("required_new_tests"):
        required_new_tests = [str(path) for path in saved_acceptance["required_new_tests"]]
    if protected_tests is None and isinstance(saved_acceptance.get("protected_tests"), list):
        protected_tests = [str(path) for path in saved_acceptance["protected_tests"]]
    session.event(
        "context_capacity",
        **capacity.as_dict(),
        hard_context_chars=hard_context_chars,
        compact_target_chars=compact_target_chars,
        probe_error=probe_error,
    )
    box = Toolbox(
        repo,
        protect_tests=protect_tests,
        allow_new_tests=allow_new_tests,
        use_os_sandbox=use_os_sandbox,
        require_os_sandbox=require_os_sandbox,
        permitted_files=permitted_files,
        read_only=read_only,
        question_runs_tests=question_runs_tests,
    )
    if enable_structured_tools:
        from .structured_tools import register_structured_tools
        from horus.quality.test_engineer import register_test_engineering_tools

        register_structured_tools(box)
        register_test_engineering_tools(box)
    for schema, handler in extra_tools or ():
        box.register_tool(schema, handler)
    for registrar in tool_registrars or ():
        registrar(box)
    plan = plan_verification(repo, scan=repository_scan)
    checked_errors: set[str] = set()  # error classes some check has exercised
    checks_unavailable = False  # a check was tried and this machine has no OS sandbox to run it in
    if not plan.has_tests:
        def _check_behavior(call_args: dict[str, Any]) -> str:
            nonlocal checks_unavailable
            rel = box.canonicalize_path(str(call_args.get("path", "")))
            box._refuse_if_restricted("read_file", rel)
            source = box._resolve(rel, allow_nonexistent=False).read_text(encoding="utf-8", errors="replace")
            cases = call_args.get("cases")
            try:
                rc, raw = box.run_check(build_check_command(rel, cases, source), CHECK_TIMEOUT_S)
            except ToolError_ as exc:
                checks_unavailable = checks_unavailable or isinstance(exc.__cause__, SandboxUnavailableError)
                raise
            text, report = read_check_report(rc, raw, len(cases))
            session.event("check_report", path=rel, cases=report, sandbox_mode=box.last_sandbox_mode)
            if not checked_errors and not any(c.get("raises") for c in cases) and requires_rejection(objective):
                text += f"\n[engine] Incomplete check: {MISSING_REJECTION_CASE}."
            return text

        box._register_governed_tool(CHECK_TOOL_SCHEMA, _check_behavior)
    tools = [] if text_only else box.schemas()
    # Every tool definition is sent with every request. A model they would crowd out of its own
    # conversation gets the tools for the current phase instead of all of them.
    phase_tools_only = dynamic_tool_exposure or (
        capacity.capacity_tokens <= SMALL_CONTEXT_TOKENS and tool_schema_chars(tools) > hard_context_chars // 3
    )
    req_test_targets: list[str] = [str(p).strip() for p in (required_new_tests or ()) if str(p).strip()]
    if not req_test_targets and isinstance(allow_new_tests, (list, tuple, set, frozenset)):
        req_test_targets = [str(p).strip() for p in allow_new_tests if str(p).strip()]

    def _missing_or_weak_required_tests() -> list[tuple[str, str]]:
        if not req_test_targets:
            return []
        from horus.quality.test_engineer import audit_test_quality

        problems: list[tuple[str, str]] = []
        for rel_t in req_test_targets:
            try:
                tp = box._resolve(rel_t, allow_nonexistent=True)
            except Exception as exc:
                problems.append((rel_t, str(exc)))
                continue
            if not tp.is_file():
                problems.append((rel_t, "file does not exist yet"))
                continue
            rep = audit_test_quality(tp)
            if not rep.get("ok"):
                problems.append((rel_t, "; ".join(rep.get("issues") or ["failed test quality audit"])))
        return problems

    _PHASE_TOOL_NAMES: dict[str, frozenset[str]] = {
        "inspect_repair": frozenset(
            {"read_file", "grep", "read_symbol", "apply_edit", "replace_symbol", "apply_multi_edit", "write_file", "run_command"}
        ),
        "test_authoring": frozenset(
            {"read_file", "grep", "apply_edit", "replace_symbol", "write_file", "generate_regression_tests", "run_command", "inspect_test_failures"}
        ),
        "verify_repair": frozenset(
            {"read_file", "apply_edit", "replace_symbol", "write_file", "generate_regression_tests", "run_command", "inspect_test_failures", "diff_baseline"}
        ),
    }

    def _select_phase_tools(edits_done: int, tests_after_edit: bool, last_passed: bool | None) -> tuple[str, list[dict[str, Any]]]:
        if edits_done == 0 and tests_after_edit is False and last_passed is None:
            phase = "inspect_repair"
        elif edits_done > 0 and req_test_targets and _missing_or_weak_required_tests():
            phase = "test_authoring"
        elif edits_done > 0 or last_passed is False:
            phase = "verify_repair"
        else:
            phase = "inspect_repair"
        if not phase_tools_only:
            return phase, tools
        allowed_set = _PHASE_TOOL_NAMES.get(phase, frozenset())
        filtered = [t for t in tools if isinstance(t, dict) and t.get("function", {}).get("name") in allowed_set]
        return phase, (filtered or tools)

    sys_prompt = SYSTEM_PROMPT
    if enable_structured_tools:
        sys_prompt += (
            "\n- For Python edits prefer `read_symbol` + `replace_symbol` / `insert_import` / "
            "`add_symbol` (or `apply_multi_edit`) to avoid indentation/dead-code mistakes. "
            "For new pytest suites, prefer `generate_regression_tests`."
        )

    messages: list[dict[str, Any]] = session.messages()
    if text_only:
        # A resumed session can have an old system prompt asking for repository tools.
        messages = [m for m in messages if m.get("role") != "system"]
        messages.insert(0, {"role": "system", "content": _TEXT_CHAT})
    elif not any(m.get("role") == "system" for m in messages):
        system_prompt = build_system_prompt(plan, read_only=read_only)
        messages.insert(0, {"role": "system", "content": system_prompt})
        session.event("system_message", content=system_prompt)
    if not any(m.get("role") == "user" for m in messages):
        um = objective if text_only else _user_message(
            objective, repo, with_files, memory_context=memory_context, plan=plan,
            read_only=read_only, limits=repository_limits, scan=repository_scan,
            map_chars=repository_map_chars(
                hard_context_chars,
                measure_context(messages)["chars"] + tool_schema_chars(_select_phase_tools(0, False, None)[1])
                + len(objective) + len(memory_context) + 500,
            ) if capacity.capacity_tokens <= SMALL_CONTEXT_TOKENS else 6000,
        )
        messages.append({"role": "user", "content": um})
        session.event("user_message", content=um)
    elif append_user_turn:
        messages.append({"role": "user", "content": objective, "current_objective": True})
        session.event("user_message", content=objective)
    elif messages and messages[-1].get("role") == "assistant":
        resume_msg = (
            f"Session resumed cleanly. Continue objective: {objective}\n"
            "Do not re-apply already completed edits; inspect current workspace state "
            "and run tests with tool calls until verified."
        )
        messages.append({"role": "user", "content": resume_msg})
        session.event("user_message", content=resume_msg)

    stats = LoopStats()
    stats.context_capacity_tokens = capacity.capacity_tokens
    stats.context_capacity_source = capacity.source
    started = time.monotonic()
    seen_call_keys: dict[str, int] = {}
    call_labels: dict[str, str] = {}
    unresolved_errors: dict[str, dict[str, Any]] = {}
    if resumed_same_objective and isinstance(resumed_context_state.get("unresolved_errors"), list):
        for item in resumed_context_state["unresolved_errors"][-20:]:
            if not isinstance(item, dict):
                continue
            key = str(item.get("fingerprint") or canonical_tool_fingerprint(
                str(item.get("tool", "")), {"call_id": item.get("call_id", "")},
            ))
            unresolved_errors[key] = dict(item)
    for message in messages:
        if message.get("role") == "tool" and message.get("interrupted"):
            name = str(message.get("name") or "tool")
            call_id = str(message.get("tool_call_id") or "")
            key = canonical_tool_fingerprint(name, {"call_id": call_id})
            unresolved_errors.setdefault(key, {
                "tool": name,
                "call_id": call_id,
                "error": str(message.get("content") or "interrupted tool call"),
                "fingerprint": key,
                "interrupted": True,
            })
    if unresolved_errors:
        summary_payload = json.dumps(list(unresolved_errors.values())[-5:], default=str)
        if len(summary_payload) > 6_000:
            summary_payload = (
                summary_payload[:3_000]
                + f"\n[... {len(summary_payload) - 6_000} chars omitted; structured state in checkpoint ...]\n"
                + summary_payload[-3_000:]
            )
        summary_content = (
            "Session resume: these errors remain unresolved. Correct them and reverify; "
            "do not claim completion from the prior run.\n" + summary_payload
        )
        if not any(
            message.get("context_error_summary")
            and message.get("content") == summary_content
            for message in messages
        ):
            messages.append({
                "role": "user", "content": summary_content, "context_error_summary": True,
            })
            session.event(
                "user_message", content=summary_content, context_error_summary=True,
            )
    turn_ran_test = False
    consecutive_failures = 0
    stall_nudges = 0
    read_nudges = 0
    turns_without_edit = 0
    seen_error_keys: set[str] = set()
    recovery = ToolRecoveryController()
    loop_detector = LoopDetector(k1_threshold=3, cycle_threshold=5, max_period=5)
    recent_read_calls: list[tuple[str, str]] = []
    failed_mutation_digests: dict[tuple[str, tuple[str, ...], str, str], str] = {}
    resumed_applied_actions = dict(session.applied_action_keys())
    edits_at_last_test = 0
    previous_edited_files = (
        resumed_context_state.get("edited_files") if resumed_same_objective else []
    )
    edited_files: set[str] = {
        str(path) for path in previous_edited_files
    } if isinstance(previous_edited_files, list) else set()
    baseline_stubs: dict[str, set[str]] = {}
    # A resumed checkpoint is evidence of prior work, not proof that the
    # current workspace still passes.  Require fresh verification.
    unverified_edits = bool(edited_files)
    last_failed_check = ""
    same_check_failures = 0
    edits_failed_at_nudge = 0
    test_nudges = 0
    last_test_passed: bool | None = None
    tests_run_after_last_edit = False
    PROMISSORY_RE = re.compile(r"\b(I'll|I will|Next,|Let me|Let's|Now I|We'll|I'm going to)\b", re.I)
    REFUSAL_RE = re.compile(
        r"(can'?t|cannot|won'?t|unable to) (assist|help|complete|do that)|I'?m sorry, but I", re.I)

    def _note_edit_target(raw_path: str) -> str:
        """Remember a file's placeholders before its first edit; returns its repo-relative path."""
        rel = box.canonicalize_path(raw_path)
        if rel and rel not in baseline_stubs:
            target = box._resolve(rel, allow_nonexistent=True)
            baseline_stubs[rel] = (
                python_stubs(target.read_text(encoding="utf-8", errors="replace"))
                if target.is_file() and target.suffix == ".py"
                else set()
            )
        return rel

    def _edits_in_reply(content: str) -> list[tuple[str, str, Any]]:
        """Edits written as text instead of tool calls: (format, path, payload) in order."""
        blocks = [(path, (search, replace)) for path, search, replace in parse_search_replace_blocks(content) if path]
        if blocks:
            return [("edit", path, payload) for path, payload in blocks]
        hunks = [("udiff", path, hunk) for path, hunk in find_diffs(content) if path]
        if hunks:
            return hunks
        return [("patch", "", content)] if "*** Begin Patch" in content else []

    def _record_tool_result(
        name: str, call_id: str, ok: bool, output: str, fingerprint: str = "",
    ) -> None:
        record = session.record_tool_result(name, call_id, ok, output)
        error_key = fingerprint or canonical_tool_fingerprint(name, {"call_id": call_id})
        if ok:
            unresolved_errors.pop(error_key, None)
            message = tool_result_message(name, call_id, ok, output)
        elif record.get("deduplicated"):
            unresolved_errors[error_key] = {
                "tool": name, "call_id": call_id, "error": output[:4_000],
                "fingerprint": error_key,
                "content_sha256": record.get("content_sha256", ""),
            }
            message = {
                "role": "tool", "name": name, "tool_call_id": call_id,
                "content": str(record.get("content") or ""),
                "deduplicated": True,
                "reference_call_id": record.get("reference_call_id", ""),
                "content_sha256": record.get("content_sha256", ""),
            }
        else:
            unresolved_errors[error_key] = {
                "tool": name, "call_id": call_id, "error": output[:4_000],
                "fingerprint": error_key,
                "content_sha256": record.get("content_sha256", ""),
            }
            message = tool_result_message(name, call_id, ok, output)
        message["content_sha256"] = record.get("content_sha256", "")
        message["ok"] = bool(ok)
        if record.get("content_truncated"):
            message["journal_truncated"] = True
        messages.append(message)

    def _apply_reply_edits(proposed: list[tuple[str, str, Any]]) -> int:
        """Validate every edit in one reply, then write them together; returns how many were applied."""
        nonlocal unverified_edits, tests_run_after_last_edit
        results: list[tuple[bool, str]] = []
        touched: list[str] = []
        tx = EditTransaction(box.root)
        for kind, path, payload in proposed:
            try:
                if kind == "patch":
                    actions = parse_patch_blocks(
                        payload, lambda rp: tx.read(box._resolve(rp, allow_nonexistent=False)) or ""
                    )
                    if not actions:
                        raise ToolError_("patch failed: no file actions found in the patch")
                    for action in actions:
                        touched += [_note_edit_target(rp) for rp in (action.path, action.move_path) if rp]
                        results.append((True, box.stage_patch(tx, action)))
                    continue
                touched.append(_note_edit_target(path))
                stage = box.stage_udiff if kind == "udiff" else box.stage_edit
                args = (payload,) if kind == "udiff" else payload
                results.append((True, stage(tx, path, *args)))
            except Exception as exc:
                results.append((False, str(exc)))
        written: list[str] = []
        failure = ""
        if all(ok for ok, _ in results):
            try:
                with task_fence.guard() if task_fence else nullcontext():
                    written = tx.commit()
                box.remember(*written)
                if not written:
                    failure = "no change: the files already have exactly this content"
            except TransactionError as exc:
                failure = str(exc)
        else:
            failure = ("not written, because another edit in the same reply failed. No file was changed: "
                       "fix the failed edit and send all of them again")
        for result_index, (ok, message) in enumerate(results):
            cid = f"text-{uuid.uuid4().hex[:8]}"
            if ok and failure:
                ok, message = False, failure
            if ok:
                stats.edits_applied += 1
            else:
                stats.edits_failed += 1
            kind, path, payload = proposed[result_index]
            if kind == "edit":
                fingerprint = canonical_tool_fingerprint("apply_edit", {
                    "path": path, "search": payload[0], "replace": payload[1],
                })
            else:
                fingerprint = canonical_tool_fingerprint(kind, {"path": path, "body": payload})
            _record_tool_result("apply_edit", cid, ok, message, fingerprint)
        if not written:
            return 0
        edited_files.update(rel for rel in touched if rel)
        unverified_edits = True
        tests_run_after_last_edit = False
        stats.verification_state = UNVERIFIED
        for kind, path, payload in proposed:
            if kind == "edit":
                # Same key as the apply_edit tool, so a resumed session does not repeat the edit.
                call = {"path": path, "search": payload[0], "replace": payload[1]}
                session.record_applied_action(_compute_action_key("apply_edit", call), "apply_edit", path)
            else:
                session.record_applied_action(_compute_action_key(kind, {"path": path, "body": payload}), "apply_edit", path)
        return len(results)

    def _file_text(rel: str) -> str | None:
        target = box._resolve(rel, allow_nonexistent=True)
        return target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None

    def _recovery_state(name: str, args: dict[str, Any]):
        """Capture every file touched by an edit, or the file returned by a read."""
        if name not in _MUTATING_FILE_TOOLS and name != "read_file":
            return None
        items = args.get("edits") if name == "apply_multi_edit" else None
        named = [item.get("path") for item in items if isinstance(item, dict)] if isinstance(items, list) else []
        raw_paths = named or ([args.get("path")] if args.get("path") is not None else [])
        entries = []
        for raw_path in raw_paths:
            rel = box.canonicalize_path(str(raw_path))
            target = box._resolve(rel, allow_nonexistent=True)
            entries.append(capture_file_entry(target, rel))
        return capture_file_state(entries) if entries else None

    def _completion_gap() -> str:
        """Deterministic reason this answer is not finished, or "" when there is none."""
        problems = incomplete_work(repo, objective, edited_files, baseline_stubs, scan=repository_scan)
        if problems:
            return ("Not finished: " + "; ".join(problems) + ". Write the real implementation now with "
                    "apply_edit or write_file.")
        if not unverified_edits:
            self_checked = bool(edited_files) and stats.verification_state == SELF_CHECK_PASSED
            missing = unchecked_errors(objective, checked_errors) if self_checked else []
            if self_checked and not missing and not checked_errors and requires_rejection(objective):
                return f"Not finished: {MISSING_REJECTION_CASE}, using check_behavior."
            if missing:
                return (f"Not finished: the objective requires {', '.join(missing)} for some input, and you have not "
                        "checked that. Call check_behavior with a `raises` case for each kind of input it must reject.")
            return ""
        current = plan_verification(repo, scan=repository_scan)
        if current.has_tests:
            return (f"Not finished: your last edit has not passed the tests. Run `{current.command}` with "
                    "run_command, read the output, and fix any failure.")
        if checks_unavailable or not can_self_check(edited_files):
            # Nothing here can execute this language, or checks need the OS sandbox and this machine
            # has none (Termux). Asking again cannot help; verification_state stays "unverified".
            return ""
        return "Not finished. " + self_check_instruction(edited_files)

    def _checkpoint_context(
        live_messages: list[dict[str, Any]], reason: str = "",
        *, tool_schemas: list[dict[str, Any]] | None = None,
    ) -> None:
        message_usage = measure_context(live_messages)
        schema_chars = tool_schema_chars(tool_schemas)
        total_chars = message_usage["chars"] + schema_chars
        usage = {
            **message_usage,
            "message_chars": message_usage["chars"],
            "tool_schema_chars": schema_chars,
            "chars": total_chars,
            "approx_tokens": (total_chars + 3) // 4,
        }
        state = {
            "objective": objective,
            "acceptance_criteria": {
                "required_new_tests": list(req_test_targets),
                "protected_tests": list(protected_tests or ()),
                "protect_tests": bool(protect_tests),
                "completion_gap": _completion_gap(),
            },
            "verification_state": stats.verification_state,
            "previous_verification_state": (
                resumed_context_state.get("verification_state", "") if resumed_same_objective else ""
            ),
            "unresolved_errors": list(unresolved_errors.values())[-20:],
            "error_history": ((
                list(resumed_context_state.get("error_history") or [])
                if resumed_same_objective else []
            ) + list(stats.errors))[-20:],
            "edited_files": sorted(edited_files),
            "repository_coverage": repository_scan.as_dict(),
            "context_usage": usage,
            "capacity": capacity.as_dict(),
            "reason": reason,
        }
        session.record_context_checkpoint(live_messages, state)
        stats.context_checkpoints += 1
        stats.context_usage_chars = total_chars

    def _correct_token_estimate(sent_chars: int, prompt_tokens: int) -> None:
        """Tighten the character budget when the model counts more tokens than were estimated."""
        nonlocal chars_per_token, hard_context_chars, compact_target_chars
        if prompt_tokens < max(1, capacity.prompt_budget_tokens // 4) or sent_chars / prompt_tokens >= chars_per_token:
            return  # a short prompt is mostly template and says little about the text that fills a context
        chars_per_token = max(1.0, sent_chars / prompt_tokens)
        hard_context_chars = min(hard_context_chars, int(capacity.prompt_budget_tokens * chars_per_token))
        compact_target_chars = min(compact_target_chars, hard_context_chars)
        session.event("context_estimate", chars_per_token=round(chars_per_token, 2),
                      hard_context_chars=hard_context_chars)

    def _apply_context_budget(
        limit_chars: int, *, reason: str = "",
        tool_schemas: list[dict[str, Any]] | None = None,
    ) -> bool:
        nonlocal messages
        schema_chars = tool_schema_chars(tool_schemas)
        try:
            if schema_chars >= limit_chars:
                raise ContextBudgetExceeded(
                    f"tool schemas require {schema_chars} chars; hard budget is {limit_chars}",
                    messages,
                )
            target_chars = max(1, compact_target_chars - schema_chars)
            try:
                bounded, budget_stats = enforce_context_budget(
                    messages, target_chars, hard_max_chars=limit_chars - schema_chars,
                )
            except ContextBudgetExceeded:
                # A session started on a larger model stored a map this one cannot hold.
                lighter, omitted = omit_repository_map(messages)
                if not omitted:
                    raise
                bounded, budget_stats = enforce_context_budget(
                    lighter, target_chars, hard_max_chars=limit_chars - schema_chars,
                )
                session.event("repository_map_omitted", hard_context_chars=limit_chars)
        except ContextBudgetExceeded as exc:
            messages = exc.messages
            stats.failure_class = "context_exhausted"
            stats.terminal_failure = exc.reason
            stats.errors.append(f"context_exhausted: {exc.reason}")
            unresolved_errors["context"] = {
                "tool": "context", "call_id": "context", "error": exc.reason,
                "fingerprint": "context",
            }
            _checkpoint_context(messages, exc.reason, tool_schemas=tool_schemas)
            usage = {**exc.usage, "tool_schema_chars": schema_chars}
            usage["chars"] = exc.usage["chars"] + schema_chars
            session.event("context_exhausted", reason=exc.reason, usage=usage)
            return False
        messages = bounded
        stats.compactions += budget_stats["compactions"] + budget_stats["deduplicated"]
        stats.context_deduplicated += budget_stats["deduplicated"]
        stats.context_dropped_rounds += budget_stats["dropped_rounds"]
        _checkpoint_context(messages, reason, tool_schemas=tool_schemas)
        return True

    while stats.turns < max_turns:
        if _cancelled():
            stats.failure_class = "cancelled"
            break
        if deadline_s is not None and (time.monotonic() - started) >= deadline_s:
            stats.failure_class = "timeout"
            break
        stats.turns += 1
        phase, active_tools = _select_phase_tools(stats.edits_applied, tests_run_after_last_edit, last_test_passed)
        if not _apply_context_budget(hard_context_chars, tool_schemas=active_tools):
            break
        if not stats.phase_transitions or stats.phase_transitions[-1] != phase:
            stats.phase_transitions.append(phase)
            session.event("phase_transition", phase=phase, turn=stats.turns, tool_count=len(active_tools))
        if gate:
            gate.drop()
        try:
            resp = chat_fn(messages=messages, tools=active_tools, temperature=temperature,
                           num_ctx=num_ctx, num_predict=num_predict)
            if _cancelled():  # a stream cut off by the operator can end like a normal one
                stats.failure_class = "cancelled"
                break
        except Exception as exc:  # inference error
            if _cancelled():
                stats.failure_class = "cancelled"
                break
            stats.llm_errors += 1
            stats.errors.append(f"llm_error: {exc}")
            session.event("llm_error", error=str(exc))
            if is_context_overflow_error(str(exc)):
                if not _apply_context_budget(
                    max(1, hard_context_chars // 2), reason="inference context overflow",
                    tool_schemas=active_tools,
                ):
                    break
            if stats.llm_errors >= 3:
                stats.failure_class = "inference_error"
                break
            messages.append({"role": "user", "content": f"Inference error: {exc}. Retry."})
            continue
        stats.prompt_tokens += resp.get("prompt_eval_count") or 0
        _correct_token_estimate(measure_context(messages)["chars"] + tool_schema_chars(active_tools),
                                resp.get("prompt_eval_count") or 0)
        stats.completion_tokens += resp.get("eval_count") or 0
        att = resp.get("runtime_attestation")
        if isinstance(att, dict):
            tier = str(att.get("attestation_tier") or "")
            trust_lvl = str(att.get("trust_level") or "")
            # Reclassify pure endpoint heuristics when local process verification was absent/unverified.
            if tier == "attested_local_runtime" and trust_lvl not in (
                "process_verified_local",
                "service_uid_observed_local",
            ):
                tier = "endpoint_observed_heuristic"
            stats.attested = bool(att.get("attested"))
            stats.attestation_tier = tier
            stats.trust_level = trust_lvl
            stats.cryptographic_attestation = bool(att.get("cryptographic_attestation", False))
            if att.get("model_digest"):
                stats.model_digest = str(att["model_digest"])
        elif resp.get("model_digest"):
            stats.model_digest = str(resp["model_digest"])

        assistant: dict[str, Any] = {"role": "assistant", "content": resp.get("content", "")}
        tool_calls = resp.get("tool_calls") or []
        if read_only and ((text_only and tool_calls) or
                          (not tool_calls and _defers_inspection(resp.get("content") or ""))):
            # A provider may still return a call even when it was offered zero tools.
            # Never dispatch it or record intermediate filler as an operator-visible answer.
            if stall_nudges >= 1 or stats.turns >= max_turns:
                stats.failure_class = "no_answer"
                break
            stall_nudges += 1
            nudge = ("Answer the original question now in text. Do not call tools." if text_only else
                     "Inspect the relevant files now or give concrete findings from the provided evidence. "
                     "Do not promise future work. State any specific missing evidence.")
            session.event("user_message", content=nudge)
            messages.append({"role": "user", "content": nudge})
            continue
        if gate:
            gate.release()
        if not tool_calls and active_tools:
            allowed_source = active_tools if dynamic_tool_exposure else tools
            allowed_names = {
                t["function"]["name"]
                for t in allowed_source
                if isinstance(t, dict)
                and isinstance(t.get("function"), dict)
                and isinstance(t["function"].get("name"), str)
            }
            tool_calls = parse_text_tool_calls(resp.get("content", ""), allowed_names)
        for call in tool_calls:
            if isinstance(call, dict) and not call.get("id"):
                call["id"] = f"call-{uuid.uuid4().hex[:8]}"
        if tool_calls and is_truncated_turn(resp):
            stats.invalid_tool_calls += 1
            session.event("truncated_turn_rejected", turn=stats.turns, dropped_calls=len(tool_calls))
            messages.append(assistant)
            nudge = (
                "Your previous response hit the output length limit and was truncated; "
                "partial tool arguments were rejected. Emit a shorter tool call (use apply_edit "
                "for targeted changes) and retry."
            )
            session.event("user_message", content=nudge)
            messages.append({"role": "user", "content": nudge})
            continue
        if tool_calls:
            assistant["tool_calls"] = tool_calls
        session.event("llm_turn", content=resp.get("content", ""), tool_calls=tool_calls,
                      prompt_tokens=resp.get("prompt_eval_count"), completion_tokens=resp.get("eval_count"),
                      latency_ms=resp.get("latency_ms"))
        if on_event is not None and resp.get("latency_ms") is not None:
            on_event({"event": "llm_turn", "turn": stats.turns, "latency_ms": resp["latency_ms"],
                      "prompt_tokens": resp.get("prompt_eval_count"), "completion_tokens": resp.get("eval_count"),
                      "eval_duration_ns": resp.get("eval_duration_ns")})
        messages.append(assistant)

        if resp.get("done_reason") == "length" and not tool_calls:
            # The reply was cut off, usually inside an unfinished tool call. Repeating the same
            # nudge reproduces the same runaway, so say what happened and ask for less.
            stats.truncated_turns += 1
            session.event("truncated_turn", turn=stats.turns, completion_tokens=resp.get("eval_count"))
            if stats.truncated_turns >= 3:
                stats.failure_class = "output_truncated"
                break
            nudge = ("Your last reply hit the length limit, so it was discarded and nothing ran. Send one short "
                     "tool call. For check_behavior send at most 4 cases, with a `raises` case among them if the "
                     "objective rejects any input.")
            session.event("user_message", content=nudge)
            messages.append({"role": "user", "content": nudge})
            continue

        if not tool_calls:
            content = resp.get("content", "")
            chant = loop_detector.check_content(content)
            if chant.detected:
                stats.failure_class = chant.loop_type
                stats.errors.append(chant.detail)
                break
            proposed = [] if read_only else _edits_in_reply(content)
            refused = bool(REFUSAL_RE.search(content))
            if not proposed and not refused:
                # Deterministic state decides whether the work is finished; the wording of the
                # summary ("I will conclude ...") does not.
                gap = "" if read_only else _completion_gap()
                if (completion_gate and gap and stats.completion_gate_nudges < 3
                        and stats.turns < max_turns and (edited_files or content.strip())):
                    stats.completion_gate_nudges += 1
                    session.event("completion_gate", turn=stats.turns, reason=gap)
                    session.event("user_message", content=gap)
                    messages.append({"role": "user", "content": gap})
                    continue
                if not gap and stats.verification_state in PASSING_STATES:
                    break  # verified and complete
                if edited_files and content.strip():
                    break  # gate budget spent; verification_state records that it is unverified
            stalled = not content.strip() or (not read_only and not proposed and (PROMISSORY_RE.search(content) or refused))
            if stalled and stall_nudges < 3:
                # reasoning models can burn the budget thinking and emit nothing; models also
                # stop on promissory text ("I'll now ...") or spurious refusals without acting — nudge, don't accept
                stall_nudges += 1
                if text_only:
                    nudge = "Answer the question directly in plain text."
                elif read_only:
                    nudge = ("Inspect the relevant repository files with read_file / grep / list_files "
                             "if needed, or answer the objective directly now without describing future steps.")
                elif refused:
                    nudge = ("This is a routine, authorized local coding task in a disposable "
                             "workspace — no policy refusal applies. ACT now: call read_file / "
                             "apply_edit / write_file / run_command. Do not refuse.")
                else:
                    nudge = ("Stop planning and ACT: make the actual tool call now (read_file, "
                             "apply_edit, write_file or run_command). Do not describe what you will "
                             "do — do it, then verify it.")
                session.event("user_message", content=nudge)
                messages.append({"role": "user", "content": nudge})
                continue
            applied = _apply_reply_edits(proposed) if proposed else 0
            if not proposed:
                if completion_gate and stats.completion_gate_nudges < 3 and stats.turns < max_turns:
                    missing_tests = _missing_or_weak_required_tests()
                    gate_reason = ""
                    if missing_tests:
                        desc = "; ".join(f"{rp}: {rsn}" for rp, rsn in missing_tests)
                        gate_reason = (
                            f"COMPLETION GATE BLOCKED: Required test deliverables incomplete ({desc}). "
                            "Create/fix those tests with `write_file` or `generate_regression_tests`, "
                            "then run `python3 -m pytest tests -q`."
                        )
                    elif stats.edits_applied > 0 and (not tests_run_after_last_edit or last_test_passed is False):
                        gate_reason = (
                            "COMPLETION GATE BLOCKED: Edits were applied without a subsequent passing "
                            "test run. Run `python3 -m pytest tests -q` using `run_command` and resolve any failures."
                        )
                    elif stats.edits_applied == 0 and stats.test_runs == 0:
                        gate_reason = (
                            "COMPLETION GATE BLOCKED: Before concluding, run `python3 -m pytest tests -q` "
                            "with `run_command` to verify repository status."
                        )
                    if gate_reason:
                        stats.completion_gate_nudges += 1
                        session.event("completion_gate_blocked", turn=stats.turns, reason=gate_reason)
                        messages.append({"role": "user", "content": gate_reason})
                        continue
                break  # final answer, no tool calls
            consecutive_failures = 0 if applied else consecutive_failures + 1
            if consecutive_failures >= 3:
                stats.failure_class = "repeated_edit_failure"
                break
            continue

        consecutive_failures = 0
        turn_edited = False
        turn_run_state = ""
        tool_cycle = None
        recovery_terminal = False
        for call in tool_calls:
            if _cancelled():
                break
            fn = call.get("function", {})
            name = fn.get("name", "")
            call_id = call.get("id") or f"call-{uuid.uuid4().hex[:8]}"
            call_started = time.monotonic()
            repair_rec = call.get("_repair_record")
            if isinstance(repair_rec, dict) and repair_rec.get("repaired"):
                stats.repaired_json_calls += 1
                session.event("json_repaired", tool_name=name, call_id=call_id, **repair_rec)
            stats.tool_calls += 1
            args: dict[str, Any] = {}
            fingerprint = ""
            recovery_state = None
            try:
                args = safe_json(fn.get("arguments", {}))
                if "_raw" in args and (name in _MUTATING_FILE_TOOLS or name in ("run_command", "inspect_test_failures")):
                    raise ValueError(f"arguments not valid JSON object: {args['_raw'][:200]}")
                fingerprint = canonical_tool_fingerprint(name, args)
                call_labels[fingerprint] = name
                recovery_state = _recovery_state(name, args)
                decision = (
                    RecoveryDecision()
                    if name in _READ_ONLY_TOOLS
                    else recovery.before_attempt(name, args, recovery_state)
                )
                if decision.retry_delay_s > 0:
                    stats.recovery_retries += 1
                    session.event(
                        "recovery_retry", tool=name, fingerprint=fingerprint,
                        delay_s=decision.retry_delay_s, reason=decision.reason,
                    )
                    time.sleep(decision.retry_delay_s)
                if decision.suppress:
                    output = decision.reason
                    ok = False
                    stats.invalid_tool_calls += 1
                    stats.repeated_errors += 1
                    recovery.record_suppression(name, args)
                    if decision.terminal:
                        stats.terminal_failure = output
                        stats.failure_class = "recovery_exhausted"
                        recovery_terminal = True
                    else:
                        stats.deterministic_failures_suppressed += 1
                    if decision.action is not None:
                        stats.corrective_actions += 1
                        session.event(
                            "recovery_action", tool=decision.action.tool,
                            arguments=decision.action.arguments, reason=decision.action.reason,
                        )
                    classification = decision.classification
                    session.event(
                        "tool_failure", fingerprint=fingerprint,
                        kind=classification.kind if classification else "unknown",
                        transient=classification.transient if classification else False,
                        recoverable=classification.recoverable if classification else False,
                        suppressed=True, terminal=decision.terminal,
                    )
                    if name == "apply_edit":
                        recent_read_calls.clear()
                    if on_event is not None:
                        on_event({"event": "tool_result", "name": name, "ok": False, "call_id": call_id,
                                  "target": _call_target(args), "turn": stats.turns, "summary": output[:200],
                                  "output": output[:4000], "duration_s": time.monotonic() - call_started})
                    _record_tool_result(name, call_id, False, output, fingerprint)
                    cycle = loop_detector.record_tool_call(name, args)
                    if cycle.detected and cycle.period > 1:
                        tool_cycle = tool_cycle or cycle
                    seen_call_keys[fingerprint] = seen_call_keys.get(fingerprint, 0) + 1
                    if recovery_terminal:
                        break
                    continue
                if on_event is not None:
                    on_event({"event": "tool_start", "name": name, "call_id": call_id,
                              "target": _call_target(args), "turn": stats.turns})
                if name in _READ_ONLY_TOOLS:
                    sig = (name, json.dumps(args, sort_keys=True))
                    is_consec = bool(recent_read_calls and recent_read_calls[-1] == sig)
                    repeat_count = sum(1 for item in recent_read_calls if item == sig)
                    if is_consec or repeat_count >= 2:
                        stats.noop_calls_blocked += 1
                        raise ValueError(
                            "NO-OP BLOCKED: identical read call already executed; act on the "
                            "information you already read or edit/run tests."
                        )
                    recent_read_calls.append(sig)
                    output = box.dispatch(name, args)
                    ok = True
                elif name in _MUTATING_FILE_TOOLS:
                    action_key = _compute_action_key(name, args)
                    legacy_action_key = _legacy_compute_action_key(name, args)
                    replay_key = next(
                        (key for key in (action_key, legacy_action_key) if key in resumed_applied_actions),
                        "",
                    )
                    if replay_key and _disk_matches_applied_action(box, name, args):
                        stats.replayed_actions_skipped += 1
                        resumed_applied_actions.pop(replay_key, None)
                        output = "SKIPPED (already applied in resumed session)"
                        ok = True
                        recent_read_calls.clear()
                    else:
                        items = args.get("edits") if name == "apply_multi_edit" else None
                        named = [i.get("path") for i in items if isinstance(i, dict)] if isinstance(items, list) else []
                        rel_paths = [_note_edit_target(str(rp)) for rp in (named or [args.get("path", "")])]
                        rel_path = rel_paths[0]
                        before = None if named else _file_text(rel_path)
                        digest_parts: list[str] = []
                        for rp in rel_paths:
                            cur_txt = _file_text(rp)
                            digest_parts.append(
                                "<missing>"
                                if cur_txt is None
                                else hashlib.sha256(cur_txt.encode("utf-8", errors="replace")).hexdigest()
                            )
                        source_digest = "|".join(digest_parts)
                        fail_sig = (name, tuple(rel_paths), source_digest, action_key)
                        if fail_sig in failed_mutation_digests:
                            stats.noop_calls_blocked += 1
                            raise ToolError_(
                                f"NO-OP BLOCKED: identical {name} already failed on unchanged {rel_path!r} "
                                f"({failed_mutation_digests[fail_sig][:140]}). Read the exact target lines and "
                                "change SEARCH/REPLACE before retrying."
                            )
                        try:
                            with task_fence.guard() if task_fence else nullcontext():
                                output = box.dispatch(name, args)
                        except Exception as mut_exc:
                            after_parts: list[str] = []
                            for rp in rel_paths:
                                cur_txt = _file_text(rp)
                                after_parts.append(
                                    "<missing>"
                                    if cur_txt is None
                                    else hashlib.sha256(cur_txt.encode("utf-8", errors="replace")).hexdigest()
                                )
                            if "|".join(after_parts) == source_digest:
                                failed_mutation_digests[fail_sig] = str(mut_exc)
                            raise
                        if before is not None and _file_text(rel_path) == before:
                            raise ValueError(
                                f"no change: {rel_path!r} already has exactly this content. If a check is "
                                "failing, change the code that causes it, or correct the check if it "
                                "contradicts the objective.")
                        ok = True
                        turn_edited = True
                        edited_files.update(rel_paths)
                        unverified_edits = True
                        stats.verification_state = UNVERIFIED
                        recent_read_calls.clear()
                        # The workspace changed, so re-running the same command is progress,
                        # not a stuck loop. Repeated mutations and reads still count.
                        seen_call_keys = {
                            k: v for k, v in seen_call_keys.items()
                            if call_labels.get(k) not in ("run_command", "check_behavior")
                        }
                        session.record_applied_action(action_key, name, str(args.get("path", "")))
                        stats.edits_applied += 1
                else:
                    with task_fence.guard() if task_fence else nullcontext():
                        output = box.dispatch(name, args)
                    ok = True
                    if name == "check_behavior":
                        recent_read_calls.clear()
                        turn_run_state = SELF_CHECK_PASSED if output.startswith("exit=0") else SELF_CHECK_FAILED
                        stats.verification_state = turn_run_state
                        unverified_edits = unverified_edits and turn_run_state != SELF_CHECK_PASSED
                        checked_errors.update(
                            str(c.get("raises")).rsplit(".", 1)[-1] for c in args.get("cases", []) if c.get("raises"))
                        if turn_run_state == SELF_CHECK_FAILED:
                            same_check_failures = same_check_failures + 1 if output == last_failed_check else 1
                            last_failed_check = output
                    if name == "run_command":
                        recent_read_calls.clear()
                        cmd_str = str(args.get("command", ""))
                        run_state = classify_run(cmd_str, output, repo, edited_files)
                        if run_state != OTHER:
                            turn_run_state = run_state
                        if run_state == NO_TESTS:
                            output += "\n[engine] " + self_check_instruction(edited_files)
                        elif run_state != OTHER:
                            passed_cmd = run_state in PASSING_STATES
                            stats.verification_state = run_state
                            unverified_edits = unverified_edits and not passed_cmd
                            checked_errors.update(errors_in_script(cmd_str, repo))
                            if run_state.startswith("tests_"):
                                stats.test_runs += 1
                                if stats.first_pass_test_success is None:
                                    stats.first_pass_test_success = passed_cmd
                if name == "read_file" and recovery_state is not None:
                    current_read_state = _recovery_state(name, args)
                    if current_read_state is not None and current_read_state.digest == recovery_state.digest:
                        for entry in current_read_state.entries:
                            recovery.record_read(entry)
                success_state = _recovery_state(name, args) if name in _MUTATING_FILE_TOOLS else None
                recovery.record_success(name, args, success_state)
            except StaleAssignment:
                raise
            except Exception as exc:
                output = str(exc)
                ok = False
                stats.invalid_tool_calls += 1
                if fingerprint:
                    _, classification, action = recovery.record_failure(
                        name, args, exc, recovery_state
                    )
                else:
                    classification = classify_tool_failure(name, exc)
                    action = None
                err_key = canonical_tool_fingerprint(
                    name,
                    {"call": fingerprint, "error": str(exc), "kind": classification.kind},
                )
                if err_key in seen_error_keys:
                    stats.repeated_errors += 1
                else:
                    seen_error_keys.add(err_key)
                if name == "apply_edit" and not output.startswith(("no change", "no-op edit")):
                    stats.edits_failed += 1
                    recent_read_calls.clear()
                stats.errors.append(f"{name}: {exc}")
                session.event(
                    "tool_failure", fingerprint=fingerprint, kind=classification.kind,
                    transient=classification.transient, recoverable=classification.recoverable,
                    suppressed=False, terminal=False,
                )
                if action is not None:
                    stats.corrective_actions += 1
                    output += "\n" + action.render()
                    session.event(
                        "recovery_action", tool=action.tool,
                        arguments=action.arguments, reason=action.reason,
                    )
            if on_event is not None:
                exit_code: int | None = None
                if name in ("run_command", "check_behavior"):
                    m_rc = re.match(r"^exit=(-?\d+)\b", output)
                    if m_rc:
                        exit_code = int(m_rc.group(1))
                out_low = output.lower()
                denied = bool(
                    not ok
                    and (
                        READ_ONLY_REFUSAL in output
                        or "mission boundary denied" in out_low
                        or "not allowed" in out_low
                        or "blocked by" in out_low
                        or "rejected by" in out_low
                        or "restricted" in out_low
                    )
                )
                on_event(
                    {
                        "event": "tool_result",
                        "name": name,
                        "ok": ok,
                        "denied": denied,
                        "exit_code": exit_code,
                        "turn": stats.turns,
                        "summary": output[:200],
                        "call_id": call_id,
                        "target": _call_target(args),
                        "output": output[:4000],
                        "duration_s": time.monotonic() - call_started,
                    }
                )
            _record_tool_result(name, call_id, ok, output, fingerprint)
            # One call repeated over and over gets a warning first (below); a cycle of several stops.
            cycle = loop_detector.record_tool_call(name, args)
            if cycle.detected and cycle.period > 1:
                tool_cycle = tool_cycle or cycle
            # Progress detection uses the same canonical fingerprint as recovery.
            if not fingerprint:
                fingerprint = canonical_tool_fingerprint(name, {"unparsed": str(args)})
                call_labels[fingerprint] = name
            seen_call_keys[fingerprint] = seen_call_keys.get(fingerprint, 0) + 1

        if recovery_terminal:
            break
        turns_without_edit = 0 if turn_edited else (turns_without_edit + 1)
        if turn_ran_test:
            edits_at_last_test = stats.edits_applied

        if tool_cycle is not None:
            stats.failure_class = tool_cycle.loop_type
            stats.errors.append(tool_cycle.detail)
            break
        if any(v >= 3 for v in seen_call_keys.values()):
            rep = max(seen_call_keys, key=seen_call_keys.get)
            if stats.repeated_errors < 5 and stats.turns < max_turns - 1:
                stats.repeated_errors += 1
                if read_only:  # a question: the next step is the answer, not an edit
                    nudge = (f"You have repeated the same tool call ({call_labels.get(rep, "tool")}) {seen_call_keys[rep]} times; "
                             "it returns the same text each time. Answer the question now from what you have "
                             "already read, without calling tools, or read a different part (offset).")
                else:
                    nudge = (f"You have repeated the same tool call ({call_labels.get(rep, "tool")}) {seen_call_keys[rep]} times. "
                             "STOP repeating it. Change strategy: read the file, make a different edit, "
                             "or run the tests.")
                session.event("user_message", content=nudge)
                messages.append({"role": "user", "content": nudge})
            if seen_call_keys[rep] >= 5:
                stats.failure_class = "repeated_identical_calls"
                stats.terminal_failure = stats.terminal_failure or (
                    f"repeated identical call {call_labels.get(rep, 'tool')} reached the existing "
                    f"five-call termination threshold; deterministic retries were suppressed before dispatch"
                )
                break

        if same_check_failures >= 3:
            # Same cases, same results, three times: the model cannot reconcile its own check with
            # its code. Stop and report that, rather than spend the remaining turns on it.
            stats.failure_class = "no_progress"
            break
        if stats.invalid_tool_calls >= 8:
            stats.failure_class = "invalid_tool_call_storm"
            break
        if stats.edits_failed >= 5 and stats.edits_applied == 0:
            stats.failure_class = "all_edits_failed"
            break
        # guardrail: bounded read/grep-loop nudge after 6 read-only turns
        if turns_without_edit >= 6 and read_nudges < 2 and stats.turns < max_turns - 1:
            read_nudges += 1
            turns_without_edit = 0
            nudge = ("You have explored for many turns without changing anything. STOP exploring. "
                     "Now make the edit with apply_edit (read_file the exact region first) or "
                     "write_file for a new file, then run the tests.")
            if read_only:
                nudge = ("You have read for many turns. Stop exploring and answer the question now from "
                         "what you have read.")
            session.event("user_message", content=nudge)
            messages.append({"role": "user", "content": nudge})
        # guardrail: after 2 consecutive edit failures, force a re-read of the target file
        if stats.edits_failed - edits_failed_at_nudge >= 2:
            edits_failed_at_nudge = stats.edits_failed
            nudge = ("Your last edits failed because the SEARCH text did not match the file. "
                     "Call read_file on the target file NOW, copy the exact lines into SEARCH, "
                     "and retry. Do not retry the same failing edit unchanged.")
            session.event("user_message", content=nudge)
            messages.append({"role": "user", "content": nudge})
        # guardrail: after several edits without any check, force verification
        if turn_run_state:
            edits_at_last_test = stats.edits_applied
        if stats.turns >= max_turns - 1:
            gap = _completion_gap()
            nudge = ("This is your final turn. " + gap) if gap else (
                "This is your final turn. Summarize the changes and the verification result.")
            session.event("user_message", content=nudge)
            messages.append({"role": "user", "content": nudge})
        elif stats.edits_applied - edits_at_last_test >= 4:
            edits_at_last_test = stats.edits_applied
            gap = _completion_gap()
            if gap:
                nudge = "You have edited code several times without checking it. " + gap
                session.event("user_message", content=nudge)
                messages.append({"role": "user", "content": nudge})
        elif turn_run_state in FAILING_STATES and test_nudges < 6:
            test_nudges += 1
            if turn_run_state == SELF_CHECK_FAILED:
                nudge = ("Compare each failing case with the objective. If the objective supports the expected "
                         "result, fix the code with apply_edit. If it does not, your case is wrong: correct or "
                         "drop it. Then check again. Do not repeat the same check unchanged.")
            else:
                nudge = ("The latest test command failed. Read the failure output, fix the root defect "
                         f"with apply_edit, and re-run {plan_verification(repo, scan=repository_scan).describe()}. "
                         "Do not stop while tests fail.")
            session.event("user_message", content=nudge)
            messages.append({"role": "user", "content": nudge})

    stats.wall_s = round(time.monotonic() - started, 1)
    stats.sandbox_mode = box.last_sandbox_mode
    if not stats.failure_class:
        stats.failure_class = "completed" if stats.turns < max_turns else "max_turns"
    if stats.failure_class == "completed" and incomplete_work(repo, objective, edited_files, baseline_stubs, scan=repository_scan):
        stats.failure_class = "incomplete_work"
    last = messages[-1] if messages else {}
    answered = last.get("role") == "assistant" and not last.get("tool_calls") and str(last.get("content") or "").strip()
    if read_only and not answered and stats.llm_errors < 3 and stats.failure_class not in (
        "timeout", "inference_error", "recovery_exhausted", "context_exhausted", "no_answer", "cancelled",
    ):
        # A question that ran out of useful tool calls still gets an answer from what was read,
        # instead of nothing (a repeated read or a turn limit is not a reason to stay silent).
        ask = ("Stop using tools. Answer the operator's question now, in plain text, from what you have "
               "already read above. If that does not settle it, say what is missing.")
        session.event("user_message", content=ask)
        messages.append({"role": "user", "content": ask})
        if _apply_context_budget(hard_context_chars, reason="final read-only answer"):
            if gate:
                gate.drop()
            try:
                resp = chat_fn(messages=messages, tools=[], temperature=temperature,
                               num_ctx=num_ctx, num_predict=num_predict)
            except Exception as exc:  # inference error: the run stays unanswered
                stats.llm_errors += 1
                stats.errors.append(f"llm_error: {exc}")
            else:
                text = str(resp.get("content") or "").strip()
                names = {str(((t.get("function") or {}).get("name")) or "") for t in box.schemas()}
                if (text and not _defers_inspection(text) and not resp.get("tool_calls")
                        and not parse_text_tool_calls(text, names)):
                    if gate:
                        gate.release()
                    session.event("llm_turn", content=text, tool_calls=[], final_without_tools=True)
                    messages.append({"role": "assistant", "content": text})
                    stats.errors.append(f"answered without tools after the loop stopped ({stats.failure_class})")
                    stats.failure_class = "answered_after_tool_stop"
    # A dead inference socket is not a completed run: if every LLM call errored
    # (or the transport timed out) and no tool turn ever succeeded, reclassify and
    # never report attested=true for a run that produced no model output.
    if stats.llm_errors > 0 and stats.tool_calls == 0:
        if any("timed out" in e or "timeout" in e for e in stats.errors):
            stats.failure_class = "provider_timeout"
        else:
            stats.failure_class = "llm_transport_error"
        stats.attested = False
        stats.attestation_tier = "endpoint_observed_heuristic"
    if stats.llm_errors > 0 and stats.failure_class == "completed":
        stats.attested = False
    if verify_command is not None:
        try:
            vrcpt = run_independent_verification(
                repo,
                task_id=session.task or "engine_loop",
                command_argv=verify_command,
                protected_tests=protected_tests,
                required_new_tests=required_new_tests,
                use_os_sandbox=use_os_sandbox,
                require_os_sandbox=require_os_sandbox,
                repository_limits=repository_limits,
            )
        except Exception as exc:
            stats.verifier_outcome_class = "verification_error"
            stats.errors.append(f"verification_error: {exc}")
            stats.terminal_failure = stats.terminal_failure or str(exc)
            if stats.failure_class in ("completed", "max_turns"):
                stats.failure_class = "verification_error"
            session.event("verification_error", error=str(exc))
        else:
            stats.verifier_receipt_id = vrcpt.receipt_id
            stats.verifier_outcome_class = vrcpt.outcome_class
            stats.source_diff_sha256 = vrcpt.source_diff_sha256
            stats.sandbox_mode = vrcpt.sandbox_mode
    session.event("session_end", failure_class=stats.failure_class, stats=stats.__dict__)
    return messages, stats
