# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Structured AST & repository engineering primitives for HORUS Toolbox (Step 2)."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import shlex
import subprocess
import textwrap
import time
import uuid
from pathlib import Path
from typing import Any, Sequence

from horus.assimilated.vibe_io import atomic_replace, read_safe
from horus.engine.tools import ToolError_, Toolbox, _ALLOWED_ENV_KEYS
from horus.security import is_forbidden_secret_name

_SKIP_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".horus", "node_modules", "build", "dist"})
_TERMINATING_STMTS = (ast.Return, ast.Raise, ast.Break, ast.Continue)


def find_unreachable_in_source(source: str, rel_path: str = "<string>") -> list[dict[str, Any]]:
    """Detect unreachable statements following return/raise/break/continue in Python AST."""
    try:
        tree = ast.parse(source, filename=rel_path)
    except SyntaxError as exc:
        return [
            {
                "path": rel_path,
                "line": exc.lineno or 0,
                "kind": "syntax_error",
                "detail": f"{type(exc).__name__}: {exc.msg}",
            }
        ]

    issues: list[dict[str, Any]] = []

    def _check_block(stmts: Sequence[ast.stmt]) -> None:
        for idx, stmt in enumerate(stmts):
            if idx < len(stmts) - 1 and isinstance(stmt, _TERMINATING_STMTS):
                nxt = stmts[idx + 1]
                try:
                    snippet = ast.unparse(nxt).splitlines()[0][:80]
                except Exception:
                    snippet = type(nxt).__name__
                issues.append(
                    {
                        "path": rel_path,
                        "line": nxt.lineno,
                        "kind": "unreachable_code",
                        "after": type(stmt).__name__.lower(),
                        "detail": f"Unreachable statement after `{type(stmt).__name__.lower()}`: {snippet}",
                    }
                )
            for attr in ("body", "orelse", "finalbody"):
                child_block = getattr(stmt, attr, None)
                if isinstance(child_block, list):
                    _check_block(child_block)
            if isinstance(stmt, ast.Try):
                for handler in stmt.handlers:
                    _check_block(handler.body)
            elif hasattr(ast, "Match") and isinstance(stmt, ast.Match):
                for case in stmt.cases:
                    _check_block(case.body)

    _check_block(tree.body)
    return issues


def check_dead_code(root: Path, path: str = ".") -> dict[str, Any]:
    """Scan a Python file or directory for unreachable statements and syntax errors."""
    target = Path(path)
    abs_target = target.resolve() if target.is_absolute() else (root / path).resolve()
    files: list[Path] = []
    if abs_target.is_file():
        files = [abs_target]
    elif abs_target.is_dir():
        for cur_root, dirs, fns in os.walk(abs_target, topdown=True, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not (Path(cur_root) / d).is_symlink())
            for fn in sorted(fns):
                fp = Path(cur_root) / fn
                if fp.is_symlink() or is_forbidden_secret_name(fn):
                    continue
                if fp.suffix == ".py":
                    files.append(fp)
    findings: list[dict[str, Any]] = []
    for fp in files:
        rel = fp.relative_to(root.resolve()).as_posix()
        txt = fp.read_text(encoding="utf-8", errors="replace")
        findings.extend(find_unreachable_in_source(txt, rel_path=rel))
    return {"checked_files": len(files), "issues": findings, "clean": len(findings) == 0}


def _find_all_symbol_nodes(tree: ast.Module, symbol: str) -> list[ast.AST]:
    parts = [p for p in str(symbol).strip().split(".") if p]
    if not parts:
        return []

    def _scan_body(body: Sequence[ast.stmt], target_name: str) -> list[ast.AST]:
        return [
            node
            for node in body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == target_name
        ]

    if len(parts) == 1:
        top_matches = _scan_body(tree.body, parts[0])
        if top_matches:
            return top_matches
        nested_matches: list[ast.AST] = []
        for n in ast.walk(tree):
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.name == parts[0]:
                nested_matches.append(n)
        return nested_matches

    frontier: list[ast.AST] = list(tree.body)
    matches: list[ast.AST] = []
    for idx, part in enumerate(parts):
        candidates = _scan_body(frontier, part)
        if not candidates:
            return []
        if idx == len(parts) - 1:
            matches = candidates
        else:
            next_body: list[ast.stmt] = []
            for c in candidates:
                next_body.extend(getattr(c, "body", []))
            frontier = next_body
    return matches


def _find_symbol_node(tree: ast.Module, symbol: str, rel_display: str = "<file>") -> ast.AST | None:
    matches = _find_all_symbol_nodes(tree, symbol)
    if not matches:
        return None
    if len(matches) > 1:
        spans = ", ".join(f"L{getattr(m, 'lineno', 0)}" for m in matches[:6])
        raise ToolError_(
            f"Ambiguous symbol {symbol!r} in {rel_display!r} matches {len(matches)} definitions ({spans}); "
            "disambiguate using Class.method or apply_edit"
        )
    return matches[0]


def _verify_precondition_sha256(content: str, expected_sha256: str | None, rel_display: str) -> str:
    actual = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if expected_sha256 is not None and str(expected_sha256).strip():
        exp = str(expected_sha256).strip().lower()
        if not actual.startswith(exp) and actual != exp:
            raise ToolError_(
                f"Stale source precondition mismatch on {rel_display!r}: "
                f"expected_sha256={exp}, actual={actual[:16]}..."
            )
    return actual


def _tx_manifest_path(root: Path, tx_id: str) -> Path:
    return root.resolve() / f".horus_tx_{tx_id}.json"


def recover_incomplete_transactions(root: str | Path) -> list[dict[str, Any]]:
    """Restore any incomplete `.horus_tx_*.json` transaction manifests after a crash."""
    ws = Path(root).resolve()
    recovered: list[dict[str, Any]] = []
    for manifest in sorted(ws.glob(".horus_tx_*.json")):
        if manifest.is_symlink() or not manifest.is_file():
            continue
        restored_paths: list[str] = []
        try:
            data = json.loads(manifest.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            recovered.append({"manifest": manifest.name, "status": "corrupt_skipped", "error": str(exc)})
            continue
        files = data.get("files") if isinstance(data, dict) else None
        if not isinstance(files, dict):
            recovered.append({"manifest": manifest.name, "status": "invalid_skipped", "restored_paths": []})
            continue
        for rel, entry in files.items():
            if not isinstance(entry, dict):
                continue
            fp = (ws / str(rel)).resolve()
            if not fp.is_relative_to(ws) or fp.is_symlink() or is_forbidden_secret_name(str(rel)):
                continue
            existed = bool(entry.get("existed"))
            backup = entry.get("backup_content")
            if existed and isinstance(backup, str):
                fp.parent.mkdir(parents=True, exist_ok=True)
                fp.write_text(backup, encoding="utf-8")
                restored_paths.append(str(rel))
            elif not existed and fp.is_file():
                fp.unlink(missing_ok=True)
                restored_paths.append(str(rel))
        manifest.unlink(missing_ok=True)
        recovered.append(
            {
                "manifest": manifest.name,
                "tx_id": str(data.get("tx_id") or ""),
                "status": "rolled_back",
                "restored_paths": sorted(restored_paths),
            }
        )
    return recovered


def _symbol_span(node: ast.AST, include_decorators: bool) -> tuple[int, int]:
    decs = getattr(node, "decorator_list", None) or []
    start = decs[0].lineno if (include_decorators and decs) else node.lineno
    end = getattr(node, "end_lineno", None) or node.lineno
    return int(start), int(end)


def _format_block_with_indent(new_code: str, target_indent: str) -> str:
    dedented = textwrap.dedent(new_code)
    out_lines: list[str] = []
    for ln in dedented.splitlines():
        out_lines.append((target_indent + ln) if ln.strip() else "")
    res = "\n".join(out_lines)
    if not res.endswith("\n"):
        res += "\n"
    return res


def read_symbol_in_file(file_path: Path, symbol: str, rel_display: str) -> str:
    content = file_path.read_text(encoding="utf-8", errors="replace")
    tree = ast.parse(content, filename=rel_display)
    node = _find_symbol_node(tree, symbol, rel_display)
    if node is None:
        raise ToolError_(f"Symbol {symbol!r} not found in {rel_display!r}")
    start, end = _symbol_span(node, include_decorators=True)
    lines = content.splitlines()
    snippet = "\n".join(f"{ln_no}: {lines[ln_no - 1]}" for ln_no in range(start, min(end, len(lines)) + 1))
    doc = ast.get_docstring(node) or ""
    f_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]
    header = f"{rel_display}:{start}-{end} symbol={symbol!r} sha256={f_sha}"
    if doc:
        header += f" docstring={doc.splitlines()[0][:80]!r}"
    return f"{header}\n{snippet}"


def locate_symbol_in_repo(root: Path, symbol: str, rel_scope: str = ".") -> str:
    scope_path = Path(rel_scope)
    abs_scope = scope_path.resolve() if scope_path.is_absolute() else (root / rel_scope).resolve()
    if abs_scope.is_file():
        files = [abs_scope]
    else:
        files = []
        for cur_root, dirs, fns in os.walk(abs_scope, topdown=True, followlinks=False):
            dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not (Path(cur_root) / d).is_symlink())
            for fn in sorted(fns):
                fp = Path(cur_root) / fn
                if not fp.is_symlink() and not is_forbidden_secret_name(fn) and fp.suffix == ".py":
                    files.append(fp)

    target = symbol.split(".")[-1].strip()
    if not target:
        raise ToolError_("symbol must be non-empty")
    word_re = re.compile(rf"\b{re.escape(target)}\b")

    defs: list[str] = []
    refs: list[str] = []
    for fp in files:
        rel = fp.relative_to(root.resolve()).as_posix()
        try:
            txt = read_safe(fp).text
        except OSError:
            continue
        try:
            tree = ast.parse(txt, filename=rel)
            for node in _find_all_symbol_nodes(tree, symbol):
                s_ln, e_ln = _symbol_span(node, include_decorators=False)
                defs.append(f"DEF {rel}:{s_ln}-{e_ln} {type(node).__name__} {symbol}")
        except SyntaxError:
            pass
        if len(refs) < 60:
            for idx, line in enumerate(txt.splitlines(), start=1):
                if word_re.search(line):
                    refs.append(f"REF {rel}:{idx}: {line.strip()[:140]}")
                    if len(refs) >= 60:
                        break

    out = defs + refs[:40]
    return "\n".join(out) or f"(no definition or references found for {symbol!r})"


def _compute_symbol_replacement(content: str, symbol: str, new_code: str, rel_display: str) -> str:
    tree = ast.parse(content, filename=rel_display)
    node = _find_symbol_node(tree, symbol, rel_display)
    if node is None:
        raise ToolError_(f"Symbol {symbol!r} not found in {rel_display!r}")
    include_decs = new_code.lstrip().startswith("@")
    start, end = _symbol_span(node, include_decorators=include_decs)
    lines = content.splitlines(keepends=True)
    target_line = lines[start - 1]
    indent = target_line[: len(target_line) - len(target_line.lstrip(" \t"))]
    formatted = _format_block_with_indent(new_code, indent)
    new_content = "".join(lines[: start - 1]) + formatted + "".join(lines[end:])
    try:
        ast.parse(new_content, filename=rel_display)
    except SyntaxError as exc:
        raise ToolError_(
            f"Refused replace_symbol on {rel_display!r}:{symbol}: SyntaxError line {exc.lineno}: {exc.msg}"
        ) from exc

    before_dead = {(d["kind"], d.get("after"), d.get("detail")) for d in find_unreachable_in_source(content, rel_display)}
    after_dead = find_unreachable_in_source(new_content, rel_display)
    new_dead = [d for d in after_dead if (d["kind"], d.get("after"), d.get("detail")) not in before_dead]
    if new_dead:
        raise ToolError_(
            f"Refused replace_symbol on {rel_display!r}:{symbol}: {new_dead[0]['detail']} "
            f"(remove dead code below return/raise)"
        )
    return new_content


def _compute_insert_import(content: str, import_stmt: str, rel_display: str) -> tuple[str, bool]:
    clean_stmt = import_stmt.strip()
    if not clean_stmt:
        raise ToolError_("import_stmt must be non-empty")
    try:
        parsed_stmt = ast.parse(clean_stmt)
    except SyntaxError as exc:
        raise ToolError_(f"Invalid Python import syntax: {exc.msg}") from exc
    if not parsed_stmt.body or not all(isinstance(n, (ast.Import, ast.ImportFrom)) for n in parsed_stmt.body):
        raise ToolError_("insert_import expects valid Python import statement(s)")

    lines = content.splitlines(keepends=True)
    normalized_existing = {re.sub(r"\s+", " ", ln.strip()) for ln in lines}
    if re.sub(r"\s+", " ", clean_stmt) in normalized_existing:
        return content, False

    insert_idx = 0
    if content.strip():
        tree = ast.parse(content, filename=rel_display)
        for node in tree.body:
            if (
                isinstance(node, ast.Expr)
                and isinstance(node.value, ast.Constant)
                and isinstance(node.value.value, str)
                and node is tree.body[0]
            ):
                insert_idx = max(insert_idx, getattr(node, "end_lineno", node.lineno))
            elif isinstance(node, ast.ImportFrom) and node.module == "__future__":
                insert_idx = max(insert_idx, getattr(node, "end_lineno", node.lineno))
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                insert_idx = max(insert_idx, getattr(node, "end_lineno", node.lineno))
            else:
                break

    new_lines = list(lines[:insert_idx]) + [clean_stmt + "\n"] + list(lines[insert_idx:])
    new_content = "".join(new_lines)
    ast.parse(new_content, filename=rel_display)
    return new_content, True


def _compute_add_symbol(content: str, code: str, after_symbol: str | None, rel_display: str) -> str:
    formatted = textwrap.dedent(code)
    if not formatted.endswith("\n"):
        formatted += "\n"
    if not formatted.strip():
        raise ToolError_("code must be non-empty")

    if not content.strip():
        new_content = formatted
    elif after_symbol:
        tree = ast.parse(content, filename=rel_display)
        node = _find_symbol_node(tree, after_symbol)
        if node is None:
            raise ToolError_(f"after_symbol {after_symbol!r} not found in {rel_display!r}")
        _, end = _symbol_span(node, include_decorators=True)
        lines = content.splitlines(keepends=True)
        insert_block = ("\n" if (end > 0 and lines[end - 1].strip()) else "") + formatted
        new_content = "".join(lines[:end]) + insert_block + "".join(lines[end:])
    else:
        sep = "\n\n" if content.endswith("\n") else "\n\n"
        new_content = content.rstrip("\n") + sep + formatted

    try:
        ast.parse(new_content, filename=rel_display)
    except SyntaxError as exc:
        raise ToolError_(f"Refused add_symbol on {rel_display!r}: SyntaxError line {exc.lineno}: {exc.msg}") from exc
    before_dead = (
        {(d["kind"], d.get("after"), d.get("detail")) for d in find_unreachable_in_source(content, rel_display)}
        if content.strip()
        else set()
    )
    after_dead = find_unreachable_in_source(new_content, rel_display)
    new_dead = [d for d in after_dead if (d["kind"], d.get("after"), d.get("detail")) not in before_dead]
    if new_dead:
        raise ToolError_(f"Refused add_symbol on {rel_display!r}: {new_dead[0]['detail']}")
    return new_content


def register_structured_tools(toolbox: Toolbox) -> None:
    """Register AST-aware structured editing, inspection, diff, and test tools on `toolbox`."""

    def _read_symbol(args: dict[str, Any]) -> str:
        rel = str(args.get("path") or "").strip()
        sym = str(args.get("symbol") or "").strip()
        if not rel or not sym:
            raise ToolError_("read_symbol requires non-empty 'path' and 'symbol'")
        p = toolbox._resolve(rel, allow_nonexistent=False)
        return read_symbol_in_file(p, sym, p.relative_to(toolbox.root).as_posix())

    def _locate_symbol(args: dict[str, Any]) -> str:
        sym = str(args.get("symbol") or "").strip()
        scope = str(args.get("path") or ".").strip() or "."
        p = toolbox._resolve(scope, allow_nonexistent=False)
        return locate_symbol_in_repo(toolbox.root, sym, p.relative_to(toolbox.root).as_posix())

    def _replace_symbol(args: dict[str, Any]) -> str:
        rel = str(args.get("path") or "").strip()
        sym = str(args.get("symbol") or "").strip()
        new_code = str(args.get("new_code") or "")
        exp_sha = args.get("expected_sha256")
        if not rel or not sym or not new_code.strip():
            raise ToolError_("replace_symbol requires non-empty 'path', 'symbol', and 'new_code'")
        toolbox._protected(rel, allow_create_new=False)
        toolbox._check_permitted(rel)
        p = toolbox._resolve(rel, allow_nonexistent=False)
        rel_disp = p.relative_to(toolbox.root).as_posix()
        decoded = read_safe(p)
        old, enc, nl = decoded.text, decoded.encoding, decoded.newline
        _verify_precondition_sha256(old, exp_sha, rel_disp)
        updated = _compute_symbol_replacement(old, sym, new_code, rel_disp)
        atomic_replace(p, updated, encoding=enc, newline=nl)
        new_sha = hashlib.sha256(updated.encode("utf-8")).hexdigest()[:16]
        return f"replaced symbol {sym!r} in {rel_disp} ({len(old)} -> {len(updated)} chars, sha256={new_sha})"

    def _insert_import(args: dict[str, Any]) -> str:
        rel = str(args.get("path") or "").strip()
        stmt = str(args.get("import_stmt") or "").strip()
        exp_sha = args.get("expected_sha256")
        if not rel or not stmt:
            raise ToolError_("insert_import requires non-empty 'path' and 'import_stmt'")
        toolbox._protected(rel, allow_create_new=False)
        toolbox._check_permitted(rel)
        p = toolbox._resolve(rel, allow_nonexistent=True)
        rel_disp = p.relative_to(toolbox.root).as_posix()
        if p.is_file():
            decoded = read_safe(p)
            old, enc, nl = decoded.text, decoded.encoding, decoded.newline
            _verify_precondition_sha256(old, exp_sha, rel_disp)
        else:
            old, enc, nl = "", "utf-8", "\n"
        updated, changed = _compute_insert_import(old, stmt, rel_disp)
        if not changed:
            return f"import already present in {rel_disp} (no-op)"
        atomic_replace(p, updated, encoding=enc, newline=nl)
        return f"inserted import in {rel_disp} ({len(old)} -> {len(updated)} chars)"

    def _add_symbol(args: dict[str, Any]) -> str:
        rel = str(args.get("path") or "").strip()
        code = str(args.get("code") or "")
        after_sym = str(args.get("after_symbol") or "").strip() or None
        exp_sha = args.get("expected_sha256")
        if not rel or not code.strip():
            raise ToolError_("add_symbol requires non-empty 'path' and 'code'")
        toolbox._protected(rel, allow_create_new=True)
        toolbox._check_permitted(rel)
        p = toolbox._resolve(rel, allow_nonexistent=True)
        rel_disp = p.relative_to(toolbox.root).as_posix()
        if p.is_file():
            decoded = read_safe(p)
            old, enc, nl = decoded.text, decoded.encoding, decoded.newline
            _verify_precondition_sha256(old, exp_sha, rel_disp)
        else:
            old, enc, nl = "", "utf-8", "\n"
        updated = _compute_add_symbol(old, code, after_sym, rel_disp)
        atomic_replace(p, updated, encoding=enc, newline=nl)
        return f"added symbol to {rel_disp} ({len(old)} -> {len(updated)} chars)"

    def _apply_multi_edit(args: dict[str, Any]) -> str:
        edits = args.get("edits")
        if not isinstance(edits, list) or not edits:
            raise ToolError_("apply_multi_edit requires a non-empty 'edits' array")

        from .edits import apply_edit_to_content

        staged: dict[Path, str] = {}
        file_meta: dict[Path, tuple[str, str]] = {}
        originals: dict[Path, tuple[bool, str, str]] = {}
        for idx, item in enumerate(edits):
            if not isinstance(item, dict):
                raise ToolError_(f"edit #{idx} must be an object")
            rel = str(item.get("path") or "").strip()
            if not rel:
                raise ToolError_(f"edit #{idx} missing 'path'")
            is_create = bool(item.get("create")) or (
                "search" in item and not str(item.get("search") or "").strip()
            )
            toolbox._protected(rel, allow_create_new=is_create)
            toolbox._check_permitted(rel)
            p = toolbox._resolve(rel, allow_nonexistent=True)
            rel_disp = p.relative_to(toolbox.root).as_posix()
            if p not in originals:
                exists = p.is_file()
                if exists:
                    decoded = read_safe(p)
                    cur_txt, enc, nl = decoded.text, decoded.encoding, decoded.newline
                else:
                    cur_txt, enc, nl = "", "utf-8", "\n"
                pre_sha = _verify_precondition_sha256(cur_txt, item.get("expected_sha256"), rel_disp) if exists else hashlib.sha256(b"").hexdigest()
                originals[p] = (exists, cur_txt, pre_sha)
                file_meta[p] = (enc, nl)
                staged[p] = cur_txt
            elif item.get("expected_sha256"):
                _verify_precondition_sha256(originals[p][1], item.get("expected_sha256"), rel_disp)
            cur = staged[p]
            if "symbol" in item and "new_code" in item:
                nxt = _compute_symbol_replacement(cur, str(item["symbol"]), str(item["new_code"]), rel_disp)
            elif "search" in item and "replace" in item:
                try:
                    nxt = apply_edit_to_content(cur, str(item["search"]), str(item["replace"]))
                except ValueError as exc:
                    raise ToolError_(f"edit #{idx} ({rel_disp}) failed: {exc}") from exc
                if p.suffix == ".py":
                    try:
                        ast.parse(nxt, filename=rel_disp)
                    except SyntaxError as exc:
                        raise ToolError_(f"edit #{idx} ({rel_disp}) syntax error at L{exc.lineno}: {exc.msg}") from exc
            else:
                raise ToolError_(f"edit #{idx} must provide either (symbol, new_code) or (search, replace)")
            staged[p] = nxt

        tx_id = uuid.uuid4().hex[:12]
        manifest_path = _tx_manifest_path(toolbox.root, tx_id)
        manifest_payload = {
            "tx_id": tx_id,
            "created_at": time.time(),
            "files": {
                p.relative_to(toolbox.root).as_posix(): {
                    "existed": existed,
                    "pre_sha256": pre_sha,
                    "backup_content": old_txt,
                }
                for p, (existed, old_txt, pre_sha) in originals.items()
            },
        }
        tmp_manifest = manifest_path.with_suffix(".json.tmp")
        tmp_manifest.write_text(json.dumps(manifest_payload), encoding="utf-8")
        os.replace(tmp_manifest, manifest_path)

        written: list[str] = []
        try:
            for p, new_txt in staged.items():
                enc, nl = file_meta.get(p, ("utf-8", "\n"))
                atomic_replace(p, new_txt, encoding=enc, newline=nl)
                written.append(p.relative_to(toolbox.root).as_posix())
        except Exception as exc:
            for p, (existed, old_txt, _pre_sha) in originals.items():
                try:
                    if existed:
                        enc, nl = file_meta.get(p, ("utf-8", "\n"))
                        atomic_replace(p, old_txt, encoding=enc, newline=nl)
                    elif p.exists():
                        p.unlink()
                except OSError:
                    pass
            manifest_path.unlink(missing_ok=True)
            raise ToolError_(f"Transactional rollback completed after error: {exc}") from exc

        manifest_path.unlink(missing_ok=True)
        return f"applied {len(edits)} transactional edits across {len(written)} file(s) (tx={tx_id}): {', '.join(written)}"

    def _check_dead_code(args: dict[str, Any]) -> str:
        rel = str(args.get("path") or ".").strip() or "."
        p = toolbox._resolve(rel, allow_nonexistent=False)
        res = check_dead_code(toolbox.root, p.relative_to(toolbox.root).as_posix())
        return json.dumps(res, indent=2, sort_keys=True)

    def _diff_baseline(args: dict[str, Any]) -> str:
        rel = str(args.get("path") or ".").strip() or "."
        p = toolbox._resolve(rel, allow_nonexistent=False)
        rel_posix = p.relative_to(toolbox.root).as_posix()
        stat = subprocess.run(
            ["git", "-C", str(toolbox.root), "status", "--short", "--", rel_posix],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        diff = subprocess.run(
            ["git", "-C", str(toolbox.root), "diff", "--", rel_posix],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        out = ""
        if (stat.stdout or "").strip():
            out += "# git status\n" + stat.stdout.strip() + "\n"
        if (diff.stdout or "").strip():
            out += "# git diff\n" + diff.stdout.strip()[:3500]
        return out.strip() or "(clean workspace — no diffs)"

    def _inspect_test_failures(args: dict[str, Any]) -> str:
        target = str(args.get("target") or "tests").strip() or "tests"
        resolved = toolbox._resolve(target, allow_nonexistent=False)
        rel_target = resolved.relative_to(toolbox.root).as_posix() or "."
        env = toolbox._sanitized_env()
        cmd = f"python3 -m pytest -p no:cacheprovider -v --tb=short {shlex.quote(rel_target)}"
        rc, out = toolbox._run_shell_bounded(cmd, env)
        failed_tests = [
            ln.strip()
            for ln in out.splitlines()
            if ln.strip().startswith("FAILED ")
        ]
        m_pass = re.search(r"(\d+)\s+passed\b", out)
        m_fail = re.search(r"(\d+)\s+failed\b", out)
        m_err = re.search(r"(\d+)\s+errors?\b", out)
        return json.dumps(
            {
                "target": target,
                "exit_code": rc,
                "passed": int(m_pass.group(1)) if m_pass else 0,
                "failed": int(m_fail.group(1)) if m_fail else 0,
                "errors": int(m_err.group(1)) if m_err else 0,
                "failed_tests": failed_tests[:20],
                "excerpt": out[-2500:],
            },
            indent=2,
            sort_keys=True,
        )

    specs: list[tuple[dict[str, Any], Any]] = [
        (
            {
                "type": "function",
                "function": {
                    "name": "read_symbol",
                    "description": "Read complete Python function, method (`Class.method`), or class definition cleanly via AST.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "repo-relative Python file path"},
                            "symbol": {"type": "string", "description": "symbol name or Class.method"},
                        },
                        "required": ["path", "symbol"],
                    },
                },
            },
            _read_symbol,
        ),
        (
            {
                "type": "function",
                "function": {
                    "name": "locate_symbol",
                    "description": "Locate Python AST definition and references for a symbol across the repository.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "symbol": {"type": "string"},
                            "path": {"type": "string", "default": "."},
                        },
                        "required": ["symbol"],
                    },
                },
            },
            _locate_symbol,
        ),
        (
            {
                "type": "function",
                "function": {
                    "name": "replace_symbol",
                    "description": "Replace a Python function, method, or class body cleanly by symbol name (auto-indents, verifies AST & dead code).",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "symbol": {"type": "string"},
                            "new_code": {"type": "string"},
                            "expected_sha256": {"type": "string", "description": "Optional precondition SHA-256 prefix from read_symbol"},
                        },
                        "required": ["path", "symbol", "new_code"],
                    },
                },
            },
            _replace_symbol,
        ),
        (
            {
                "type": "function",
                "function": {
                    "name": "insert_import",
                    "description": "Idempotently insert a Python import statement at the proper module header location.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "import_stmt": {"type": "string"},
                            "expected_sha256": {"type": "string", "description": "Optional precondition SHA-256 prefix"},
                        },
                        "required": ["path", "import_stmt"],
                    },
                },
            },
            _insert_import,
        ),
        (
            {
                "type": "function",
                "function": {
                    "name": "add_symbol",
                    "description": "Add a new Python function or class to a file (optionally right after `after_symbol`), validating AST.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string"},
                            "code": {"type": "string"},
                            "after_symbol": {"type": "string"},
                            "expected_sha256": {"type": "string", "description": "Optional precondition SHA-256 prefix"},
                        },
                        "required": ["path", "code"],
                    },
                },
            },
            _add_symbol,
        ),
        (
            {
                "type": "function",
                "function": {
                    "name": "apply_multi_edit",
                    "description": "Atomically apply multiple edits across one or more files with full pre-validation and rollback on failure.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "edits": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "path": {"type": "string"},
                                        "symbol": {"type": "string"},
                                        "new_code": {"type": "string"},
                                        "search": {"type": "string"},
                                        "replace": {"type": "string"},
                                        "expected_sha256": {"type": "string"},
                                    },
                                },
                                "description": "List of {path, symbol, new_code} or {path, search, replace}",
                            }
                        },
                        "required": ["edits"],
                    },
                },
            },
            _apply_multi_edit,
        ),
        (
            {
                "type": "function",
                "function": {
                    "name": "check_dead_code",
                    "description": "Check Python files for syntax errors and unreachable statements below return/raise/break/continue.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string", "default": "."}},
                        "required": [],
                    },
                },
            },
            _check_dead_code,
        ),
        (
            {
                "type": "function",
                "function": {
                    "name": "diff_baseline",
                    "description": "Inspect current git status and unified diff against HEAD for a path or repo.",
                    "parameters": {
                        "type": "object",
                        "properties": {"path": {"type": "string", "default": "."}},
                        "required": [],
                    },
                },
            },
            _diff_baseline,
        ),
        (
            {
                "type": "function",
                "function": {
                    "name": "inspect_test_failures",
                    "description": "Run scoped pytest in sandbox and return structured pass/fail counts and failure tracebacks.",
                    "parameters": {
                        "type": "object",
                        "properties": {"target": {"type": "string", "default": "tests"}},
                        "required": [],
                    },
                },
            },
            _inspect_test_failures,
        ),
    ]
    for schema, handler in specs:
        toolbox.register_tool(schema, handler)
