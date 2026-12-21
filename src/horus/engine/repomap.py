# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Lightweight repository map for small-context local models.

Mechanism adapted from Aider's repomap (aider/repomap.py, Apache-2.0): rank files by
relevance to the task and emit a compact ``path: symbols`` outline instead of sending
whole repositories. HORUS version is stdlib-only: Python symbols via ``ast``, other
languages via regex; no tree-sitter dependency. Ranking uses simple term-frequency
overlap with the objective plus identifier boosts.
"""

from __future__ import annotations

import ast
import os
import re
from pathlib import Path
from typing import Sequence

from horus.security import is_forbidden_secret_name

SKIP_DIRS = {
    ".git", ".hg", ".svn", "node_modules", "__pycache__", ".venv", "venv", ".tox",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build", ".idea", ".vscode",
    "target", "vendor", ".next", "coverage", ".cache",
}
MAX_FILE_BYTES = 256 * 1024
TEXT_EXTS = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".mjs", ".cjs", ".json", ".md", ".txt",
    ".yaml", ".yml", ".toml", ".cfg", ".ini", ".html", ".css", ".sh", ".bash",
    ".rs", ".go", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs", ".rb",
    ".sql", ".xml", ".env.example", ".dockerfile", ".rst",
}

OTHER_DEF_RE = re.compile(
    r"^\s*(?:export\s+)?(?:async\s+)?(?:function|class|interface|enum|struct|def|fn)\s+([A-Za-z_][\w]*)"
    r"|^\s*(?:export\s+)?const\s+([A-Za-z_][\w]*)\s*=|^\s*([A-Za-z_][\w]*)\s*\([^)]*\)\s*\{",
    re.MULTILINE,
)


def _python_symbols(path: Path, content: str) -> list[tuple[str, int]]:
    syms: list[tuple[str, int]] = []
    try:
        tree = ast.parse(content)
    except SyntaxError:
        return syms
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            syms.append((node.name, node.lineno))
    return sorted(syms, key=lambda s: s[1])


def _generic_symbols(content: str) -> list[tuple[str, int]]:
    syms: list[tuple[str, int]] = []
    for m in OTHER_DEF_RE.finditer(content):
        name = next((g for g in m.groups() if g), None)
        if name:
            line = content.count("\n", 0, m.start()) + 1
            syms.append((name, line))
    return syms


def iter_repo_files(root: Path, max_files: int = 2000) -> list[Path]:
    from horus.quality.procedures import not_a_project

    root_resolved = Path(root).resolve()
    if not_a_project(root_resolved):
        return []
    files: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root_resolved):
        dirnames[:] = [
            d
            for d in dirnames
            if d not in SKIP_DIRS and not d.startswith(".git") and not is_forbidden_secret_name(d)
        ]
        for fn in filenames:
            if is_forbidden_secret_name(fn):
                continue
            p = Path(dirpath) / fn
            if p.is_symlink():
                try:
                    target = p.resolve(strict=False)
                except OSError:
                    continue
                if not target.is_relative_to(root_resolved):
                    continue
                if any(is_forbidden_secret_name(part) for part in target.relative_to(root_resolved).parts):
                    continue
            if p.suffix.lower() in TEXT_EXTS or fn in ("Dockerfile", "Makefile"):
                try:
                    if p.stat().st_size <= MAX_FILE_BYTES:
                        files.append(p)
                except OSError:
                    continue
            if len(files) >= max_files:
                return files
    return sorted(files)


def _terms(text: str) -> set[str]:
    return {t for t in re.split(r"[^a-zA-Z0-9_]+", text.lower()) if len(t) >= 3}


def build_repo_map(root: Path, objective: str, max_files: int = 40, max_chars: int = 6000) -> str:
    """Return a compact ranked outline of the repository relevant to `objective`."""
    from horus.quality.procedures import not_a_project

    root = Path(root)
    reason = not_a_project(root)
    if reason:
        return f"(broad scan skipped: {reason})"
    query_terms = _terms(objective)
    scored: list[tuple[float, str, list[tuple[str, int]]]] = []
    for p in iter_repo_files(root):
        rel = p.relative_to(root).as_posix()
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        low = content.lower()
        score = sum(1.0 for t in query_terms if t in low)
        # boost: objective terms appearing in the path or symbol names
        path_terms = _terms(rel)
        score += 2.0 * len(query_terms & path_terms)
        syms = _python_symbols(p, content) if p.suffix == ".py" else _generic_symbols(content)
        sym_names = _terms(" ".join(s for s, _ in syms))
        score += 2.0 * len(query_terms & sym_names)
        if score > 0 or len(scored) < max_files:
            scored.append((score, rel, syms))
    scored.sort(key=lambda s: (-s[0], s[1]))
    out: list[str] = []
    total = 0
    shown = 0
    for score, rel, syms in scored[:max_files]:
        if score <= 0 and out:
            break
        line = rel + (":" if syms else "")
        if syms:
            line += " " + ", ".join(f"{name} (L{n})" for name, n in syms[:12])
            if len(syms) > 12:
                line += f", ... +{len(syms) - 12} more"
        if total + len(line) > max_chars:
            break
        out.append(line)
        total += len(line) + 1
        shown += 1
    omitted = max(0, len(scored) - shown)
    if omitted > 0 and out:
        out.append(f"... [truncated: {omitted} additional files omitted]")
    return "\n".join(out)


def map_implementation_to_tests(root: Path, target_paths: Sequence[str]) -> list[str]:
    """Locate test files importing or naming the given implementation paths via Python AST."""
    ws = Path(root).resolve()
    target_stems = {Path(p).stem for p in target_paths if str(p).strip().endswith(".py")}
    target_norm = {Path(str(p)).as_posix() for p in target_paths}
    if not target_stems and not target_norm:
        return []
    matched: list[str] = []
    for fp in iter_repo_files(ws):
        rel = fp.relative_to(ws).as_posix()
        if not (fp.name.startswith("test_") or "/tests/" in f"/{rel}"):
            continue
        if rel in target_norm:
            matched.append(rel)
            continue
        if fp.suffix != ".py":
            continue
        txt = fp.read_text(encoding="utf-8", errors="replace")
        try:
            tree = ast.parse(txt, filename=rel)
        except SyntaxError:
            continue
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.update(alias.name.split("."))
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.update(node.module.split("."))
        if imported & target_stems or any(stem in fp.stem for stem in target_stems):
            matched.append(rel)
    return sorted(set(matched))


def read_relevant_files(root: Path, objective: str, budget_chars: int = 12000) -> dict[str, str]:
    """Read the top-ranked files (by objective relevance) up to a character budget."""
    root = Path(root)
    query_terms = _terms(objective)
    scored: list[tuple[float, str]] = []
    for p in iter_repo_files(root):
        rel = p.relative_to(root).as_posix()
        try:
            content = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        low = content.lower()
        score = sum(1.0 for t in query_terms if t in low) + 2.0 * len(query_terms & _terms(rel))
        scored.append((score, rel))
        scored[-1] = (score, rel)
    scored = [(s, r) for s, r in scored if s > 0]
    scored.sort(key=lambda s: (-s[0], s[1]))
    out: dict[str, str] = {}
    total = 0
    for _, rel in scored:
        if total >= budget_chars:
            break
        content = (root / rel).read_text(encoding="utf-8", errors="replace")
        if total + len(content) > budget_chars and out:
            continue
        out[rel] = content
        total += len(content)
    return out
