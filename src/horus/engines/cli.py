# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""CLI commands for unified engineering engine discovery, probing, and contained execution."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from horus.engines.base import EngineTaskSpec
from horus.engines.registry import discover_all_engines, get_engine


def _cmd_list(args: argparse.Namespace) -> int:
    rows = discover_all_engines()
    if args.json:
        print(json.dumps({"engines": rows}, indent=2))
        return 0
    for r in rows:
        print(
            f"- {r['engine_id']:14s} status={r['status']:22s} "
            f"ver={str(r.get('version') or '-'):22s} lic={r.get('license_spdx')} "
            f"bin={r.get('binary_path') or '-'}"
        )
    return 0


def _cmd_probe(args: argparse.Namespace) -> int:
    eng = get_engine(args.engine)
    caps = eng.probe_capabilities()
    ok_model, reason = eng.supports_model(args.model)
    payload = {"capabilities": caps.__dict__, "model_check": {"model": args.model, "supported": ok_model, "reason": reason}}
    if args.json:
        print(json.dumps(payload, indent=2))
    else:
        print(f"{caps.engine_id}: status={caps.status} available={caps.available} model_ok={ok_model} ({reason})")
    return 0 if caps.available else 1


def _cmd_run(args: argparse.Namespace) -> int:
    from horus.engines.base import EngineOutcome
    from horus.quality.acceptance import (
        AcceptanceLifecycleState,
        compute_live_workspace_digest,
        finalize_repository_acceptance,
        independent_evidence_gap,
    )
    from horus.quality.procedures import extract_requirement_checklist

    ws = Path(args.repo).expanduser().resolve()
    init_sha, _ = compute_live_workspace_digest(ws)
    eng = get_engine(args.engine)
    spec = EngineTaskSpec(
        task_id=args.task_id or "cli-task",
        workspace=ws,
        objective=args.objective,
        model=args.model,
        timeout_s=args.timeout_s,
        max_turns=args.max_turns,
        protected_tests=tuple(args.protect_test or ()),
        required_new_tests=tuple(args.require_test or ()),
        use_os_sandbox=not args.no_sandbox,
    )
    res = eng.execute(spec)
    final_outcome = res.outcome.value
    acceptance_receipt = None
    verification_note = independent_evidence_gap(
        protected_tests=spec.protected_tests, operator_tests=None, changed_files=res.changed_files
    )
    checks_passed = res.outcome in {EngineOutcome.INTERNAL_CHECKS_PASSED, EngineOutcome.INDEPENDENT_VERIFICATION_PENDING}
    if checks_passed and verification_note:
        final_outcome = AcceptanceLifecycleState.INDEPENDENT_VERIFICATION_PENDING.value
    elif checks_passed:
        decision, validated_rcpt, _ = finalize_repository_acceptance(
            ws,
            task_id=spec.task_id,
            objective=spec.objective,
            requirements=extract_requirement_checklist(spec.objective),
            initial_workspace_sha256=init_sha,
            protected_tests=spec.protected_tests,
            required_new_tests=spec.required_new_tests,
            use_os_sandbox=spec.use_os_sandbox,
            changed_files=res.changed_files,
        )
        final_outcome = decision.value
        acceptance_receipt = validated_rcpt
    payload = {
        "engine_id": res.engine_id,
        "model": res.model,
        "engine_candidate_outcome": res.outcome.value,
        "outcome": final_outcome,
        "verification_note": verification_note if checks_passed else "",
        "wall_s": res.wall_s,
        "exit_code": 0 if final_outcome == AcceptanceLifecycleState.VERIFIED_SUCCESS.value else 1,
        "changed_files": res.changed_files,
        "rolled_back": res.rolled_back,
        "error": res.error,
        "acceptance_receipt": acceptance_receipt,
        "metadata": res.metadata,
    }
    print(json.dumps(payload, indent=2))
    return 0 if final_outcome == AcceptanceLifecycleState.VERIFIED_SUCCESS.value else 1


def register_cli(subparsers: Any) -> None:
    p = subparsers.add_parser("engines", help="Discover, probe, and run heterogeneous engineering engines")
    sub = p.add_subparsers(dest="engines_cmd", required=True)

    p_list = sub.add_parser("list", help="Discover available engineering engines")
    p_list.add_argument("--json", action="store_true")
    p_list.set_defaults(func=_cmd_list)

    p_probe = sub.add_parser("probe", help="Inspect engine capabilities and model compatibility")
    p_probe.add_argument("--engine", required=True)
    p_probe.add_argument("--model", default="qwen3-8b-16k:latest")
    p_probe.add_argument("--json", action="store_true")
    p_probe.set_defaults(func=_cmd_probe)

    p_run = sub.add_parser("run", help="Run a task via a qualified engine under HORUS containment")
    p_run.add_argument("--engine", required=True)
    p_run.add_argument("--repo", required=True)
    p_run.add_argument("--objective", required=True)
    p_run.add_argument("--model", default="qwen25c-7b-16k:latest")
    p_run.add_argument("--task-id", default="cli-task")
    p_run.add_argument("--timeout-s", type=int, default=180)
    p_run.add_argument("--max-turns", type=int, default=14)
    p_run.add_argument("--protect-test", action="append", default=[])
    p_run.add_argument("--require-test", action="append", default=[])
    p_run.add_argument("--no-sandbox", action="store_true")
    p_run.set_defaults(func=_cmd_run)
