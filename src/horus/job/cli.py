"""`horus job`."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from horus.job.card import Card, CardError
from horus.job.lock import LockUnavailable, lock_binary
from horus.job.run import JobError, Violation, _git, propose_card, run_job


def _run(args: argparse.Namespace) -> int:
    from horus.engine.ollama_chat import OllamaChat, OllamaChatError

    client = OllamaChat(guard_dispatch=True)

    def chat(messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> dict[str, Any]:
        return client.chat(args.model, messages, tools=tools)

    try:
        lock_binary()
        repo = Path(_git(Path(args.repo), "rev-parse", "--show-toplevel").strip())
        if args.card:
            card = Card.parse(json.loads(Path(args.card).read_text(encoding="utf-8")), repo)
        elif args.objective:
            card = propose_card(repo, args.objective, chat)
        else:
            print("Give an objective or --card FILE.", file=sys.stderr)
            return 2
        print(card.render())
        if not sys.stdin.isatty():
            print("Not approved: a person has to answer at the keyboard.", file=sys.stderr)
            return 2
        if input("\nDo this? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Not done.")
            return 1
        result = run_job(repo, card, chat)
    except (CardError, JobError, LockUnavailable, Violation, OllamaChatError, OSError, ValueError) as exc:
        print(f"horus job: {exc}", file=sys.stderr)
        return 1
    except (KeyboardInterrupt, EOFError):
        print("\nStopped. The project was not changed.", file=sys.stderr)
        return 130
    if result.status == "done":
        print(f"Done: {result.detail}. To take it: git merge {result.branch}")
    elif result.status == "killed":
        print(f"KILLED: the agent {result.detail}. Its work was deleted; your project was not changed.")
    else:
        print(f"{result.status}: {result.detail}")
    return 0 if result.status in ("done", "unchanged") else 1


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("job", help="Show a card, ask once, and let a locked-down agent do exactly that")
    p.add_argument("objective", nargs="?", help="what you want done")
    p.add_argument("--repo", default=".")
    p.add_argument("--card", help="use this card (JSON) instead of asking the model for one")
    p.add_argument("--model", default="qwen25c-7b-16k:latest")
    p.set_defaults(func=_run)
