# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus thoth ...` CLI subcommand registration via horus.cli modular hook."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from typing import Any

from horus.db import connect, init_db
from horus.inference.base import ProviderUnavailableError
from horus.thoth.audit import audit_and_remediate_credentials
from horus.thoth.catalog import list_catalog, seed_python_foundations
from horus.thoth.remediation import (
    extract_remediation_signals,
    run_remediation_pilot,
    seed_se_remediation_program,
)
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    award_degree,
    compile_course,
    create_course,
    grade_exam,
    issue_course_qualifications,
    list_credentials,
    run_lab,
)


def _emit(payload: Any, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(json.dumps(payload, indent=2, sort_keys=True))


def _cmd_catalog(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        if args.seed:
            seed_python_foundations(conn, compile_bundles=True)
        payload = list_catalog(conn, ensure_builtin=True)
        if args.json:
            _emit(payload, as_json=True)
        else:
            print(f"THOTH Catalog ({len(payload['courses'])} course(s)):")
            for c in payload["courses"]:
                print(
                    f"  - {c['slug']}: {c['title']} "
                    f"(lessons={len(c['lessons'])}, labs={len(c['laboratories'])}, "
                    f"exams={len(c['examinations'])})"
                )
        return 0
    finally:
        conn.close()


def _cmd_create_course(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            course = create_course(
                conn,
                manifest_path=args.manifest,
                slug=args.slug,
                title=args.title,
                description=args.description or "",
            )
        except (ValueError, FileNotFoundError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(course)
        if args.json:
            _emit(payload, as_json=True)
        else:
            print(f"Created THOTH course {course.slug} ({course.id}): {course.title}")
        return 0
    finally:
        conn.close()


def _cmd_compile_course(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            res = compile_course(conn, args.slug, bundle_root=args.bundle_root)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        if args.json:
            _emit(res, as_json=True)
        else:
            print(
                f"Compiled THOTH course {res['course_slug']} "
                f"(digest={res['compiled_digest'][:16]}..., labs={len(res['laboratories'])})"
            )
        return 0
    finally:
        conn.close()


def _cmd_run_lab(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            res = run_lab(
                conn,
                args.lab_slug,
                subject_id=args.subject,
                code_file=args.code_file,
                provider=args.provider,
                model=args.model,
                allow_gpu_contend=args.allow_gpu_contend,
                submission_is_fixture=args.fixture_submission,
            )
        except (ValueError, FileNotFoundError, ProviderUnavailableError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(res)
        if args.json:
            _emit(payload, as_json=True)
        else:
            print(
                f"Lab {args.lab_slug} [{res.id}]: passed={res.passed} "
                f"({res.tests_passed}/{res.tests_total}) "
                f"capability_class={res.capability_class} is_fixture={res.is_fixture}"
            )
        return 0 if res.passed else 1
    finally:
        conn.close()


def _cmd_grade_exam(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            attempt = grade_exam(
                conn,
                args.exam_slug,
                subject_id=args.subject,
                submission_dir=args.submission_dir,
                provider=args.provider,
                model=args.model,
                allow_gpu_contend=args.allow_gpu_contend,
                source_is_fixture=True if args.fixture_submission else None,
            )
            awarded_quals: list[dict[str, Any]] = []
            if args.award_qualifications and attempt.passed:
                quals = issue_course_qualifications(
                    conn,
                    subject_id=args.subject,
                    exam_attempt_id=attempt.id,
                    allow_non_credentialed_fixture=args.allow_non_credentialed_fixture,
                )
                awarded_quals = [asdict(q) for q in quals]
        except FixtureCredentialBlockedError as exc:
            if args.json:
                _emit({"error": str(exc), "blocked_fixture_credential": True}, as_json=True)
            else:
                print(f"BLOCKED: {exc}", file=sys.stderr)
            return 3
        except (ValueError, FileNotFoundError, ProviderUnavailableError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = {
            **asdict(attempt),
            "grading_report": json.loads(attempt.grading_report_json),
            "awarded_qualifications": awarded_quals,
        }
        if args.json:
            _emit(payload, as_json=True)
        else:
            print(
                f"Exam {args.exam_slug} [{attempt.id}]: score={attempt.score:.4f} "
                f"passed={attempt.passed} capability_class={attempt.capability_class} "
                f"is_fixture={attempt.is_fixture}"
            )
        return 0 if attempt.passed else 1
    finally:
        conn.close()


def _cmd_award_degree(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            degree = award_degree(
                conn,
                subject_id=args.subject,
                course_slug=args.course,
                exam_attempt_id=args.exam_attempt,
                title=args.title,
                allow_non_credentialed_fixture=args.allow_non_credentialed_fixture,
            )
        except FixtureCredentialBlockedError as exc:
            if args.json:
                _emit({"error": str(exc), "blocked_fixture_credential": True}, as_json=True)
            else:
                print(f"BLOCKED: {exc}", file=sys.stderr)
            return 3
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(degree)
        if args.json:
            _emit(payload, as_json=True)
        else:
            print(
                f"Awarded THOTH degree {degree.id} to {degree.subject_id}: "
                f"{degree.title} (tier={degree.credential_tier})"
            )
        return 0
    finally:
        conn.close()


def _cmd_credentials(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        payload = list_credentials(conn, subject_id=args.subject)
        if args.json:
            _emit(payload, as_json=True)
        else:
            print(
                f"Credentials for {args.subject}: "
                f"attempts={len(payload['exam_attempts'])}, "
                f"qualifications={len(payload['qualifications'])}, "
                f"degrees={len(payload['degrees'])}, "
                f"experience={len(payload['professional_experience'])}"
            )
        return 0
    finally:
        conn.close()


def _cmd_audit_credentials(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        report = audit_and_remediate_credentials(conn, apply=bool(args.remediate))
        if args.json:
            _emit(report, as_json=True)
        else:
            print(
                f"THOTH credential audit (apply={report['applied']}): "
                f"invalid_count={report['invalid_count']}, remediated={report['remediated']}"
            )
        return 0 if (report["invalid_count"] == 0 or report["applied"]) else 1
    finally:
        conn.close()


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `horus thoth ...` subcommands onto the root HORUS parser."""
    p_thoth = subparsers.add_parser("thoth", help="THOTH computational education pilot")
    thoth_sub = p_thoth.add_subparsers(dest="thoth_command", required=True)

    p_cat = thoth_sub.add_parser("catalog", help="List built-in and registered THOTH courses")
    p_cat.add_argument("--seed", action="store_true", help="Compile built-in python-foundations bundles")
    p_cat.add_argument("--db", default=None, help="Path to SQLite database")
    p_cat.add_argument("--json", action="store_true", help="Emit JSON output")
    p_cat.set_defaults(func=_cmd_catalog)

    p_create = thoth_sub.add_parser("create-course", help="Create course from manifest JSON or metadata")
    p_create.add_argument("--manifest", default=None, help="Path to JSON curriculum manifest")
    p_create.add_argument("--slug", default=None, help="Course slug (when --manifest not given)")
    p_create.add_argument("--title", default=None, help="Course title (when --manifest not given)")
    p_create.add_argument("--description", default="", help="Course description")
    p_create.add_argument("--db", default=None, help="Path to SQLite database")
    p_create.add_argument("--json", action="store_true", help="Emit JSON output")
    p_create.set_defaults(func=_cmd_create_course)

    p_comp = thoth_sub.add_parser("compile-course", help="Compile course labs into anti-leakage bundles")
    p_comp.add_argument("slug", help="Course slug to compile")
    p_comp.add_argument("--bundle-root", default=None, help="Target root for compiled lab directories")
    p_comp.add_argument("--db", default=None, help="Path to SQLite database")
    p_comp.add_argument("--json", action="store_true", help="Emit JSON output")
    p_comp.set_defaults(func=_cmd_compile_course)

    p_lab = thoth_sub.add_parser("run-lab", help="Execute a laboratory submission in isolated sandbox")
    p_lab.add_argument("lab_slug", help="Laboratory slug")
    p_lab.add_argument("--subject", required=True, help="Learner or agent subject_id")
    src_group = p_lab.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--code-file", default=None, help="Path to Python submission file")
    src_group.add_argument(
        "--provider",
        choices=("auto", "ollama", "litert", "fixture"),
        default=None,
        help="Generate submission via inference provider",
    )
    p_lab.add_argument("--model", default=None, help="Model override when --provider is set")
    p_lab.add_argument(
        "--fixture-submission",
        action="store_true",
        help="Label the --code-file submission as a test fixture (fixture_driven; never credential-eligible)",
    )
    p_lab.add_argument("--allow-gpu-contend", action="store_true", default=None, help="Allow Ollama GPU contention")
    p_lab.add_argument("--db", default=None, help="Path to SQLite database")
    p_lab.add_argument("--json", action="store_true", help="Emit JSON output")
    p_lab.set_defaults(func=_cmd_run_lab)

    p_exam = thoth_sub.add_parser("grade-exam", help="Independently grade held-out functional examination")
    p_exam.add_argument("exam_slug", help="Examination slug")
    p_exam.add_argument("--subject", required=True, help="Learner or agent subject_id")
    ex_src = p_exam.add_mutually_exclusive_group(required=True)
    ex_src.add_argument("--submission-dir", default=None, help="Directory with candidate Python files")
    ex_src.add_argument(
        "--provider",
        choices=("auto", "ollama", "litert", "fixture"),
        default=None,
        help="Generate exam solutions via inference provider",
    )
    p_exam.add_argument("--model", default=None, help="Model override when --provider is set")
    p_exam.add_argument("--allow-gpu-contend", action="store_true", default=None, help="Allow Ollama GPU contention")
    p_exam.add_argument(
        "--award-qualifications",
        action="store_true",
        help="Issue skill qualifications if exam passes with model-authored (live_inference) provenance",
    )
    p_exam.add_argument(
        "--fixture-submission",
        action="store_true",
        help="Label --submission-dir files as test fixtures (fixture_driven; never credential-eligible)",
    )
    p_exam.add_argument(
        "--allow-non-credentialed-fixture",
        action="store_true",
        help="With --award-qualifications, record non-model-authored passes as non_credentialed_fixture",
    )
    p_exam.add_argument("--db", default=None, help="Path to SQLite database")
    p_exam.add_argument("--json", action="store_true", help="Emit JSON output")
    p_exam.set_defaults(func=_cmd_grade_exam)

    p_deg = thoth_sub.add_parser("award-degree", help="Award THOTH degree after all course skills qualify")
    p_deg.add_argument("--subject", required=True, help="Learner or agent subject_id")
    p_deg.add_argument("--course", required=True, help="Course slug")
    p_deg.add_argument("--exam-attempt", default=None, help="Specific passed exam attempt ID")
    p_deg.add_argument("--title", default=None, help="Optional custom degree title")
    p_deg.add_argument(
        "--allow-non-credentialed-fixture",
        action="store_true",
        help="Record a non-model-authored pass as a non_credentialed_fixture degree (never verified_credential)",
    )
    p_deg.add_argument("--db", default=None, help="Path to SQLite database")
    p_deg.add_argument("--json", action="store_true", help="Emit JSON output")
    p_deg.set_defaults(func=_cmd_award_degree)

    p_cred = thoth_sub.add_parser("credentials", help="Inspect subject exam attempts, qualifications, and degrees")
    p_cred.add_argument("--subject", required=True, help="Learner or agent subject_id")
    p_cred.add_argument("--db", default=None, help="Path to SQLite database")
    p_cred.add_argument("--json", action="store_true", help="Emit JSON output")
    p_cred.set_defaults(func=_cmd_credentials)

    p_audit = thoth_sub.add_parser("audit-credentials", help="Audit and optionally remediate invalid verified credentials")
    p_audit.add_argument("--remediate", action="store_true", help="Downgrade invalid verified_credential rows and revoke invalid hires")
    p_audit.add_argument("--db", default=None, help="Path to SQLite database")
    p_audit.add_argument("--json", action="store_true", help="Emit JSON output")
    p_audit.set_defaults(func=_cmd_audit_credentials)

    def _cmd_seed_remediation(args: argparse.Namespace) -> int:
        conn = connect(init_db(args.db))
        try:
            _emit(seed_se_remediation_program(conn), as_json=args.json)
            return 0
        finally:
            conn.close()

    def _cmd_diagnose_trajectory(args: argparse.Namespace) -> int:
        _emit(extract_remediation_signals(args.session), as_json=args.json)
        return 0

    def _cmd_remediation_pilot(args: argparse.Namespace) -> int:
        from horus.engine.ollama_chat import OllamaChat

        conn = connect(init_db(args.db))
        try:
            client = OllamaChat(base_url=args.host, timeout_s=args.timeout, guard_dispatch=True)
            res = run_remediation_pilot(
                conn,
                model=args.model,
                client=client,
                trajectory_paths=args.trajectory or [],
                include_control=not args.no_control,
                max_turns=args.max_turns,
                use_os_sandbox=not args.no_sandbox,
            )
            _emit(res, as_json=args.json)
            return 0
        finally:
            conn.close()

    p_seed_rem = thoth_sub.add_parser("seed-remediation", help="Seed S5 role competencies and SE remediation course")
    p_seed_rem.add_argument("--db", default=None, help="Path to SQLite database")
    p_seed_rem.add_argument("--json", action="store_true", help="Emit JSON output")
    p_seed_rem.set_defaults(func=_cmd_seed_remediation)

    p_diag = thoth_sub.add_parser("diagnose-trajectory", help="Extract failure-mode remediation signals from JSONL logs")
    p_diag.add_argument("session", nargs="+", help="JSONL session path(s)")
    p_diag.add_argument("--json", action="store_true", help="Emit JSON output")
    p_diag.set_defaults(func=_cmd_diagnose_trajectory)

    p_pil = thoth_sub.add_parser("remediation-pilot", help="Run S5 narrow pre-test/post-test SE remediation pilot")
    p_pil.add_argument("--model", default="qwen3-8b-16k:latest")
    p_pil.add_argument("--host", default="http://127.0.0.1:11434")
    p_pil.add_argument("--timeout", type=float, default=180.0)
    p_pil.add_argument("--max-turns", type=int, default=8)
    p_pil.add_argument("--trajectory", action="append", default=[])
    p_pil.add_argument("--no-control", action="store_true")
    p_pil.add_argument("--no-sandbox", action="store_true")
    p_pil.add_argument("--db", default=None, help="Path to SQLite database")
    p_pil.add_argument("--json", action="store_true", help="Emit JSON output")
    p_pil.set_defaults(func=_cmd_remediation_pilot)
