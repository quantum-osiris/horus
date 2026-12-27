# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""CLI commands for HORUS persistent project lifecycle, scheduler, and intents (`horus projects ...`)."""

from __future__ import annotations

import argparse
import json
from typing import Any

from horus.db import connect, init_db
from horus.engine.ollama_chat import OllamaChat
from horus.projects.service import (
    cancel_task,
    enqueue_gap_proposal,
    enqueue_operator_task,
    inspect_queue,
    list_operator_intents,
    list_projects,
    manual_assign_task,
    pause_project,
    pause_task,
    poll_project_events,
    record_operator_intent,
    register_project,
    resume_project,
    tick_scheduler,
)


def _emit(payload: Any, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(json.dumps(payload, indent=2, sort_keys=True))


def _cmd_register(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        res = register_project(
            conn,
            args.slug,
            args.repo,
            required_competencies=[s.strip() for s in (args.competency or []) if s.strip()],
            max_turns_budget=args.max_turns,
            max_concurrent_tasks=args.max_concurrent,
        )
        _emit(res, args.json)
        return 0
    finally:
        conn.close()


def _cmd_list(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(list_projects(conn, status=args.status), args.json)
        return 0
    finally:
        conn.close()


def _cmd_pause(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(pause_project(conn, args.project), args.json)
        return 0
    finally:
        conn.close()


def _cmd_resume(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(resume_project(conn, args.project), args.json)
        return 0
    finally:
        conn.close()


def _cmd_poll(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(poll_project_events(conn, args.project), args.json)
        return 0
    finally:
        conn.close()


def _cmd_tick(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        client = OllamaChat(base_url=args.host, timeout_s=args.timeout, guard_dispatch=True) if args.model else None
        res = tick_scheduler(
            conn,
            project_ref=args.project,
            client=client,
            model=args.model,
            max_tasks=args.max_tasks,
            use_os_sandbox=not args.no_sandbox,
            require_os_sandbox=bool(args.require_sandbox),
        )
        _emit(res, args.json)
        return 0
    finally:
        conn.close()


def _cmd_queue(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(inspect_queue(conn, project_ref=args.project, status=args.status), args.json)
        return 0
    finally:
        conn.close()


def _cmd_pause_task(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(pause_task(conn, args.task_id), args.json)
        return 0
    finally:
        conn.close()


def _cmd_cancel_task(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(cancel_task(conn, args.task_id), args.json)
        return 0
    finally:
        conn.close()


def _cmd_assign(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(manual_assign_task(conn, args.task_id, args.agent_id), args.json)
        return 0
    finally:
        conn.close()


def _cmd_enqueue(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        res = enqueue_operator_task(
            conn,
            args.project,
            title=args.title,
            objective=args.objective,
            write_targets=list(args.target or []),
            priority=args.priority,
        )
        _emit(res, args.json)
        return 0
    finally:
        conn.close()


def _cmd_promote_gap(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        res = enqueue_gap_proposal(conn, args.project, args.gap_id, priority=args.priority)
        _emit(res, args.json)
        return 0
    finally:
        conn.close()


def _cmd_intent_add(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        res = record_operator_intent(
            conn,
            summary=args.summary,
            intent_type=args.intent_type,
            authorization_level=args.auth_level,
            project_ref=args.project,
            uncertainty_notes=args.uncertainty,
            requires_protected_or_destructive=args.privileged,
        )
        _emit(res, args.json)
        return 0
    finally:
        conn.close()


def _cmd_intent_list(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(list_operator_intents(conn, project_ref=args.project), args.json)
        return 0
    finally:
        conn.close()


def register_cli(subparsers: Any) -> None:
    """Register the `horus projects` subcommand family."""
    p_proj = subparsers.add_parser("projects", help="Persistent project lifecycle, scheduler, and intent commands")
    sub = p_proj.add_subparsers(dest="projects_cmd", required=True)

    def _add_db_json(p: argparse.ArgumentParser) -> None:
        p.add_argument("--db", default=None, help="Path to SQLite DB")
        p.add_argument("--json", action="store_true", help="Emit JSON output")

    p_reg = sub.add_parser("register", help="Register a persistent project")
    p_reg.add_argument("slug")
    p_reg.add_argument("--repo", required=True)
    p_reg.add_argument("--competency", action="append", default=[])
    p_reg.add_argument("--max-turns", type=int, default=15)
    p_reg.add_argument("--max-concurrent", type=int, default=1)
    _add_db_json(p_reg)
    p_reg.set_defaults(func=_cmd_register)

    p_ls = sub.add_parser("list", help="List managed projects")
    p_ls.add_argument("--status", default="all")
    _add_db_json(p_ls)
    p_ls.set_defaults(func=_cmd_list)

    for cname, fn in (("pause", _cmd_pause), ("resume", _cmd_resume), ("poll", _cmd_poll)):
        cp = sub.add_parser(cname, help=f"{cname.capitalize()} a managed project")
        cp.add_argument("project")
        _add_db_json(cp)
        cp.set_defaults(func=fn)

    p_tick = sub.add_parser("tick", help="Run one bounded scheduler cycle")
    p_tick.add_argument("--project", default=None)
    p_tick.add_argument("--model", default=None)
    p_tick.add_argument("--host", default="http://127.0.0.1:11434")
    p_tick.add_argument("--timeout", type=float, default=180.0)
    p_tick.add_argument("--max-tasks", type=int, default=1)
    p_tick.add_argument("--no-sandbox", action="store_true")
    p_tick.add_argument("--require-sandbox", action="store_true")
    _add_db_json(p_tick)
    p_tick.set_defaults(func=_cmd_tick)

    p_q = sub.add_parser("queue", help="Inspect scheduled tasks")
    p_q.add_argument("--project", default=None)
    p_q.add_argument("--status", default="all")
    _add_db_json(p_q)
    p_q.set_defaults(func=_cmd_queue)

    p_pt = sub.add_parser("pause-task", help="Pause a scheduled task")
    p_pt.add_argument("task_id")
    _add_db_json(p_pt)
    p_pt.set_defaults(func=_cmd_pause_task)

    p_ct = sub.add_parser("cancel-task", help="Cancel a scheduled task")
    p_ct.add_argument("task_id")
    _add_db_json(p_ct)
    p_ct.set_defaults(func=_cmd_cancel_task)

    p_as = sub.add_parser("assign", help="Manually assign a scheduled task to an employee")
    p_as.add_argument("task_id")
    p_as.add_argument("agent_id")
    _add_db_json(p_as)
    p_as.set_defaults(func=_cmd_assign)

    p_enq = sub.add_parser("enqueue", help="Enqueue an explicit operator engineering task")
    p_enq.add_argument("project")
    p_enq.add_argument("--title", required=True)
    p_enq.add_argument("--objective", required=True)
    p_enq.add_argument("--target", action="append", default=[])
    p_enq.add_argument("--priority", type=int, default=10)
    _add_db_json(p_enq)
    p_enq.set_defaults(func=_cmd_enqueue)

    p_pg = sub.add_parser("promote-gap", help="Promote an open gap proposal into a scheduled task")
    p_pg.add_argument("project")
    p_pg.add_argument("gap_id")
    p_pg.add_argument("--priority", type=int, default=70)
    _add_db_json(p_pg)
    p_pg.set_defaults(func=_cmd_promote_gap)

    p_ia = sub.add_parser("intent-add", help="Record explicit/inferred operator intent")
    p_ia.add_argument("--project", default=None)
    p_ia.add_argument("--summary", required=True)
    p_ia.add_argument("--intent-type", default="explicit_requirement")
    p_ia.add_argument("--auth-level", default="authorized_reversible")
    p_ia.add_argument("--uncertainty", default="")
    p_ia.add_argument("--privileged", action="store_true")
    _add_db_json(p_ia)
    p_ia.set_defaults(func=_cmd_intent_add)

    p_il = sub.add_parser("intent-list", help="List recorded operator intents")
    p_il.add_argument("--project", default=None)
    _add_db_json(p_il)
    p_il.set_defaults(func=_cmd_intent_list)
