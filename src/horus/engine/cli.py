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
    run.add_argument("--host", default=None, help="Optional Ollama loopback base URL override")
    run.add_argument("--json-out", default=None)
    run.add_argument("--experience-dir", default=None)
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
    res.set_defaults(func=_cmd_engine_dispatch, engine_cmd="resume")

    mod = sub.add_parser("models", help="List available local Ollama models")
    mod.add_argument("--host", default=None)
    mod.set_defaults(func=_cmd_engine_dispatch, engine_cmd="models")


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `horus engine ...` subcommands onto the root HORUS parser."""
    p_eng = subparsers.add_parser(
        "engine",
        help="Native HORUS coding & scientific engineering intelligence engine",
    )
    eng_sub = p_eng.add_subparsers(dest="engine_cmd", required=True)
    _add_engine_subcommands(eng_sub)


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

    repo = Path(args.repo).resolve()
    if cmd == "run":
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

    client = OllamaChat(base_url=host)
    try:
        _, stats = run_loop(
            repo=repo,
            objective=task,
            model=args.model,
            client=client,
            session=session,
            max_turns=args.max_turns,
            num_ctx=args.num_ctx,
            temperature=args.temperature,
            num_predict=getattr(args, "num_predict", 4096),
            with_files=with_files,
            protect_tests=protect,
            allow_new_tests=bool(getattr(args, "allow_new_tests", False)),
            memory_context=memory_context,
            think=getattr(args, "think", False),
        )
    except OllamaChatError as exc:
        if conn is not None:
            conn.close()
        print(json.dumps({"error": str(exc), "failure_class": "inference_unavailable"}), file=sys.stderr)
        return 2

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
