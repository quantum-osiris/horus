# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""CLI commands for HORUS-SES-001 Engineering Quality Directorate (`horus quality ...`, `horus dispatch ...`)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from horus.db import connect, init_db
from horus.projects.service import inspect_queue, list_projects, register_project
from horus.quality.context import build_project_context
from horus.quality.service import (
    inspect_cross_repo_quality,
    list_quality_findings,
    list_quality_reviews,
    run_eqd_pipeline,
    run_independent_qc_review,
    seed_eqd_roles_and_qualifications,
)
from horus.quality.verifier import run_deterministic_quality_checks


def _emit(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _cmd_q_inspect(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        if args.cross_repo:
            _emit(inspect_cross_repo_quality(args.cross_repo, conn))
        else:
            _emit(build_project_context(args.repo, args.objective, conn, include_github=args.with_github))
        return 0
    finally:
        conn.close()


def _cmd_q_verify(args: argparse.Namespace) -> int:
    res = run_deterministic_quality_checks(
        args.repo,
        use_os_sandbox=not args.no_sandbox,
        require_os_sandbox=bool(args.require_sandbox),
        required_new_tests=args.require_test or [],
        permitted_files=args.permit_file or None,
    )
    res.pop("receipt_obj", None)
    _emit(res)
    return 0 if res["all_passed"] else 1


def _cmd_q_review(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        proj = register_project(conn, args.project_slug or Path(args.repo).resolve().name, args.repo)
        det = run_deterministic_quality_checks(
            args.repo,
            use_os_sandbox=not args.no_sandbox,
            require_os_sandbox=bool(args.require_sandbox),
            permitted_files=args.permit_file or None,
        )
        receipt_obj = det.pop("receipt_obj")
        from horus.db import record_verification_receipt, utc_now_iso
        import uuid

        record_verification_receipt(conn, receipt_obj)
        tid = f"task_{uuid.uuid4().hex[:14]}"
        ts = utc_now_iso()
        conn.execute(
            """
            INSERT INTO scheduled_tasks (
                task_id, project_id, event_id, gap_id, dedup_key, priority, intent_class,
                authorization_state, title, objective, status, created_at, updated_at
            ) VALUES (?, ?, NULL, NULL, ?, 10, 'explicit_requirement', 'standing_authorized', 'CLI QC review', ?, 'completed', ?, ?)
            """,
            (tid, proj["project_id"], f"cliqca:{tid}", args.objective, ts, ts),
        )
        conn.commit()
        client = None
        if args.model:
            from horus.configuration.settings import load_settings
            from horus.engine.ollama_chat import OllamaChat

            client = OllamaChat(
                base_url=args.host or load_settings(args.repo).get("models.ollama_url"),
                timeout_s=args.timeout, guard_dispatch=True,
            )
        rev = run_independent_qc_review(
            conn,
            workspace=args.repo,
            task_id=tid,
            project_id=proj["project_id"],
            objective=args.objective,
            requirements=[{"id": "R1", "behavior": args.objective, "mandatory": True}],
            deterministic_report=det,
            model=args.model,
            client=client,
        )
        _emit(rev)
        return 0 if rev["verdict"] == "accepted" else 1
    finally:
        conn.close()


def _cmd_q_findings(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(list_quality_findings(conn, status=args.status))
        return 0
    finally:
        conn.close()


def _cmd_q_repair(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        proj = register_project(conn, args.project_slug or Path(args.repo).resolve().name, args.repo)
        res = run_eqd_pipeline(
            conn,
            project_ref=proj["project_id"],
            title="CLI EQD repair",
            objective=args.objective,
            requirements=[{"id": "R1", "behavior": args.objective, "mandatory": True}],
            required_new_tests=args.require_test or None,
            model=args.model,
            max_iterations=args.max_iterations,
            use_os_sandbox=not args.no_sandbox,
            require_os_sandbox=bool(args.require_sandbox),
            permitted_files=args.permit_file or None,
        )
        _emit(res)
        return 0 if res["accepted"] else 1
    finally:
        conn.close()


def _cmd_q_report(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(
            {
                "projects": list_projects(conn),
                "reviews": list_quality_reviews(conn),
                "open_findings": list_quality_findings(conn, status="open"),
            }
        )
        return 0
    finally:
        conn.close()


def _cmd_q_seed_roles(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(seed_eqd_roles_and_qualifications(conn))
        return 0
    finally:
        conn.close()


def _cmd_d_status(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        projs = list_projects(conn)
        q = inspect_queue(conn)
        _emit({"project_count": len(projs), "projects": projs, "queued_tasks": sum(1 for t in q if t["status"] == "queued"), "total_tasks": len(q)})
        return 0
    finally:
        conn.close()


def _cmd_d_queue(args: argparse.Namespace) -> int:
    conn = connect(init_db(args.db))
    try:
        _emit(inspect_queue(conn, project_ref=args.project, status=args.status))
        return 0
    finally:
        conn.close()


def register_cli(subparsers: Any) -> None:
    """Register `horus quality` and `horus dispatch` subcommand families."""
    p_q = subparsers.add_parser("quality", help="Engineering Quality Directorate (HORUS-SES-001) commands")
    qsub = p_q.add_subparsers(dest="quality_cmd", required=True)

    def _add_db_json(p: argparse.ArgumentParser) -> None:
        p.add_argument("--db", default=None)
        p.add_argument("--json", action="store_true")

    pi = qsub.add_parser("inspect", help="Inspect canonical project quality context or cross-repo landscape")
    pi.add_argument("--repo", default=".")
    pi.add_argument("--objective", default="Inspect codebase quality")
    pi.add_argument("--with-github", action="store_true")
    pi.add_argument("--cross-repo", action="append", default=[])
    _add_db_json(pi)
    pi.set_defaults(func=_cmd_q_inspect)

    pv = qsub.add_parser("verify", help="Run deterministic AST, secret, linter, and test verification")
    pv.add_argument("--repo", default=".")
    pv.add_argument("--require-test", action="append", default=[])
    pv.add_argument("--permit-file", action="append", default=[])
    pv.add_argument("--no-sandbox", action="store_true")
    pv.add_argument("--require-sandbox", action="store_true")
    pv.add_argument("--json", action="store_true")
    pv.set_defaults(func=_cmd_q_verify)

    pr = qsub.add_parser("review", help="Run read-only independent quality control assessment")
    pr.add_argument("--repo", default=".")
    pr.add_argument("--project-slug", default=None)
    pr.add_argument("--objective", required=True)
    pr.add_argument("--permit-file", action="append", default=[])
    pr.add_argument("--model", default=None)
    pr.add_argument("--host", help="Override the configured local Ollama endpoint")
    pr.add_argument("--timeout", type=float, default=180.0)
    pr.add_argument("--no-sandbox", action="store_true")
    pr.add_argument("--require-sandbox", action="store_true")
    _add_db_json(pr)
    pr.set_defaults(func=_cmd_q_review)

    pf = qsub.add_parser("findings", help="List open/resolved quality findings")
    pf.add_argument("--status", default="open")
    _add_db_json(pf)
    pf.set_defaults(func=_cmd_q_findings)

    prep = qsub.add_parser("repair", help="Dispatch bounded EQD closed-loop repair")
    prep.add_argument("--repo", default=".")
    prep.add_argument("--project-slug", default=None)
    prep.add_argument("--objective", required=True)
    prep.add_argument("--require-test", action="append", default=[])
    prep.add_argument("--permit-file", action="append", default=[])
    prep.add_argument("--model", default="qwen3-8b-16k:latest")
    prep.add_argument("--max-iterations", type=int, default=2)
    prep.add_argument("--no-sandbox", action="store_true")
    prep.add_argument("--require-sandbox", action="store_true")
    _add_db_json(prep)
    prep.set_defaults(func=_cmd_q_repair)

    prp = qsub.add_parser("report", help="Emit EQD summary across projects, reviews, and findings")
    _add_db_json(prp)
    prp.set_defaults(func=_cmd_q_report)

    psr = qsub.add_parser("seed-roles", help="Seed HORUS-PQE and HORUS-QCA THOTH qualifications")
    _add_db_json(psr)
    psr.set_defaults(func=_cmd_q_seed_roles)

    p_d = subparsers.add_parser("dispatch", help="Engineering Quality Directorate dispatcher status and queue")
    dsub = p_d.add_subparsers(dest="dispatch_cmd", required=True)

    pds = dsub.add_parser("status", help="Inspect dispatcher project and queue status")
    _add_db_json(pds)
    pds.set_defaults(func=_cmd_d_status)

    pdq = dsub.add_parser("queue", help="List dispatcher scheduled tasks")
    pdq.add_argument("--project", default=None)
    pdq.add_argument("--status", default="all")
    _add_db_json(pdq)
    pdq.set_defaults(func=_cmd_d_queue)
