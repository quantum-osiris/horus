# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus workforce ...` CLI subcommand registration via horus.cli modular hook."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from typing import Any

from horus.db import connect, init_db
from horus.inference.base import VALID_CAPABILITY_CLASSES, ProviderUnavailableError
from horus.thoth.service import FixtureCredentialBlockedError
from horus.workforce.models import VALID_PERMISSION_SCOPES
from horus.workforce.permissions import PermissionDeniedError, grant_permission
from horus.workforce.service import (
    assess_agent,
    assign_agent,
    create_position,
    educate_agent,
    evaluate_assignment,
    examine_agent,
    get_status,
    hire_agent,
    improve_agent,
    qualify_agent,
    recruit_agent,
    synthesize_agent,
)


def _emit(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _parse_bool_arg(raw: Any) -> bool | None:
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    lowered = str(raw).strip().lower()
    if lowered in ("1", "true", "yes", "y", "pass", "passed"):
        return True
    if lowered in ("0", "false", "no", "n", "fail", "failed"):
        return False
    raise ValueError(f"Invalid boolean value: {raw!r}")


def _cmd_recruit(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            cfg = json.loads(args.config_json) if args.config_json else None
            agent = recruit_agent(
                conn,
                name=args.name,
                role_specialization=args.role,
                base_model=args.model,
                provider_hint=args.provider_hint,
                synthesis_config=cfg,
            )
        except (ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(agent)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Recruited agent {agent.agent_id} ({agent.name}, role={agent.role_specialization}, "
                f"base_model={agent.base_model}, stage={agent.lifecycle_stage})"
            )
        return 0
    finally:
        conn.close()


def _cmd_assess(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            passed_val = _parse_bool_arg(args.passed)
            res = assess_agent(
                conn,
                args.agent,
                assessment_type=args.assessment_type,
                score=args.score,
                passed=passed_val,
                provider=args.provider,
                model=args.model,
                allow_gpu_contend=args.allow_gpu_contend,
            )
        except (ValueError, ProviderUnavailableError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(res)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Assessed agent {res.agent_id} [{res.id}]: score={res.score:.4f} "
                f"passed={res.passed} capability_class={res.capability_class} is_fixture={res.is_fixture}"
            )
        return 0 if res.passed else 1
    finally:
        conn.close()


def _cmd_synthesize(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            agent = synthesize_agent(
                conn,
                args.agent,
                config=args.config_json,
                system_instructions=args.system_instructions,
                harness_profile=args.harness_profile,
                role_specialization=args.role,
            )
        except (ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(agent)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Synthesized agent {agent.agent_id} (base_model={agent.base_model}, "
                f"stage={agent.lifecycle_stage})"
            )
        return 0
    finally:
        conn.close()


def _cmd_educate(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            res = educate_agent(
                conn,
                args.agent,
                args.course,
                code_dir=args.code_dir,
                provider=args.provider,
                model=args.model,
                allow_gpu_contend=args.allow_gpu_contend,
                bundle_root=args.bundle_root,
                use_reference_solutions=args.use_reference_solutions,
                code_is_fixture=args.fixture_submission,
            )
        except (ValueError, FileNotFoundError, ProviderUnavailableError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        if args.json:
            _emit(res)
        else:
            print(
                f"Educated agent {res['agent_id']} on {res['course_slug']}: "
                f"passed={res['passed_count']}/{res['total_count']} stage={res['lifecycle_stage']}"
            )
        return 0
    finally:
        conn.close()


def _cmd_examine(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            attempt = examine_agent(
                conn,
                args.agent,
                args.exam,
                submission_dir=args.submission_dir,
                provider=args.provider,
                model=args.model,
                allow_gpu_contend=args.allow_gpu_contend,
                submission_is_fixture=args.fixture_submission,
            )
        except (ValueError, FileNotFoundError, ProviderUnavailableError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = {
            **asdict(attempt),
            "grading_report": json.loads(attempt.grading_report_json),
        }
        if args.json:
            _emit(payload)
        else:
            print(
                f"Examined agent {args.agent} on {args.exam} [{attempt.id}]: "
                f"score={attempt.score:.4f} passed={attempt.passed} "
                f"capability_class={attempt.capability_class} is_fixture={attempt.is_fixture}"
            )
        return 0 if attempt.passed else 1
    finally:
        conn.close()


def _cmd_qualify(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            comps = qualify_agent(
                conn,
                args.agent,
                args.attempt,
                skill_slug=args.skill,
                allow_non_credentialed_fixture=args.allow_non_credentialed_fixture,
            )
        except FixtureCredentialBlockedError as exc:
            if args.json:
                _emit({"error": str(exc), "blocked_fixture_credential": True})
            else:
                print(f"BLOCKED: {exc}", file=sys.stderr)
            return 3
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = {"agent_id": args.agent, "competencies": [asdict(c) for c in comps]}
        if args.json:
            _emit(payload)
        else:
            print(
                f"Qualified agent {args.agent}: {len(comps)} competency(ies) established "
                f"(tier={comps[0].credential_tier})"
            )
        return 0
    finally:
        conn.close()


def _cmd_position_create(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            pos = create_position(
                conn,
                title=args.title,
                required_skills=args.skills_json,
                min_proficiency=args.min_proficiency,
                allow_fixture_hire=args.allow_fixture_hire,
            )
        except (ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(pos)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Created position {pos.position_id} ({pos.title}, "
                f"min_proficiency={pos.min_proficiency}, allow_fixture_hire={pos.allow_fixture_hire})"
            )
        return 0
    finally:
        conn.close()


def _cmd_hire(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            hire = hire_agent(conn, args.agent, args.position)
        except FixtureCredentialBlockedError as exc:
            if args.json:
                _emit({"error": str(exc), "blocked_fixture_credential": True})
            else:
                print(f"BLOCKED: {exc}", file=sys.stderr)
            return 3
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(hire)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Hired agent {hire.agent_id} for position {hire.position_id} "
                f"[{hire.hire_id}] (tier={hire.hire_tier}, permissions_granted=0)"
            )
        return 0
    finally:
        conn.close()


def _cmd_grant_permission(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            perm = grant_permission(
                conn,
                args.agent,
                args.hire,
                args.scope,
                granted_by=args.granted_by,
            )
        except PermissionDeniedError as exc:
            if args.json:
                _emit({"error": str(exc), "permission_denied": True})
            else:
                print(f"DENIED: {exc}", file=sys.stderr)
            return 4
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(perm)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Granted scope={perm.scope} to agent {perm.agent_id} on hire {perm.hire_id} "
                f"[{perm.permission_id}]"
            )
        return 0
    finally:
        conn.close()


def _cmd_assign(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            assign = assign_agent(
                conn,
                args.hire,
                args.project,
                args.task,
                sandbox_only=args.sandbox_only,
            )
        except PermissionDeniedError as exc:
            if args.json:
                _emit({"error": str(exc), "permission_denied": True})
            else:
                print(f"DENIED: {exc}", file=sys.stderr)
            return 4
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(assign)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Assigned project={assign.project_slug} to agent {assign.agent_id} "
                f"[{assign.assignment_id}]"
            )
        return 0
    finally:
        conn.close()


def _cmd_evaluate(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            if args.failed:
                passed = False
            else:
                parsed = _parse_bool_arg(args.passed)
                if parsed is None:
                    raise ValueError("evaluate requires either --passed [true|false] or --failed")
                passed = parsed
            ev = evaluate_assignment(
                conn,
                args.assignment,
                passed=passed,
                score=args.score,
                capability_class=args.capability_class,
                feedback=args.feedback,
                improvement_action=args.improvement_action,
                artifact_digest=args.artifact_digest,
                verification_receipt_id=args.verification_receipt_id,
                require_verifier_receipt=not bool(args.allow_legacy_unreceipted),
            )
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(ev)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Evaluated assignment {ev.assignment_id} [{ev.eval_id}]: "
                f"score={ev.score:.4f} passed={ev.passed} capability_class={ev.capability_class}"
            )
        return 0
    finally:
        conn.close()


def _cmd_improve(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            res = improve_agent(
                conn,
                args.agent,
                args.eval_id,
                lesson_learned=args.lesson,
            )
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        if args.json:
            _emit(res)
        else:
            print(
                f"Improved agent {res['agent_id']}: iteration={res['improvement_iteration']} "
                f"memory={res['memory_entry_id']} ({res['memory_category']})"
            )
        return 0
    finally:
        conn.close()


def _cmd_status(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            status = get_status(conn, agent_id=args.agent)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        if args.json:
            _emit(status)
        else:
            print(
                f"Workforce status: agents={len(status['agents'])}, "
                f"competencies={len(status['competencies'])}, "
                f"hires={len(status['hires'])}, "
                f"permissions={len(status['permissions'])}, "
                f"assignments={len(status['assignments'])}, "
                f"evaluations={len(status['evaluations'])}"
            )
        return 0
    finally:
        conn.close()


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `horus workforce ...` subcommands onto the root HORUS parser."""
    p_wf = subparsers.add_parser(
        "workforce",
        help="Computational workforce 10-stage lifecycle & qualification-dependent hiring",
    )
    wf_sub = p_wf.add_subparsers(dest="workforce_command", required=True)

    p_rec = wf_sub.add_parser("recruit", help="Stage 1: Recruit a persistent agent identity")
    p_rec.add_argument("--name", required=True, help="Agent display name")
    p_rec.add_argument("--role", required=True, help="Agent role specialization")
    p_rec.add_argument("--model", required=True, help="Shared or dedicated base model identifier")
    p_rec.add_argument("--provider-hint", default="auto", help="Preferred provider hint")
    p_rec.add_argument("--config-json", default=None, help="Optional initial synthesis config JSON")
    p_rec.add_argument("--db", default=None, help="Path to SQLite database")
    p_rec.add_argument("--json", action="store_true", help="Emit JSON output")
    p_rec.set_defaults(func=_cmd_recruit)

    p_ass = wf_sub.add_parser("assess", help="Stage 2: Run baseline capability assessment")
    p_ass.add_argument("--agent", required=True, help="Agent ID")
    p_ass.add_argument("--type", dest="assessment_type", default="baseline", help="Assessment type")
    p_ass.add_argument(
        "--provider",
        choices=("auto", "ollama", "litert", "fixture"),
        default=None,
        help="Optional inference provider for assessment",
    )
    p_ass.add_argument("--model", default=None, help="Optional model override")
    p_ass.add_argument(
        "--score",
        type=float,
        default=None,
        help="Operator-asserted normalized score in [0.0, 1.0] (recorded as unverified)",
    )
    p_ass.add_argument("--passed", nargs="?", const=True, default=None, help="Assessment pass boolean")
    p_ass.add_argument("--allow-gpu-contend", action="store_true", default=None, help="Allow Ollama GPU contention")
    p_ass.add_argument("--db", default=None, help="Path to SQLite database")
    p_ass.add_argument("--json", action="store_true", help="Emit JSON output")
    p_ass.set_defaults(func=_cmd_assess)

    p_syn = wf_sub.add_parser("synthesize", help="Stage 3: Synthesize agent profile/instructions")
    p_syn.add_argument("--agent", required=True, help="Agent ID")
    p_syn.add_argument("--config-json", default=None, help="JSON object merged into synthesis_config_json")
    p_syn.add_argument("--system-instructions", default=None, help="Harness-agnostic system instructions")
    p_syn.add_argument("--harness-profile", default=None, help="Portable harness profile identifier")
    p_syn.add_argument("--role", default=None, help="Optional updated role specialization")
    p_syn.add_argument("--db", default=None, help="Path to SQLite database")
    p_syn.add_argument("--json", action="store_true", help="Emit JSON output")
    p_syn.set_defaults(func=_cmd_synthesize)

    p_edu = wf_sub.add_parser("educate", help="Stage 4: Educate agent through THOTH labs")
    p_edu.add_argument("--agent", required=True, help="Agent ID")
    p_edu.add_argument("--course", required=True, help="THOTH course slug")
    edu_src = p_edu.add_mutually_exclusive_group(required=True)
    edu_src.add_argument("--code-dir", default=None, help="Directory with lab submission files")
    edu_src.add_argument(
        "--provider",
        choices=("auto", "ollama", "litert", "fixture"),
        default=None,
        help="Generate lab solutions via inference provider",
    )
    edu_src.add_argument(
        "--use-reference-solutions",
        action="store_true",
        help="Run course labs deterministically with reference solutions",
    )
    p_edu.add_argument("--model", default=None, help="Optional model override")
    p_edu.add_argument(
        "--fixture-submission",
        action="store_true",
        help="Label --code-dir files as test fixtures (fixture_driven; never credential-eligible)",
    )
    p_edu.add_argument("--bundle-root", default=None, help="Optional compiled bundle directory")
    p_edu.add_argument("--allow-gpu-contend", action="store_true", default=None, help="Allow Ollama GPU contention")
    p_edu.add_argument("--db", default=None, help="Path to SQLite database")
    p_edu.add_argument("--json", action="store_true", help="Emit JSON output")
    p_edu.set_defaults(func=_cmd_educate)

    p_exm = wf_sub.add_parser("examine", help="Stage 5: Examine agent against held-out THOTH exam")
    p_exm.add_argument("--agent", required=True, help="Agent ID")
    p_exm.add_argument("--exam", required=True, help="THOTH examination slug")
    exm_src = p_exm.add_mutually_exclusive_group(required=True)
    exm_src.add_argument("--submission-dir", default=None, help="Directory with exam submissions")
    exm_src.add_argument(
        "--provider",
        choices=("auto", "ollama", "litert", "fixture"),
        default=None,
        help="Generate exam solutions via inference provider",
    )
    p_exm.add_argument("--model", default=None, help="Optional model override")
    p_exm.add_argument(
        "--fixture-submission",
        action="store_true",
        help="Label --submission-dir files as test fixtures (fixture_driven; never credential-eligible)",
    )
    p_exm.add_argument("--allow-gpu-contend", action="store_true", default=None, help="Allow Ollama GPU contention")
    p_exm.add_argument("--db", default=None, help="Path to SQLite database")
    p_exm.add_argument("--json", action="store_true", help="Emit JSON output")
    p_exm.set_defaults(func=_cmd_examine)

    p_qual = wf_sub.add_parser("qualify", help="Stage 6: Qualify agent & establish competencies")
    p_qual.add_argument("--agent", required=True, help="Agent ID")
    p_qual.add_argument("--attempt", required=True, help="Passed THOTH exam_attempt_id")
    p_qual.add_argument("--skill", default=None, help="Optional single skill slug (default: all course skills)")
    p_qual.add_argument(
        "--allow-non-credentialed-fixture",
        action="store_true",
        help="Record fixture run strictly as non_credentialed_fixture (never verified_credential)",
    )
    p_qual.add_argument("--db", default=None, help="Path to SQLite database")
    p_qual.add_argument("--json", action="store_true", help="Emit JSON output")
    p_qual.set_defaults(func=_cmd_qualify)

    p_pos = wf_sub.add_parser("position-create", help="Create a competency-gated workforce position")
    p_pos.add_argument("--title", required=True, help="Position title")
    p_pos.add_argument("--skills-json", required=True, help="JSON array of {skill, min_proficiency}")
    p_pos.add_argument("--min-proficiency", type=float, default=0.8, help="Default min proficiency [0.0, 1.0]")
    p_pos.add_argument("--allow-fixture-hire", action="store_true", help="Allow fixture_sandbox_only hires")
    p_pos.add_argument("--db", default=None, help="Path to SQLite database")
    p_pos.add_argument("--json", action="store_true", help="Emit JSON output")
    p_pos.set_defaults(func=_cmd_position_create)

    p_hire = wf_sub.add_parser("hire", help="Stage 7: Match competencies & hire agent (grants 0 permissions)")
    p_hire.add_argument("--agent", required=True, help="Agent ID")
    p_hire.add_argument("--position", required=True, help="Position ID")
    p_hire.add_argument("--db", default=None, help="Path to SQLite database")
    p_hire.add_argument("--json", action="store_true", help="Emit JSON output")
    p_hire.set_defaults(func=_cmd_hire)

    p_grant = wf_sub.add_parser("grant-permission", help="Explicitly grant an execution permission scope")
    p_grant.add_argument("--agent", required=True, help="Agent ID")
    p_grant.add_argument("--hire", required=True, help="Hire ID")
    p_grant.add_argument("--scope", required=True, choices=VALID_PERMISSION_SCOPES, help="Permission scope")
    p_grant.add_argument("--granted-by", default="operator", help="Granting principal")
    p_grant.add_argument("--db", default=None, help="Path to SQLite database")
    p_grant.add_argument("--json", action="store_true", help="Emit JSON output")
    p_grant.set_defaults(func=_cmd_grant_permission)

    p_asn = wf_sub.add_parser(
        "assign",
        help="Stage 8: Assign project task (requires execute_assignment, or run_lab_sandbox with --sandbox-only)",
    )
    p_asn.add_argument("--hire", required=True, help="Hire ID")
    p_asn.add_argument("--project", required=True, help="Project slug")
    p_asn.add_argument("--task", required=True, help="Task description")
    p_asn.add_argument(
        "--sandbox-only",
        action="store_true",
        help="Isolated sandbox assignment (requires run_lab_sandbox; allowed for fixture_sandbox_only hires)",
    )
    p_asn.add_argument("--db", default=None, help="Path to SQLite database")
    p_asn.add_argument("--json", action="store_true", help="Emit JSON output")
    p_asn.set_defaults(func=_cmd_assign)

    p_eval = wf_sub.add_parser("evaluate", help="Stage 9: Evaluate assignment & record experience")
    p_eval.add_argument("--assignment", required=True, help="Assignment ID")
    p_eval.add_argument("--score", type=float, required=True, help="Normalized evaluation score [0.0, 1.0]")
    p_eval.add_argument("--passed", nargs="?", const=True, default=None, help="Passed boolean (true/false)")
    p_eval.add_argument("--failed", action="store_true", help="Mark evaluation as failed")
    p_eval.add_argument(
        "--capability-class",
        default="deterministic_verification",
        choices=sorted(VALID_CAPABILITY_CLASSES),
        help="Provenance capability class",
    )
    p_eval.add_argument("--feedback", default="", help="Evaluation feedback")
    p_eval.add_argument("--improvement-action", default="", help="Recommended improvement focus")
    p_eval.add_argument("--artifact-digest", default="", help="Optional artifact SHA-256 digest")
    p_eval.add_argument("--verification-receipt-id", default=None, help="Verification receipt ID (required by default)")
    p_eval.add_argument(
        "--allow-legacy-unreceipted",
        action="store_true",
        help="Allow legacy unreceipted evaluation (never promotes to professional experience)",
    )
    p_eval.add_argument("--db", default=None, help="Path to SQLite database")
    p_eval.add_argument("--json", action="store_true", help="Emit JSON output")
    p_eval.set_defaults(func=_cmd_evaluate)

    p_imp = wf_sub.add_parser("improve", help="Stage 10: Record experience & update synthesis config")
    p_imp.add_argument("--agent", required=True, help="Agent ID")
    p_imp.add_argument("--eval", dest="eval_id", required=True, help="Evaluation ID")
    p_imp.add_argument("--lesson", default=None, help="Explicit lesson learned override")
    p_imp.add_argument("--db", default=None, help="Path to SQLite database")
    p_imp.add_argument("--json", action="store_true", help="Emit JSON output")
    p_imp.set_defaults(func=_cmd_improve)

    p_st = wf_sub.add_parser("status", help="Inspect persistent workforce state")
    p_st.add_argument("--agent", default=None, help="Optional Agent ID filter")
    p_st.add_argument("--db", default=None, help="Path to SQLite database")
    p_st.add_argument("--json", action="store_true", help="Emit JSON output")
    p_st.set_defaults(func=_cmd_status)
