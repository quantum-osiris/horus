"""CLI commands for Project HORUS Track A competitive benchmarking."""

from __future__ import annotations

import argparse
import json
from typing import Any

from horus.benchmarks.competitive import (
    list_tasks,
    qualify_local_models,
    run_track_a_benchmark,
)
from horus.benchmarks.s9_harness import S9_CONFIGS, run_s9_benchmark


def _cmd_list(args: argparse.Namespace) -> int:
    tasks = list_tasks(args.suite)
    if args.json:
        print(json.dumps({"suite": args.suite, "tasks": tasks}, indent=2))
        return 0
    for t in tasks:
        print(f"- {t['task_id']:26s} [{t['suite']}:{t['domain']}] {t['title']}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    runners = [r.strip() for r in args.runner.split(",") if r.strip()] if args.runner else None
    task_ids = [t.strip() for t in args.task.split(",") if t.strip()] if args.task else None
    report = run_track_a_benchmark(
        runners=runners,
        task_ids=task_ids,
        suite=args.suite,
        model=args.model,
        max_turns=args.max_turns,
        num_ctx=args.num_ctx,
        use_os_sandbox=not args.no_sandbox,
        timeout_s=args.timeout_s,
        out_path=args.out,
        resume=args.resume,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Track A Model: {report['model']}")
        for row in report["summary"]:
            print(
                f"  {row['runner']:18s} passed={row['tasks_passed']}/{row['tasks_run']} "
                f"unavail={row['unavailable_count']} wall={row['total_wall_s']}s "
                f"tokens={row['total_prompt_tokens']}+{row['total_completion_tokens']}"
            )
    return 0


def _cmd_qualify_models(args: argparse.Namespace) -> int:
    models = [m.strip() for m in args.models.split(",") if m.strip()] if args.models else None
    report = qualify_local_models(models=models, num_ctx=args.num_ctx, out_path=args.out)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for row in report["models"]:
            print(
                f"  {row['model']:24s} status={row['status']:10s} "
                f"tool={row.get('tool_call_ok')} syn={row.get('syntax_ok')} "
                f"wall={row.get('wall_s')}s gpu={row.get('gpu_offload_pct')}%"
            )
    return 0


def register_cli(subparsers: Any) -> None:
    p = subparsers.add_parser("bench", help="Run controlled Track A competitive benchmarks")
    sub = p.add_subparsers(dest="bench_cmd", required=True)

    p_list = sub.add_parser("list", help="List diagnostic and held-out benchmark tasks")
    p_list.add_argument("--suite", choices=["diagnostic", "heldout", "all"], default="diagnostic")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_cmd_list)

    p_run = sub.add_parser("run", help="Run Track A benchmark suite")
    p_run.add_argument(
        "--runner",
        help="Comma-separated runners (horus-baseline,horus-optimized,horus-s8,horus-ablate-gate,horus-ablate-dyn,aider,vibe,opencode)",
    )
    p_run.add_argument("--suite", choices=["diagnostic", "heldout", "all"], default="diagnostic")
    p_run.add_argument("--task", help="Comma-separated task IDs to run")
    p_run.add_argument("--model", default="qwen3-8b-16k:latest")
    p_run.add_argument("--max-turns", type=int, default=12)
    p_run.add_argument("--num-ctx", type=int, default=16384)
    p_run.add_argument("--timeout-s", type=int, default=180)
    p_run.add_argument("--no-sandbox", action="store_true")
    p_run.add_argument("--out", help="Write full JSON benchmark report to path")
    p_run.add_argument("--resume", action="store_true", help="Resume from existing --out checkpoint")
    p_run.add_argument("--json", action="store_true")
    p_run.set_defaults(func=_cmd_run)

    p_qual = sub.add_parser("qualify-models", help="Sequentially probe installed local Ollama models")
    p_qual.add_argument("--models", help="Comma-separated Ollama model tags")
    p_qual.add_argument("--num-ctx", type=int, default=16384)
    p_qual.add_argument("--out", help="Write JSON model qualification report to path")
    p_qual.add_argument("--json", action="store_true")
    p_qual.set_defaults(func=_cmd_qualify_models)
    p_s9 = sub.add_parser("s9", help="Run S9 5-config heterogeneous unseen engineering qualification")
    p_s9.add_argument("--config", help=f"Comma-separated configs ({','.join(S9_CONFIGS.keys())})")
    p_s9.add_argument("--task", help="Comma-separated S9 unseen task IDs")
    p_s9.add_argument("--model", default="qwen3-8b-16k:latest")
    p_s9.add_argument("--trials", type=int, default=1)
    p_s9.add_argument("--max-turns", type=int, default=14)
    p_s9.add_argument("--timeout-s", type=int, default=180)
    p_s9.add_argument("--no-sandbox", action="store_true")
    p_s9.add_argument("--out", help="Write full S9 JSON report to path")
    p_s9.add_argument("--resume", action="store_true")
    p_s9.add_argument("--json", action="store_true")
    p_s9.set_defaults(func=_cmd_s9)


def _cmd_s9(args: argparse.Namespace) -> int:
    configs = [c.strip() for c in args.config.split(",") if c.strip()] if args.config else None
    tasks = [t.strip() for t in args.task.split(",") if t.strip()] if args.task else None
    report = run_s9_benchmark(
        configs=configs,
        task_ids=tasks,
        model=args.model,
        trials=args.trials,
        timeout_s=args.timeout_s,
        max_turns=args.max_turns,
        use_os_sandbox=not args.no_sandbox,
        out_path=args.out,
        resume=args.resume,
    )
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        for row in report["summary"]:
            print(
                f"  {row['config']:30s} pass={row['tasks_passed']}/{row['tasks_attempted']} "
                f"unavail={row['unavailable_count']} wall={row['total_wall_s']}s "
                f"tok={row['total_prompt_tokens']}+{row['total_completion_tokens']}"
            )
    return 0


