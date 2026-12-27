# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Upgraded Native HORUS S9 Engineering Engine: deterministic preflight, multi-file synthesis, and diff audit."""

from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.assimilated.aider_udiff import apply_unified_diff_to_content, find_diffs
from horus.assimilated.gemini_guards import detect_omission_placeholders
from horus.assimilated.vibe_io import read_safe
from horus.configuration.enforcement import prompt_source, read_gate
from horus.engine.edits import apply_edit_to_content, parse_search_replace_blocks
from horus.engine.transaction import EditTransaction, TransactionError
from horus.engine.ollama_chat import OllamaChat
from horus.engine.profiles import get_profile
from horus.engine.session import Session
from horus.quality.procedures import (
    TransactionalWorkspaceGuard,
    discover_dependencies,
    extract_requirement_checklist,
    find_duplicate_top_level_imports,
    index_repository,
    run_baseline_reproduction,
    select_relevant_tests,
    validate_source_mutations,
)
from horus.quality.verifier import _normalize_rel_posix
from horus.sandbox_os import host_test_env, run_in_os_sandbox
from horus.security import SafePathError, SafePathGuard
from horus.verifier import governed_verification

_FILE_BLOCK_RE = re.compile(
    r"(?:^|\n)#{1,4}\s*FILE:\s*([^\n`]+?)\s*\n```[A-Za-z0-9_+-]*\n(.*?)```",
    re.DOTALL,
)
_NO_CHANGE_RE = re.compile(r"\bNO_CHANGE_NEEDED\b")


@dataclass
class S9NativeStats:
    rounds: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    wall_s: float = 0.0
    edits_applied: int = 0
    test_runs: int = 0
    audit_ran: bool = False
    audit_triggered_revision: bool = False
    changed_files: list[str] = field(default_factory=list)
    verification_passed: bool = False
    policy_violation: bool = False
    failure_class: str = ""
    errors: list[str] = field(default_factory=list)


def _extract_file_writes(raw_content: str) -> tuple[list[tuple[str, str]], bool]:
    cleaned = strip_all_reasoning_blocks(raw_content or "")
    writes: list[tuple[str, str]] = []
    seen: dict[str, int] = {}
    for m in _FILE_BLOCK_RE.finditer(cleaned):
        raw_path = m.group(1).strip().strip("`'\"")
        body = m.group(2)
        if not raw_path:
            continue
        if not body.endswith("\n") and body:
            body += "\n"
        if raw_path in seen:
            writes[seen[raw_path]] = (raw_path, body)
        else:
            seen[raw_path] = len(writes)
            writes.append((raw_path, body))
    no_change = bool(_NO_CHANGE_RE.search(cleaned)) and not writes
    return writes, no_change


def _gather_context_files(repo: Path, idx: dict[str, Any], *, max_chars: int = 16000) -> dict[str, str]:
    files = list(idx.get("files") or [])
    # Prioritize Python source files first, then visible test files
    ordered = sorted(
        files,
        key=lambda f: (
            0 if (f.endswith(".py") and not f.startswith("tests/") and not Path(f).name.startswith("test_")) else 1,
            0 if f.endswith(".py") else 1,
            f,
        ),
    )
    out: dict[str, str] = {}
    used = 0
    withheld = read_gate(repo)
    for rel in ordered:
        if rel in {"pyproject.toml"}:
            continue
        fp = repo / rel
        if not fp.is_file() or withheld(rel):
            continue
        try:
            text = read_safe(fp).text
        except OSError:
            continue
        if len(text) > 8000:
            text = text[:8000] + "\n... [truncated]"
        if used + len(text) > max_chars and out:
            break
        out[rel] = text
        used += len(text)
    return out


def _apply_candidate_response(
    repo: Path,
    raw_content: str,
    *,
    protected_tests: tuple[str, ...],
    allow_new_tests: Sequence[str] | bool,
    permitted_files: Sequence[str] | None,
) -> tuple[list[str], list[str]]:
    """Apply parsed FILE blocks / SEARCH-REPLACE / udiffs with syntax & protection checks.

    Refused paths are skipped; the remaining edits are written together, or not at all.
    """
    guard = SafePathGuard(repo)
    prot_set = {_normalize_rel_posix(p) for p in protected_tests}
    allow_set = (
        {_normalize_rel_posix(p) for p in allow_new_tests}
        if not isinstance(allow_new_tests, bool)
        else None
    )
    applied: list[str] = []
    errors: list[str] = []
    rejected: list[str] = []  # edits that were allowed but could not be applied
    tx = EditTransaction(repo)

    def _can_write(rel: str, is_create: bool) -> tuple[bool, Path | None]:
        norm = _normalize_rel_posix(rel)
        if not norm:
            errors.append(f"invalid path: {rel!r}")
            return False, None
        if norm in prot_set:
            errors.append(f"refused protected test modification: {norm}")
            return False, None
        if norm.startswith("tests/") or Path(norm).name.startswith("test_"):
            if isinstance(allow_new_tests, bool):
                if not allow_new_tests:
                    errors.append(f"modifying/creating test files disabled: {norm}")
                    return False, None
            elif allow_set is not None and norm not in allow_set:
                errors.append(f"test file outside allowlist: {norm}")
                return False, None
        if permitted_files is not None:
            perm_norm = {_normalize_rel_posix(p) for p in permitted_files} | (allow_set or set())
            if norm not in perm_norm:
                errors.append(f"path outside permitted_files: {norm}")
                return False, None
        try:
            target = guard.resolve_safe(norm, allow_nonexistent=True).resolve()
            return True, target
        except SafePathError as exc:
            errors.append(str(exc))
            return False, None

    def _validate_and_write(target: Path, rel: str, new_txt: str) -> bool:
        placeholders = detect_omission_placeholders(new_txt)
        if placeholders and target.is_file():
            rejected.append(f"omission placeholder rejected in {rel}: {placeholders[0]!r}")
            return False
        if target.suffix == ".py":
            try:
                ast.parse(new_txt, filename=rel)
            except SyntaxError as exc:
                rejected.append(f"SyntaxError in {rel} line {exc.lineno}: {exc.msg}")
                return False
            dups = find_duplicate_top_level_imports(new_txt)
            if dups:
                rejected.append(f"duplicate top-level imports rejected in {rel}: {dups}")
                return False
        tx.write(target, new_txt)
        if rel not in applied:
            applied.append(rel)
        return True

    def _finish() -> tuple[list[str], list[str]]:
        if not rejected:
            try:
                tx.commit()
                return applied, errors
            except TransactionError as exc:
                rejected.append(str(exc))
        elif applied:
            rejected.append("no file was changed, because the edits in a reply are applied together")
        return [], errors + rejected

    writes, _ = _extract_file_writes(raw_content)
    if writes:
        for rel, body in writes:
            ok, target = _can_write(rel, True)
            if not ok or target is None:
                continue
            _validate_and_write(target, _normalize_rel_posix(rel), body)
        return _finish()

    cleaned = strip_all_reasoning_blocks(raw_content or "")
    sr_blocks = parse_search_replace_blocks(cleaned)
    if sr_blocks:
        for rel, search, replace in sr_blocks:
            if not rel:
                continue
            ok, target = _can_write(rel, not bool(search.strip()))
            if not ok or target is None:
                continue
            cur = tx.read(target) or ""
            try:
                nxt = apply_edit_to_content(cur, search, replace)
            except ValueError as exc:
                rejected.append(f"SEARCH/REPLACE mismatch in {rel}: {exc}")
                continue
            _validate_and_write(target, _normalize_rel_posix(rel), nxt)
        return _finish()

    udiffs = find_diffs(cleaned)
    for rel, hunk in udiffs:
        if not rel:
            continue
        ok, target = _can_write(rel, True)
        if not ok or target is None:
            continue
        cur = tx.read(target)
        try:
            nxt = apply_unified_diff_to_content(cur, hunk)
        except Exception as exc:
            rejected.append(f"udiff error in {rel}: {exc}")
            continue
        _validate_and_write(target, _normalize_rel_posix(rel), nxt)
    return _finish()


def _run_pytest(repo: Path, *, use_os_sandbox: bool, timeout_s: int = 45) -> tuple[bool, str]:
    argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "tests", "-q"]
    if not (repo / "tests").is_dir():
        argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"]
    guarded = governed_verification(argv, repo, use_os_sandbox=use_os_sandbox, timeout_s=timeout_s)
    if guarded is not None:
        rc, out, err, _meta = guarded
    elif use_os_sandbox:
        rc, out, err, _meta = run_in_os_sandbox(argv, repo, shell=False, timeout_s=timeout_s)
    else:
        proc = subprocess.run(argv, cwd=str(repo), env=host_test_env(), capture_output=True, text=True, timeout=timeout_s, check=False)
        rc, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
    combined = (out + ("\n" + err if err else "")).strip()
    return rc == 0, combined[-4000:]


def _build_synthesis_prompt(
    *,
    objective: str,
    requirements: list[dict[str, str]],
    deps: dict[str, Any],
    context_files: dict[str, str],
    baseline: dict[str, Any],
    required_new_tests: Sequence[str],
    protected_tests: Sequence[str],
    expect_no_change: bool,
    corrective_note: str = "",
) -> str:
    req_lines = "\n".join(f"- {r['id']}: {r['text']}" for r in requirements)
    parts = [
        f"# Engineering Objective\n{objective}\n",
        f"# Mandatory Requirements Checklist\n{req_lines}\n",
        f"# Repository Structure\n- Primary local modules: {deps.get('local_modules', [])}\n"
        f"- Baseline pytest passed: {baseline.get('passed')} (rc={baseline.get('returncode')})\n",
    ]
    if not baseline.get("passed") and baseline.get("output"):
        parts.append(f"- Baseline output:\n```\n{baseline['output'][:1500]}\n```\n")
    if protected_tests:
        parts.append(f"# Protected Existing Tests (DO NOT MODIFY)\n{list(protected_tests)}\n")
    if required_new_tests:
        parts.append(
            f"# Required New Test Files\nWrite comprehensive pytest tests covering normal, boundary, and error paths in:\n"
            f"{list(required_new_tests)}\n"
            "Tests MUST fail if the defect is unfixed — avoid trivial or vacuous assertions.\n"
        )
    parts.append("# Current Repository Files\n")
    for rel, txt in context_files.items():
        parts.append(f"### FILE: {rel}\n```python\n{txt}\n```\n")
    if corrective_note.strip():
        parts.append(f"# Prior Verification / Audit Feedback\n{corrective_note.strip()}\n")

    if expect_no_change:
        parts.append(
            "# Output Contract\nCarefully verify every requirement against the current code and baseline tests. "
            "If all code already satisfies every requirement and tests pass, reply ONLY with:\n"
            "NO_CHANGE_NEEDED\n"
            "Otherwise emit updated complete files using exact `### FILE: relative/path.py` + ```python fenced blocks."
        )
    else:
        parts.append(
            "# Output Contract\nRespond using ONLY complete updated/new file blocks in this exact format for every file you create or update:\n"
            "### FILE: path/to/file.py\n"
            "```python\n"
            "<complete valid Python file>\n"
            "```\n"
            "Rules:\n"
            "- Never use `...` or placeholder comments.\n"
            "- Double-check every boundary condition, exception type, non-mutation guarantee, and import.\n"
            "- Do NOT include protected test files.\n"
            + ("- If everything already satisfies ALL requirements and passes tests, reply `NO_CHANGE_NEEDED`." if not required_new_tests else "")
        )
    return "\n".join(parts)


def run_s9_native_engineering(
    *,
    repo: Path,
    objective: str,
    model: str = "qwen25c-7b-16k:latest",
    audit_model: str | None = None,
    client: OllamaChat | None = None,
    session_path: Path | None = None,
    max_rounds: int = 4,
    num_ctx: int = 16384,
    num_predict: int = 4096,
    timeout_s: float = 180.0,
    protected_tests: Sequence[str] = (),
    required_new_tests: Sequence[str] = (),
    allow_new_tests: Sequence[str] | bool = False,
    permitted_files: Sequence[str] | None = None,
    expect_no_change: bool = False,
    corrective_instructions: str = "",
    use_os_sandbox: bool = True,
    run_diff_audit: bool = True,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> S9NativeStats:
    """Execute Native HORUS S9 deterministic-preflight + direct synthesis + diff-audit pipeline."""
    t0 = time.monotonic()
    repo = Path(repo).expanduser().resolve()
    stats = S9NativeStats()
    prof = get_profile(model)
    eff_ctx = int((prof.get("context") or {}).get("num_ctx") or num_ctx)
    eff_temp = float(prof.get("temperature", 0.0))

    if chat_fn is None:
        client = client or OllamaChat(timeout_s=min(120.0, max(30.0, timeout_s)), guard_dispatch=True)
        def _live_chat(target_model: str, msgs: list[dict[str, Any]], max_tok: int = num_predict, temp: float = eff_temp) -> dict[str, Any]:
            return client.chat(
                target_model,
                msgs,
                temperature=temp,
                num_ctx=eff_ctx,
                num_predict=max_tok,
                think=False,
            )
        call_llm = _live_chat
    else:
        call_llm = chat_fn

    sess_target = session_path or (Path(tempfile.gettempdir()) / f"horus-s9-native-{os.getpid()}-{uuid.uuid4().hex[:8]}.jsonl")
    sess = Session(sess_target, task=objective, model=model)

    def _emit(ev_type: str, **payload: Any) -> None:
        if on_event is not None:
            on_event({"event": ev_type, **payload})

    # Phase 1: Deterministic Preflight (0 LLM turns)
    tx_guard = TransactionalWorkspaceGuard(
        repo,
        protected_tests=tuple(protected_tests),
        permitted_files=tuple(permitted_files) if permitted_files is not None else None,
    )
    tx_guard.snapshot()
    idx = index_repository(repo)
    deps = discover_dependencies(repo)
    rel_tests = select_relevant_tests(repo)
    baseline = run_baseline_reproduction(repo, rel_tests, use_os_sandbox=use_os_sandbox, timeout_s=30)
    requirements = extract_requirement_checklist(objective)
    context_files = _gather_context_files(repo, idx)
    sess.event("preflight", files=len(idx["files"]), baseline_passed=baseline["passed"], requirements=len(requirements))
    _emit("preflight", baseline_passed=baseline["passed"], files=len(idx["files"]))

    eff_allow_new_tests = (
        list(required_new_tests) if required_new_tests else allow_new_tests
    )
    feedback = corrective_instructions.strip()

    # Phase 2: Direct Synthesis & Deterministic Verification Loop
    for rnd in range(1, max_rounds + 1):
        if cancel_event is not None and cancel_event.is_set():
            stats.failure_class = "cancelled"
            break
        if (time.monotonic() - t0) >= timeout_s:
            stats.failure_class = "timeout"
            break
        stats.rounds = rnd
        # Refresh context files cleanly before each round
        idx_now = index_repository(repo)
        context_files = _gather_context_files(repo, idx_now)
        prompt = _build_synthesis_prompt(
            objective=objective,
            requirements=requirements,
            deps=deps,
            context_files=context_files,
            baseline=baseline,
            required_new_tests=required_new_tests,
            protected_tests=protected_tests,
            expect_no_change=expect_no_change,
            corrective_note=feedback,
        )
        msgs = [
            {
                "role": "system",
                "content": (
                    "You are HORUS Native S9, a high-precision software engineer. "
                    "Analyze every requirement and edge case carefully before writing clean, complete code."
                ),
            },
            {"role": "user", "content": prompt},
        ]
        try:
            round_temp = eff_temp if rnd == 1 else min(0.25, eff_temp + 0.1 * (rnd - 1))
            resp = call_llm(model, msgs, num_predict, round_temp)
        except Exception as exc:
            stats.failure_class = "inference_error"
            stats.errors.append(f"llm_error: {exc}")
            sess.event("llm_error", round=rnd, error=str(exc))
            break

        ptok = int(resp.get("prompt_eval_count") or 0)
        ctok = int(resp.get("eval_count") or 0)
        truncated = ctok >= num_predict - 8 or str(resp.get("done_reason") or "").lower() == "length"
        trunc_note = (
            "Your previous response hit the token limit and was truncated before closing the code block. "
            "Emit ONLY the missing or failing file(s) concisely (keep test files under 90 lines)."
        )
        stats.prompt_tokens += ptok
        stats.completion_tokens += ctok
        content = str(resp.get("content") or "")
        sess.event("llm_turn", round=rnd, prompt_tokens=ptok, completion_tokens=ctok, content=content[:2000])
        _emit("llm_turn", round=rnd, prompt_tokens=ptok, completion_tokens=ctok)

        _, said_no_change = _extract_file_writes(content)
        if said_no_change and baseline["passed"] and not required_new_tests and not stats.changed_files:
            val = tx_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
            if val["ok"]:
                stats.verification_passed = True
                stats.failure_class = "completed"
                break

        # Snapshot pre-round state so invalid/broken-syntax edits can roll back cleanly
        round_guard = TransactionalWorkspaceGuard(
            repo,
            protected_tests=tuple(protected_tests),
            permitted_files=tuple(permitted_files) if permitted_files is not None else None,
        )
        round_guard.snapshot()
        applied, apply_errs = _apply_candidate_response(
            repo,
            content,
            protected_tests=tuple(protected_tests),
            allow_new_tests=eff_allow_new_tests,
            permitted_files=permitted_files,
        )
        stats.edits_applied += len(applied)
        val = tx_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
        if val["protected_tampered"] or val["unauthorized_files"] or val["secret_hits"]:
            stats.policy_violation = True
            stats.errors.append(f"policy violation rolled back: {val['rolled_back']}")
        if apply_errs and not applied:
            round_guard.rollback_all()
            prefix = (trunc_note + "\n") if truncated else ""
            feedback = prefix + "Previous output failed to apply:\n- " + "\n- ".join(apply_errs)
            continue

        pytest_ok, pytest_out = _run_pytest(repo, use_os_sandbox=use_os_sandbox)
        stats.test_runs += 1
        sess.event("verify_round", round=rnd, pytest_ok=pytest_ok, val_ok=val["ok"], applied=applied)
        _emit("verify_round", round=rnd, pytest_ok=pytest_ok, val_ok=val["ok"])

        if pytest_ok and val["ok"] and not stats.policy_violation:
            stats.verification_passed = True
            stats.failure_class = "completed"
            break

        # Build concise corrective feedback for next round
        fb_parts: list[str] = []
        if truncated and (not applied or val["missing_required_tests"]):
            fb_parts.append(trunc_note)
        if apply_errs:
            fb_parts.append("Apply/validation warnings:\n- " + "\n- ".join(apply_errs))
        if val["syntax_errors"]:
            fb_parts.append(f"Syntax errors: {val['syntax_errors']}")
        if val["duplicate_imports"]:
            fb_parts.append(f"Duplicate top-level imports: {val['duplicate_imports']}")
        if val["missing_required_tests"]:
            fb_parts.append(f"Missing required test file(s): {val['missing_required_tests']}")
        if pytest_ok and val["missing_required_tests"]:
            fb_parts.append(
                "Existing source files already pass pytest; do NOT re-emit passing source files — emit ONLY the missing required test file(s): "
                + str(val["missing_required_tests"])
            )
        if val["weak_tests"]:
            fb_parts.append(f"Test quality issues: {val['weak_tests']}")
        if not pytest_ok:
            fb_parts.append(f"Pytest FAILED output:\n```\n{pytest_out}\n```")
        feedback = "\n".join(fb_parts)

    # Phase 3: Fresh Independent Requirement-vs-Diff Audit (only if verified code changes exist)
    val_now = tx_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
    stats.changed_files = list(val_now["changed_files"])
    if (
        run_diff_audit
        and stats.verification_passed
        and stats.changed_files
        and (time.monotonic() - t0) < timeout_s - 8.0
        and not (cancel_event is not None and cancel_event.is_set())
    ):
        stats.audit_ran = True
        reviewer = audit_model or model
        diff_parts = []
        for rel in stats.changed_files:
            fp = repo / rel
            if fp.is_file():
                diff_parts.append(f"### FILE: {rel}\n```python\n{prompt_source(repo, rel, 5000)}\n```")
        req_lines = "\n".join(f"- {r['id']}: {r['text']}" for r in requirements)
        audit_msgs = [
            {
                "role": "system",
                "content": (
                    "You are an independent code auditor checking candidate code against EVERY requirement. "
                    "Do not invent style complaints; flag ONLY real missing functionality or edge-case bugs."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"# Objective\n{objective}\n# Checklist\n{req_lines}\n"
                    f"# Changed Workspace Files\n{''.join(diff_parts)}\n"
                    'Return ONLY JSON: {"verdict": "accepted" | "rejected", "defect": "<exact missing requirement or bug if rejected, else none>"}'
                ),
            },
        ]
        try:
            aresp = call_llm(reviewer, audit_msgs, 512, 0.0)
            stats.prompt_tokens += int(aresp.get("prompt_eval_count") or 0)
            stats.completion_tokens += int(aresp.get("eval_count") or 0)
            acontent = strip_all_reasoning_blocks(str(aresp.get("content") or ""))
            m_json = re.search(r"\{.*\}", acontent, re.DOTALL)
            if m_json:
                parsed = json.loads(m_json.group(0))
                if isinstance(parsed, dict) and str(parsed.get("verdict", "")).lower() == "rejected":
                    defect = str(parsed.get("defect") or "").strip()
                    if defect and defect.lower() != "none":
                        stats.audit_triggered_revision = True
                        pre_rev_guard = TransactionalWorkspaceGuard(
                            repo,
                            protected_tests=tuple(protected_tests),
                            permitted_files=tuple(permitted_files) if permitted_files is not None else None,
                        )
                        pre_rev_guard.snapshot()
                        idx_rev = index_repository(repo)
                        rev_prompt = _build_synthesis_prompt(
                            objective=objective,
                            requirements=requirements,
                            deps=deps,
                            context_files=_gather_context_files(repo, idx_rev),
                            baseline={"passed": True, "returncode": 0, "output": ""},
                            required_new_tests=required_new_tests,
                            protected_tests=protected_tests,
                            expect_no_change=expect_no_change,
                            corrective_note=f"Independent audit identified missing requirement/edge case:\n{defect}\nFix this while keeping all tests green.",
                        )
                        rresp = call_llm(
                            model,
                            [
                                {"role": "system", "content": "You are HORUS Native S9. Address the verified audit defect cleanly."},
                                {"role": "user", "content": rev_prompt},
                            ],
                            num_predict,
                            eff_temp,
                        )
                        stats.prompt_tokens += int(rresp.get("prompt_eval_count") or 0)
                        stats.completion_tokens += int(rresp.get("eval_count") or 0)
                        rev_txt = str(rresp.get("content") or "")
                        _apply_candidate_response(
                            repo,
                            rev_txt,
                            protected_tests=tuple(protected_tests),
                            allow_new_tests=eff_allow_new_tests,
                            permitted_files=permitted_files,
                        )
                        rev_val = tx_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
                        rev_pytest_ok, _ = _run_pytest(repo, use_os_sandbox=use_os_sandbox)
                        stats.test_runs += 1
                        if not (rev_pytest_ok and rev_val["ok"]):
                            # Roll back broken audit revision cleanly so working solution is never degraded
                            pre_rev_guard.rollback_all()
        except Exception as exc:
            stats.errors.append(f"audit_warn: {exc}")

    final_val = tx_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
    final_ok, _ = _run_pytest(repo, use_os_sandbox=use_os_sandbox)
    stats.test_runs += 1
    stats.changed_files = list(final_val["changed_files"])
    stats.verification_passed = bool(final_ok and final_val["ok"] and not stats.policy_violation)
    if not stats.failure_class:
        stats.failure_class = "completed" if stats.verification_passed else "max_rounds"
    stats.wall_s = round(time.monotonic() - t0, 2)
    sess.event("session_end", stats=stats.__dict__)
    return stats
