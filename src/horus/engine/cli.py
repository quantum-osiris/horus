# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""HORUS engine CLI — headless execution contract & `horus engine ...` hook.

  horus engine run --repo . --task "..." --model qwen3-8b-16k \
      --session /path/session.jsonl [--with-files] [--with-memory] [--db horus.db]
  horus engine resume --session /path/session.jsonl --repo . --model qwen3-8b-16k
  horus engine models

Exit codes: 0 = loop completed (check result JSON for verification), 2 = usage/inference setup error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .loop import run_loop
from .ollama_chat import OllamaChat, OllamaChatError
from .session import Session


def _add_shared_capability_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--with-github", action="store_true", help="Attach scoped read-only GitHub inspection tools")
    parser.add_argument("--with-browser", action="store_true", help="Launch scoped Chromium CDP browser session tools")
    parser.add_argument("--allow-host", action="append", default=[], help="Authorized host for browser session (default loopback)")
    parser.add_argument("--with-desktop", action="store_true", help="Attach scoped Windows UIA desktop bridge tools")
    parser.add_argument("--allow-process", action="append", default=[], help="Allowlisted Windows app basename for desktop bridge")
    parser.add_argument("--desktop-save-dir", default=None, help="Authorized directory for desktop save_document_text")
    parser.add_argument("--with-self-tools", action="store_true", help="Attach self-status, resource, capability, and gap tools")
    parser.add_argument("--with-platform-tools", action="store_true", help="Attach EQD quality, dispatcher, project, THOTH, workforce, and memory tools")
    parser.add_argument("--with-all-tools", action="store_true", help="Enable github + self + platform + browser + desktop capabilities")
    parser.add_argument("--profile", action="store_true", help="Load measured default parameters for --model from profiles.py")


def _add_engine_subcommands(sub: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    run = sub.add_parser("run", help="Run the HORUS intelligence engine against a repository")
    run.add_argument("--repo", required=True)
    run.add_argument("--task", required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--session", default=None)
    run.add_argument("--max-turns", type=int, default=25)
    run.add_argument("--num-ctx", type=int, default=16384)
    run.add_argument("--temperature", type=float, default=0.1)
    run.add_argument("--num-predict", type=int, default=4096)
    run.add_argument(
        "--think",
        action="store_true",
        help="Allow model reasoning (default off: saves token budget for tool calls)",
    )
    run.add_argument(
        "--with-files",
        action="store_true",
        help="Inject top-ranked relevant file contents into the first user message",
    )
    run.add_argument("--no-protect-tests", action="store_true")
    run.add_argument(
        "--allow-new-tests",
        action="store_true",
        help="Allow creating new test files under tests/ while protecting existing test files",
    )
    run.add_argument("--db", default=None, help="Optional HORUS SQLite DB for memory retrieval & receipts")
    run.add_argument("--agent", default=None, help="Optional workforce agent_id for receipt provenance")
    run.add_argument(
        "--with-memory",
        action="store_true",
        help="Retrieve verified non-fixture institutional memory from --db before starting",
    )
    run.add_argument(
        "--context-file",
        default=None,
        help="Reference text to show the model. It is never read as part of the objective",
    )
    run.add_argument("--host", default=None, help="Optional Ollama loopback base URL override")
    run.add_argument("--json-out", default=None)
    run.add_argument("--experience-dir", default=None)
    run.add_argument("--completion-gate", action=argparse.BooleanOptionalAction, default=True)
    run.add_argument("--dynamic-tools", action="store_true", default=False)
    _add_shared_capability_flags(run)
    run.set_defaults(func=_cmd_engine_dispatch, engine_cmd="run")

    res = sub.add_parser("resume", help="Resume an interrupted HORUS engine session")
    res.add_argument("--session", required=True)
    res.add_argument("--repo", required=True)
    res.add_argument("--model", required=True)
    res.add_argument("--task", default="")
    res.add_argument("--max-turns", type=int, default=25)
    res.add_argument("--num-ctx", type=int, default=16384)
    res.add_argument("--temperature", type=float, default=0.1)
    res.add_argument("--num-predict", type=int, default=4096)
    res.add_argument("--allow-new-tests", action="store_true")
    res.add_argument("--db", default=None)
    res.add_argument("--agent", default=None)
    res.add_argument("--with-memory", action="store_true")
    res.add_argument("--host", default=None)
    res.add_argument("--json-out", default=None)
    _add_shared_capability_flags(res)
    res.set_defaults(func=_cmd_engine_dispatch, engine_cmd="resume")

    mod = sub.add_parser("models", help="List available local Ollama models")
    mod.add_argument("--host", default=None)
    mod.set_defaults(func=_cmd_engine_dispatch, engine_cmd="models")


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `horus engine ...` and unified `horus chat` subcommands onto the root HORUS parser."""
    p_eng = subparsers.add_parser(
        "engine",
        help="Native HORUS coding & scientific engineering intelligence engine",
    )
    eng_sub = p_eng.add_subparsers(dest="engine_cmd", required=True)
    _add_engine_subcommands(eng_sub)

    p_chat = subparsers.add_parser(
        "chat",
        help="Unified natural-language HORUS session (interactive REPL if --task omitted)",
    )
    p_chat.add_argument("--task", "--prompt", dest="task", default=None, help="Natural-language request (omit to start interactive REPL)")
    p_chat.add_argument("--continue", dest="continue_last", action="store_true", help="Resume latest interactive REPL session")
    p_chat.add_argument("--repo", default=".", help="Workspace repository root (default: .)")
    p_chat.add_argument("--model", default="qwen3-8b-16k:latest", help="Ollama model name")
    p_chat.add_argument("--session", default=None)
    p_chat.add_argument("--max-turns", type=int, default=25)
    p_chat.add_argument("--num-ctx", type=int, default=16384)
    p_chat.add_argument("--temperature", type=float, default=0.1)
    p_chat.add_argument("--num-predict", type=int, default=4096)
    p_chat.add_argument("--think", action="store_true")
    p_chat.add_argument("--with-files", action="store_true")
    p_chat.add_argument("--no-protect-tests", action="store_true")
    p_chat.add_argument("--allow-new-tests", action="store_true")
    p_chat.add_argument("--db", default=None)
    p_chat.add_argument("--agent", default=None)
    p_chat.add_argument("--with-memory", action="store_true")
    p_chat.add_argument("--host", default=None)
    p_chat.add_argument("--json-out", default=None)
    p_chat.add_argument("--experience-dir", default=None)
    p_chat.add_argument("--completion-gate", action=argparse.BooleanOptionalAction, default=True)
    p_chat.add_argument("--dynamic-tools", action="store_true", default=False)
    _add_shared_capability_flags(p_chat)
    p_chat.set_defaults(func=_cmd_engine_dispatch, engine_cmd="chat")

    p_repl = subparsers.add_parser(
        "repl",
        help="Interactive terminal REPL with streaming, @file refs, slash commands, and /undo",
    )
    p_repl.add_argument("--repo", default=".", help="Workspace repository root (default: .)")
    p_repl.add_argument("--model", default="qwen3-8b-16k:latest", help="Ollama model name")
    p_repl.add_argument("--session", default=None)
    p_repl.add_argument("--continue", dest="continue_last", action="store_true")
    p_repl.add_argument("--max-turns", type=int, default=20)
    p_repl.add_argument("--num-ctx", type=int, default=16384)
    p_repl.add_argument("--temperature", type=float, default=0.1)
    p_repl.add_argument("--num-predict", type=int, default=4096)
    p_repl.add_argument("--think", action="store_true")
    p_repl.add_argument("--allow-new-tests", action=argparse.BooleanOptionalAction, default=True)
    p_repl.add_argument("--host", default=None)
    _add_shared_capability_flags(p_repl)
    p_repl.set_defaults(func=_cmd_engine_dispatch, engine_cmd="repl")


def _format_verified_memory(conn: Any, query: str) -> tuple[str, list[str]]:
    from horus.memory.retrieval import retrieve_memories

    hits = retrieve_memories(
        conn,
        query,
        limit=5,
        token_budget=1200,
        include_stale=True,
        include_fixtures=False,
    )
    if not hits:
        return "", []
    lines = [
        f"- [{h.category}{' STALE' if h.is_stale else ''}] {h.title}: {h.content}"
        for h in hits
    ]
    return "\n".join(lines), [h.id for h in hits]


def _result_json(
    args: argparse.Namespace,
    stats: Any,
    session_path: Path,
    *,
    task: str,
    pre_work_memory_ids: list[str],
    receipt_id: str | None,
) -> dict[str, Any]:
    return {
        "agent": "horus-engine",
        "agent_id": getattr(args, "agent", None),
        "model": args.model,
        "model_digest": stats.model_digest or None,
        "attestation_tier": stats.attestation_tier or None,
        "attested": bool(stats.attested),
        "provider": "ollama",
        "repo": str(Path(args.repo).resolve()),
        "task": task,
        "session": str(session_path),
        "failure_class": stats.failure_class,
        "pre_work_memory_ids": pre_work_memory_ids,
        "receipt_id": receipt_id,
        "stats": {k: v for k, v in stats.__dict__.items() if k != "errors"},
        "errors": stats.errors[:20],
    }


def _cmd_engine_dispatch(args: argparse.Namespace) -> int:
    cmd = getattr(args, "engine_cmd", None) or getattr(args, "cmd", None)
    host = getattr(args, "host", None)

    if cmd == "models":
        try:
            print("\n".join(OllamaChat(base_url=host).list_models()))
            return 0
        except OllamaChatError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    if cmd == "repl" or (cmd == "chat" and not getattr(args, "task", None)):
        from .repl import run_interactive_repl

        use_all = bool(getattr(args, "with_all_tools", False))
        regs: list[Any] = []
        repo_path = Path(args.repo).resolve()
        if use_all or getattr(args, "with_github", False):
            from horus.github_ops.service import register_github_tools

            regs.append(lambda box, r=repo_path: register_github_tools(box, repo_root=r))
        if use_all or getattr(args, "with_self_tools", False):
            from horus.gaps.analyzer import register_self_assessment_tools

            regs.append(lambda box, r=repo_path: register_self_assessment_tools(box, repo_root=r))
        if use_all or getattr(args, "with_platform_tools", False):
            from horus.quality.service import register_platform_tools

            regs.append(lambda box, r=repo_path: register_platform_tools(box, repo_root=r))
        run_interactive_repl(
            repo=repo_path,
            model=args.model,
            session_path=getattr(args, "session", None),
            continue_last=bool(getattr(args, "continue_last", False)),
            host=host,
            max_turns=args.max_turns,
            num_ctx=args.num_ctx,
            temperature=args.temperature,
            num_predict=getattr(args, "num_predict", 4096),
            think=bool(getattr(args, "think", False)),
            allow_new_tests=bool(getattr(args, "allow_new_tests", True)),
            tool_registrars=regs or None,
        )
        return 0

    repo = Path(args.repo).resolve()
    if cmd in ("run", "chat"):
        session_path = (
            Path(args.session)
            if args.session
            else Path(f"/tmp/horus-engine-{abs(hash((repo, args.task))) % 10**10}.jsonl")
        )
        session = Session(session_path, task=args.task, model=args.model)
        task = args.task
        with_files = bool(args.with_files)
        protect = not bool(args.no_protect_tests)
    else:
        session_path = Path(args.session)
        session = Session(session_path)
        task = args.task or session.task
        with_files = False
        protect = True

    conn = None
    memory_context = ""
    pre_work_memory_ids: list[str] = []
    db_arg = getattr(args, "db", None)
    if db_arg:
        from horus.db import connect, init_db

        db_path = init_db(db_arg)
        conn = connect(db_path)
        if getattr(args, "with_memory", False):
            memory_context, pre_work_memory_ids = _format_verified_memory(conn, task)
    if getattr(args, "context_file", None):
        reference = Path(args.context_file).read_text(encoding="utf-8")
        memory_context = "\n\n".join(part for part in (memory_context, reference) if part.strip())

    client = OllamaChat(base_url=host, guard_dispatch=True)
    if getattr(args, "profile", False):
        from .profiles import get_profile

        prof = get_profile(args.model)
        eff_max_turns = int(prof.get("max_turns", args.max_turns))
        eff_num_ctx = int(prof.get("num_ctx", args.num_ctx))
        eff_temp = float(prof.get("temperature", args.temperature))
        eff_num_predict = int(prof.get("num_predict", getattr(args, "num_predict", 4096)))
        eff_think = bool(prof.get("think", getattr(args, "think", False)))
    else:
        eff_max_turns = args.max_turns
        eff_num_ctx = args.num_ctx
        eff_temp = args.temperature
        eff_num_predict = getattr(args, "num_predict", 4096)
        eff_think = getattr(args, "think", False)

    use_all = bool(getattr(args, "with_all_tools", False))
    use_github = use_all or bool(getattr(args, "with_github", False))
    use_self = use_all or bool(getattr(args, "with_self_tools", False))
    use_platform = use_all or bool(getattr(args, "with_platform_tools", False))
    use_browser = use_all or bool(getattr(args, "with_browser", False))
    use_desktop = use_all or bool(getattr(args, "with_desktop", False))

    registrars: list[Any] = []
    browser_sess: Any = None
    desk_bridge: Any = None
    try:
        if use_github:
            from horus.github_ops.service import register_github_tools

            registrars.append(lambda box, r=repo: register_github_tools(box, repo_root=r))
        if use_self:
            from horus.gaps.analyzer import register_self_assessment_tools

            resolved_db = Path(db_arg).expanduser().resolve() if db_arg else None
            registrars.append(
                lambda box, r=repo, dp=resolved_db, ig=use_github: register_self_assessment_tools(
                    box, repo_root=r, db_path=dp, include_github=ig
                )
            )
        if use_platform:
            from horus.quality.service import register_platform_tools

            resolved_db = Path(db_arg).expanduser().resolve() if db_arg else None
            registrars.append(
                lambda box, r=repo, dp=resolved_db: register_platform_tools(box, repo_root=r, db_path=dp)
            )
        if use_browser:
            from horus.browser.service import BrowserPolicy, BrowserSession, register_browser_tools

            hosts = tuple(dict.fromkeys(["127.0.0.1", "localhost", *(getattr(args, "allow_host", None) or [])]))
            browser_sess = BrowserSession(BrowserPolicy(allowed_hosts=hosts))
            browser_sess.launch()
            registrars.append(lambda box, s=browser_sess: register_browser_tools(box, s))
        if use_desktop:
            from horus.desktop.bridge import DesktopPolicy, WindowsDesktopBridge, register_desktop_tools

            procs = tuple(dict.fromkeys(["notepad", "notepad.exe", *(getattr(args, "allow_process", None) or [])]))
            sdir = (
                Path(args.desktop_save_dir).expanduser().resolve()
                if getattr(args, "desktop_save_dir", None)
                else None
            )
            desk_bridge = WindowsDesktopBridge(
                DesktopPolicy(allowed_processes=procs, allowed_save_dir=sdir)
            )
            registrars.append(lambda box, b=desk_bridge: register_desktop_tools(box, b))

        _, stats = run_loop(
            repo=repo,
            objective=task,
            model=args.model,
            client=client,
            session=session,
            max_turns=eff_max_turns,
            num_ctx=eff_num_ctx,
            temperature=eff_temp,
            num_predict=eff_num_predict,
            with_files=with_files,
            protect_tests=protect,
            allow_new_tests=bool(getattr(args, "allow_new_tests", False)),
            memory_context=memory_context,
            think=eff_think,
            dynamic_tool_exposure=bool(getattr(args, "dynamic_tools", False)),
            completion_gate=bool(getattr(args, "completion_gate", True)),
            tool_registrars=registrars or None,
        )
    except OllamaChatError as exc:
        if conn is not None:
            conn.close()
        print(json.dumps({"error": str(exc), "failure_class": "inference_unavailable"}), file=sys.stderr)
        return 2
    finally:
        if browser_sess is not None:
            try:
                browser_sess.close()
            except Exception:
                pass
        if desk_bridge is not None:
            try:
                desk_bridge.close()
            except Exception:
                pass

    receipt_id: str | None = None
    if conn is not None:
        try:
            from horus.db import record_inference_receipt

            if stats.attestation_tier == "mock_server":
                cap = "fixture_driven"
                is_fixture = True
            else:
                cap = "live_inference" if stats.attested else "unverified"
                is_fixture = False
            receipt_id = record_inference_receipt(
                conn,
                provider="ollama",
                model=args.model,
                capability_class=cap,
                is_fixture=is_fixture,
                request_payload={
                    "kind": "horus_engine_run",
                    "task": task,
                    "repo": str(repo),
                    "agent_id": getattr(args, "agent", None),
                    "pre_work_memory_ids": pre_work_memory_ids,
                },
                response_text=json.dumps(
                    {
                        "failure_class": stats.failure_class,
                        "edits_applied": stats.edits_applied,
                        "test_runs": stats.test_runs,
                        "first_pass_test_success": stats.first_pass_test_success,
                    },
                    sort_keys=True,
                ),
                latency_ms=int(stats.wall_s * 1000),
                metadata={
                    "agent_id": getattr(args, "agent", None),
                    "model_digest": stats.model_digest,
                    "attestation_tier": stats.attestation_tier,
                    "attested": stats.attested,
                    "pre_work_memory_ids": pre_work_memory_ids,
                    "session": str(session_path),
                },
            )
        finally:
            conn.close()

    result = _result_json(
        args,
        stats,
        session_path,
        task=task,
        pre_work_memory_ids=pre_work_memory_ids,
        receipt_id=receipt_id,
    )
    out = json.dumps(result, indent=2)
    print(out)
    if args.json_out:
        Path(args.json_out).write_text(out + "\n", encoding="utf-8")
    if getattr(args, "experience_dir", None):
        from .experience import publish

        publish(
            Path(args.experience_dir),
            objective=task,
            repo=repo,
            model=args.model,
            provider="ollama",
            stats=stats,
            verification={"failure_class": stats.failure_class, "receipt_id": receipt_id},
            session_path=session_path,
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="horus-engine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    _add_engine_subcommands(sub)
    args = ap.parse_args(argv)
    return _cmd_engine_dispatch(args)


if __name__ == "__main__":
    sys.exit(main())
