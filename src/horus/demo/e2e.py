# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Section 15 multi-subprocess end-to-end vertical slice runner for Project HORUS."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

from horus.thoth.catalog import (
    PYTHON_FOUNDATIONS_COURSE_SLUG,
    PYTHON_FOUNDATIONS_EXAM_SLUG,
    python_foundations_manifest,
)
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES


def _run_horus_cli(
    args: Sequence[str],
    *,
    env: dict[str, str],
    expected_codes: tuple[int, ...] = (0,),
) -> tuple[int, dict[str, Any]]:
    """Invoke `python -m horus ...` in a fresh OS subprocess and parse JSON stdout."""
    cmd = [sys.executable, "-m", "horus", *args]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode not in expected_codes:
        raise RuntimeError(
            f"HORUS CLI subprocess failed (rc={proc.returncode}, expected={expected_codes}): "
            f"{' '.join(args)}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    raw = proc.stdout.strip()
    if not raw:
        return proc.returncode, {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"Expected JSON output from `horus {' '.join(args)}`, got:\n{proc.stdout}"
        ) from exc
    if not isinstance(parsed, dict):
        return proc.returncode, {"data": parsed}
    return proc.returncode, parsed


def _run_fixture_passing_exam_subprocess(
    *,
    db_path: Path,
    agent_id: str,
    env: dict[str, str],
) -> str:
    """Run a fixture-backed exam with valid code in a subprocess to test anti-laundering gates."""
    script = """
import json, sys
from horus.db import connect
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.router import InferenceRouter
from horus.thoth.catalog import PYTHON_FOUNDATIONS_EXAM_SLUG
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.workforce.service import examine_agent

db_path, agent_id = sys.argv[1], sys.argv[2]
fixture_map = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
conn = connect(db_path)
try:
    router = InferenceRouter(conn, fixture_provider=FixtureInferenceProvider(responses=fixture_map))
    attempt = examine_agent(
        conn,
        agent_id,
        PYTHON_FOUNDATIONS_EXAM_SLUG,
        provider="fixture",
        inference_router=router,
    )
    print(json.dumps({
        "attempt_id": attempt.id,
        "passed": attempt.passed,
        "score": attempt.score,
        "capability_class": attempt.capability_class,
        "is_fixture": attempt.is_fixture,
    }))
finally:
    conn.close()
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(db_path), agent_id],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"Fixture exam helper subprocess failed (rc={proc.returncode}):\n{proc.stderr}"
        )
    data = json.loads(proc.stdout.strip())
    if not data["passed"] or not data["is_fixture"] or data["capability_class"] != "fixture_driven":
        raise RuntimeError(f"Unexpected fixture exam attempt provenance: {data}")
    return str(data["attempt_id"])


def run_section15_demo(
    db_path: str | Path | None = None,
    *,
    provider: str = "deterministic",
    verify_fixture_guard: bool = True,
    keep_db: bool = False,
    allow_gpu_contend: bool = False,
    work_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Execute the full Section 15 HORUS vertical slice across separate CLI subprocesses."""
    clean_provider = (provider or "deterministic").strip().lower()
    if clean_provider not in ("deterministic", "ollama"):
        raise ValueError(
            f"Unsupported Section 15 demo provider {provider!r}; choose 'deterministic' or 'ollama'"
        )

    auto_temp_db = db_path is None
    if work_dir is not None:
        scratch_root = Path(work_dir).expanduser().resolve()
        scratch_root.mkdir(parents=True, exist_ok=True)
        cleanup_scratch = False
    else:
        scratch_root = Path(tempfile.mkdtemp(prefix="horus_sec15_"))
        cleanup_scratch = not (auto_temp_db and keep_db)

    if db_path is None:
        resolved_db = (scratch_root / "horus_section15.db").resolve()
    else:
        resolved_db = Path(db_path).expanduser().resolve()
        resolved_db.parent.mkdir(parents=True, exist_ok=True)

    horus_home = scratch_root / "horus_home"
    bundles_root = scratch_root / "bundles"
    submissions_dir = scratch_root / "submissions"
    exports_dir = scratch_root / "exports"
    horus_home.mkdir(parents=True, exist_ok=True)
    submissions_dir.mkdir(parents=True, exist_ok=True)
    exports_dir.mkdir(parents=True, exist_ok=True)

    sub_env = dict(os.environ)
    sub_env["HORUS_HOME"] = str(horus_home)
    if allow_gpu_contend:
        sub_env["HORUS_ALLOW_GPU_CONTEND"] = "1"

    invocations: list[dict[str, Any]] = []

    def invoke(args: Sequence[str], *, expected_codes: tuple[int, ...] = (0,)) -> dict[str, Any]:
        rc, payload = _run_horus_cli(args, env=sub_env, expected_codes=expected_codes)
        invocations.append(
            {
                "command": f"horus {' '.join(args[:3])}",
                "returncode": rc,
            }
        )
        return payload

    try:
        db_arg = str(resolved_db)

        # 1. Initialize database via fresh subprocess.
        init_res = invoke(["init", "--db", db_arg, "--json"])
        if init_res.get("status") != "initialized":
            raise RuntimeError(f"Unexpected init payload: {init_res}")

        # 2. Seed institutional memory across all 8 categories & exercise staleness/revalidation.
        seed_memories = [
            (
                "repository_architecture",
                "HORUS Deterministic Sandbox Protocol",
                "Execute python-foundations laboratories in isolated temp directories with ASTFirewall checks.",
                "docs/ARCHITECTURE.md",
                "python-foundations,sandbox,ast_firewall,deterministic",
            ),
            (
                "operator_objectives",
                "Zero Fixture Credential Laundering",
                "Fixture-driven outputs must never earn verified_credential qualifications or production hires.",
                "README.md",
                "governance,fixture_guard,credentials",
            ),
            (
                "engineering_decisions",
                "SQLite WAL + FTS5 + BM25F/RRF Persistence",
                "Persist THOTH courses, workforce lifecycle, and institutional memory in one SQLite DB.",
                "docs/ARCHITECTURE.md",
                "sqlite,fts5,bm25f,rrf",
            ),
            (
                "successful_solutions",
                "Two-Fer and Binary Search Verified Patterns",
                "Default parameters and explicit ValueError boundary checks pass held-out functional suites.",
                "thoth/python-foundations",
                "two_fer,binary_search,python-foundations",
            ),
            (
                "failed_approaches",
                "Avoid Unquoted FTS5 Queries and Naked Imports",
                "Raw punctuation in FTS5 MATCH fails without quote_fts5_query; os/subprocess fail ASTFirewall.",
                "src/horus/memory/retrieval.py",
                "fts5,ast_firewall,lessons",
            ),
            (
                "scientific_knowledge",
                "Reciprocal Rank Fusion Scoring",
                "RRF combines BM25F and FTS5 rank positions via 1 / (60 + rank) without score normalization drift.",
                "src/horus/memory/retrieval.py",
                "bm25f,rrf,retrieval",
            ),
            (
                "educational_material",
                "Python Foundations Curriculum Scope",
                "Covers two-fer, leap, isogram, pangram, hamming, rna-transcription, word-count, binary-search.",
                "src/horus/thoth/catalog.py",
                "thoth,curriculum,exercism",
            ),
            (
                "professional_experience",
                "Prior Sandbox Verification Practice",
                "Always verify empty sequences and boundary inputs before submitting python-foundations code.",
                "workforce/baseline",
                "experience,two_fer,binary_search",
            ),
        ]
        seeded_ids: dict[str, str] = {}
        for cat, title, content, src_ref, tags in seed_memories:
            mem = invoke(
                [
                    "memory",
                    "add",
                    "--category",
                    cat,
                    "--title",
                    title,
                    "--content",
                    content,
                    "--source-ref",
                    src_ref,
                    "--tags",
                    tags,
                    "--db",
                    db_arg,
                    "--json",
                ]
            )
            seeded_ids[cat] = str(mem["id"])

        stale_mem = invoke(
            [
                "memory",
                "add",
                "--category",
                "engineering_decisions",
                "--title",
                "Stale Legacy Endpoint Note",
                "--content",
                "Deprecated probe threshold pending revalidation for python-foundations.",
                "--status",
                "stale",
                "--tags",
                "stale,revalidation",
                "--db",
                db_arg,
                "--json",
            ]
        )
        stale_list = invoke(["memory", "stale", "--db", db_arg, "--json"])
        if not any(e["id"] == stale_mem["id"] for e in stale_list["entries"]):
            raise RuntimeError("Stale memory entry was not detected by `horus memory stale`")

        revalidated = invoke(
            [
                "memory",
                "revalidate",
                str(stale_mem["id"]),
                "--note",
                "Revalidated during Section 15 E2E verification",
                "--db",
                db_arg,
                "--json",
            ]
        )
        if revalidated["status"] != "active" or revalidated["is_stale"] is not False:
            raise RuntimeError(f"Memory revalidation failed: {revalidated}")
        mem_history = invoke(["memory", "history", str(stale_mem["id"]), "--db", db_arg, "--json"])
        if len(mem_history["events"]) < 2:
            raise RuntimeError(f"Expected ADD + REVALIDATE history events, got: {mem_history}")

        # 3. Create & compile THOTH `python-foundations` course via CLI subprocesses.
        manifest_path = scratch_root / "python_foundations_manifest.json"
        manifest_path.write_text(
            json.dumps(python_foundations_manifest(), indent=2, sort_keys=True),
            encoding="utf-8",
        )
        create_res = invoke(
            [
                "thoth",
                "create-course",
                "--manifest",
                str(manifest_path),
                "--db",
                db_arg,
                "--json",
            ]
        )
        compile_res = invoke(
            [
                "thoth",
                "compile-course",
                PYTHON_FOUNDATIONS_COURSE_SLUG,
                "--bundle-root",
                str(bundles_root),
                "--db",
                db_arg,
                "--json",
            ]
        )
        if not compile_res.get("compiled_digest") or len(compile_res.get("laboratories", [])) != 8:
            raise RuntimeError(f"Unexpected compile-course output: {compile_res}")

        # Materialize reference-solution submissions for offline verification. These are TEST
        # FIXTURES (not model-authored work): every deterministic-mode step that consumes them
        # passes --fixture-submission so they are recorded as fixture_driven and can never be
        # represented as earned competence. Real credentials require --provider ollama.
        for ex in PYTHON_FOUNDATIONS_EXERCISES:
            (submissions_dir / f"{ex.module_name}.py").write_text(
                ex.reference_solution,
                encoding="utf-8",
            )

        gpu_flags = ["--allow-gpu-contend"] if allow_gpu_contend else []
        fixture_mode = clean_provider == "deterministic"
        non_cred_flags = ["--allow-non-credentialed-fixture"] if fixture_mode else []
        expected_cred_tier = "non_credentialed_fixture" if fixture_mode else "verified_credential"

        def provenance_ok(res: dict[str, Any]) -> bool:
            # Deterministic mode must stay fixture-tainted; ollama mode must be model-authored.
            if fixture_mode:
                return bool(res.get("is_fixture")) and res.get("capability_class") == "fixture_driven"
            return not res.get("is_fixture") and res.get("capability_class") == "live_inference"

        # 4. Run practical THOTH laboratory in anti-leakage sandbox.
        if clean_provider == "deterministic":
            lab_args = [
                "thoth",
                "run-lab",
                "lab-two-fer",
                "--subject",
                "learner-section15",
                "--code-file",
                str(submissions_dir / "two_fer.py"),
                "--fixture-submission",
                "--db",
                db_arg,
                "--json",
            ]
        else:
            lab_args = [
                "thoth",
                "run-lab",
                "lab-two-fer",
                "--subject",
                "learner-section15",
                "--provider",
                "ollama",
                *gpu_flags,
                "--db",
                db_arg,
                "--json",
            ]
        lab_res = invoke(lab_args)
        if not lab_res.get("passed") or not provenance_ok(lab_res):
            raise RuntimeError(f"THOTH run-lab failed or has unexpected provenance: {lab_res}")

        # 5. Independently grade held-out THOTH examination & award degree.
        if clean_provider == "deterministic":
            exam_args = [
                "thoth",
                "grade-exam",
                PYTHON_FOUNDATIONS_EXAM_SLUG,
                "--subject",
                "learner-section15",
                "--submission-dir",
                str(submissions_dir),
                "--fixture-submission",
                "--award-qualifications",
                "--allow-non-credentialed-fixture",
                "--db",
                db_arg,
                "--json",
            ]
        else:
            exam_args = [
                "thoth",
                "grade-exam",
                PYTHON_FOUNDATIONS_EXAM_SLUG,
                "--subject",
                "learner-section15",
                "--provider",
                "ollama",
                *gpu_flags,
                "--award-qualifications",
                "--db",
                db_arg,
                "--json",
            ]
        exam_res = invoke(exam_args)
        if not exam_res.get("passed") or not provenance_ok(exam_res):
            raise RuntimeError(f"THOTH grade-exam failed or has unexpected provenance: {exam_res}")
        if any(
            q.get("credential_tier") != expected_cred_tier
            for q in exam_res.get("awarded_qualifications", [])
        ):
            raise RuntimeError(f"Expected {expected_cred_tier} exam qualifications, got: {exam_res}")

        degree_res = invoke(
            [
                "thoth",
                "award-degree",
                "--subject",
                "learner-section15",
                "--course",
                PYTHON_FOUNDATIONS_COURSE_SLUG,
                "--exam-attempt",
                str(exam_res["id"]),
                *non_cred_flags,
                "--db",
                db_arg,
                "--json",
            ]
        )
        if degree_res.get("credential_tier") != expected_cred_tier:
            raise RuntimeError(f"Expected {expected_cred_tier} degree, got: {degree_res}")

        # 6. Workforce Recruit -> Assess -> Synthesize -> Educate -> Examine -> Qualify
        # Plus second agent sharing the same base_model (`gemma3:1b`) for weight-sharing check.
        shared_model = os.environ.get("HORUS_OLLAMA_MODEL", "gemma3:1b")
        agent_rec = invoke(
            [
                "workforce",
                "recruit",
                "--name",
                "horus-sec15-engineer",
                "--role",
                "python-systems-engineer",
                "--model",
                shared_model,
                "--db",
                db_arg,
                "--json",
            ]
        )
        agent_id = str(agent_rec["agent_id"])

        peer_rec = invoke(
            [
                "workforce",
                "recruit",
                "--name",
                "horus-sec15-auditor",
                "--role",
                "security-auditor",
                "--model",
                shared_model,
                "--db",
                db_arg,
                "--json",
            ]
        )
        peer_agent_id = str(peer_rec["agent_id"])
        peer_syn = invoke(
            [
                "workforce",
                "synthesize",
                "--agent",
                peer_agent_id,
                "--harness-profile",
                "auditor-v1",
                "--system-instructions",
                "Audit AST boundaries and capability provenance.",
                "--db",
                db_arg,
                "--json",
            ]
        )

        if clean_provider == "deterministic":
            assess_args = [
                "workforce",
                "assess",
                "--agent",
                agent_id,
                "--score",
                "0.94",
                "--passed",
                "true",
                "--db",
                db_arg,
                "--json",
            ]
        else:
            assess_args = [
                "workforce",
                "assess",
                "--agent",
                agent_id,
                "--provider",
                "ollama",
                *gpu_flags,
                "--db",
                db_arg,
                "--json",
            ]
        assess_res = invoke(assess_args)
        if not assess_res.get("passed") or assess_res.get("is_fixture"):
            raise RuntimeError(f"Workforce assessment failed or tainted: {assess_res}")

        syn_res = invoke(
            [
                "workforce",
                "synthesize",
                "--agent",
                agent_id,
                "--harness-profile",
                "portable-sec15-v1",
                "--system-instructions",
                "Author clean, AST-safe Python implementations passing held-out functional tests.",
                "--db",
                db_arg,
                "--json",
            ]
        )

        if clean_provider == "deterministic":
            edu_args = [
                "workforce",
                "educate",
                "--agent",
                agent_id,
                "--course",
                PYTHON_FOUNDATIONS_COURSE_SLUG,
                "--code-dir",
                str(submissions_dir),
                "--fixture-submission",
                "--bundle-root",
                str(bundles_root),
                "--db",
                db_arg,
                "--json",
            ]
            wf_exam_args = [
                "workforce",
                "examine",
                "--agent",
                agent_id,
                "--exam",
                PYTHON_FOUNDATIONS_EXAM_SLUG,
                "--submission-dir",
                str(submissions_dir),
                "--fixture-submission",
                "--db",
                db_arg,
                "--json",
            ]
        else:
            edu_args = [
                "workforce",
                "educate",
                "--agent",
                agent_id,
                "--course",
                PYTHON_FOUNDATIONS_COURSE_SLUG,
                "--provider",
                "ollama",
                *gpu_flags,
                "--bundle-root",
                str(bundles_root),
                "--db",
                db_arg,
                "--json",
            ]
            wf_exam_args = [
                "workforce",
                "examine",
                "--agent",
                agent_id,
                "--exam",
                PYTHON_FOUNDATIONS_EXAM_SLUG,
                "--provider",
                "ollama",
                *gpu_flags,
                "--db",
                db_arg,
                "--json",
            ]

        edu_res = invoke(edu_args)
        wf_exam_res = invoke(wf_exam_args)
        if not wf_exam_res.get("passed") or not provenance_ok(wf_exam_res):
            raise RuntimeError(f"Workforce examination failed or has unexpected provenance: {wf_exam_res}")

        qual_res = invoke(
            [
                "workforce",
                "qualify",
                "--agent",
                agent_id,
                "--attempt",
                str(wf_exam_res["id"]),
                *non_cred_flags,
                "--db",
                db_arg,
                "--json",
            ]
        )
        competencies = qual_res.get("competencies", [])
        if len(competencies) != 8 or any(
            c.get("credential_tier") != expected_cred_tier for c in competencies
        ):
            raise RuntimeError(f"Expected 8 {expected_cred_tier} competencies, got: {qual_res}")

        # 7. Position -> Hire (0 permissions) -> Permission check -> Grant -> Assign -> Evaluate -> Improve
        # Deterministic (fixture) mode uses an allow_fixture_hire sandbox position: the hire is
        # fixture_sandbox_only, may only hold run_lab_sandbox, and only gets sandbox assignments.
        req_skills_json = json.dumps(
            [
                {"skill": PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug, "min_proficiency": 0.85},
                {"skill": PYTHON_FOUNDATIONS_EXERCISES[-1].skill_slug, "min_proficiency": 0.85},
            ]
        )
        pos_res = invoke(
            [
                "workforce",
                "position-create",
                "--title",
                (
                    "Python Foundations Sandbox Trainee (fixture)"
                    if fixture_mode
                    else "Python Foundations Production Engineer"
                ),
                "--skills-json",
                req_skills_json,
                "--min-proficiency",
                "0.85",
                *(["--allow-fixture-hire"] if fixture_mode else []),
                "--db",
                db_arg,
                "--json",
            ]
        )
        position_id = str(pos_res["position_id"])
        expected_hire_tier = "fixture_sandbox_only" if fixture_mode else "production_qualified"
        assign_scope = "run_lab_sandbox" if fixture_mode else "execute_assignment"
        sandbox_flags = ["--sandbox-only"] if fixture_mode else []

        hire_res = invoke(
            [
                "workforce",
                "hire",
                "--agent",
                agent_id,
                "--position",
                position_id,
                "--db",
                db_arg,
                "--json",
            ]
        )
        hire_id = str(hire_res["hire_id"])
        if hire_res.get("hire_tier") != expected_hire_tier:
            raise RuntimeError(f"Expected {expected_hire_tier} hire, got: {hire_res}")

        pre_grant_status = invoke(
            ["workforce", "status", "--agent", agent_id, "--db", db_arg, "--json"]
        )
        if pre_grant_status.get("permissions") != []:
            raise RuntimeError(
                f"Hiring must grant 0 execution permissions; found: {pre_grant_status['permissions']}"
            )

        # Verify assign fails closed (rc=4) before the assignment permission is granted.
        _, denied_assign = _run_horus_cli(
            [
                "workforce",
                "assign",
                "--hire",
                hire_id,
                "--project",
                "horus-sec15-project",
                "--task",
                "Verify permission separation before grant",
                *sandbox_flags,
                "--db",
                db_arg,
                "--json",
            ],
            env=sub_env,
            expected_codes=(4,),
        )
        invocations.append({"command": "horus workforce assign (pre-grant)", "returncode": 4})
        if not denied_assign.get("permission_denied"):
            raise RuntimeError(f"Expected permission_denied=True before grant, got: {denied_assign}")

        perm_res = invoke(
            [
                "workforce",
                "grant-permission",
                "--agent",
                agent_id,
                "--hire",
                hire_id,
                "--scope",
                assign_scope,
                "--granted-by",
                "operator",
                "--db",
                db_arg,
                "--json",
            ]
        )

        production_assign_denied = False
        if fixture_mode:
            # A fixture_sandbox_only hire must never receive a production project assignment.
            _, denied_prod_assign = _run_horus_cli(
                [
                    "workforce",
                    "assign",
                    "--hire",
                    hire_id,
                    "--project",
                    "horus-sec15-project",
                    "--task",
                    "Attempt production assignment from fixture hire",
                    "--db",
                    db_arg,
                    "--json",
                ],
                env=sub_env,
                expected_codes=(4,),
            )
            invocations.append({"command": "horus workforce assign (fixture production block)", "returncode": 4})
            if not denied_prod_assign.get("permission_denied"):
                raise RuntimeError(
                    f"Fixture hire must be denied production assignment, got: {denied_prod_assign}"
                )
            production_assign_denied = True

        assign_res = invoke(
            [
                "workforce",
                "assign",
                "--hire",
                hire_id,
                "--project",
                "horus-sec15-project",
                "--task",
                "Execute python-foundations sandbox verification for two_fer and binary_search",
                *sandbox_flags,
                "--db",
                db_arg,
                "--json",
            ]
        )
        assignment_id = str(assign_res["assignment_id"])
        pre_work_ids = json.loads(str(assign_res.get("pre_work_memory_ids_json", "[]")))
        if not pre_work_ids:
            raise RuntimeError(
                "Expected automatic pre-work memory retrieval to populate pre_work_memory_ids_json"
            )

        eval_cap = "live_inference" if clean_provider == "ollama" else "fixture_driven"
        eval_res = invoke(
            [
                "workforce",
                "evaluate",
                "--assignment",
                assignment_id,
                "--score",
                "0.96",
                "--passed",
                "true",
                "--capability-class",
                eval_cap,
                "--feedback",
                "Verified all python-foundations invariants in isolated sandbox.",
                "--improvement-action",
                "Retain edge-case checks for empty inputs and single-element arrays.",
                "--artifact-digest",
                str(compile_res["compiled_digest"]),
                "--db",
                db_arg,
                "--json",
            ]
        )
        eval_id = str(eval_res["eval_id"])

        improve_res = invoke(
            [
                "workforce",
                "improve",
                "--agent",
                agent_id,
                "--eval",
                eval_id,
                "--db",
                db_arg,
                "--json",
            ]
        )

        # 8. Fresh subprocess restart verification + dataset exports.
        post_status = invoke(
            ["workforce", "status", "--agent", agent_id, "--db", db_arg, "--json"]
        )
        peer_status = invoke(
            ["workforce", "status", "--agent", peer_agent_id, "--db", db_arg, "--json"]
        )
        creds_res = invoke(
            ["thoth", "credentials", "--subject", agent_id, "--db", db_arg, "--json"]
        )
        learner_creds_res = invoke(
            ["thoth", "credentials", "--subject", "learner-section15", "--db", db_arg, "--json"]
        )
        mem_search_res = invoke(
            [
                "memory",
                "search",
                "python-foundations sandbox binary_search",
                "--db",
                db_arg,
                "--json",
            ]
        )
        default_exp_search = invoke(
            [
                "memory",
                "search",
                "horus-sec15-project sandbox verification two_fer binary_search lesson",
                "--category",
                str(improve_res["memory_category"]),
                "--limit",
                "20",
                "--db",
                db_arg,
                "--json",
            ]
        )
        default_retrieved_ids = [str(h["id"]) for h in default_exp_search.get("hits", [])]
        if fixture_mode and improve_res["memory_entry_id"] in default_retrieved_ids:
            raise RuntimeError(
                f"Fixture-derived experience memory {improve_res['memory_entry_id']} must be excluded "
                "from default memory retrieval"
            )
        experience_search_res = (
            invoke(
                [
                    "memory",
                    "search",
                    "horus-sec15-project sandbox verification two_fer binary_search lesson",
                    "--category",
                    str(improve_res["memory_category"]),
                    "--limit",
                    "20",
                    "--include-fixtures",
                    "--db",
                    db_arg,
                    "--json",
                ]
            )
            if fixture_mode
            else default_exp_search
        )

        if post_status["agent"]["lifecycle_stage"] != "improved":
            raise RuntimeError(f"Restart persistence check failed on agent status: {post_status}")
        if peer_status["agent"]["lifecycle_stage"] != "synthesized" or peer_status["competencies"]:
            raise RuntimeError(
                f"Shared base_model isolation check failed on peer agent: {peer_status}"
            )
        experience_ids = [str(r["id"]) for r in post_status.get("experience_records", [])]
        if improve_res["experience_record_id"] not in experience_ids:
            raise RuntimeError(
                f"Experience record {improve_res['experience_record_id']} not recovered after restart"
            )
        retrieved_experience_ids = [str(h["id"]) for h in experience_search_res.get("hits", [])]
        if improve_res["memory_entry_id"] not in retrieved_experience_ids:
            raise RuntimeError(
                f"Improvement experience memory {improve_res['memory_entry_id']} was not retrieved: "
                f"{experience_search_res}"
            )
        prof_exps = creds_res.get("professional_experience", [])
        if fixture_mode:
            # Fixture-driven sandbox work is preserved as experience/memory, but it is NOT
            # recorded as verified professional experience.
            if prof_exps:
                raise RuntimeError(f"Fixture sandbox work must not record professional experience: {prof_exps}")
        elif not prof_exps or prof_exps[0].get("verified_by_eval_id") != eval_id:
            raise RuntimeError(
                f"Expected thoth_professional_experience.verified_by_eval_id={eval_id}, got {prof_exps}"
            )
        if mem_search_res.get("count", 0) < 1:
            raise RuntimeError(f"Expected memory search hits across restart, got: {mem_search_res}")

        verified_credential_rows = sum(
            1
            for creds in (creds_res, learner_creds_res)
            for row in (*creds.get("qualifications", []), *creds.get("degrees", []))
            if row.get("credential_tier") == "verified_credential"
        )
        credentials_earned = verified_credential_rows > 0
        if fixture_mode and credentials_earned:
            raise RuntimeError(
                f"Deterministic (fixture) demo must not earn credentials; found {verified_credential_rows} "
                "verified_credential row(s)"
            )

        # 9. Explicit --verify-fixture-guard negative checks across CLI subprocesses.
        fixture_guard_report: dict[str, Any] = {"executed": False}
        if verify_fixture_guard:
            fix_lab_rc, fix_lab_res = _run_horus_cli(
                [
                    "thoth",
                    "run-lab",
                    "lab-two-fer",
                    "--subject",
                    "fixture-subject",
                    "--provider",
                    "fixture",
                    "--db",
                    db_arg,
                    "--json",
                ],
                env=sub_env,
                expected_codes=(0, 1),
            )
            invocations.append({"command": "horus thoth run-lab (fixture)", "returncode": fix_lab_rc})
            if not fix_lab_res.get("is_fixture") or fix_lab_res.get("capability_class") != "fixture_driven":
                raise RuntimeError(f"Fixture lab run lost taint: {fix_lab_res}")

            fix_agent = invoke(
                [
                    "workforce",
                    "recruit",
                    "--name",
                    "fixture-guard-agent",
                    "--role",
                    "sandbox-probe",
                    "--model",
                    "fixture-echo-v1",
                    "--provider-hint",
                    "fixture",
                    "--db",
                    db_arg,
                    "--json",
                ]
            )
            fix_agent_id = str(fix_agent["agent_id"])

            passed_fix_attempt_id = _run_fixture_passing_exam_subprocess(
                db_path=resolved_db,
                agent_id=fix_agent_id,
                env=sub_env,
            )

            # Attempt to qualify without --allow-non-credentialed-fixture MUST block (rc=3).
            _, qual_blocked = _run_horus_cli(
                [
                    "workforce",
                    "qualify",
                    "--agent",
                    fix_agent_id,
                    "--attempt",
                    passed_fix_attempt_id,
                    "--db",
                    db_arg,
                    "--json",
                ],
                env=sub_env,
                expected_codes=(3,),
            )
            invocations.append({"command": "horus workforce qualify (fixture block)", "returncode": 3})
            if not qual_blocked.get("blocked_fixture_credential"):
                raise RuntimeError(f"Fixture qualify should have blocked: {qual_blocked}")

            # Explicit non-credentialed fixture record works, but hire into allow_fixture_hire=0 MUST block (rc=3).
            fix_qual = invoke(
                [
                    "workforce",
                    "qualify",
                    "--agent",
                    fix_agent_id,
                    "--attempt",
                    passed_fix_attempt_id,
                    "--allow-non-credentialed-fixture",
                    "--db",
                    db_arg,
                    "--json",
                ]
            )
            if any(c.get("credential_tier") != "non_credentialed_fixture" for c in fix_qual["competencies"]):
                raise RuntimeError(f"Expected non_credentialed_fixture competencies: {fix_qual}")

            if fixture_mode:
                prod_pos_res = invoke(
                    [
                        "workforce",
                        "position-create",
                        "--title",
                        "Python Foundations Production Engineer",
                        "--skills-json",
                        req_skills_json,
                        "--min-proficiency",
                        "0.85",
                        "--db",
                        db_arg,
                        "--json",
                    ]
                )
                prod_position_id = str(prod_pos_res["position_id"])
            else:
                prod_position_id = position_id

            _, hire_blocked = _run_horus_cli(
                [
                    "workforce",
                    "hire",
                    "--agent",
                    fix_agent_id,
                    "--position",
                    prod_position_id,
                    "--db",
                    db_arg,
                    "--json",
                ],
                env=sub_env,
                expected_codes=(3,),
            )
            invocations.append({"command": "horus workforce hire (fixture block)", "returncode": 3})
            if not hire_blocked.get("blocked_fixture_credential"):
                raise RuntimeError(f"Fixture hire into production position should have blocked: {hire_blocked}")

            primary_production_hire_blocked: bool | None = None
            if fixture_mode:
                # The demo agent itself (reference-solution submissions) must also be rejected
                # by a production position: it holds only non_credentialed_fixture competencies.
                _, primary_hire_blocked = _run_horus_cli(
                    [
                        "workforce",
                        "hire",
                        "--agent",
                        agent_id,
                        "--position",
                        prod_position_id,
                        "--db",
                        db_arg,
                        "--json",
                    ],
                    env=sub_env,
                    expected_codes=(3,),
                )
                invocations.append(
                    {"command": "horus workforce hire (demo agent production block)", "returncode": 3}
                )
                if not primary_hire_blocked.get("blocked_fixture_credential"):
                    raise RuntimeError(
                        f"Demo agent production hire should have blocked: {primary_hire_blocked}"
                    )
                primary_production_hire_blocked = True

            fixture_guard_report = {
                "executed": True,
                "fixture_lab_run_id": fix_lab_res["id"],
                "fixture_agent_id": fix_agent_id,
                "passed_fixture_attempt_id": passed_fix_attempt_id,
                "qualify_blocked_rc": 3,
                "hire_blocked_rc": 3,
                "verified_credential_awarded": False,
                "production_hire_blocked": True,
                "production_position_id": prod_position_id,
                "demo_agent_production_hire_blocked": primary_production_hire_blocked,
            }

        # Export datasets AFTER fixture guard so sft_rl exclusion of fixture rows is also verified!
        contextual_out = exports_dir / "contextual.jsonl"
        sft_rl_out = exports_dir / "sft_rl.jsonl"
        ctx_export = invoke(
            [
                "dataset",
                "export",
                "--out",
                str(contextual_out),
                "--mode",
                "contextual",
                "--db",
                db_arg,
                "--json",
            ]
        )
        sft_export = invoke(
            [
                "dataset",
                "export",
                "--out",
                str(sft_rl_out),
                "--mode",
                "sft_rl",
                "--db",
                db_arg,
                "--json",
            ]
        )
        sft_lines = [
            json.loads(line)
            for line in sft_rl_out.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        if any(
            row.get("is_fixture") or row.get("capability_class") in ("fixture_driven", "unverified")
            for row in sft_lines
        ):
            raise RuntimeError("sft_rl export leaked fixture_driven or unverified rows!")
        if verify_fixture_guard and sft_export.get("excluded_count", 0) < 1:
            raise RuntimeError(
                f"Expected sft_rl export to exclude fixture_driven rows, got: {sft_export}"
            )

        db_persisted = (not auto_temp_db) or keep_db
        return {
            "status": "passed",
            "provider": clean_provider,
            "capability_class": (
                "live_inference+deterministic_verification"
                if clean_provider == "ollama"
                else "fixture_driven+deterministic_verification"
            ),
            "submission_authorship": "fixture_driven" if fixture_mode else "live_inference",
            "grading": "deterministic_verification",
            "credentials_earned": credentials_earned,
            "verified_credential_rows": verified_credential_rows,
            "credential_note": (
                "Deterministic mode grades Exercism reference solutions labelled as test fixtures "
                "(fixture_driven); they are never represented as earned competence. Only the "
                "non-credentialed / fixture_sandbox_only path is exercised. Real verified_credential "
                "qualifications, degrees and production_qualified hires require model-authored work: "
                "run with --provider ollama."
                if fixture_mode
                else "Credentials were issued only from model-authored (live_inference) exam submissions "
                "bound to their Ollama inference receipts."
            ),
            "db_path": db_arg,
            "db_persisted": db_persisted,
            "subprocess_count": len(invocations),
            "subprocesses": invocations,
            "memory": {
                "seeded_categories": sorted(seeded_ids.keys()),
                "seeded_count": len(seeded_ids),
                "revalidated_entry_id": stale_mem["id"],
                "search_hits": mem_search_res["count"],
                "pre_work_retrieved_ids": pre_work_ids,
                "experience_memory_entry_id": improve_res["memory_entry_id"],
                "experience_retrieved_after_restart": True,
            },
            "thoth": {
                "course_slug": create_res["slug"],
                "compiled_digest": compile_res["compiled_digest"],
                "lab_run_id": lab_res["id"],
                "exam_attempt_id": exam_res["id"],
                "degree_id": degree_res["id"],
                "degree_tier": degree_res["credential_tier"],
                "exam_capability_class": exam_res["capability_class"],
            },
            "workforce": {
                "agent_id": agent_id,
                "peer_agent_id": peer_agent_id,
                "shared_base_model": shared_model,
                "peer_lifecycle_stage": peer_status["agent"]["lifecycle_stage"],
                "peer_harness_profile": json.loads(peer_syn["synthesis_config_json"]).get(
                    "harness_profile"
                ),
                "primary_harness_profile": json.loads(syn_res["synthesis_config_json"]).get(
                    "harness_profile"
                ),
                "assess_id": assess_res["id"],
                "educated_passed": edu_res["passed_count"],
                "examined_attempt_id": wf_exam_res["id"],
                "qualified_count": len(competencies),
                "competency_tier": expected_cred_tier,
                "position_id": position_id,
                "position_allows_fixture_hire": bool(pos_res.get("allow_fixture_hire")),
                "hire_id": hire_id,
                "hire_tier": hire_res["hire_tier"],
                "permissions_on_hire": 0,
                "permission_id": perm_res["permission_id"],
                "permission_scope": assign_scope,
                "assignment_id": assignment_id,
                "assignment_status": assign_res["status"],
                "production_assignment_denied": production_assign_denied if fixture_mode else None,
                "eval_id": eval_id,
                "eval_capability_class": eval_cap,
                "improvement_iteration": improve_res["improvement_iteration"],
                "experience_record_id": improve_res["experience_record_id"],
                "professional_experience_eval_id": (
                    prof_exps[0]["verified_by_eval_id"] if prof_exps else None
                ),
                "final_lifecycle_stage": post_status["agent"]["lifecycle_stage"],
            },
            "datasets": {
                "contextual": {
                    "exported_count": ctx_export["exported_count"],
                    "learning_paradigm": ctx_export["learning_paradigm"],
                },
                "sft_rl": {
                    "exported_count": sft_export["exported_count"],
                    "excluded_count": sft_export["excluded_count"],
                    "learning_paradigm": sft_export["learning_paradigm"],
                    "weights_downloaded": sft_export["weights_downloaded"],
                },
            },
            "fixture_guard": fixture_guard_report,
        }
    finally:
        if cleanup_scratch and scratch_root.exists():
            shutil.rmtree(scratch_root, ignore_errors=True)
