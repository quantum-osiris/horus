# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Clean-room workspace path confinement and static Python AST firewall."""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Sequence

FORBIDDEN_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"^\.env($|\.)", re.IGNORECASE),
    re.compile(r"^apikey.*\.json$", re.IGNORECASE),
    re.compile(r".*\.(pem|key|age)$", re.IGNORECASE),
    re.compile(r"^id_", re.IGNORECASE),
    re.compile(r".*_history$", re.IGNORECASE),
    re.compile(r"^\.netrc$", re.IGNORECASE),
)

DANGEROUS_MODULES: frozenset[str] = frozenset(
    {
        "os",
        "posix",
        "nt",
        "sys",
        "subprocess",
        "pty",
        "importlib",
        "pathlib",
        "shutil",
        "socket",
        "ctypes",
        "builtins",
        "_io",
        "io",
        "codecs",
        "linecache",
        "glob",
        "sqlite3",
        "platform",
        "logging",
        "pickle",
        "marshal",
        "shelve",
        "tempfile",
        "mmap",
        "urllib",
        "http",
        "ftplib",
        "ssl",
        "webbrowser",
        "multiprocessing",
        "threading",
        "asyncio",
        "signal",
        "resource",
        "gc",
        "inspect",
        "traceback",
        "types",
        "code",
        "codeop",
        "runpy",
        "pkgutil",
        "zipimport",
        "venv",
        "ensurepip",
        "pip",
        "fcntl",
        "pwd",
        "grp",
        "termios",
        "tty",
        "syslog",
        "select",
        "selectors",
        "fileinput",
        "tarfile",
        "zipfile",
        "shlex",
    }
)

DANGEROUS_BUILTINS: frozenset[str] = frozenset(
    {
        "exec",
        "eval",
        "compile",
        "__import__",
        "open",
        "getattr",
        "setattr",
        "delattr",
        "globals",
        "locals",
        "vars",
        "dir",
        "breakpoint",
        "input",
    }
)

DANGEROUS_DUNDER_ATTRS: frozenset[str] = frozenset(
    {
        "__import__",
        "__builtins__",
        "__globals__",
        "__subclasses__",
        "__code__",
        "__closure__",
        "__class__",
        "__mro__",
        "__bases__",
        "__dict__",
        "__getattribute__",
        "__traceback__",
        "__loader__",
        "__spec__",
    }
)

FORBIDDEN_INTROSPECTION_ATTRS: frozenset[str] = frozenset(
    {
        "gi_frame",
        "gi_code",
        "gi_yieldfrom",
        "cr_frame",
        "cr_code",
        "cr_await",
        "ag_frame",
        "ag_code",
        "ag_await",
        "tb_frame",
        "tb_next",
        "tb_lasti",
        "tb_lineno",
        "f_builtins",
        "f_globals",
        "f_locals",
        "f_back",
        "f_code",
        "f_trace",
    }
)


class SafePathError(ValueError):
    """Raised when a path escapes the workspace root or touches a forbidden secret."""


class ASTFirewallViolation(ValueError):
    """Raised when candidate Python source violates ASTFirewall policy."""

    def __init__(self, violations: list[str]) -> None:
        self.violations = violations
        super().__init__("; ".join(violations))


@dataclass(frozen=True)
class ASTFirewallResult:
    """Result of scanning Python source with ASTFirewall."""

    allowed: bool
    violations: list[str] = field(default_factory=list)
    mode: str = "strict_sandbox"


def is_forbidden_secret_name(name: str) -> bool:
    """Return True if a filename matches any forbidden credential/secret pattern."""
    base = name.strip()
    if not base:
        return False
    return any(pat.match(base) for pat in FORBIDDEN_SECRET_PATTERNS)


def normalize_rel_posix(raw_path: str) -> str:
    """Workspace-relative POSIX form of `raw_path`, for comparing paths in scope checks.

    Only a leading `./` goes. `.env` stays `.env`, and `../x` or `/x` keep the part that puts
    them outside the workspace, so a scope check cannot mistake them for files inside it.
    """
    norm = Path(str(raw_path).strip().replace("\\", "/")).as_posix()
    while norm.startswith("./"):
        norm = norm[2:]
    return "" if norm == "." else norm


def is_path_permitted(rel_posix: str, permitted: Sequence[str]) -> bool:
    """True when `rel_posix` is one of the `permitted` files, or inside a permitted `folder/`.

    A path outside the workspace (`../x`, `/x`) is never permitted, whatever the list says.
    """
    norm_rel = normalize_rel_posix(rel_posix)
    if not norm_rel or norm_rel.startswith("/") or ".." in Path(norm_rel).parts:
        return False
    for raw_pat in permitted:
        raw_str = str(raw_pat).strip().replace("\\", "/")
        if raw_str.endswith("/"):
            prefix = normalize_rel_posix(raw_str.rstrip("/"))
            if prefix and (norm_rel == prefix or norm_rel.startswith(prefix + "/")):
                return True
        elif norm_rel == normalize_rel_posix(raw_str):
            return True
    return False


class SafePathGuard:
    """Clean-room path guard blocking symlink escapes and secret paths."""

    def __init__(self, workspace_root: str | Path) -> None:
        self.workspace_root = Path(workspace_root).resolve()

    def _assert_not_secret(self, path_obj: Path) -> None:
        for part in path_obj.parts:
            if part in ("", "/", "."):
                continue
            if is_forbidden_secret_name(part):
                raise SafePathError(f"Access to forbidden secret path segment rejected: {part!r}")

    def resolve_safe(self, user_path: str | Path, *, allow_nonexistent: bool = True) -> Path:
        """Resolve user_path strictly inside workspace_root with hop-by-hop symlink checks."""
        raw_str = str(user_path)
        if not raw_str or "\x00" in raw_str:
            raise SafePathError("Invalid empty or NUL-containing path")

        candidate = Path(raw_str)
        if candidate.is_absolute():
            try:
                rel = candidate.relative_to(self.workspace_root)
            except ValueError as exc:
                # Could still be a symlink inside workspace_root or outside root entirely.
                resolved_abs = candidate.resolve(strict=False)
                if not resolved_abs.is_relative_to(self.workspace_root):
                    raise SafePathError(f"Path outside workspace root: {raw_str!r}") from exc
                rel = resolved_abs.relative_to(self.workspace_root)
        else:
            rel = candidate

        # Hop-by-hop traversal and symlink escape check.
        cur = self.workspace_root
        for part in rel.parts:
            if part in ("", "."):
                continue
            if part == "..":
                cur = cur.parent
                if not cur.is_relative_to(self.workspace_root):
                    raise SafePathError(f"Path traversal escapes workspace root: {raw_str!r}")
                continue
            if is_forbidden_secret_name(part):
                raise SafePathError(f"Access to forbidden secret path segment rejected: {part!r}")

            cur = cur / part
            if cur.is_symlink():
                target = cur.resolve(strict=False)
                if not target.is_relative_to(self.workspace_root):
                    raise SafePathError(f"Symlink escape outside workspace root: {cur} -> {target}")
                self._assert_not_secret(target.relative_to(self.workspace_root))
                cur = target

        resolved = cur.resolve(strict=not allow_nonexistent)
        if not resolved.is_relative_to(self.workspace_root):
            raise SafePathError(f"Resolved path escapes workspace root: {resolved}")

        self._assert_not_secret(resolved.relative_to(self.workspace_root))
        return resolved

    def is_safe(self, user_path: str | Path, *, allow_nonexistent: bool = True) -> bool:
        """Return True iff user_path resolves safely within workspace_root."""
        try:
            self.resolve_safe(user_path, allow_nonexistent=allow_nonexistent)
            return True
        except (SafePathError, OSError):
            return False


class _FirewallVisitor(ast.NodeVisitor):
    def __init__(self, mode: str) -> None:
        self.mode = mode
        self.violations: list[str] = []
        self.module_aliases: dict[str, str] = {}
        self.name_aliases: dict[str, str] = {}

    def _add(self, node: ast.AST, msg: str) -> None:
        lineno = getattr(node, "lineno", 0)
        self.violations.append(f"line {lineno}: {msg}")

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            root_mod = alias.name.split(".", 1)[0]
            local_name = alias.asname or root_mod
            self.module_aliases[local_name] = alias.name
            if root_mod in DANGEROUS_MODULES or (
                self.mode == "strict_sandbox" and root_mod.startswith("_")
            ):
                self._add(node, f"forbidden import '{alias.name}'")
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        root_mod = module.split(".", 1)[0]
        for alias in node.names:
            if alias.name == "*":
                self._add(node, f"forbidden wildcard import from '{module or '.'}'")
            if root_mod == "sys":
                self._add(node, f"forbidden sys import 'from sys import {alias.name}'")
            elif root_mod in DANGEROUS_MODULES or (
                self.mode == "strict_sandbox" and root_mod.startswith("_")
            ):
                self._add(node, f"forbidden import from '{module}'")
            elif alias.name in DANGEROUS_BUILTINS:
                self._add(node, f"forbidden builtin import '{alias.name}'")
            else:
                local_name = alias.asname or alias.name
                self.name_aliases[local_name] = f"{module}.{alias.name}" if module else alias.name
        self.generic_visit(node)

    def visit_Assign(self, node: ast.Assign) -> None:
        if isinstance(node.value, ast.Name):
            rhs = self.module_aliases.get(node.value.id) or self.name_aliases.get(node.value.id) or node.value.id
            for target in node.targets:
                if isinstance(target, ast.Name):
                    self.name_aliases[target.id] = rhs
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        resolved = self.name_aliases.get(node.id, node.id)
        base_name = resolved.split(".")[-1]
        if node.id in DANGEROUS_BUILTINS or base_name in DANGEROUS_BUILTINS:
            self._add(node, f"forbidden builtin reference '{node.id}'")
        elif node.id in DANGEROUS_DUNDER_ATTRS:
            self._add(node, f"forbidden dunder reference '{node.id}'")
        self.generic_visit(node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if node.attr in DANGEROUS_DUNDER_ATTRS or (
            self.mode == "strict_sandbox" and node.attr.startswith("__")
        ):
            self._add(node, f"forbidden dunder attribute access '.{node.attr}'")
        elif node.attr in FORBIDDEN_INTROSPECTION_ATTRS:
            self._add(node, f"forbidden frame/generator introspection attribute '.{node.attr}'")
        if isinstance(node.value, ast.Name):
            target_mod = self.module_aliases.get(node.value.id) or self.name_aliases.get(node.value.id) or node.value.id
            root_mod = target_mod.split(".", 1)[0]
            if root_mod == "sys":
                self._add(node, f"forbidden sys attribute access/mutation 'sys.{node.attr}'")
            elif root_mod in DANGEROUS_MODULES or (
                self.mode == "strict_sandbox" and root_mod.startswith("_")
            ):
                self._add(node, f"forbidden module attribute access '{root_mod}.{node.attr}'")
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if isinstance(node.func, ast.Name):
            resolved = self.name_aliases.get(node.func.id, node.func.id)
            if node.func.id in DANGEROUS_BUILTINS or resolved in DANGEROUS_BUILTINS:
                self._add(node, f"forbidden call to '{node.func.id}()'")
        elif isinstance(node.func, ast.Attribute):
            if isinstance(node.func.value, ast.Name):
                target_mod = (
                    self.module_aliases.get(node.func.value.id)
                    or self.name_aliases.get(node.func.value.id)
                    or node.func.value.id
                )
                root_mod = target_mod.split(".", 1)[0]
                if root_mod == "sys" or root_mod in DANGEROUS_MODULES:
                    self._add(node, f"forbidden call '{root_mod}.{node.func.attr}()'")
        self.generic_visit(node)


class ASTFirewall:
    """Static Python AST firewall supporting strict_sandbox inspection."""

    def __init__(self, mode: str = "strict_sandbox") -> None:
        if mode not in ("strict_sandbox", "standard"):
            raise ValueError(f"Unsupported ASTFirewall mode: {mode!r}")
        self.mode = mode

    def scan(self, source: str) -> ASTFirewallResult:
        """Scan Python source code and return ASTFirewallResult without executing it."""
        try:
            tree = ast.parse(source)
        except SyntaxError as exc:
            return ASTFirewallResult(
                allowed=False,
                violations=[f"SyntaxError at line {exc.lineno}: {exc.msg}"],
                mode=self.mode,
            )

        visitor = _FirewallVisitor(mode=self.mode)
        visitor.visit(tree)
        # Deduplicate while preserving order.
        unique_violations = list(dict.fromkeys(visitor.violations))
        return ASTFirewallResult(
            allowed=len(unique_violations) == 0,
            violations=unique_violations,
            mode=self.mode,
        )

    def check(self, source: str) -> None:
        """Raise ASTFirewallViolation if source violates policy."""
        res = self.scan(source)
        if not res.allowed:
            raise ASTFirewallViolation(res.violations)
