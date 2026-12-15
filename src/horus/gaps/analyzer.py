# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Dynamic capability self-assessment & deduplicated SQLite gap proposals."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from horus.db import utc_now_iso
from horus.github_ops.service import GitHubOperationError, compare_local_vs_remote
from horus.sandbox_os import probe_bwrap_sandbox
from horus.self_state.snapshot import detect_runtime_identity, resolve_repo_root
from horus.thoth.audit import audit_and_remediate_credentials


def _pkg_present(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _exists_all(root: Path, rels: tuple[str, ...]) -> bool:
    return all((root / r).exists() for r in rels)


def assess_capabilities(
    repo_root: str | Path | None = None,
    *,
    db_path: str | Path | None = None,
    include_github: bool = False,
    repo_slug: str = "quantum-osiris/horus",
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Build an evidence-backed inventory classifying every HORUS subsystem."""
    root = resolve_repo_root(repo_root)
    runtime = detect_runtime_identity(root)
    bwrap_probe = probe_bwrap_sandbox()

    subsystems: list[dict[str, Any]] = []

    def _rec(
        name: str,
        files: tuple[str, ...],
        tests: tuple[str, ...],
        *,
        status_override: str | None = None,
        defects: list[str] | None = None,
        missing: list[str] | None = None,
    ) -> None:
        has_src = _exists_all(root, files)
        has_tests = _exists_all(root, tests)
        if status_override is not None:
            status = status_override
        elif not has_src:
            status = "missing"
        elif has_tests:
            status = "demonstrated"
        else:
            status = "implemented"
        subsystems.append(
            {
                "capability": name,
                "status": status,
                "source_present": has_src,
                "tests_present": has_tests,
                "paths": list(files),
                "test_paths": list(tests),
                "known_defects": list(defects or []),
                "missing_functionality": list(missing or []),
            }
        )

    _rec(
        "self_state",
        ("src/horus/self_state/snapshot.py", "src/horus/self_state/cli.py"),
        ("tests/test_s0_baseline_integrity.py",),
        defects=(["installed_artifact_mismatch"] if runtime.get("installed_artifact_mismatch") else []),
    )
    _rec(
        "verifier",
        ("src/horus/verifier.py",),
        ("tests/test_s0_baseline_integrity.py",),
    )
    _rec(
        "sandbox_os",
        ("src/horus/sandbox_os.py",),
        ("tests/test_s0_baseline_integrity.py",),
        status_override=("demonstrated" if bwrap_probe.get("available") else "blocked"),
        defects=([] if bwrap_probe.get("available") else [str(bwrap_probe.get("reason"))]),
    )
    _rec(
        "engine",
        ("src/horus/engine/loop.py", "src/horus/engine/tools.py", "src/horus/engine/session.py"),
        ("tests/test_engine.py", "tests/test_s1_engine_reliability.py"),
    )
    _rec(
        "github_ops",
        ("src/horus/github_ops/service.py", "src/horus/github_ops/cli.py"),
        ("tests/test_s2_github_resources_gaps.py",),
    )
    _rec(
        "resources",
        ("src/horus/resources/discovery.py", "src/horus/resources/cli.py"),
        ("tests/test_s2_github_resources_gaps.py",),
    )
    _rec(
        "gaps",
        ("src/horus/gaps/analyzer.py", "src/horus/gaps/cli.py"),
        ("tests/test_s2_github_resources_gaps.py",),
    )
    _rec(
        "browser",
        ("src/horus/browser/service.py", "src/horus/browser/cli.py"),
        ("tests/test_s3_browser_desktop.py",),
        missing=(
            []
            if _exists_all(root, ("src/horus/browser/service.py",))
            else ["Playwright/CDP adapter & `horus browser` CLI not yet implemented (S3.1)"]
        ),
    )
    _rec(
        "desktop",
        ("src/horus/desktop/bridge.py", "src/horus/desktop/cli.py"),
        ("tests/test_s3_browser_desktop.py",),
        missing=(
            []
            if _exists_all(root, ("src/horus/desktop/bridge.py",))
            else ["Authenticated WSL2<->Windows UIA desktop bridge & `horus computer` CLI not yet implemented (S3.2)"]
        ),
    )
    _rec(
        "thoth",
        ("src/horus/thoth/service.py", "src/horus/thoth/grader.py", "src/horus/thoth/audit.py"),
        ("tests/test_thoth_progression.py", "tests/test_thoth_grading_integrity.py"),
    )
    _rec(
        "workforce",
        ("src/horus/workforce/service.py", "src/horus/workforce/permissions.py"),
        ("tests/test_workforce_lifecycle.py", "tests/test_workforce_fixture_guard.py"),
    )
    _rec(
        "memory",
        ("src/horus/memory/retrieval.py", "src/horus/memory/service.py"),
        ("tests/test_memory_retrieval.py",),
    )
    _rec(
        "datasets",
        ("src/horus/datasets/exporter.py",),
        ("tests/test_datasets.py",),
    )

    db_audit: dict[str, Any] | None = None
    if conn is not None:
        db_audit = audit_and_remediate_credentials(conn, apply=False)
    elif db_path is not None:
        from horus.db import connect

        c = connect(db_path)
        try:
            db_audit = audit_and_remediate_credentials(c, apply=False)
        finally:
            c.close()

    github_state: dict[str, Any] | None = None
    if include_github:
        try:
            github_state = compare_local_vs_remote(root, repo_slug)
        except GitHubOperationError as exc:
            github_state = {"error": str(exc), "repo_slug": repo_slug}

    counts: dict[str, int] = {}
    for s in subsystems:
        counts[s["status"]] = counts.get(s["status"], 0) + 1

    return {
        "assessed_at": datetime.now(timezone.utc).isoformat(),
        "repo_root": str(root),
        "runtime": runtime,
        "bwrap_sandbox": bwrap_probe,
        "optional_packages": {
            "playwright": _pkg_present("playwright"),
            "PIL": _pkg_present("PIL"),
            "pyautogui": _pkg_present("pyautogui"),
            "pywinauto": _pkg_present("pywinauto"),
        },
        "status_counts": counts,
        "subsystems": subsystems,
        "db_audit": db_audit,
        "github_comparison": github_state,
    }


def _candidate_gaps(
    assessment: dict[str, Any],
    *,
    include_optional_packages: bool = True,
) -> list[dict[str, Any]]:
    """Convert raw verified capability evidence into deduplicated actionable gaps."""
    gaps: list[dict[str, Any]] = []
    subs_by_name = {s["capability"]: s for s in assessment.get("subsystems", [])}

    runtime = assessment.get("runtime") or {}
    if runtime.get("installed_artifact_mismatch"):
        gaps.append(
            {
                "dedup_key": "self_state:installed_artifact_mismatch",
                "title": "Installed HORUS package path diverges from target repository checkout",
                "classification": "incomplete_deployment_correspondence",
                "severity": "P1",
                "affected_paths": ["src/horus/self_state/snapshot.py", "pyproject.toml"],
                "evidence": {
                    "horus_file": runtime.get("horus_file"),
                    "expected_src_dir": runtime.get("expected_src_dir"),
                    "deployed_source_dir": runtime.get("deployed_source_dir"),
                },
                "required_competencies": ["python-packaging", "horus-self-state"],
                "acceptance_criteria": ["horus self status reports installed_artifact_mismatch=false"],
                "upstream_candidates": [],
            }
        )

    sbx = subs_by_name.get("sandbox_os") or {}
    if sbx.get("status") == "blocked":
        gaps.append(
            {
                "dedup_key": "sandbox:bwrap_unavailable",
                "title": "OS-enforced bubblewrap isolation unavailable on host substrate",
                "classification": "security_containment",
                "severity": "P0",
                "affected_paths": ["src/horus/sandbox_os.py"],
                "evidence": {"known_defects": sbx.get("known_defects", [])},
                "required_competencies": ["linux-namespaces", "horus-security"],
                "acceptance_criteria": ["probe_bwrap_sandbox()['available'] is True"],
                "upstream_candidates": ["bubblewrap"],
            }
        )

    browser = subs_by_name.get("browser") or {}
    if browser.get("status") == "missing":
        pw_installed = bool((assessment.get("optional_packages") or {}).get("playwright"))
        gaps.append(
            {
                "dedup_key": "s3_1:browser_control_missing",
                "title": "Real local Playwright/CDP browser control adapter (`horus browser`) missing",
                "classification": "missing_feature",
                "severity": "P0",
                "affected_paths": ["src/horus/browser/service.py", "src/horus/browser/cli.py"],
                "evidence": {
                    "source_present": browser.get("source_present"),
                    "playwright_python_installed": pw_installed,
                },
                "required_competencies": ["browser-automation", "python-systems"],
                "acceptance_criteria": [
                    "horus browser navigates local web app, extracts DOM/console/network, blocks prompt-injection/unauthorized sites",
                ],
                "upstream_candidates": ["playwright-python", "chromium-devtools-protocol"],
            }
        )
    elif include_optional_packages and not (assessment.get("optional_packages") or {}).get("playwright"):
        gaps.append(
            {
                "dedup_key": "deps:playwright_missing",
                "title": "Python `playwright` package not installed in active HORUS venv",
                "classification": "missing_dependency",
                "severity": "P1",
                "affected_paths": ["pyproject.toml"],
                "evidence": {"playwright_python_installed": False},
                "required_competencies": ["python-packaging"],
                "acceptance_criteria": ["python -c 'import playwright' succeeds"],
                "upstream_candidates": ["playwright-python"],
            }
        )

    desktop = subs_by_name.get("desktop") or {}
    if desktop.get("status") == "missing":
        gaps.append(
            {
                "dedup_key": "s3_2:windows_desktop_bridge_missing",
                "title": "Authenticated Windows UIA/desktop computer-use bridge (`horus computer`) missing",
                "classification": "missing_feature",
                "severity": "P1",
                "affected_paths": ["src/horus/desktop/bridge.py", "src/horus/desktop/cli.py"],
                "evidence": {"source_present": desktop.get("source_present")},
                "required_competencies": ["windows-uia", "ipc-security"],
                "acceptance_criteria": [
                    "HORUS opens scoped Windows host app, types text, saves temp file, reads back, blocks unauthorized windows",
                ],
                "upstream_candidates": ["UIAutomationClient", "pywinauto"],
            }
        )

    db_audit = assessment.get("db_audit")
    if isinstance(db_audit, dict):
        unver = db_audit.get("unverified_passed_evaluations") or []
        if db_audit.get("invalid_count", 0) > 0 or unver:
            gaps.append(
                {
                    "dedup_key": "provenance:unverified_db_credentials_or_evals",
                    "title": "Database contains unverified passed evaluations or invalid credentials",
                    "classification": "provenance_integrity",
                    "severity": "P0",
                    "affected_paths": ["src/horus/thoth/audit.py", "src/horus/workforce/service.py"],
                    "evidence": {
                        "invalid_count": db_audit.get("invalid_count", 0),
                        "unverified_passed_eval_ids": [e.get("eval_id") for e in unver],
                    },
                    "required_competencies": ["horus-provenance", "sqlite"],
                    "acceptance_criteria": ["invalid_count == 0 and unverified_passed_evaluations == []"],
                    "upstream_candidates": [],
                }
            )

    gh = assessment.get("github_comparison")
    if isinstance(gh, dict) and not gh.get("error"):
        latest_ci = gh.get("latest_ci_run") or {}
        if latest_ci.get("conclusion") in ("failure", "timed_out", "cancelled"):
            gaps.append(
                {
                    "dedup_key": f"github:ci_failure:{gh.get('repo_slug')}",
                    "title": f"Latest GitHub Actions run failed ({latest_ci.get('name')})",
                    "classification": "ci_failure",
                    "severity": "P0",
                    "affected_paths": [".github/workflows/ci.yml"],
                    "evidence": latest_ci,
                    "required_competencies": ["github-ci", "python-testing"],
                    "acceptance_criteria": ["Latest CI workflow concludes with success"],
                    "upstream_candidates": [],
                }
            )

    return gaps


def scan_and_record_gaps(
    conn: sqlite3.Connection,
    repo_root: str | Path | None = None,
    *,
    include_github: bool = False,
    repo_slug: str = "quantum-osiris/horus",
    include_optional_packages: bool = True,
) -> dict[str, Any]:
    """Scan operational evidence, deduplicate/upsert open gaps, and resolve cleared gaps."""
    assessment = assess_capabilities(
        repo_root,
        include_github=include_github,
        repo_slug=repo_slug,
        conn=conn,
    )
    observed = _candidate_gaps(assessment, include_optional_packages=include_optional_packages)
    observed_keys = {g["dedup_key"] for g in observed}
    ts = utc_now_iso()

    existing_rows = {
        str(r["dedup_key"]): dict(r)
        for r in conn.execute("SELECT * FROM gap_proposals").fetchall()
    }

    new_gaps: list[dict[str, Any]] = []
    existing_open_gaps: list[dict[str, Any]] = []
    resolved_gaps: list[dict[str, Any]] = []

    for gap in observed:
        dkey = gap["dedup_key"]
        if dkey in existing_rows:
            prev = existing_rows[dkey]
            gid = str(prev["gap_id"])
            new_status = "open" if prev["status"] in ("open", "resolved") else str(prev["status"])
            conn.execute(
                """
                UPDATE gap_proposals
                SET title = ?, classification = ?, severity = ?,
                    affected_paths_json = ?, evidence_json = ?,
                    required_competencies_json = ?, acceptance_criteria_json = ?,
                    upstream_candidates_json = ?, status = ?, updated_at = ?
                WHERE dedup_key = ?
                """,
                (
                    gap["title"],
                    gap["classification"],
                    gap["severity"],
                    json.dumps(gap["affected_paths"]),
                    json.dumps(gap["evidence"], sort_keys=True),
                    json.dumps(gap["required_competencies"]),
                    json.dumps(gap["acceptance_criteria"]),
                    json.dumps(gap["upstream_candidates"]),
                    new_status,
                    ts,
                    dkey,
                ),
            )
            existing_open_gaps.append({"gap_id": gid, "dedup_key": dkey, "title": gap["title"], "severity": gap["severity"]})
        else:
            gid = f"gap_{uuid.uuid4().hex[:14]}"
            conn.execute(
                """
                INSERT INTO gap_proposals (
                    gap_id, dedup_key, title, classification, severity,
                    affected_paths_json, evidence_json, required_competencies_json,
                    acceptance_criteria_json, upstream_candidates_json, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
                """,
                (
                    gid,
                    dkey,
                    gap["title"],
                    gap["classification"],
                    gap["severity"],
                    json.dumps(gap["affected_paths"]),
                    json.dumps(gap["evidence"], sort_keys=True),
                    json.dumps(gap["required_competencies"]),
                    json.dumps(gap["acceptance_criteria"]),
                    json.dumps(gap["upstream_candidates"]),
                    ts,
                    ts,
                ),
            )
            new_gaps.append({"gap_id": gid, "dedup_key": dkey, "title": gap["title"], "severity": gap["severity"]})

    for dkey, prev in existing_rows.items():
        if prev["status"] == "open" and dkey not in observed_keys:
            conn.execute(
                "UPDATE gap_proposals SET status = 'resolved', updated_at = ? WHERE dedup_key = ?",
                (ts, dkey),
            )
            resolved_gaps.append(
                {
                    "gap_id": str(prev["gap_id"]),
                    "dedup_key": dkey,
                    "title": str(prev["title"]),
                }
            )

    conn.commit()
    open_count = conn.execute(
        "SELECT COUNT(*) AS cnt FROM gap_proposals WHERE status = 'open'"
    ).fetchone()["cnt"]
    return {
        "repo_root": assessment["repo_root"],
        "scanned_at": ts,
        "new_gaps": new_gaps,
        "existing_open_gaps": existing_open_gaps,
        "resolved_gaps": resolved_gaps,
        "open_total": int(open_count),
        "no_action_needed": int(open_count) == 0,
    }


def list_gaps(
    conn: sqlite3.Connection,
    *,
    status: str = "open",
) -> list[dict[str, Any]]:
    """List recorded gap proposals filtered by status ('open', 'resolved', 'all')."""
    sql = "SELECT * FROM gap_proposals"
    params: list[Any] = []
    if status != "all":
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY severity ASC, created_at ASC"
    out: list[dict[str, Any]] = []
    for row in conn.execute(sql, params).fetchall():
        out.append(
            {
                "gap_id": str(row["gap_id"]),
                "dedup_key": str(row["dedup_key"]),
                "title": str(row["title"]),
                "classification": str(row["classification"]),
                "severity": str(row["severity"]),
                "affected_paths": json.loads(str(row["affected_paths_json"])),
                "evidence": json.loads(str(row["evidence_json"])),
                "required_competencies": json.loads(str(row["required_competencies_json"])),
                "acceptance_criteria": json.loads(str(row["acceptance_criteria_json"])),
                "upstream_candidates": json.loads(str(row["upstream_candidates_json"])),
                "status": str(row["status"]),
                "created_at": str(row["created_at"]),
                "updated_at": str(row["updated_at"]),
            }
        )
    return out


def register_self_assessment_tools(
    toolbox: Any,
    *,
    repo_root: Path | None = None,
    db_path: Path | None = None,
    include_github: bool = False,
) -> None:
    """Register canonical self-state, resource discovery, capability audit, and gap tools on Toolbox."""
    from horus.config import get_horus_home
    from horus.db import connect, init_db
    from horus.resources.discovery import discover_resources
    from horus.self_state.snapshot import capture_operational_snapshot

    root = resolve_repo_root(repo_root or toolbox.root)

    def _self_status(_: dict[str, Any]) -> str:
        snap = capture_operational_snapshot(root)
        return json.dumps(
            {
                "snapshot_id": snap.snapshot_id,
                "repo_root": snap.repo_root,
                "source_revision": snap.source_revision,
                "active_branch": snap.active_branch,
                "tree_hash": snap.tree_hash,
                "remote_revision": snap.remote_revision,
                "dirty_count": len(snap.dirty_files),
                "runtime": snap.runtime,
                "enabled_tools": snap.enabled_tools,
            },
            sort_keys=True,
        )

    def _gaps_scan(args: dict[str, Any]) -> str:
        target_db = init_db(db_path or (get_horus_home() / "horus.db"))
        conn = connect(target_db)
        try:
            res = scan_and_record_gaps(
                conn,
                root,
                include_github=bool(args.get("include_github", include_github)),
                repo_slug=str(args.get("repo", "quantum-osiris/horus")),
            )
        finally:
            conn.close()
        return json.dumps(res, sort_keys=True)

    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "self_status",
                "description": "Inspect HORUS's actual running source revision, branch, runtime, and enabled tools.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        _self_status,
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "resources_discover",
                "description": "Discover local hardware, VRAM, toolchains, browsers, and Ollama models.",
                "parameters": {
                    "type": "object",
                    "properties": {"refresh": {"type": "boolean", "default": False}},
                    "required": [],
                },
            },
        },
        lambda args: json.dumps(
            discover_resources(refresh=bool(args.get("refresh", False)), workspace_root=root),
            sort_keys=True,
        ),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "inspect_capabilities",
                "description": "Run evidence-backed capability inventory across HORUS subsystems.",
                "parameters": {
                    "type": "object",
                    "properties": {"include_github": {"type": "boolean", "default": include_github}},
                    "required": [],
                },
            },
        },
        lambda args: json.dumps(
            assess_capabilities(root, include_github=bool(args.get("include_github", include_github))),
            sort_keys=True,
        ),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "gaps_scan",
                "description": "Scan HORUS operational evidence and record deduplicated actionable gaps.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "include_github": {"type": "boolean", "default": include_github},
                        "repo": {"type": "string", "default": "quantum-osiris/horus"},
                    },
                    "required": [],
                },
            },
        },
        _gaps_scan,
    )
