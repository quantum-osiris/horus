# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Canonical engineering context builder & structural AST project index (EQD SYS-032)."""

from __future__ import annotations

import ast
import json
import os
import sqlite3
import subprocess
from pathlib import Path
from typing import Any

from horus.engine.repomap import build_repo_map
from horus.gaps.analyzer import list_gaps
from horus.github_ops.service import compare_local_vs_remote
from horus.memory.service import retrieve_memories
from horus.quality.verifier import discover_verification_tools
from horus.security import is_forbidden_secret_name
from horus.self_state.snapshot import detect_runtime_identity

_SKIP_DIRS = frozenset({".git", ".hg", ".svn", ".venv", "venv", "__pycache__", ".pytest_cache", ".horus", "node_modules", "build", "dist"})


def _git_quick_state(repo: Path) -> dict[str, Any]:
    rc_h = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    rc_b = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, check=False)
    rc_s = subprocess.run(["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True, check=False)
    rc_d = subprocess.run(["git", "-C", str(repo), "diff", "--name-only"], capture_output=True, text=True, check=False)
    dirty_lines = [ln for ln in (rc_s.stdout or "").splitlines() if ln.strip()]
    return {
        "is_git": rc_h.returncode == 0,
        "head_sha": (rc_h.stdout or "").strip() if rc_h.returncode == 0 else "non-git",
        "branch": (rc_b.stdout or "").strip() if rc_b.returncode == 0 else "none",
        "dirty_count": len(dirty_lines),
        "dirty_files": [ln[3:].strip() for ln in dirty_lines[:40]],
        "diff_files": [ln.strip() for ln in (rc_d.stdout or "").splitlines() if ln.strip()][:40],
    }


def _ast_project_index(repo: Path, *, max_files: int = 80) -> dict[str, Any]:
    """Build compact structural index: modules, symbols, imports, and module->test dependencies."""
    modules: list[dict[str, Any]] = []
    tests_by_stem: dict[str, list[str]] = {}
    all_test_files: list[tuple[str, set[str]]] = []

    for cur_root, dirs, files in os.walk(repo, topdown=True, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not (Path(cur_root) / d).is_symlink())
        for fname in sorted(files):
            if not fname.endswith(".py"):
                continue
            fpath = Path(cur_root) / fname
            if fpath.is_symlink() or is_forbidden_secret_name(fname):
                continue
            rel = fpath.relative_to(repo).as_posix()
            try:
                src = fpath.read_text(encoding="utf-8", errors="ignore")
                tree = ast.parse(src, filename=rel)
            except (OSError, SyntaxError):
                continue
            symbols: list[str] = []
            imports: set[str] = set()
            for node in tree.body if isinstance(tree, ast.Module) else []:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    arg_names = [a.arg for a in node.args.args[:5]]
                    symbols.append(f"{node.name}({', '.join(arg_names)})@L{node.lineno}")
                elif isinstance(node, ast.ClassDef):
                    symbols.append(f"class {node.name}@L{node.lineno}")
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for a in node.names:
                        imports.update(a.name.split("."))
                elif isinstance(node, ast.ImportFrom):
                    if node.module:
                        imports.update(node.module.split("."))
            if fname.startswith("test_"):
                all_test_files.append((rel, imports))
            elif len(modules) < max_files:
                modules.append(
                    {
                        "path": rel,
                        "stem": Path(rel).stem,
                        "lines": len(src.splitlines()),
                        "symbols": symbols[:20],
                    }
                )

    for m in modules:
        deps = [trel for trel, imps in all_test_files if m["stem"] in imps]
        tests_by_stem[m["path"]] = deps

    return {
        "module_count": len(modules),
        "test_file_count": len(all_test_files),
        "modules": modules[:30],
        "module_to_tests": tests_by_stem,
    }


def build_project_context(
    repo_root: str | Path,
    objective: str,
    conn: sqlite3.Connection | None = None,
    *,
    project_ref: str | None = None,
    include_github: bool = False,
    limit_memory: int = 5,
    requirements: list[dict[str, Any]] | tuple[dict[str, Any], ...] | None = None,
    failure_excerpt: str = "",
) -> dict[str, Any]:
    """Assemble task-relevant canonical context without dumping entire repositories."""
    repo = Path(repo_root).expanduser().resolve()
    git_state = _git_quick_state(repo)
    runtime = detect_runtime_identity(repo)
    ast_index = _ast_project_index(repo)
    ranked_map = build_repo_map(repo, objective)
    tools = discover_verification_tools()

    candidate_diff = ""
    if git_state.get("is_git"):
        rc_diff = subprocess.run(
            ["git", "-C", str(repo), "diff", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        candidate_diff = (rc_diff.stdout or "")[:3000]

    open_gaps: list[dict[str, Any]] = []
    active_intents: list[dict[str, Any]] = []
    memories: list[dict[str, Any]] = []
    available_employees: list[dict[str, Any]] = []
    if conn is not None:
        try:
            open_gaps = list_gaps(conn, status="open")[:10]
        except sqlite3.OperationalError:
            open_gaps = []
        try:
            sql = "SELECT intent_id, intent_type, authorization_level, summary FROM operator_intents WHERE status = 'active'"
            params: list[Any] = []
            if project_ref:
                prow = conn.execute(
                    "SELECT project_id FROM managed_projects WHERE project_id = ? OR slug = ?",
                    (project_ref, project_ref),
                ).fetchone()
                if prow is not None:
                    sql += " AND project_id = ?"
                    params.append(str(prow["project_id"]))
            active_intents = [dict(r) for r in conn.execute(sql + " ORDER BY created_at DESC LIMIT 10", params).fetchall()]
        except sqlite3.OperationalError:
            active_intents = []
        try:
            hits = retrieve_memories(conn, objective, limit=limit_memory)
            memories = [
                {
                    "id": str(h.id),
                    "category": str(h.category),
                    "title": str(h.title),
                    "content": str(h.content),
                }
                for h in hits
            ]
        except sqlite3.OperationalError:
            memories = []
        try:
            rows = conn.execute(
                """
                SELECT a.agent_id, a.name, a.base_model, c.skill_slug, c.credential_tier
                FROM workforce_agents a
                JOIN workforce_hires h ON h.agent_id = a.agent_id AND h.status = 'active'
                LEFT JOIN workforce_competencies c ON c.agent_id = a.agent_id
                LIMIT 10
                """
            ).fetchall()
            available_employees = [dict(r) for r in rows]
        except sqlite3.OperationalError:
            available_employees = []

    github_state: dict[str, Any] | None = None
    if include_github:
        try:
            github_state = compare_local_vs_remote(repo)
        except Exception as exc:
            github_state = {"error": str(exc)}

    return {
        "repo_root": str(repo),
        "objective": objective,
        "git_state": git_state,
        "candidate_diff": candidate_diff,
        "runtime": runtime,
        "ast_index": ast_index,
        "ranked_repo_map": ranked_map,
        "verification_tools": tools,
        "open_gaps": [{"gap_id": g["gap_id"], "severity": g["severity"], "title": g["title"]} for g in open_gaps],
        "active_intents": active_intents,
        "memories": memories,
        "available_employees": available_employees,
        "requirements": [dict(r) for r in (requirements or [])],
        "failure_excerpt": (failure_excerpt or "")[:2000],
        "github_state": github_state,
    }


def format_prompt_context(ctx: dict[str, Any]) -> str:
    """Format canonical EQD context concisely for production or quality-control model prompts."""
    lines = [
        f"Repository: {ctx['repo_root']} (HEAD={ctx['git_state']['head_sha'][:12]}, branch={ctx['git_state']['branch']}, dirty={ctx['git_state']['dirty_count']})",
        f"Runtime loaded_from_repo={ctx['runtime'].get('loaded_from_repo')} mismatch={ctx['runtime'].get('installed_artifact_mismatch')}",
    ]
    if ctx.get("requirements"):
        lines.append(
            "Explicit requirements:\n"
            + "\n".join(
                f"- {r.get('id') or r.get('req_key')} [{r.get('status', 'pending')}]: {r.get('behavior')}"
                for r in ctx["requirements"][:12]
            )
        )
    if ctx.get("ranked_repo_map"):
        lines.append("Relevant symbols:\n" + "\n".join(str(ctx["ranked_repo_map"]).splitlines()[:25]))
    dep_map = ctx.get("ast_index", {}).get("module_to_tests", {})
    if dep_map:
        mapped = [f"{m} -> {ts}" for m, ts in list(dep_map.items())[:10] if ts]
        if mapped:
            lines.append("Module-to-test map: " + "; ".join(mapped))
    if ctx.get("candidate_diff"):
        lines.append("Current candidate diff:\n" + str(ctx["candidate_diff"])[:1500])
    if ctx.get("failure_excerpt"):
        lines.append("Latest verification failure output:\n" + str(ctx["failure_excerpt"])[:1500])
    if ctx.get("memories"):
        lines.append("Retrieved verified memories:\n" + "\n".join(f"- [{m['category']}] {m['title']}: {m['content']}" for m in ctx["memories"]))
    if ctx.get("open_gaps"):
        lines.append("Open gaps: " + "; ".join(f"{g['gap_id']}({g['severity']}): {g['title']}" for g in ctx["open_gaps"][:5]))
    return "\n".join(lines)


def format_role_context(ctx: dict[str, Any], *, role: str = "pqe") -> str:
    """Return role-scoped context projection for PQE (implementation) or QCA (independent review)."""
    role_norm = (role or "pqe").strip().lower()
    if role_norm != "qca":
        return format_prompt_context(ctx)

    lines = [
        f"Independent QCA Review Context | repo={ctx['repo_root']} (HEAD={ctx['git_state']['head_sha'][:12]})",
    ]
    if ctx.get("requirements"):
        lines.append(
            "Immutable Acceptance Requirements:\n"
            + "\n".join(
                f"- {r.get('id') or r.get('req_key')} [{r.get('status', 'pending')}]: {r.get('behavior')}"
                for r in ctx["requirements"][:12]
            )
        )
    dep_map = ctx.get("ast_index", {}).get("module_to_tests", {})
    if dep_map:
        mapped = [f"{m} -> {ts}" for m, ts in list(dep_map.items())[:10] if ts]
        if mapped:
            lines.append("Module-to-test obligations: " + "; ".join(mapped))
    if ctx.get("candidate_diff"):
        lines.append("Verified Candidate Diff Against Baseline:\n" + str(ctx["candidate_diff"])[:2500])
    if ctx.get("failure_excerpt"):
        lines.append("Deterministic Verifier Failures:\n" + str(ctx["failure_excerpt"])[:1500])
    return "\n".join(lines)
