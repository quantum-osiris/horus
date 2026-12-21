# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Bounded repository maps with explicit, measurable coverage.

Mechanism adapted from Aider's repomap (Apache-2.0): rank files by relevance and
emit a compact ``path: symbols`` outline. HORUS shares one bounded walker across
mapping, source retrieval, test mapping, listing, and grep.
"""

from __future__ import annotations

import ast
import re
import time
from pathlib import Path
from typing import Sequence

from horus.repository import (
    DEFAULT_SKIP_DIRS,
    Coverage,
    RepositoryFile,
    TraversalLimits,
    TraversalResult,
    walk_repository,
)

SKIP_DIRS = DEFAULT_SKIP_DIRS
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
    return sorted(syms, key=lambda symbol: symbol[1])


def _generic_symbols(content: str) -> list[tuple[str, int]]:
    syms: list[tuple[str, int]] = []
    for match in OTHER_DEF_RE.finditer(content):
        name = next((group for group in match.groups() if group), None)
        if name:
            line = content.count("\n", 0, match.start()) + 1
            syms.append((name, line))
    return syms


def _terms(text: str) -> set[str]:
    return {term for term in re.split(r"[^a-zA-Z0-9_]+", text.lower()) if len(term) >= 3}


def _text_file(relative: str, path: Path) -> bool:
    return path.suffix.lower() in TEXT_EXTS or path.name in ("Dockerfile", "Makefile")


def _not_a_project_reason(root: Path) -> str:
    from horus.quality.procedures import not_a_project

    return not_a_project(root)


def scan_repo_files(
    root: Path,
    *,
    max_files: int | None = None,
    limits: TraversalLimits | None = None,
) -> TraversalResult:
    """Scan text source files; use the returned coverage for every partial result."""
    effective = limits or TraversalLimits()
    changes: dict[str, object] = {}
    if max_files is not None:
        changes["max_files"] = max_files
    if effective.max_file_bytes is None:
        changes["max_file_bytes"] = MAX_FILE_BYTES
    if changes:
        effective = effective.with_overrides(**changes)
    resolved = Path(root).expanduser().resolve()
    if _not_a_project_reason(resolved):
        coverage = Coverage()
        coverage.mark("not_a_project")
        started = time.monotonic()
        result = TraversalResult(resolved, effective, coverage, time.monotonic, started)
        result.coverage.ignore_mode = "not-a-project"
        return result
    return walk_repository(resolved, limits=effective, include_file=_text_file)


def iter_repo_files(
    root: Path,
    max_files: int = 2000,
    *,
    limits: TraversalLimits | None = None,
) -> list[Path]:
    """Compatibility wrapper; new code should use scan_repo_files for coverage."""
    result = scan_repo_files(root, max_files=max_files, limits=limits)
    return sorted((file.path for file in result.files), key=lambda path: path.as_posix())


def build_repo_map_report(
    root: Path,
    objective: str,
    max_files: int = 40,
    max_chars: int = 6000,
    *,
    max_context_tokens: int | None = None,
    limits: TraversalLimits | None = None,
    scan: TraversalResult | None = None,
    include_notice: bool = True,
) -> tuple[str, dict[str, object]]:
    """Return a ranked outline and the exact coverage of the inspection."""
    root = Path(root)
    reason = _not_a_project_reason(root)
    result = scan or scan_repo_files(root, max_files=2000 if limits is None else None, limits=limits)
    query_terms = _terms(objective)
    scored: list[tuple[float, str, list[tuple[str, int]]]] = []
    for file in result.files:
        content = result.read_text(file)
        if content is None:
            continue
        relative = file.relative_path
        low = content.lower()
        score = sum(1.0 for term in query_terms if term in low)
        path_terms = _terms(relative)
        score += 2.0 * len(query_terms & path_terms)
        symbols = _python_symbols(file.path, content) if file.path.suffix == ".py" else _generic_symbols(content)
        symbol_names = _terms(" ".join(name for name, _line in symbols))
        score += 2.0 * len(query_terms & symbol_names)
        if score > 0 or len(scored) < max_files:
            scored.append((score, relative, symbols))
    scored.sort(key=lambda item: (-item[0], item[1]))

    token_budget = result.limits.max_context_tokens
    if max_context_tokens is not None:
        token_budget = min(token_budget, max_context_tokens)
    char_budget = min(max_chars, token_budget * 4)
    out: list[str] = []
    total = 0
    shown = 0
    for score, relative, symbols in scored[:max_files]:
        if score <= 0 and out:
            result.coverage.mark("ranking")
            break
        line = relative + (":" if symbols else "")
        if symbols:
            line += " " + ", ".join(f"{name} (L{line_number})" for name, line_number in symbols[:12])
            if len(symbols) > 12:
                line += f", ... +{len(symbols) - 12} more"
        if total + len(line) > char_budget:
            result.coverage.mark("context_chars")
            break
        if not result.add_context(line + "\n"):
            break
        out.append(line)
        total += len(line) + 1
        shown += 1
    omitted = max(0, len(scored) - shown)
    if omitted:
        result.coverage.mark("files", omitted)
    notice = result.notice() if include_notice else ""
    if notice:
        out.append(notice)
    if reason and include_notice:
        out.insert(0, f"(broad scan skipped: {reason})")
    return "\n".join(out), result.as_dict()


def build_repo_map(
    root: Path,
    objective: str,
    max_files: int = 40,
    max_chars: int = 6000,
    *,
    max_context_tokens: int | None = None,
    limits: TraversalLimits | None = None,
    scan: TraversalResult | None = None,
) -> str:
    """Return a compact ranked outline; truncation is always explicit."""
    return build_repo_map_report(
        root,
        objective,
        max_files,
        max_chars,
        max_context_tokens=max_context_tokens,
        limits=limits,
        scan=scan,
    )[0]


def map_implementation_to_tests(
    root: Path,
    target_paths: Sequence[str],
    *,
    limits: TraversalLimits | None = None,
    scan: TraversalResult | None = None,
) -> list[str]:
    """Locate test files importing or naming the given implementation paths via Python AST."""
    ws = Path(root).resolve()
    target_stems = {Path(path).stem for path in target_paths if str(path).strip().endswith(".py")}
    target_norm = {Path(str(path)).as_posix() for path in target_paths}
    if not target_stems and not target_norm:
        return []
    result = scan or scan_repo_files(ws, max_files=2000 if limits is None else None, limits=limits)
    matched: list[str] = []
    for file in result.files:
        relative = file.relative_path
        if not (file.path.name.startswith("test_") or "/tests/" in f"/{relative}"):
            continue
        if relative in target_norm:
            matched.append(relative)
            continue
        if file.path.suffix != ".py":
            continue
        text = result.read_text(file)
        if text is None:
            continue
        try:
            tree = ast.parse(text, filename=relative)
        except SyntaxError:
            continue
        imported: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imported.update(alias.name.split("."))
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.update(node.module.split("."))
        if imported & target_stems or any(stem in file.path.stem for stem in target_stems):
            matched.append(relative)
    return sorted(set(matched))


def read_relevant_files_report(
    root: Path,
    objective: str,
    budget_chars: int = 12000,
    *,
    max_context_tokens: int | None = None,
    limits: TraversalLimits | None = None,
    scan: TraversalResult | None = None,
) -> tuple[dict[str, str], dict[str, object]]:
    """Read relevant source regions within byte and generated-context budgets."""
    root = Path(root)
    result = scan or scan_repo_files(root, max_files=2000 if limits is None else None, limits=limits)
    query_terms = _terms(objective)
    scored: list[tuple[float, str, RepositoryFile, str]] = []
    for file in result.files:
        content = result.read_text(file)
        if content is None:
            continue
        low = content.lower()
        score = sum(1.0 for term in query_terms if term in low)
        score += 2.0 * len(query_terms & _terms(file.relative_path))
        if score > 0:
            scored.append((score, file.relative_path, file, content))
    scored.sort(key=lambda item: (-item[0], item[1]))

    token_budget = result.limits.max_context_tokens
    if max_context_tokens is not None:
        token_budget = min(token_budget, max_context_tokens)
    char_budget = min(budget_chars, token_budget * 4)
    out: dict[str, str] = {}
    total = 0
    for _score, relative, _file, content in scored:
        if total + len(content) > char_budget:
            result.coverage.mark("context_chars")
            continue
        if not result.add_context(content):
            continue
        out[relative] = content
        total += len(content)
    return out, result.as_dict()


def read_relevant_files(
    root: Path,
    objective: str,
    budget_chars: int = 12000,
    *,
    max_context_tokens: int | None = None,
    limits: TraversalLimits | None = None,
    scan: TraversalResult | None = None,
) -> dict[str, str]:
    """Compatibility wrapper returning only source text; use the report variant for coverage."""
    return read_relevant_files_report(
        root,
        objective,
        budget_chars,
        max_context_tokens=max_context_tokens,
        limits=limits,
        scan=scan,
    )[0]
