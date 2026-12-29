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
import hashlib
import json
import os
import re
import shlex
import shutil
import tempfile
import textwrap
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.workspace_scan import ScanError, WorkspaceScan
from horus.assimilated.aider_linter import lint_python_compile
from horus.assimilated.aider_patch import ActionType, PatchAction, apply_update_action
from horus.assimilated.aider_udiff import apply_unified_diff_to_content
from horus.assimilated.gemini_guards import detect_omission_placeholders
from horus.assimilated.vibe_io import normalize_edit_strings, read_lines_safe
from horus.assimilated.vibe_python_ro import is_read_only_python
from horus.assimilated.vibe_shell_policy import (
    analyze_shell_command_policy,
    git_repository_requires_approval,
    is_read_only_command,
    path_candidates,
)
from horus.repository import RepositoryFile, TraversalLimits
from horus.security import (
    SafePathError,
    SafePathGuard,
    is_forbidden_secret_name,
    is_path_permitted,
    normalize_rel_posix,
)

from .edits import AmbiguousEditError, apply_edit_to_content, build_edit_miss_hint
from .transaction import EditTransaction, TransactionError
from horus.sandbox_os import (
    DEFAULT_MAX_OUTPUT_BYTES,
    SOURCE_ONLY_PYTHON_ENV,
    SandboxUnavailableError,
    probe_bwrap_sandbox,
    run_in_os_sandbox,
    run_process_bounded,
)

DANGEROUS_PATTERNS = [
    r"\brm\s+(-[a-zA-Z]*\s+)*-[a-zA-Z]*r[a-zA-Z]*f",  # rm -rf variants
    r"\bmkfs\b", r"\bdd\s+.*of=/dev/", r":\(\)\s*\{", r"\bshutdown\b", r"\breboot\b",
    r"\bchmod\s+(-R\s+)?777\b", r">\s*/dev/sd", r"\bmv\s+\S+\s+/dev/",
    r"\bgit\s+(clone|fetch|pull|push|reset\s+--hard|clean\s+-f)\b",
    r"\b(curl|wget|ssh|scp|rsync|nc|ncat|netcat)\b",
    r"\b(bash|sh|zsh)\s+<\(",
    r"\bpython3?\s+-c\b[^\n]*(?:urllib|http\.client|subprocess\.|os\.system)",
    r"\bpip3?\s+install\b", r"\bnpm\s+(install|ci|i)\b", r"\buv\s+(pip\s+install|sync)\b",
    r"\bollama\s+(pull|run|rm|create)\b",  # no weight downloads / model changes
]

_ALLOWED_ENV_KEYS: tuple[str, ...] = ("PATH", "LANG", "LC_ALL", "TERM", "VIRTUAL_ENV")
_REDIRECT_RE = re.compile(r"(?:^|[\s;|&])(?:\d*>>?|>{1,2}\|?)\s*(['\"]?)([^\s'\"|;&]+)\1")
# Command and process substitution run a second command that no segment check sees.
_SUBSTITUTION_RE = re.compile(r"\$\(|`|<\(|>\(")
# Output that goes nowhere: what is left with a `>` in it may write a file (even `a.py>out`).
_HARMLESS_REDIRECT_RE = re.compile(r"(?:&|\d*)>>?\s*/dev/null\b|\d*>&\d")


class ToolError_(Exception):
    pass


class _CommandReplay(ToolError_):
    """A DONE receipt is not an exit code or fresh verification evidence."""


def command_reads_only(command: str) -> bool:
    """True only when every part of a shell command just reads: no substitution, no output to a file,
    and each `;`/`&&`/`|` segment is a read-only invocation. Anything unclear counts as writing."""
    if not command.strip() or _SUBSTITUTION_RE.search(command) or ">" in _HARMLESS_REDIRECT_RE.sub("", command):
        return False
    for seg in _split_shell_segments(command):
        try:
            tokens = shlex.split(seg)
        except ValueError:
            return False
        if tokens and not is_read_only_command(tokens):
            return False
    return True


READ_ONLY_REFUSAL = (
    "refused: this request is read-only (the operator asked a question, or asked for no file changes). "
    "Answer from what you have read; the operator can ask for the change next."
)
_READ_ONLY_FORBIDDEN_TOOLS = frozenset({
    "apply_edit",
    "write_file",
    "replace_symbol",
    "insert_import",
    "add_symbol",
    "apply_multi_edit",
    "generate_regression_tests",
    "check_behavior",
})


def _python_syntax_note(path: Path, text: str) -> str:
    if path.suffix != ".py":
        return ""
    res = lint_python_compile(path.name, text)
    if res is not None:
        return (
            f"\n[WARNING: Python syntax/compile issue in {path.name}:\n"
            f"{res.text.strip()}\nRe-read {path.name} and fix indentation/syntax before running pytest.]"
        )
    return ""


def _split_shell_segments(command: str) -> list[str]:
    """Split shell command on &&, ||, ;, |, and newlines while respecting quotes."""
    segments: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    escaped = False
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        if escaped:
            buf.append(ch)
            escaped = False
            i += 1
            continue
        if quote == "'":
            if ch == "'":
                quote = None
            buf.append(ch)
            i += 1
            continue
        if quote == '"':
            if ch == "\\":
                escaped = True
            elif ch == '"':
                quote = None
            buf.append(ch)
            i += 1
            continue
        if ch == "\\":
            escaped = True
            buf.append(ch)
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch in (";", "|", "\n"):
            if ch == "|" and i + 1 < n and command[i + 1] == "|":
                i += 1
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            buf.clear()
            i += 1
            continue
        if ch == "&" and i + 1 < n and command[i + 1] == "&":
            seg = "".join(buf).strip()
            if seg:
                segments.append(seg)
            buf.clear()
            i += 2
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        segments.append(tail)
    return segments


def _is_test_path(rel_posix: str) -> bool:
    parts = Path(rel_posix).parts
    if not parts:
        return False
    if "tests" in parts or "test" in parts:
        return True
    name = parts[-1]
    return name.startswith("test_") and name.endswith(".py") or name.endswith("_test.py")


def _without_env_assignments(tokens: list[str]) -> list[str]:
    """Drop the leading `NAME=value` words of a shell command."""
    start = 0
    while start < len(tokens) and re.match(r"[A-Za-z_]\w*=", tokens[start]):
        start += 1
    return tokens[start:]


def _is_test_runner_invocation(tokens: list[str]) -> bool:
    tokens = _without_env_assignments(tokens)
    if not tokens:
        return False
    cmd = tokens[0].rsplit("/", 1)[-1].lower()
    if cmd in ("pytest", "py.test"):
        return True
    if cmd in ("python", "python3") and len(tokens) >= 3 and tokens[1] == "-m":
        return tokens[2] in ("pytest", "unittest")
    return False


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


# The verifier checks scope with the same functions (it once had its own copy, and the two
# disagreed: this one stripped every leading dot, so a scope of `github/` let `.github/` through).
_normalize_rel_posix = normalize_rel_posix
_is_path_permitted = is_path_permitted


class Toolbox:
    def __init__(
        self,
        workspace: Path,
        *,
        protect_tests: bool = True,
        allow_new_tests: bool = False,
        cmd_timeout_s: int = 120,
        cmd_max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
        use_os_sandbox: bool = True,
        require_os_sandbox: bool = False,
        permitted_files: Sequence[str] | None = None,
        read_only: bool = False,
        question_runs_tests: bool = True,
        restrictions: Any = None,
    ):
        self.root = Path(workspace).resolve()
        # An operator-activated restrictions profile (HORUS-CFG-004). None: read the settings at each
        # call, so a profile turned on mid-run applies at once. It only ever takes permissions away.
        self._restrictions = restrictions
        # The operator's own words can make a request read-only; nothing can make it less so.
        self.read_only = bool(read_only)
        self.question_runs_tests = bool(question_runs_tests)  # read-only only: may a test run help?
        # repo-relative path -> sha256 of the bytes as the model last read them or HORUS last wrote them.
        # A write to a file that has changed since then would overwrite an edit made outside this session.
        self._seen: dict[str, str] = {}
        self._guard = SafePathGuard(self.root)
        self.protect_tests = protect_tests
        self.allow_new_tests = allow_new_tests
        self.cmd_timeout_s = cmd_timeout_s
        self.cmd_max_output_bytes = int(cmd_max_output_bytes)
        self.use_os_sandbox = bool(use_os_sandbox)
        self.require_os_sandbox = bool(require_os_sandbox)
        self.permitted_files: tuple[str, ...] = tuple(
            str(p).strip() for p in (permitted_files or ()) if str(p).strip()
        )
        self.last_sandbox_mode = "uninitialized"
        self._extra_schemas: list[dict[str, Any]] = []
        self._governed_handlers: set[str] = set()
        self._extra_handlers: dict[str, Callable[[dict[str, Any]], str]] = {}
        # The test files that existed before the first change, which the worker may not modify. Listed
        # on first need (see _initial_test_files), not here: in a home folder this walk alone took
        # half a minute, and a session that only reads, plans or chats never needs it.
        self._initial_tests: set[Path] | None = None
        # Pre-resolve the interpreter once, deterministically, instead of retrying a
        # side-effectful command after a 127 (SYS: resolve executables before execution).
        self._python_exe = shutil.which("python3") or shutil.which("python") or "python3"
        # S11 mission enforcement: when HORUS_MISSION_ID + HORUS_MISSION_DB are set,
        # every mutating tool call passes the mission authorization boundary.
        from horus.missions.enforcement import mission_binding

        self._mission_id, self._mission_db = mission_binding()
        self._mission_store = None

    def _enforce_mission(self, op: str, *, detail: dict[str, Any]) -> Any:
        """Check the current grant and retain the exact request for post-effect recording."""
        from horus.missions.capabilities import ActionResult
        from horus.missions.enforcement import MissionBoundary, MissionDenied

        self._pending_mission_request = None
        try:
            current = MissionBoundary.from_env()
            if (self._mission_id, self._mission_db) != (
                (current.mission_id, current.mission_db) if current else (None, None)
            ):
                raise ToolError_("mission binding changed: start a fresh toolbox")
            if current is None:
                return None
            if self._mission_store is None:
                self._mission_store = current
            outcome = self._mission_store.enforce(op, detail)
        except MissionDenied as exc:
            raise ToolError_(f"mission boundary denied op {op!r}: {exc}") from exc
        if isinstance(outcome, ActionResult):
            return outcome
        self._pending_mission_request = outcome
        return None

    def _record_mission(self) -> None:
        req = self._pending_mission_request
        self._pending_mission_request = None
        if req is not None:
            self._mission_store.record_authorized(req)

    @staticmethod
    def _replay_text(result: Any) -> str:
        recorded = getattr(result, "recorded_result", None) or {}
        return json.dumps(recorded, sort_keys=True)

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
        except OSError as exc:
            if isinstance(exc, FileNotFoundError):
                raise ToolError_(f"not found: {rel!r}") from exc
            raise ToolError_(str(exc)) from exc

    def _initial_test_files(self) -> set[Path]:
        """The test files that existed before this toolbox changed anything, listed once.

        Every tool that can change a file reaches this before it changes anything (write_file and
        the staged edits through _protected, run_command at its start, an added tool in dispatch),
        so the list is the one a walk at construction would have made.
        """
        if self._initial_tests is None:
            from horus.repository import DEFAULT_SKIP_DIRS, walk_repository

            try:
                for _found in WorkspaceScan(self.root).files(skip_dirs=DEFAULT_SKIP_DIRS):
                    pass
            except ScanError as exc:
                raise ToolError_(f"cannot establish test protections: {exc}") from exc
            result = walk_repository(self.root)
            if result.coverage.truncated:
                raise ToolError_(
                    "cannot establish complete test protection; mutation refused: " + result.notice()
                )
            self._initial_tests = {
                file.path.resolve()
                for file in result.files
                if _is_test_path(file.relative_path)
            }
        return self._initial_tests

    def _protected(self, rel: str, *, allow_create_new: bool = False, from_shell: bool = False) -> None:
        p = self._resolve(rel, allow_nonexistent=True)
        from horus.devlog import protected_log

        if protected_log(p):
            raise ToolError_("saved conversation is read-only evidence")
        rel_posix = p.relative_to(self.root).as_posix()
        if not self.protect_tests:
            return
        if p in self._initial_test_files():
            raise ToolError_(f"modifying test files is not allowed: {rel!r}")
        if _is_test_path(rel_posix):
            if from_shell or (not allow_create_new and isinstance(self.allow_new_tests, bool) and not self.allow_new_tests):
                raise ToolError_(f"modifying test files is not allowed: {rel!r}")
            if isinstance(self.allow_new_tests, bool):
                if self.allow_new_tests:
                    return
                raise ToolError_(f"modifying test files is not allowed: {rel!r}")
            allowed = {
                str(x).strip().replace("\\", "/").lstrip("./")
                for x in self.allow_new_tests
                if str(x).strip()
            }
            if rel_posix in allowed:
                return
            raise ToolError_(
                f"creating test file {rel_posix!r} not in allowlisted new tests: {sorted(allowed)}"
            )

    def remember(self, *paths: str | Path) -> None:
        """Record files as the model now knows them: after it read them, or after HORUS wrote them."""
        for raw in paths:
            p = Path(raw) if Path(raw).is_absolute() else self.root / str(raw)
            try:
                key = p.resolve().relative_to(self.root).as_posix()
            except (OSError, ValueError):
                continue  # outside the repository: never written by the toolbox
            from horus.engine.recovery import FileStateChangedError, capture_file_entry

            try:
                entry = capture_file_entry(p, key)
                if entry.exists and entry.sha256 is not None:
                    self._seen[key] = entry.sha256
                else:
                    self._seen.pop(key, None)  # gone: nothing left to protect
            except FileStateChangedError as exc:
                raise ToolError_(f"refused: {key!r} changed while being read; read it again") from exc
            except OSError:
                self._seen.pop(key, None)  # gone: nothing left to protect

    def _refuse_if_changed_outside(self, rel: str) -> None:
        try:
            p = self._resolve(rel, allow_nonexistent=True)
            key = p.relative_to(self.root).as_posix()
        except (ToolError_, ValueError):
            return  # the path checks that follow give the real refusal
        seen = self._seen.get(key)
        if seen is None:
            return
        from horus.engine.recovery import FileStateChangedError, capture_file_entry

        try:
            entry = capture_file_entry(p, key)
            now: str | None = entry.sha256 if entry.exists else None
        except FileStateChangedError as exc:
            raise ToolError_(f"refused: {key!r} changed while being validated; read it again") from exc
        except OSError:
            now = None
        if now != seen:
            what = "was deleted" if now is None else "changed"
            raise ToolError_(
                f"refused: {key!r} {what} since you last read it (an edit made outside this session). "
                "Nothing was written. Read it again and make the change against the current text."
            )

    @property
    def restrictions(self) -> Any:
        if self._restrictions is not None:
            return self._restrictions
        from horus.configuration.enforcement import active_restrictions

        return active_restrictions()

    @property
    def governed(self) -> bool:
        from horus.missions.enforcement import mission_binding

        return bool(self._mission_id or self._mission_db or self.restrictions.active or any(mission_binding()))

    def _refuse_if_restricted(self, tool: str, rel: str | None = None, *, command: str | None = None,
                              restrictions: Any = None) -> None:
        """Refuse what the restrictions profile forbids; a link is judged by the file it reaches too."""
        restrictions = restrictions if restrictions is not None else self.restrictions
        if not restrictions.active:
            return
        target: Path | None = None
        paths: list[str | None] = [None]
        if rel is not None:
            paths = [self.canonicalize_path(rel)]
            try:
                target = self._resolve(rel, allow_nonexistent=True)
                reached = target.relative_to(self.root).as_posix()
            except (ToolError_, ValueError):
                reached = None
            if reached and reached not in paths:
                paths.append(reached)
        done = "run" if command is not None else ("read" if tool == "read_file" else "written")
        for path in paths:
            refusal = restrictions.refusal(tool=tool, path=path, command=command)
            if refusal:
                raise ToolError_(f"{refusal}. Nothing was {done}.")
        if target is not None and tool != "bash":  # a command sees the sandbox's own masks
            from horus.configuration.enforcement import linked_file_refusal

            refusal = linked_file_refusal(self.root, target, restrictions, tool=tool)
            if refusal:
                raise ToolError_(f"{refusal}. Nothing was {done}.")

    def _check_permitted(self, rel: str, *, tool: str = "edit") -> None:
        """Every tool that writes a file calls this first."""
        from horus.missions.enforcement import mission_binding

        if (self._mission_id, self._mission_db) != mission_binding():
            raise ToolError_("mission binding changed: start a fresh toolbox")
        if self.read_only:
            raise ToolError_(f"{READ_ONLY_REFUSAL} Nothing was written to {rel!r}.")
        self._refuse_if_changed_outside(rel)
        try:
            creates = not self._resolve(rel, allow_nonexistent=True).exists()
        except ToolError_:
            creates = False  # the path checks below give the real refusal
        # Creating a file is the profile's write_file, whichever HORUS tool does it.
        self._refuse_if_restricted("write_file" if creates else tool, rel)
        p = self._resolve(rel, allow_nonexistent=True)
        if self.governed:
            from horus.configuration.enforcement import control_file_refusal

            refusal = control_file_refusal(self.root, p, self.restrictions)
            if refusal:
                raise ToolError_(f"{refusal}. Nothing was written.")
        if not self.permitted_files:
            return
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
        env.update(SOURCE_ONLY_PYTHON_ENV)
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

    def list_files(self, pattern: str = "", *, limits: TraversalLimits | None = None) -> str:
        from .repomap import scan_repo_files

        result = scan_repo_files(self.root, limits=limits)
        files = [file.relative_path for file in result.files]
        if pattern:
            rx = re.compile(pattern)
            files = [file for file in files if rx.search(file)]
        omitted = max(0, len(files) - 500)
        if omitted:
            result.coverage.mark("output_files", omitted)
        lines = files[:500]
        notice = result.notice()
        if notice:
            lines.append(notice)
        return "\n".join(lines) or "(no files)"

    def read_file(self, path: str, offset: int = 0, limit: int = 400) -> str:
        self._refuse_if_restricted("read_file", path)
        p = self._resolve(path, allow_nonexistent=False)
        if not p.is_file():
            raise ToolError_(f"not a file: {path!r}")
        try:
            res = read_lines_safe(p, start_line=max(1, offset + 1), limit=max(1, limit), max_bytes=262_144)
        except OSError as exc:
            raise ToolError_(str(exc)) from exc
        total_desc = str(res.total_lines) if res.total_lines is not None else "truncated"
        end_line = offset + len(res.lines)
        start_disp = offset + 1 if res.lines else offset
        header = f"{path} [{total_desc} lines total, showing {start_disp}-{end_line}]"
        self.remember(p)
        return header + "\n" + "\n".join(res.lines)

    def grep(self, pattern: str, path: str = ".", *, limits: TraversalLimits | None = None) -> str:
        if str(path).strip() in {"", ".*", "*", "**", "**/*", "./*", "./**"}:
            path = "."  # local models often put a pattern where the folder belongs: search everywhere
        try:
            rx = re.compile(pattern)
        except re.error as exc:
            raise ToolError_(f"invalid regex {pattern!r}: {exc}") from exc
        restrictions = self.restrictions
        self._refuse_if_restricted("read_file", None if path in ("", ".") else path, restrictions=restrictions)
        base = self._resolve(path, allow_nonexistent=False)
        if restrictions.active and base.is_dir() and base != self.root:
            # "**/private/**" protects the folder itself: searching it is refused, not "no matches".
            self._refuse_if_restricted("read_file", base.relative_to(self.root).as_posix() + "/",
                                       restrictions=restrictions)
        from .repomap import scan_repo_files

        result = scan_repo_files(self.root, limits=limits)
        if base.is_file():
            relative = base.relative_to(self.root).as_posix()
            try:
                size = base.stat().st_size
            except OSError as exc:
                raise ToolError_(str(exc)) from exc
            candidates = [RepositoryFile(relative, base, size)]
        else:
            candidates = [
                file for file in result.files
                if file.path == base or base in file.path.parents
            ]

        def search(files: list[RepositoryFile], hit_limit: int) -> tuple[list[str], bool]:
            hits: list[str] = []
            for file in files:
                if is_forbidden_secret_name(file.path.name):
                    continue
                if restrictions.active and restrictions.refusal(
                    tool="read_file", path=file.relative_path
                ):
                    continue
                suffix = file.path.suffix
                if suffix not in {".py", ".js", ".ts", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".sh", ".rs", ".go", ""} and suffix:
                    continue
                text = result.read_text(file)
                if text is None:
                    continue
                for line_number, line in enumerate(text.splitlines(), 1):
                    if rx.search(line):
                        hits.append(f"{file.relative_path}:{line_number}: {line.strip()[:200]}")
                        if len(hits) >= hit_limit:
                            return hits, True
            return hits, False

        def finish(text: str) -> str:
            notice = result.notice()
            return text + ("\n" + notice if notice else "")

        hits, hit_cap = search(candidates, 100)
        if hit_cap:
            result.coverage.mark("grep_hits")
        if hits:
            return finish("\n".join(hits) + ("\n...(truncated)" if hit_cap else ""))
        if base == self.root:
            return finish("(no matches)")
        # Search elsewhere with the same bounded scan and content cache.
        other_hits, other_cap = search(result.files, 5)
        if other_cap:
            result.coverage.mark("grep_hits")
        where = list(dict.fromkeys(
            match.split(":", 1)[0] for match in other_hits if ":" in match
        ))[:5]
        scope = base.relative_to(self.root).as_posix()
        if not where:
            return finish(f"(no matches in {scope}, nor anywhere else in the repository)")
        return finish(f"(no matches in {scope}; elsewhere in the repository: {', '.join(where)})")

    def _checked_python(self, path: str, p: Path, old: str, new: str) -> None:
        """Refuse a change that breaks a Python file which parsed before."""
        if p.suffix != ".py" or _python_syntax_error(p, old) is not None:
            return
        exc = _python_syntax_error(p, new)
        if exc is not None:
            raise ToolError_(
                f"refused edit to {path!r}: would introduce Python {type(exc).__name__} "
                f"at line {exc.lineno}: {exc.msg}. Re-read file and fix indentation/syntax."
            ) from exc

    @staticmethod
    def _refuse_placeholders(path: str, text: str) -> None:
        """Refuse shorthand such as `# ... rest of the code` that would replace real code."""
        placeholders = detect_omission_placeholders(text)
        if placeholders:
            raise ToolError_(
                f"refused edit to {path!r}: omission placeholder detected ({placeholders[0]!r}); "
                "provide complete code instead of shorthand stubs."
            )

    @staticmethod
    def _refuse_noop(path: str) -> None:
        raise ToolError_(
            f"no-op edit for {path!r}: search and replace produced identical file contents; "
            "change the replacement block so it actually modifies the code."
        )

    def _edit_target(self, path: str, *, create: bool) -> Path:
        self._protected(path, allow_create_new=create)
        self._check_permitted(path, tool="write_file" if create else "edit")
        return self._resolve(path, allow_nonexistent=True)

    def stage_edit(self, tx: EditTransaction, path: str, search: str, replace: str) -> str:
        """Validate one SEARCH/REPLACE and stage it in `tx`; nothing is written until `tx` commits."""
        p = self._edit_target(path, create=not search.strip())
        old = tx.read(p)
        content = old or ""
        if old is not None:
            if not search.strip():
                raise ToolError_(
                    f"refused edit to {path!r}: empty SEARCH cannot overwrite an existing file; "
                    "the replacement is likely truncated. Provide exact SEARCH text from the file, "
                    "or use write_file(..., overwrite=True) for explicit whole-file replacement."
                )
            self._refuse_placeholders(path, replace)
        search, replace = normalize_edit_strings(search, replace)
        try:
            new_content = apply_edit_to_content(content, search, replace)
        except AmbiguousEditError as exc:
            raise ToolError_(f"edit failed for {path!r}: {exc}") from exc
        except ValueError as exc:
            hint = build_edit_miss_hint(content, search, replace)
            raise ToolError_(
                f"edit failed for {path!r}: {exc}. Re-read the file with read_file and copy the "
                f"exact text into SEARCH.{hint}"
            ) from exc
        if old is not None and content.strip() and not new_content.strip():
            raise ToolError_(
                f"refused edit to {path!r}: apply_edit cannot erase all content of a non-empty file. "
                "Keep the remaining lines or use write_file(..., content='', overwrite=True) if explicit erasure is intended."
            )
        if old is not None and new_content == content:
            self._refuse_noop(path)
        try:
            self._checked_python(path, p, content, new_content)
        except ToolError_:
            realigned = self._realigned_edit(p, content, search, replace)
            if realigned is None:
                raise
            new_content = realigned
        tx.write(p, new_content)
        note = _python_syntax_note(p, new_content)
        return f"applied edit to {path} ({len(content)} -> {len(new_content)} chars){note}"

    @staticmethod
    def _realigned_edit(p: Path, content: str, search: str, replace: str) -> str | None:
        """Retry with REPLACE shifted to SEARCH's indent; None when that does not parse either."""
        margins = [len(line) - len(line.lstrip()) for line in search.splitlines() if line.strip()]
        if not margins or not replace.strip():
            return None
        aligned = textwrap.indent(textwrap.dedent(replace), " " * min(margins))
        try:
            candidate = apply_edit_to_content(content, search, aligned)
        except ValueError:
            return None
        return candidate if _python_syntax_error(p, candidate) is None else None

    def stage_udiff(self, tx: EditTransaction, path: str, hunk: list[str]) -> str:
        """Validate one unified-diff hunk and stage it in `tx`."""
        p = self._edit_target(path, create=True)
        old = tx.read(p)
        try:
            new = apply_unified_diff_to_content(old, hunk)
        except ValueError as exc:
            raise ToolError_(f"diff failed for {path!r}: {exc}") from exc
        self._checked_python(path, p, old or "", new)
        if old is not None:
            self._refuse_placeholders(path, "".join(line[1:] for line in hunk if line.startswith("+")))
            if new == old:
                self._refuse_noop(path)
        tx.write(p, new)
        return f"applied diff to {path} ({len(old or '')} -> {len(new)} chars)"

    def stage_patch(self, tx: EditTransaction, action: PatchAction) -> str:
        """Validate one `*** Begin Patch` file action and stage it in `tx`."""
        path = action.path
        p = self._edit_target(path, create=action.type is ActionType.ADD)
        old = tx.read(p)
        if action.type is ActionType.ADD:
            if old is not None:
                raise ToolError_(f"patch failed for {path!r}: the file to add already exists")
            new = action.new_content or ""
            self._checked_python(path, p, "", new)
            tx.write(p, new)
            return f"added {path} ({len(new)} chars)"
        if old is None:
            raise ToolError_(f"patch failed for {path!r}: file not found")
        if action.type is ActionType.DELETE:
            tx.delete(p)
            return f"deleted {path}"
        try:
            new = apply_update_action(old, action)
        except ValueError as exc:
            raise ToolError_(f"patch failed for {path!r}: {exc}") from exc
        self._checked_python(path, p, old, new)
        self._refuse_placeholders(path, "\n".join(line for chunk in action.chunks for line in chunk.ins_lines))
        if not action.move_path:
            if new == old:
                self._refuse_noop(path)
            tx.write(p, new)
            return f"patched {path} ({len(old)} -> {len(new)} chars)"
        dest = self._edit_target(action.move_path, create=True)
        if tx.read(dest) is not None:
            raise ToolError_(f"patch failed for {path!r}: {action.move_path!r} already exists")
        tx.write(dest, new)
        tx.delete(p)
        return f"patched and moved {path} to {action.move_path} ({len(old)} -> {len(new)} chars)"

    def apply_edit(self, path: str, search: str, replace: str) -> str:
        # Commit authorizes the complete, rendered batch immediately before writing.
        try:
            tx = EditTransaction(self.root)
            message = self.stage_edit(tx, path, search, replace)
            changed = tx.commit()
            self.remember(*changed)
        except TransactionError as exc:
            raise ToolError_(f"edit failed for {path!r}: {exc}") from exc
        return message if changed or not self.governed else "unchanged: no new bytes written"

    def write_file(self, path: str, content: str, overwrite: bool = False) -> str:
        self._protected(path, allow_create_new=not overwrite)
        self._check_permitted(path, tool="write_file")
        replay = self._enforce_mission(
            "edit", detail={"path": path, "content": content, "overwrite": overwrite}
        )
        if replay is not None:
            return self._replay_text(replay)
        p = self._resolve(path, allow_nonexistent=True)
        old = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        if old is not None:
            self._refuse_placeholders(path, content)
        if old is not None and not overwrite:
            _refuse_truncating_overwrite(path, old, content)
        error = _python_syntax_error(p, content)
        if error is not None and (old is None or _python_syntax_error(p, old) is None):
            raise ToolError_(
                f"refused write to {path!r}: content has Python {type(error).__name__} at line "
                f"{error.lineno}: {error.msg}. Nothing was written. Fix the syntax and send the file again."
            )
        _atomic_write(p, content)
        self.remember(p)
        self._record_mission()
        note = _python_syntax_note(p, content)
        return f"wrote {path} ({len(content)} chars){note}"

    def _workspace_state(self) -> str | None:
        """Under a mission, the project's content: a command repeated after an edit is a new action.

        On unchanged files the repeat stays a replay. None (keep the plain key) when it cannot be read whole.
        """
        if not self._mission_id:
            return None
        scan = WorkspaceScan(self.root)
        digest = hashlib.sha256()
        try:
            for path in scan.files(project=True):
                if self._mission_db and str(path).startswith(str(Path(self._mission_db).resolve())):
                    continue  # the mission's own record changes with every action
                name = path.relative_to(self.root).as_posix()
                digest.update(f"{name}\0{hashlib.sha256(scan.read(path)).hexdigest()}\n".encode())
        except ScanError:
            return None
        return digest.hexdigest()

    def _authorize_command(self, command: str, *, check: bool = False, run: str | None = None) -> None:
        self._refuse_if_restricted("bash", command=command)
        try:
            is_test = check or _is_test_runner_invocation(shlex.split(command))
        except ValueError:
            is_test = False
        detail = {"command": command}
        if run is not None:
            detail["run"] = run
        elif state := self._workspace_state():
            detail["workspace_sha256"] = state
        replay = self._enforce_mission("test" if is_test else "build", detail=detail)
        if replay is not None:
            raise _CommandReplay(self._replay_text(replay))

    def _run_shell_bounded(self, command: str, env: dict[str, str], *, require_sandbox: bool = False) -> tuple[int, str]:
        # Both structured test inspection and ordinary commands arrive here.
        require_sandbox = self.require_os_sandbox or require_sandbox or self.governed
        if require_sandbox and not self.use_os_sandbox:
            raise ToolError_("refused [CONTAINMENT_REQUIRED]: OS sandbox disabled")
        self._authorize_command(command)
        if self.use_os_sandbox:
            ro_subs: list[Path] = []
            if self.protect_tests:
                ro_subs.extend(sorted(self._initial_test_files()))
            git_dir = self.root / ".git"
            if git_dir.exists():
                ro_subs.append(git_dir)
            try:
                rc, stdout, stderr, meta = run_in_os_sandbox(
                    command,
                    self.root,
                    shell=True,
                    timeout_s=self.cmd_timeout_s,
                    env=env,
                    max_output_bytes=self.cmd_max_output_bytes,
                    allow_network=False,
                    ro_subpaths=ro_subs,
                    require_os_sandbox=require_sandbox,
                    # In a question: read-only mount wherever the sandbox exists; a test run needs it
                    # (no bwrap on Termux: `ls` or `git status` still run, a test run is refused).
                    workspace_read_only=self.governed or (self.read_only and (
                        not command_reads_only(command) or bool(probe_bwrap_sandbox().get("available"))
                    )),
                )
            except SandboxUnavailableError as exc:
                raise ToolError_(str(exc)) from exc
            self._record_mission()
            self.last_sandbox_mode = str(meta.get("sandbox_mode") or "unknown")
            if meta.get("timed_out"):
                raise ToolError_(f"command timed out after {self.cmd_timeout_s}s: {command!r}")
            if meta.get("output_truncated"):
                raise ToolError_(
                    f"command output exceeded {self.cmd_max_output_bytes} bytes; "
                    f"output was truncated and is not verification evidence: {command!r}"
                )
            if meta.get("pipe_cleanup_incomplete") or meta.get("process_cleanup_incomplete"):
                raise ToolError_(f"command process cleanup was incomplete; result is not evidence: {command!r}")
            return rc, ((stdout or "") + (stderr or "")).strip()

        self.last_sandbox_mode = "unsandboxed_disabled"
        rc, stdout, stderr, meta = run_process_bounded(
            command,
            self.root,
            shell=True,
            timeout_s=self.cmd_timeout_s,
            env=env,
            max_output_bytes=self.cmd_max_output_bytes,
        )
        if meta.get("timed_out"):
            raise ToolError_(f"command timed out after {self.cmd_timeout_s}s: {command!r}")
        if meta.get("output_truncated"):
            raise ToolError_(
                f"command output exceeded {self.cmd_max_output_bytes} bytes; "
                f"output was truncated and is not verification evidence: {command!r}"
            )
        if meta.get("pipe_cleanup_incomplete") or meta.get("process_cleanup_incomplete"):
            raise ToolError_(f"command process cleanup was incomplete; result is not evidence: {command!r}")
        return rc, (stdout + stderr).strip()

    def _refuse_if_command_writes(self, command: str) -> None:
        """Read-only requests run only commands that read: listing, searching, git inspection, tests."""
        if _SUBSTITUTION_RE.search(command):
            raise ToolError_(f"{READ_ONLY_REFUSAL} Command substitution can run anything; run the inner command by itself.")
        if ">" in _HARMLESS_REDIRECT_RE.sub("", command):
            raise ToolError_(f"{READ_ONLY_REFUSAL} The command sends output to a file.")
        for r_match in _REDIRECT_RE.finditer(command):
            if r_match.group(2) != "/dev/null":
                raise ToolError_(f"{READ_ONLY_REFUSAL} The command writes to {r_match.group(2)!r}.")
        for seg in _split_shell_segments(command):
            try:
                tokens = shlex.split(seg)
            except ValueError:
                tokens = seg.split()
            if tokens and not (is_read_only_command(tokens) or _is_test_runner_invocation(tokens)):
                raise ToolError_(f"{READ_ONLY_REFUSAL} {seg.strip()!r} may change files.")

    def run_command(self, command: str) -> str:
        try:
            rc, out = self.run_command_result(command)
        except _CommandReplay as replay:
            return str(replay)
        return f"exit={rc}\n{out[-4000:]}"

    def run_command_result(self, command: str) -> tuple[int, str]:
        """Shared execution path for model tools and approved operator commands."""
        if self.protect_tests and not self.read_only:
            self._initial_test_files()  # before the command can create or change a test file
        if self.read_only:
            self._refuse_if_command_writes(command)
            # A test run in a question is arbitrary code: it runs only in the OS sandbox, with the
            # repository mounted read-only (seen live: a question ran the whole test suite).
            if not command_reads_only(command) and not self.question_runs_tests:
                raise ToolError_(f"{READ_ONLY_REFUSAL} This question is not about tests or a failure, so "
                                 "running them will not answer it.")
            if not command_reads_only(command) and not self.use_os_sandbox:
                raise ToolError_(f"{READ_ONLY_REFUSAL} Running tests in a question needs the OS sandbox, which "
                                 "keeps the files unchanged; it is off here.")
        restrictions = self.restrictions
        if restrictions.active:
            self._refuse_if_restricted("bash", command=command, restrictions=restrictions)
            # A restricted command runs only inside the OS sandbox: never a fallback to the host.
            refusal = restrictions.refusal(tool="bash", containment=self.use_os_sandbox)
            if refusal:
                raise ToolError_(f"{refusal}. Nothing was run.")
        for pat in DANGEROUS_PATTERNS:
            if re.search(pat, command):
                raise ToolError_(f"command rejected by safety denylist: {command!r}")
        for r_match in _REDIRECT_RE.finditer(command):
            redir_target = r_match.group(2)
            if is_forbidden_secret_name(redir_target):
                raise ToolError_(f"command rejected by Vibe path policy (forbidden secret path): {redir_target!r}")
            self._protected(redir_target, allow_create_new=False, from_shell=True)
            self._resolve(redir_target, allow_nonexistent=True)

        cwd = self.root
        for seg_str in _split_shell_segments(command):
            # Catch attached redirects and quoted paths with spaces before starting the shell.
            if ">" in seg_str:
                lexer = shlex.shlex(seg_str, posix=True, punctuation_chars="><;|&")
                lexer.whitespace_split = True
                lexer.commenters = ""
                try:
                    for token in lexer:
                        if token in (">", ">>", ">|", "&>", "&>>"):
                            target = next(lexer, "")
                            if target and target != "/dev/null":
                                self._protected(str(cwd / target), from_shell=True)
                except ValueError as exc:
                    raise ToolError_("invalid command quoting") from exc
            try:
                tokens = shlex.split(seg_str)
            except ValueError:
                tokens = seg_str.split()
            if not tokens:
                continue
            policy = analyze_shell_command_policy(tokens)
            if policy.requires_approval:
                raise ToolError_(f"command rejected by Vibe option policy (side-effecting flag): {seg_str!r}")
            if git_repository_requires_approval(tokens, cwd=self.root):
                raise ToolError_(f"command rejected by Vibe git config policy: {seg_str!r}")
            argv = _without_env_assignments(tokens)
            cmd_name = argv[0].rsplit("/", 1)[-1].lower() if argv else ""
            if cmd_name in ("python", "python3") and len(argv) >= 3 and argv[1] == "-c":
                inline_src = argv[2]
                if not is_read_only_python(inline_src) and (
                    re.search(r"\btests/|test_[A-Za-z0-9_]+\.py\b", inline_src) is not None
                    or re.search(r"(?<![A-Za-z0-9_])\.env(?![A-Za-z0-9_])", inline_src) is not None
                ):
                    raise ToolError_(f"command rejected by Vibe python read-only guard: {seg_str!r}")
            ro_cmd = is_read_only_command(tokens)
            test_runner = _is_test_runner_invocation(tokens)
            for cand_path in path_candidates(tokens, inspect_positional_paths=True):
                if is_forbidden_secret_name(cand_path):
                    raise ToolError_(f"command rejected by Vibe path policy (forbidden secret path): {cand_path!r}")
                if restrictions.active and not cand_path.startswith("-"):
                    self._refuse_if_restricted("bash", cand_path, command=command, restrictions=restrictions)
                if cand_path in {".", ".."} or cand_path.startswith("-"):
                    continue
                if not ro_cmd and not test_runner and cmd_name != "cd":
                    self._protected(cand_path, allow_create_new=False, from_shell=True)
                    if cwd != self.root:
                        self._protected(str(cwd / cand_path), from_shell=True)
                if "/" in cand_path or Path(cand_path).is_absolute():
                    self._resolve(cand_path, allow_nonexistent=True)
            if cmd_name == "cd" and len(argv) >= 2:
                dest = cwd / argv[-1]
                if dest.is_dir():
                    cwd = self._resolve(str(dest), allow_nonexistent=False)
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
        return self._run_shell_bounded(resolved_cmd, env, require_sandbox=restrictions.active)

    def run_verification_argv(
        self, argv: list[str], *, timeout_s: float, env: dict[str, str] | None = None,
    ) -> tuple[int, str, str, dict[str, Any]]:
        """Trusted runner argv still needs the same policy, grant and containment."""
        if not self.use_os_sandbox:
            raise ToolError_("refused [CONTAINMENT_REQUIRED]: verification needs the OS sandbox")
        # Authorized afresh every time. The workspace is mounted read-only with no network, so there is
        # no effect to protect from a repeat, and a recorded DONE says nothing about the files as they
        # are now: without this a mission could never check its work again after its first test run.
        self._authorize_command(shlex.join(argv), run=uuid.uuid4().hex)
        result = run_in_os_sandbox(
            argv, self.root, shell=False, timeout_s=timeout_s, env=env or self._sanitized_env(),
            max_output_bytes=self.cmd_max_output_bytes, allow_network=False,
            require_os_sandbox=True, workspace_read_only=True,
        )
        self._record_mission()
        return result

    def run_check(self, command: str, timeout_s: int) -> tuple[int, str]:
        """Run an engine-built behaviour check. Unlike run_command it never falls back to the host."""
        for pat in DANGEROUS_PATTERNS:
            if re.search(pat, command):
                raise ToolError_("check rejected by safety denylist")
        self._authorize_command(command, check=True)
        try:
            rc, stdout, stderr, meta = run_in_os_sandbox(
                command,
                self.root,
                shell=True,
                timeout_s=timeout_s,
                env=self._sanitized_env(),
                max_output_bytes=self.cmd_max_output_bytes,
                allow_network=False,
                require_os_sandbox=True,
                workspace_read_only=self.read_only or self.governed,
            )
        except SandboxUnavailableError as exc:
            raise ToolError_(str(exc)) from exc
        self._record_mission()
        self.last_sandbox_mode = str(meta.get("sandbox_mode") or "unknown")
        if meta.get("timed_out"):
            raise ToolError_(f"check timed out after {timeout_s}s: the code under test may never finish for one of these cases")
        if meta.get("output_truncated"):
            raise ToolError_(
                f"check output exceeded {self.cmd_max_output_bytes} bytes; "
                "truncated output is not behavioral evidence"
            )
        if meta.get("pipe_cleanup_incomplete") or meta.get("process_cleanup_incomplete"):
            raise ToolError_("check process cleanup was incomplete; the result is not behavioral evidence")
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
        self._governed_handlers.discard(clean_name)

    def _register_governed_tool(self, schema: dict[str, Any], handler: Callable[[dict[str, Any]], str]) -> None:
        """Reserved for native handlers that route effects through this toolbox."""
        self.register_tool(schema, handler)
        self._governed_handlers.add(schema["function"]["name"].strip())

    # --- schema + dispatch ---

    def schemas(self) -> list[dict[str, Any]]:
        all_schemas: list[dict[str, Any]] = [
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
                        "Run a read-only inspection shell command in the repo (writes and destructive commands are rejected)."
                        if self.read_only
                        else "Run a shell command in the repo (e.g. 'python -m pytest tests -q'). "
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
        if self.read_only:
            return [
                s
                for s in all_schemas
                if ((s.get("function") or {}).get("name") not in _READ_ONLY_FORBIDDEN_TOOLS)
            ]
        return all_schemas

    def dispatch(self, name: str, arguments: dict[str, Any]) -> str:
        fn: Callable[..., str]
        if self.read_only and name in _READ_ONLY_FORBIDDEN_TOOLS:
            raise ToolError_(f"{READ_ONLY_REFUSAL} Tool {name!r} is not permitted in read-only mode.")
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
            if self.governed and name not in self._governed_handlers:
                raise ToolError_(f"refused: {name!r} is not a governed native tool")
            if self.protect_tests and not self.read_only:
                self._initial_test_files()  # an added tool may change files: list the tests first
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
