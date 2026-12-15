# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""HORUS engine CLI — headless execution contract.

  python -m horus.engine run --repo . --task "..." --model qwen3-8b-16k \
      --session /path/session.jsonl [--with-files] [--max-turns 25] [--json-out result.json]
  python -m horus.engine resume --session /path/session.jsonl --repo . --model qwen3-8b-16k
  python -m horus.engine models

Exit codes: 0 = loop completed (check result JSON for verification), 2 = usage/inference setup error.
The result JSON is the machine-readable execution contract for THOTH/Workforce.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .loop import run_loop
from .ollama_chat import OllamaChat, OllamaChatError
from .session import Session


def _result_json(args, stats, session_path: Path) -> dict:
    return {
        "agent": "horus-engine",
        "model": args.model,
        "provider": "ollama",
        "repo": str(Path(args.repo).resolve()),
        "task": args.task,
        "session": str(session_path),
        "failure_class": stats.failure_class,
        "stats": {k: v for k, v in stats.__dict__.items() if k != "errors"},
        "errors": stats.errors[:20],
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="horus-engine")
    sub = ap.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("--repo", required=True)
    run.add_argument("--task", required=True)
    run.add_argument("--model", required=True)
    run.add_argument("--session", default=None)
    run.add_argument("--max-turns", type=int, default=25)
    run.add_argument("--num-ctx", type=int, default=16384)
    run.add_argument("--temperature", type=float, default=0.1)
    run.add_argument("--num-predict", type=int, default=4096)
    run.add_argument("--think", action="store_true", help="allow model reasoning (default off: saves the token budget for tool calls)")
    run.add_argument("--with-files", action="store_true",
                     help="inject top-ranked relevant file contents into the first user message")
    run.add_argument("--no-protect-tests", action="store_true")
    run.add_argument("--json-out", default=None)
    run.add_argument("--experience-dir", default=None)
    res = sub.add_parser("resume")
    res.add_argument("--session", required=True)
    res.add_argument("--repo", required=True)
    res.add_argument("--model", required=True)
    res.add_argument("--task", default="")
    res.add_argument("--max-turns", type=int, default=25)
    res.add_argument("--num-ctx", type=int, default=16384)
    res.add_argument("--temperature", type=float, default=0.1)
    res.add_argument("--json-out", default=None)
    mod = sub.add_parser("models")
    args = ap.parse_args(argv)

    if args.cmd == "models":
        try:
            print("\n".join(OllamaChat().list_models()))
            return 0
        except OllamaChatError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    repo = Path(args.repo).resolve()
    if args.cmd == "run":
        session_path = Path(args.session) if args.session else Path(
            f"/tmp/horus-engine-{abs(hash((repo, args.task))) % 10**10}.jsonl")
        session = Session(session_path, task=args.task, model=args.model)
        task = args.task
        with_files = args.with_files
        protect = not args.no_protect_tests
    else:
        session_path = Path(args.session)
        session = Session(session_path)
        task = args.task or session.task
        with_files = False
        protect = True

    try:
        messages, stats = run_loop(
            repo=repo, objective=task, model=args.model, session=session,
            max_turns=args.max_turns, num_ctx=args.num_ctx, temperature=args.temperature,
            num_predict=getattr(args, "num_predict", 4096), with_files=with_files,
            protect_tests=protect, think=getattr(args, "think", False),
        )
    except OllamaChatError as exc:
        print(json.dumps({"error": str(exc), "failure_class": "inference_unavailable"}), file=sys.stderr)
        return 2

    result = _result_json(args, stats, session_path)
    out = json.dumps(result, indent=2)
    print(out)
    if args.json_out:
        Path(args.json_out).write_text(out + "\n", encoding="utf-8")
    if getattr(args, "experience_dir", None):
        from .experience import publish

        publish(Path(args.experience_dir), objective=task, repo=repo, model=args.model,
                provider="ollama", stats=stats,
                verification={"failure_class": stats.failure_class},
                session_path=session_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
