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
import time
import uuid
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
from horus.verifier import run_independent_verification

from .edits import parse_search_replace_blocks
from .ollama_chat import OllamaChat, parse_text_tool_calls
from .repomap import build_repo_map, read_relevant_files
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
                  plan: VerificationPlan | None = None, *, read_only: bool = False) -> str:
    parts = [f"# Objective\n{objective}\n"]
    if memory_context.strip():
        parts.append(f"# Retrieved Verified Experience\n{memory_context.strip()}\n")
    rmap = build_repo_map(repo, objective)
    parts.append("# Repository map (ranked by relevance)\n```\n" + (rmap or "(empty)") + "\n```\n")
    if with_files:
        files = read_relevant_files(repo, objective)
        if files:
            parts.append("# Most relevant file contents\n")
            for rel, content in files.items():
                parts.append(f"## {rel}\n```\n{content}\n```\n")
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
    num_ctx: int = 16384,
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
    use_os_sandbox: bool = True,
    require_os_sandbox: bool = False,
    permitted_files: Sequence[str] | None = None,
    enable_structured_tools: bool = True,
    read_only: bool = False,
    question_runs_tests: bool = True,
    dynamic_tool_exposure: bool = False,
    append_user_turn: bool = False,
    completion_gate: bool = False,
    deadline_s: float | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    on_token: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], LoopStats]:
    """Run the agent loop. Returns (messages, stats). `chat_fn` allows fixture injection.

    `completion_gate` sends an unfinished or unchecked final answer back to the model (at most
    three times). Leave it off when the caller verifies independently and redispatches itself.
    """
    repo = Path(repo).resolve()
    try:
        from .structured_tools import recover_incomplete_transactions

        recover_incomplete_transactions(repo)
    except OSError:
        pass
    client = client or OllamaChat()
    if chat_fn is None:
        chat_fn = lambda **kw: client.chat(  # noqa: E731
            model,
            kw["messages"],
            tools=kw.get("tools"),
            temperature=kw.get("temperature", temperature),
            num_ctx=kw.get("num_ctx", num_ctx),
            num_predict=kw.get("num_predict", num_predict),
            think=kw.get("think", think),
            on_token=on_token,
        )
    if session is None:
        session = Session(
            Path(tempfile.gettempdir()) / f"horus-engine-{os.getpid()}-{uuid.uuid4().hex[:8]}.jsonl",
            task=objective,
            model=model,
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
    plan = plan_verification(repo)
    checked_errors: set[str] = set()  # error classes some check has exercised
    if not plan.has_tests:
        def _check_behavior(call_args: dict[str, Any]) -> str:
            rel = box.canonicalize_path(str(call_args.get("path", "")))
            source = box._resolve(rel, allow_nonexistent=False).read_text(encoding="utf-8", errors="replace")
            cases = call_args.get("cases")
            rc, raw = box.run_check(build_check_command(rel, cases, source), CHECK_TIMEOUT_S)
            text, report = read_check_report(rc, raw, len(cases))
            session.event("check_report", path=rel, cases=report, sandbox_mode=box.last_sandbox_mode)
            if not checked_errors and not any(c.get("raises") for c in cases) and requires_rejection(objective):
                text += f"\n[engine] Incomplete check: {MISSING_REJECTION_CASE}."
            return text

        box.register_tool(CHECK_TOOL_SCHEMA, _check_behavior)
    tools = box.schemas()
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
        if not dynamic_tool_exposure:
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
    if not any(m.get("role") == "system" for m in messages):
        system_prompt = build_system_prompt(plan, read_only=read_only)
        messages.insert(0, {"role": "system", "content": system_prompt})
        session.event("system_message", content=system_prompt)
    if not any(m.get("role") == "user" for m in messages):
        um = _user_message(objective, repo, with_files, memory_context=memory_context, plan=plan, read_only=read_only)
        messages.append({"role": "user", "content": um})
        session.event("user_message", content=um)
    elif append_user_turn:
        messages.append({"role": "user", "content": objective})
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
    started = time.monotonic()
    seen_call_keys: dict[tuple[str, str], int] = {}
    turn_ran_test = False
    consecutive_failures = 0
    stall_nudges = 0
    read_nudges = 0
    turns_without_edit = 0
    seen_error_keys: set[tuple[str, str]] = set()
    loop_detector = LoopDetector(k1_threshold=3, cycle_threshold=5, max_period=5)
    recent_read_calls: list[tuple[str, str]] = []
    failed_mutation_digests: dict[tuple[str, tuple[str, ...], str, str], str] = {}
    resumed_applied_actions = dict(session.applied_action_keys())
    edits_at_last_test = 0
    edited_files: set[str] = set()
    baseline_stubs: dict[str, set[str]] = {}
    unverified_edits = False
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
                written = tx.commit()
                box.remember(*written)
                if not written:
                    failure = "no change: the files already have exactly this content"
            except TransactionError as exc:
                failure = str(exc)
        else:
            failure = ("not written, because another edit in the same reply failed. No file was changed: "
                       "fix the failed edit and send all of them again")
        for ok, message in results:
            cid = f"text-{uuid.uuid4().hex[:8]}"
            if ok and failure:
                ok, message = False, failure
            if ok:
                stats.edits_applied += 1
            else:
                stats.edits_failed += 1
            session.event("tool_result", name="apply_edit", call_id=cid, ok=ok, content=message)
            messages.append(tool_result_message("apply_edit", cid, ok, message))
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

    def _completion_gap() -> str:
        """Deterministic reason this answer is not finished, or "" when there is none."""
        problems = incomplete_work(repo, objective, edited_files, baseline_stubs)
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
        current = plan_verification(repo)
        if current.has_tests:
            return (f"Not finished: your last edit has not passed the tests. Run `{current.command}` with "
                    "run_command, read the output, and fix any failure.")
        if not can_self_check(edited_files):
            return ""  # nothing here can execute this language; verification_state stays "unverified"
        return "Not finished. " + self_check_instruction(edited_files)

    while stats.turns < max_turns:
        if deadline_s is not None and (time.monotonic() - started) >= deadline_s:
            stats.failure_class = "timeout"
            break
        stats.turns += 1
        stats.compactions += _compact_messages(messages, max_chars=compact_max_chars)
        phase, active_tools = _select_phase_tools(stats.edits_applied, tests_run_after_last_edit, last_test_passed)
        if not stats.phase_transitions or stats.phase_transitions[-1] != phase:
            stats.phase_transitions.append(phase)
            session.event("phase_transition", phase=phase, turn=stats.turns, tool_count=len(active_tools))
        try:
            resp = chat_fn(messages=messages, tools=active_tools, temperature=temperature,
                           num_ctx=num_ctx, num_predict=num_predict)
        except Exception as exc:  # inference error
            stats.llm_errors += 1
            stats.errors.append(f"llm_error: {exc}")
            session.event("llm_error", error=str(exc))
            if is_context_overflow_error(str(exc)):
                stats.compactions += _compact_messages(
                    messages, max_chars=max(6000, compact_max_chars // 2)
                )
            if stats.llm_errors >= 3:
                stats.failure_class = "inference_error"
                break
            messages.append({"role": "user", "content": f"Inference error: {exc}. Retry."})
            continue
        stats.prompt_tokens += resp.get("prompt_eval_count") or 0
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
            stalled = not content.strip() or (not proposed and (PROMISSORY_RE.search(content) or refused))
            if stalled and stall_nudges < 3:
                # reasoning models can burn the budget thinking and emit nothing; models also
                # stop on promissory text ("I'll now ...") or spurious refusals without acting — nudge, don't accept
                stall_nudges += 1
                if read_only:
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
        for call in tool_calls:
            fn = call.get("function", {})
            name = fn.get("name", "")
            call_id = call.get("id") or f"call-{uuid.uuid4().hex[:8]}"
            repair_rec = call.get("_repair_record")
            if isinstance(repair_rec, dict) and repair_rec.get("repaired"):
                stats.repaired_json_calls += 1
                session.event("json_repaired", tool_name=name, call_id=call_id, **repair_rec)
            stats.tool_calls += 1
            args: dict[str, Any] = {}
            try:
                args = safe_json(fn.get("arguments", {}))
                if "_raw" in args and (name in _MUTATING_FILE_TOOLS or name in ("run_command", "inspect_test_failures")):
                    raise ValueError(f"arguments not valid JSON object: {args['_raw'][:200]}")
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
                    if action_key in resumed_applied_actions and _disk_matches_applied_action(box, name, args):
                        stats.replayed_actions_skipped += 1
                        resumed_applied_actions.pop(action_key, None)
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
                            k: v for k, v in seen_call_keys.items() if k[0] not in ("run_command", "check_behavior")
                        }
                        session.record_applied_action(action_key, name, str(args.get("path", "")))
                        stats.edits_applied += 1
                else:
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
            except Exception as exc:
                output = str(exc)
                ok = False
                stats.invalid_tool_calls += 1
                err_key = (name, output[:80])
                if err_key in seen_error_keys:
                    stats.repeated_errors += 1
                else:
                    seen_error_keys.add(err_key)
                if name == "apply_edit" and not output.startswith(("no change", "no-op edit")):
                    stats.edits_failed += 1
                    recent_read_calls.clear()
                stats.errors.append(f"{name}: {exc}")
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
                    }
                )
            session.event("tool_result", name=name, call_id=call_id, ok=ok, content=output[:4000])
            messages.append(tool_result_message(name, call_id, ok, output))
            # One call repeated over and over gets a warning first (below); a cycle of several stops.
            cycle = loop_detector.record_tool_call(name, args)
            if cycle.detected and cycle.period > 1:
                tool_cycle = tool_cycle or cycle
            # progress detection: repeated identical tool calls indicate a stuck loop
            call_key = (name, json.dumps(args, sort_keys=True, default=str))
            seen_call_keys[call_key] = seen_call_keys.get(call_key, 0) + 1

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
                    nudge = (f"You have repeated the same tool call ({rep[0]}) {seen_call_keys[rep]} times; "
                             "it returns the same text each time. Answer the question now from what you have "
                             "already read, without calling tools, or read a different part (offset).")
                else:
                    nudge = (f"You have repeated the same tool call ({rep[0]}) {seen_call_keys[rep]} times. "
                             "STOP repeating it. Change strategy: read the file, make a different edit, "
                             "or run the tests.")
                session.event("user_message", content=nudge)
                messages.append({"role": "user", "content": nudge})
            if seen_call_keys[rep] >= 5:
                stats.failure_class = "repeated_identical_calls"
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
                         f"with apply_edit, and re-run {plan_verification(repo).describe()}. "
                         "Do not stop while tests fail.")
            session.event("user_message", content=nudge)
            messages.append({"role": "user", "content": nudge})

    stats.wall_s = round(time.monotonic() - started, 1)
    stats.sandbox_mode = box.last_sandbox_mode
    if not stats.failure_class:
        stats.failure_class = "completed" if stats.turns < max_turns else "max_turns"
    if stats.failure_class == "completed" and incomplete_work(repo, objective, edited_files, baseline_stubs):
        stats.failure_class = "incomplete_work"
    last = messages[-1] if messages else {}
    answered = last.get("role") == "assistant" and not last.get("tool_calls") and str(last.get("content") or "").strip()
    if read_only and not answered and stats.llm_errors < 3 and stats.failure_class not in ("timeout", "inference_error"):
        # A question that ran out of useful tool calls still gets an answer from what was read,
        # instead of nothing (a repeated read or a turn limit is not a reason to stay silent).
        ask = ("Stop using tools. Answer the operator's question now, in plain text, from what you have "
               "already read above. If that does not settle it, say what is missing.")
        session.event("user_message", content=ask)
        messages.append({"role": "user", "content": ask})
        try:
            resp = chat_fn(messages=messages, tools=[], temperature=temperature,
                           num_ctx=num_ctx, num_predict=num_predict)
        except Exception as exc:  # inference error: the run stays unanswered
            stats.llm_errors += 1
            stats.errors.append(f"llm_error: {exc}")
        else:
            text = str(resp.get("content") or "").strip()
            names = {str(((t.get("function") or {}).get("name")) or "") for t in box.schemas()}
            if text and not resp.get("tool_calls") and not parse_text_tool_calls(text, names):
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
        vrcpt = run_independent_verification(
            repo,
            task_id=session.task or "engine_loop",
            command_argv=verify_command,
            protected_tests=protected_tests,
            required_new_tests=required_new_tests,
            use_os_sandbox=use_os_sandbox,
        )
        stats.verifier_receipt_id = vrcpt.receipt_id
        stats.verifier_outcome_class = vrcpt.outcome_class
        stats.source_diff_sha256 = vrcpt.source_diff_sha256
        stats.sandbox_mode = vrcpt.sandbox_mode
    session.event("session_end", failure_class=stats.failure_class, stats=stats.__dict__)
    return messages, stats
