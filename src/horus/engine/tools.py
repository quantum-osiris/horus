# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Engine tool set with workspace confinement and bounded execution.

Security properties (documented, not claimed as complete isolation):
- All file paths are resolved and confined to the workspace root (no ../ escapes).
- Commands run with cwd=workspace, a hard timeout, and a denylist for destructive
  patterns. For real isolation, run the engine under bwrap (see qualification harness).
- Tests directory protection: the engine refuses to modify files under tests/ when
  `protect_tests` is set (grading integrity), returning an error instead.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import signal
import subprocess
import tempfile
import textwrap
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.security import SafePathError, SafePathGuard, is_forbidden_secret_name

from .edits import apply_edit_to_content, find_similar_lines
from horus.sandbox_os import SandboxUnavailableError, run_in_os_sandbox

DANGEROUS_PATTERNS = [
    r"\brm\s+(-[a-zA-Z]*\s+)*-[a-zA-Z]*r[a-zA-Z]*f",  # rm -rf variants
    r"\bmkfs\b", r"\bdd\s+.*of=/dev/", r":\(\)\s*\{", r"\bshutdown\b", r"\breboot\b",
    r"\bchmod\s+(-R\s+)?777\b", r">\s*/dev/sd", r"\bmv\s+\S+\s+/dev/",
    r"\bgit\s+(clone|fetch|pull|push|reset\s+--hard|clean\s+-f)\b",
    r"\b(curl|wget|ssh|scp|rsync|nc|ncat|netcat)\b",
    r"\bpip3?\s+install\b", r"\bnpm\s+(install|ci|i)\b", r"\buv\s+(pip\s+install|sync)\b",
    r"\bollama\s+(pull|run|rm|create)\b",  # no weight downloads / model changes
]

_ALLOWED_ENV_KEYS: tuple[str, ...] = ("PATH", "LANG", "LC_ALL", "TERM", "VIRTUAL_ENV")


class ToolError_(Exception):
    pass


def _python_syntax_note(path: Path, text: str) -> str:
    if path.suffix != ".py":
        return ""
    try:
        ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        return (
            f"\n[WARNING: Python {type(exc).__name__} at line {exc.lineno}: "
            f"{exc.msg}. Re-read {path.name} and fix indentation/syntax before running pytest.]"
        )
    return ""


def _python_syntax_error(path: Path, text: str) -> SyntaxError | None:
    if path.suffix != ".py" or not text.strip():
        return None
    try:
        ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        return exc
    return None


def _atomic_write(path: Path, text: str) -> None:
    """Replace `path` in one step, so an interrupted write never leaves a partial file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        if path.exists():
            shutil.copymode(path, tmp)
        else:
            umask = os.umask(0)
            os.umask(umask)
            tmp.chmod(0o666 & ~umask)
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


_TRUNCATION_MIN_CHARS = 500
_TRUNCATION_RATIO = 0.35


def _top_level_symbols(source: str) -> set[str] | None:
    """Names of module-level functions and classes, or None when the source does not parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    return {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))}


def _refuse_truncating_overwrite(path: str, old: str, new: str) -> None:
    """Refuse a whole-file overwrite that looks cut off.

    Small files are exempt: a concise implementation is often much shorter than the verbose
    stub it replaces.
    """
    if len(old) < _TRUNCATION_MIN_CHARS:
        return
    reason = ""
    if path.endswith(".py"):
        before, after = _top_level_symbols(old), _top_level_symbols(new)
        if before and after is not None and before - after:
            reason = f"new content drops top-level {', '.join(sorted(before - after))}"
    if not reason and len(new) < _TRUNCATION_RATIO * len(old):
        reason = f"new content ({len(new)} chars) is much shorter than the existing file ({len(old)} chars)"
    if reason:
        raise ToolError_(
            f"refusing to overwrite {path!r}: {reason} — likely truncated. "
            "Use apply_edit with exact SEARCH text instead, or write_file with overwrite=true only "
            "if you really intend whole-file replacement."
        )


def _normalize_rel_posix(raw_path: str) -> str:
    norm = Path(str(raw_path).strip().replace("\\", "/")).as_posix().lstrip("./")
    return "" if norm == "." else norm


def _is_path_permitted(rel_posix: str, permitted: Sequence[str]) -> bool:
    norm_rel = _normalize_rel_posix(rel_posix)
    if not norm_rel:
        return False
    for raw_pat in permitted:
        raw_str = str(raw_pat).strip().replace("\\", "/").lstrip("./")
        if raw_str.endswith("/"):
            prefix = raw_str.rstrip("/")
            if norm_rel == prefix or norm_rel.startswith(prefix + "/"):
                return True
        elif norm_rel == _normalize_rel_posix(raw_str):
            return True
    return False


class Toolbox:
    def __init__(
        self,
        workspace: Path,
        *,
        protect_tests: bool = True,
        allow_new_tests: bool = False,
        cmd_timeout_s: int = 120,
        use_os_sandbox: bool = True,
        require_os_sandbox: bool = False,
        permitted_files: Sequence[str] | None = None,
    ):
        self.root = Path(workspace).resolve()
        self._guard = SafePathGuard(self.root)
        self.protect_tests = protect_tests
        self.allow_new_tests = allow_new_tests
        self.cmd_timeout_s = cmd_timeout_s
        self.use_os_sandbox = bool(use_os_sandbox)
        self.require_os_sandbox = bool(require_os_sandbox)
        self.permitted_files: tuple[str, ...] = tuple(
            str(p).strip() for p in (permitted_files or ()) if str(p).strip()
        )
        self.last_sandbox_mode = "uninitialized"
        self._extra_schemas: list[dict[str, Any]] = []
        self._extra_handlers: dict[str, Callable[[dict[str, Any]], str]] = {}
        tests_dir = self.root / "tests"
        self._initial_test_files: set[Path] = (
            {p.resolve() for p in tests_dir.rglob("*") if p.is_file()}
            if tests_dir.exists()
            else set()
        )
        # Pre-resolve the interpreter once, deterministically, instead of retrying a
        # side-effectful command after a 127 (SYS: resolve executables before execution).
        self._python_exe = shutil.which("python3") or shutil.which("python") or "python3"

    def _resolve_interpreters(self, command: str) -> str:
        """Rewrite bare `python` to the resolved absolute interpreter BEFORE execution."""
        return re.sub(r"(?<![\w/.-])python(?![\w3.-])", self._python_exe, command)

    def canonicalize_path(self, raw: str) -> str:
        """Normalize a model-supplied path to a clean repo-relative POSIX path.

        S1.3 lesson: local models sometimes emit absolute workspace prefixes
        (e.g. ``/tmp/s13repo/src/horus/engine/edits.py``) or ``./`` prefixes. If the
        candidate resolves strictly inside repo_root with no escaping symlinks, strip
        the root prefix. Out-of-root paths, ``..`` escapes, and external symlinks still
        fail closed via SafePathGuard.
        """
        text = str(raw).strip().strip("`\"'")
        if not text:
            return text
        candidate = Path(text)
        if candidate.is_absolute():
            try:
                resolved = candidate.resolve(strict=False)
            except OSError:
                return text
            if resolved == self.root or self.root in resolved.parents:
                text = resolved.relative_to(self.root).as_posix()
            # else: leave as-is; resolve_safe will fail closed
        text = re.sub(r"^\./+", "", text)
        return text

    def _resolve(self, rel: str, *, allow_nonexistent: bool = True) -> Path:
        try:
            return self._guard.resolve_safe(
                self.canonicalize_path(rel), allow_nonexistent=allow_nonexistent
            )
        except SafePathError as exc:
            raise ToolError_(str(exc)) from exc

    def _protected(self, rel: str, *, allow_create_new: bool = False) -> None:
        p = self._resolve(rel, allow_nonexistent=True)
        rel_parts = p.relative_to(self.root).parts
        if self.protect_tests and rel_parts and rel_parts[0] == "tests":
            if self.allow_new_tests and p not in self._initial_test_files:
                return
            raise ToolError_(f"modifying test files is not allowed: {rel!r}")

    def _check_permitted(self, rel: str) -> None:
        if not self.permitted_files:
            return
        p = self._resolve(rel, allow_nonexistent=True)
        rel_posix = p.relative_to(self.root).as_posix()
        if not _is_path_permitted(rel_posix, self.permitted_files):
            raise ToolError_(
                f"Write blocked by permitted_files scope: {rel_posix!r} is outside "
                f"permitted targets {sorted(self.permitted_files)}"
            )

    def _sanitized_env(self) -> dict[str, str]:
        env: dict[str, str] = {}
        for key in _ALLOWED_ENV_KEYS:
            val = os.environ.get(key)
            if val:
                env[key] = val
        env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
        isolated_home = Path(tempfile.gettempdir()) / f"horus_engine_cmd_{os.getpid()}"
        isolated_home.mkdir(parents=True, exist_ok=True)
        env["HOME"] = str(isolated_home)
        env["TMPDIR"] = str(isolated_home)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        env["http_proxy"] = "http://127.0.0.1:9"
        env["https_proxy"] = "http://127.0.0.1:9"
        env["HTTP_PROXY"] = "http://127.0.0.1:9"
        env["HTTPS_PROXY"] = "http://127.0.0.1:9"
        env["NO_PROXY"] = ""
        env["no_proxy"] = ""
        src_dir = self.root / "src"
        if src_dir.is_dir():
            env["PYTHONPATH"] = str(src_dir.resolve())
        return env

    # --- tool implementations ---

    def list_files(self, pattern: str = "") -> str:
        from .repomap import iter_repo_files

        files = [p.relative_to(self.root).as_posix() for p in iter_repo_files(self.root)]
        if pattern:
            rx = re.compile(pattern)
            files = [f for f in files if rx.search(f)]
        return "\n".join(files[:500]) or "(no files)"

    def read_file(self, path: str, offset: int = 0, limit: int = 400) -> str:
        p = self._resolve(path, allow_nonexistent=False)
        if not p.is_file():
            raise ToolError_(f"not a file: {path!r}")
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        chunk = lines[offset : offset + limit]
        header = f"{path} [{len(lines)} lines total, showing {offset + 1}-{offset + len(chunk)}]"
        return header + "\n" + "\n".join(chunk)

    def grep(self, pattern: str, path: str = ".") -> str:
        rx = re.compile(pattern)
        base = self._resolve(path, allow_nonexistent=False)
        hits: list[str] = []
        if base.is_file():
            paths = [base]
        else:
            from .repomap import iter_repo_files

            paths = [p for p in iter_repo_files(self.root) if p == base or base in p.parents]
        for p in paths:
            if not p.is_file() or is_forbidden_secret_name(p.name):
                continue
            if p.suffix not in {".py", ".js", ".ts", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".sh", ".rs", ".go", ""} and p.suffix:
                continue
            try:
                text = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for i, line in enumerate(text.splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{p.relative_to(self.root).as_posix()}:{i}: {line.strip()[:200]}")
                    if len(hits) >= 100:
                        return "\n".join(hits) + "\n...(truncated)"
        return "\n".join(hits) or "(no matches)"

    def apply_edit(self, path: str, search: str, replace: str) -> str:
        self._protected(path, allow_create_new=not bool(search.strip()))
        self._check_permitted(path)
        p = self._resolve(path, allow_nonexistent=True)
        content = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
        if content.strip() and not search.strip():
            # A missing SEARCH on an existing file is a whole-file overwrite; hold it to the same rule.
            _refuse_truncating_overwrite(path, content, replace)
        try:
            new_content = apply_edit_to_content(content, search, replace)
        except ValueError as exc:
            similar = find_similar_lines(search, content)
            hint = (" Closest lines actually in the file:\n" + "\n".join(similar[:5])) if similar else ""
            raise ToolError_(
                f"edit failed for {path!r}: {exc}. Re-read the file with read_file and copy the "
                f"exact text into SEARCH.{hint}"
            )
        if p.suffix == ".py":
            prev_valid = True
            if content.strip():
                try:
                    ast.parse(content, filename=str(p))
                except SyntaxError:
                    prev_valid = False
            if prev_valid:
                try:
                    ast.parse(new_content, filename=str(p))
                except SyntaxError as exc:
                    realigned: str | None = None
                    s_lines = [ln for ln in search.splitlines() if ln.strip()]
                    if s_lines and replace.strip():
                        base_indent = min(len(ln) - len(ln.lstrip()) for ln in s_lines)
                        s_prefix = " " * base_indent
                        dedented = textwrap.dedent(replace)
                        aligned_replace = "\n".join(
                            (s_prefix + ln if ln.strip() else ln)
                            for ln in dedented.splitlines()
                        )
                        if replace.endswith("\n"):
                            aligned_replace += "\n"
                        try:
                            candidate = apply_edit_to_content(content, search, aligned_replace)
                            ast.parse(candidate, filename=str(p))
                            realigned = candidate
                        except (ValueError, SyntaxError):
                            realigned = None
                    if realigned is not None:
                        new_content = realigned
                    else:
                        raise ToolError_(
                            f"refused edit to {path!r}: would introduce Python {type(exc).__name__} "
                            f"at line {exc.lineno}: {exc.msg}. Re-read file and fix indentation/syntax."
                        ) from exc
        _atomic_write(p, new_content)
        note = _python_syntax_note(p, new_content)
        return f"applied edit to {path} ({len(content)} -> {len(new_content)} chars){note}"

    def write_file(self, path: str, content: str, overwrite: bool = False) -> str:
        self._protected(path, allow_create_new=not overwrite)
        self._check_permitted(path)
        p = self._resolve(path, allow_nonexistent=True)
        old = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        if old is not None and not overwrite:
            _refuse_truncating_overwrite(path, old, content)
        error = _python_syntax_error(p, content)
        if error is not None and (old is None or _python_syntax_error(p, old) is None):
            raise ToolError_(
                f"refused write to {path!r}: content has Python {type(error).__name__} at line "
                f"{error.lineno}: {error.msg}. Nothing was written. Fix the syntax and send the file again."
            )
        _atomic_write(p, content)
        note = _python_syntax_note(p, content)
        return f"wrote {path} ({len(content)} chars){note}"

    def _run_shell_bounded(self, command: str, env: dict[str, str]) -> tuple[int, str]:
        if self.use_os_sandbox:
            try:
                rc, stdout, stderr, meta = run_in_os_sandbox(
                    command,
                    self.root,
                    shell=True,
                    timeout_s=self.cmd_timeout_s,
                    env=env,
                    allow_network=False,
                    require_os_sandbox=self.require_os_sandbox,
                )
            except SandboxUnavailableError as exc:
                raise ToolError_(str(exc)) from exc
            self.last_sandbox_mode = str(meta.get("sandbox_mode") or "unknown")
            if meta.get("timed_out"):
                raise ToolError_(f"command timed out after {self.cmd_timeout_s}s: {command!r}")
            return rc, ((stdout or "") + (stderr or "")).strip()

        self.last_sandbox_mode = "unsandboxed_disabled"
        proc = subprocess.Popen(
            command,
            shell=True,
            cwd=str(self.root),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            start_new_session=True,
        )
        try:
            stdout, stderr = proc.communicate(timeout=self.cmd_timeout_s)
        except subprocess.TimeoutExpired as exc:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
            raise ToolError_(f"command timed out after {self.cmd_timeout_s}s: {command!r}") from exc
        return proc.returncode, ((stdout or "") + (stderr or "")).strip()

    def run_command(self, command: str) -> str:
        for pat in DANGEROUS_PATTERNS:
            if re.search(pat, command):
                raise ToolError_(f"command rejected by safety denylist: {command!r}")
        env = self._sanitized_env()
        # main's pre-resolution (kept); equivalent to sprint's _resolve_interpreters
        resolved_cmd = command
        if shutil.which("python", path=env.get("PATH")) is None and re.search(
            r"(^|[;&|]\s*)python(?=\s|$)", resolved_cmd
        ):
            resolved_cmd = re.sub(
                r"(^|[;&|]\s*)python(?=\s|$)",
                r"\1python3",
                resolved_cmd,
            )
        rc, out = self._run_shell_bounded(resolved_cmd, env)
        return f"exit={rc}\n{out[-4000:]}"

    def run_check(self, command: str, timeout_s: int) -> tuple[int, str]:
        """Run an engine-built behaviour check. Unlike run_command it never falls back to the host."""
        for pat in DANGEROUS_PATTERNS:
            if re.search(pat, command):
                raise ToolError_("check rejected by safety denylist")
        try:
            rc, stdout, stderr, meta = run_in_os_sandbox(
                command,
                self.root,
                shell=True,
                timeout_s=timeout_s,
                env=self._sanitized_env(),
                allow_network=False,
                require_os_sandbox=True,
            )
        except SandboxUnavailableError as exc:
            raise ToolError_(str(exc)) from exc
        self.last_sandbox_mode = str(meta.get("sandbox_mode") or "unknown")
        if meta.get("timed_out"):
            raise ToolError_(f"check timed out after {timeout_s}s: the code under test may never finish for one of these cases")
        return rc, ((stdout or "") + (stderr or "")).strip()

    def register_tool(
        self,
        schema: dict[str, Any],
        handler: Callable[[dict[str, Any]], str],
    ) -> None:
        """Register an additional external tool onto the shared Toolbox registry."""
        fn = schema.get("function") if isinstance(schema, dict) else None
        name = fn.get("name") if isinstance(fn, dict) else None
        if not isinstance(name, str) or not name.strip():
            raise ValueError("Custom tool schema must define function.name")
        clean_name = name.strip()
        self._extra_schemas = [
            s
            for s in self._extra_schemas
            if (s.get("function") or {}).get("name") != clean_name
        ]
        self._extra_schemas.append(schema)
        self._extra_handlers[clean_name] = handler

    # --- schema + dispatch ---

    def schemas(self) -> list[dict[str, Any]]:
        def p(name, t, desc, required=False, **kw):
            return {"name": name, "type": t, "description": desc, "required": required, **kw}

        return [
            {
                "type": "function",
                "function": {
                    "name": "list_files",
                    "description": "List files in the repository, optionally filtered by a regex pattern.",
                    "parameters": {
                        "type": "object",
                        "properties": {"pattern": {"type": "string", "description": "optional regex"}},
                        "required": [],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "read_file",
                    "description": "Read a file (line-windowed). Use offset/limit for large files.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "repo-relative path"},
                            "offset": {"type": "integer", "description": "0-based start line", "default": 0},
                            "limit": {"type": "integer", "description": "max lines", "default": 400},
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "grep",
                    "description": "Regex search across repo files.",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "pattern": {"type": "string", "description": "regex"},
                            "path": {"type": "string", "description": "file or dir, repo-relative", "default": "."},
                        },
                        "required": ["pattern"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "apply_edit",
                    "description": (
                        "Replace exact SEARCH text with REPLACE text in a file. SEARCH must match the "
                        "file exactly (whitespace-tolerant). Use empty SEARCH only to create a new file. "
                        "Never edit files under tests/."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "repo-relative path"},
                            "search": {"type": "string", "description": "exact current text to replace"},
                            "replace": {"type": "string", "description": "new text"},
                        },
                        "required": ["path", "search", "replace"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "write_file",
                    "description": (
                        "Write a whole NEW file (or a small file you have fully read). "
                        "Refuses to overwrite a much larger existing file — use apply_edit for that. "
                        "Never use for existing tests/."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {"type": "string", "description": "repo-relative path"},
                            "content": {"type": "string", "description": "full file content"},
                            "overwrite": {"type": "boolean", "description": "allow replacing an existing file", "default": False},
                        },
                        "required": ["path", "content"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "run_command",
                    "description": (
                        "Run a shell command in the repo (e.g. 'python -m pytest tests -q'). "
                        "Bounded timeout. Destructive commands are rejected."
                    ),
                    "parameters": {
                        "type": "object",
                        "properties": {"command": {"type": "string"}},
                        "required": ["command"],
                    },
                },
            },
            *self._extra_schemas,
        ]

    def dispatch(self, name: str, arguments: dict[str, Any]) -> str:
        fn: Callable[..., str]
        if name == "list_files":
            return self.list_files(arguments.get("pattern", ""))
        if name == "read_file":
            return self.read_file(arguments["path"], int(arguments.get("offset", 0)), int(arguments.get("limit", 400)))
        if name == "grep":
            return self.grep(arguments["pattern"], arguments.get("path", "."))
        if name == "apply_edit":
            return self.apply_edit(arguments["path"], arguments.get("search", ""), arguments.get("replace", ""))
        if name == "write_file":
            return self.write_file(arguments["path"], arguments.get("content", ""),
                                   bool(arguments.get("overwrite", False)))
        if name == "run_command":
            return self.run_command(arguments["command"])
        if name in self._extra_handlers:
            return self._extra_handlers[name](arguments)
        raise ToolError_(f"unknown tool: {name!r}")


def tool_result_message(name: str, call_id: str, ok: bool, output: str) -> dict[str, Any]:
    return {
        "role": "tool",
        "name": name,
        "tool_call_id": call_id,
        "content": (output if ok else f"ERROR: {output}")[:8000],
    }


def safe_json(tool_args: Any) -> dict[str, Any]:
    if isinstance(tool_args, dict):
        return tool_args
    if isinstance(tool_args, str):
        try:
            v = json.loads(tool_args)
            return v if isinstance(v, dict) else {"_raw": tool_args}
        except json.JSONDecodeError:
            return {"_raw": tool_args}
    return {"_raw": str(tool_args)}
