# SPDX-License-Identifier: Apache-2.0
"""Shared bounded repository traversal with explicit coverage accounting.

The walker is deliberately low-level so engine and quality packages can share it
without import cycles. Limits are conservative: selected byte budgets bound later
reads, and TraversalResult accounts actual reads again when content is requested.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
import fnmatch
import os
from pathlib import Path
import subprocess
import time
from typing import Callable, Iterator

from horus.security import is_forbidden_secret_name, normalize_rel_posix

DEFAULT_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules", "__pycache__",
    ".tox", ".nox", ".mypy_cache", ".pytest_cache", ".ruff_cache", ".cache",
    ".gradle", ".npm", ".yarn", ".next", ".nuxt", ".output", ".turbo",
    ".parcel-cache", ".terraform", ".serverless", ".horus", ".ssh", ".gnupg",
    "dist", "build", "out", "target", "vendor", "site-packages", "coverage",
    ".idea", ".vscode",
})
GENERATED_SUFFIXES = frozenset({
    ".pyc", ".pyo", ".class", ".o", ".obj", ".so", ".dll", ".dylib", ".exe",
    ".tsbuildinfo", ".min.js", ".min.css", ".map",
})
_READ_CHUNK_BYTES = 64 * 1024
_IGNORE_FILE_MAX_BYTES = 64 * 1024


@dataclass(frozen=True)
class TraversalLimits:
    max_depth: int = 12
    max_files: int = 20_000
    max_directories: int = 5_000
    max_bytes: int = 32 * 1024 * 1024
    max_seconds: float = 10.0
    max_context_tokens: int = 25_000
    max_file_bytes: int | None = None
    follow_symlinks: bool = False
    respect_gitignore: bool = True

    def __post_init__(self) -> None:
        for name in ("max_depth", "max_files", "max_directories", "max_bytes", "max_context_tokens"):
            if int(getattr(self, name)) < 0:
                raise ValueError(f"{name} must be non-negative")
        if self.max_seconds < 0:
            raise ValueError("max_seconds must be non-negative")
        if self.max_file_bytes is not None and self.max_file_bytes < 0:
            raise ValueError("max_file_bytes must be non-negative or None")

    def with_overrides(self, **changes: object) -> "TraversalLimits":
        return replace(self, **changes)


@dataclass
class Coverage:
    directories_visited: int = 0
    files_visited: int = 0
    files_included: int = 0
    bytes_selected: int = 0
    bytes_read: int = 0
    context_chars: int = 0
    context_tokens: int = 0
    ignored_files: int = 0
    ignored_directories: int = 0
    generated_skipped: int = 0
    symlinks_skipped: int = 0
    truncated_reasons: dict[str, int] = field(default_factory=dict)
    ignore_mode: str = "disabled"

    def mark(self, reason: str, amount: int = 1) -> None:
        self.truncated_reasons[reason] = self.truncated_reasons.get(reason, 0) + amount

    @property
    def truncated(self) -> bool:
        return bool(self.truncated_reasons)

    def as_dict(self, *, elapsed_s: float = 0.0) -> dict[str, object]:
        return {
            "complete": not self.truncated,
            "truncated": self.truncated,
            "truncated_reasons": dict(sorted(self.truncated_reasons.items())),
            "directories_visited": self.directories_visited,
            "files_visited": self.files_visited,
            "files_included": self.files_included,
            "bytes_selected": self.bytes_selected,
            "bytes_read": self.bytes_read,
            "context_chars": self.context_chars,
            "context_tokens": self.context_tokens,
            "ignored_files": self.ignored_files,
            "ignored_directories": self.ignored_directories,
            "generated_skipped": self.generated_skipped,
            "symlinks_skipped": self.symlinks_skipped,
            "ignore_mode": self.ignore_mode,
            "elapsed_s": round(max(0.0, elapsed_s), 6),
        }

    def notice(self) -> str:
        if not self.truncated:
            return ""
        reasons = ", ".join(f"{key}={value}" for key, value in sorted(self.truncated_reasons.items()))
        return f"... [truncated: {reasons}; repository coverage is partial, not comprehensive]"


@dataclass(frozen=True)
class RepositoryFile:
    relative_path: str
    path: Path
    size: int


class TraversalResult:
    """Files and shared read/context budgets for one logical repository inspection."""

    def __init__(
        self,
        root: Path,
        limits: TraversalLimits,
        coverage: Coverage,
        clock: Callable[[], float],
        started: float,
    ) -> None:
        self.root = root
        self.limits = limits
        self.coverage = coverage
        self.files: list[RepositoryFile] = []
        self._clock = clock
        self._started = started
        self._cache: dict[str, bytes | None] = {}
        self._signatures: dict[str, tuple[int, int, int, int]] = {}
        self._exhausted = False
        self._gate: Callable[[str | Path], str | None] | None = None  # set by the first read_text

    @property
    def elapsed_s(self) -> float:
        return max(0.0, self._clock() - self._started)

    def check_time(self) -> bool:
        if self.elapsed_s > self.limits.max_seconds:
            self.coverage.mark("time")
            self._exhausted = True
            return False
        return True

    def as_dict(self) -> dict[str, object]:
        return self.coverage.as_dict(elapsed_s=self.elapsed_s)

    def notice(self) -> str:
        return self.coverage.notice()

    @staticmethod
    def _signature(path: Path) -> tuple[int, int, int, int]:
        stat = path.stat()
        return stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_size

    def read_bytes(self, file: RepositoryFile) -> bytes | None:
        relative = file.relative_path
        try:
            signature = self._signature(file.path)
        except OSError:
            self.coverage.mark("io")
            self._cache[relative] = None
            return None
        if relative in self._cache and self._signatures.get(relative) == signature:
            return self._cache[relative]
        self._cache.pop(relative, None)
        self._signatures.pop(relative, None)
        if not self.check_time():
            self._cache[relative] = None
            return None
        current_size = signature[3]
        if current_size == 0:
            self._cache[relative] = b""
            self._signatures[relative] = signature
            return b""
        remaining = self.limits.max_bytes - self.coverage.bytes_read
        if remaining <= 0:
            self.coverage.mark("bytes")
            self._cache[relative] = None
            return None
        allowed = min(current_size, remaining)
        if self.limits.max_file_bytes is not None:
            allowed = min(allowed, self.limits.max_file_bytes)
        if allowed <= 0:
            self.coverage.mark("bytes")
            self._cache[relative] = None
            return None
        data = bytearray()
        try:
            with file.path.open("rb") as handle:
                while len(data) < allowed:
                    chunk = handle.read(min(_READ_CHUNK_BYTES, allowed - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
            after = self._signature(file.path)
        except OSError:
            self.coverage.mark("io")
            self._cache[relative] = None
            return None
        if after != signature:
            self.coverage.mark("io")
            self._cache[relative] = None
            return None
        raw = bytes(data)
        self.coverage.bytes_read += len(raw)
        if len(raw) < current_size:
            self.coverage.mark("file_bytes")
        self._cache[relative] = raw
        self._signatures[relative] = after
        self.check_time()
        return raw

    def read_text(self, file: RepositoryFile) -> str | None:
        """A file's text for a model or an index; None when it cannot, or may not, be read."""
        if self._gate is None:
            from horus.configuration.enforcement import read_gate

            self._gate = read_gate(self.root)
        if self._gate(file.relative_path) is not None:
            self.coverage.mark("restricted")
            return None
        raw = self.read_bytes(file)
        return None if raw is None else raw.decode("utf-8", errors="replace")

    def add_context(self, text: str) -> bool:
        tokens = (len(text) + 3) // 4
        if self.coverage.context_tokens + tokens > self.limits.max_context_tokens:
            self.coverage.mark("context_tokens")
            return False
        self.coverage.context_chars += len(text)
        self.coverage.context_tokens += tokens
        return True

    def __iter__(self) -> Iterator[RepositoryFile]:
        return iter(self.files)


@dataclass(frozen=True)
class _IgnoreRule:
    pattern: str
    negated: bool
    directory_only: bool
    anchored: bool

    def matches(self, relative_path: str, is_dir: bool) -> bool:
        path = relative_path.strip("/")
        parts = path.split("/") if path else []
        if self.directory_only:
            candidates = ["/".join(parts[:index]) for index in range(1, len(parts) + 1)]
        else:
            candidates = [path]
        for candidate in candidates:
            if self.anchored:
                if fnmatch.fnmatchcase(candidate, self.pattern):
                    return True
            elif any(fnmatch.fnmatchcase(part, self.pattern) for part in candidate.split("/")):
                return True
        return False


class _RootIgnoreRules:
    def __init__(self, rules: list[_IgnoreRule]) -> None:
        self.rules = rules

    @classmethod
    def load(cls, root: Path) -> "_RootIgnoreRules":
        path = root / ".gitignore"
        try:
            if path.stat().st_size > _IGNORE_FILE_MAX_BYTES:
                return cls([])
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return cls([])
        rules: list[_IgnoreRule] = []
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            negated = line.startswith("!")
            if negated:
                line = line[1:]
            directory_only = line.endswith("/")
            line = line.rstrip("/")
            anchored = line.startswith("/") or "/" in line
            line = line.lstrip("/")
            if line:
                rules.append(_IgnoreRule(line, negated, directory_only, anchored))
        return cls(rules)

    def ignored(self, relative_path: str, is_dir: bool) -> bool:
        ignored = False
        for rule in self.rules:
            if rule.matches(relative_path, is_dir):
                ignored = not rule.negated
        return ignored


def _generated_file(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(":zone.identifier") or any(lower.endswith(suffix) for suffix in GENERATED_SUFFIXES)


def _safe_symlink(path: Path, root: Path) -> bool:
    try:
        target = path.resolve(strict=False)
        relative = target.relative_to(root)
    except (OSError, ValueError):
        return False
    return not any(is_forbidden_secret_name(part) for part in relative.parts)


def _git_mode(root: Path, result: TraversalResult) -> str:
    if not result.limits.respect_gitignore:
        result.coverage.ignore_mode = "disabled"
        return "disabled"
    try:
        proc = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=min(1.0, max(0.05, result.limits.max_seconds - result.elapsed_s)),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        # A missing/hung git binary must not erase an otherwise usable scan.
        # Root-only fallback is explicitly partial because nested Git ignore
        # semantics cannot be established without the probe.
        result.coverage.ignore_mode = "root-gitignore-fallback-probe-unavailable"
        result.coverage.mark("ignore_rules")
        return "fallback"
    if proc.returncode == 0 and proc.stdout.strip() == "true":
        result.coverage.ignore_mode = "git-check-ignore"
        return "git"
    result.coverage.ignore_mode = "root-gitignore-fallback"
    return "fallback"


def _resync_selection_coverage(result: TraversalResult) -> None:
    result.coverage.files_included = len(result.files)
    result.coverage.bytes_selected = sum(file.size for file in result.files)


def _apply_git_ignore(result: TraversalResult) -> None:
    if not result.files:
        return
    if not result.check_time():
        result.files.clear()
        _resync_selection_coverage(result)
        result.coverage.mark("ignore_rules")
        return
    payload = b"\0".join(os.fsencode(file.relative_path) for file in result.files) + b"\0"
    try:
        proc = subprocess.run(
            ["git", "-C", str(result.root), "check-ignore", "-z", "--stdin"],
            input=payload,
            capture_output=True,
            timeout=max(0.05, result.limits.max_seconds - result.elapsed_s),
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        proc = None
    if proc is None or proc.returncode not in (0, 1):
        result.coverage.mark("ignore_rules")
        result.files.clear()
        _resync_selection_coverage(result)
        return
    ignored = {os.fsdecode(part) for part in proc.stdout.split(b"\0") if part}
    before = len(result.files)
    result.files[:] = [file for file in result.files if file.relative_path not in ignored]
    result.coverage.ignored_files += before - len(result.files)
    _resync_selection_coverage(result)


def walk_repository(
    root: str | Path,
    *,
    limits: TraversalLimits | None = None,
    include_file: Callable[[str, Path], bool] | None = None,
    secret_name_handler: Callable[[str, bool], None] | None = None,
    clock: Callable[[], float] = time.monotonic,
) -> TraversalResult:
    """Walk a repository deterministically within every configured resource limit."""
    resolved = Path(root).expanduser().resolve()
    effective = limits or TraversalLimits()
    started = clock()
    result = TraversalResult(resolved, effective, Coverage(), clock, started)
    if not resolved.is_dir():
        result.coverage.mark("root")
        return result
    if not result.check_time():
        return result
    mode = _git_mode(resolved, result)
    fallback = _RootIgnoreRules.load(resolved) if mode == "fallback" else None
    visited: set[tuple[int, int]] = set()

    def stop(reason: str) -> None:
        result.coverage.mark(reason)
        result._exhausted = True

    def visit(directory: Path, prefix: str, depth: int) -> None:
        if result._exhausted or not result.check_time():
            result._exhausted = True
            return
        if result.coverage.directories_visited >= effective.max_directories:
            stop("directories")
            return
        try:
            stat = directory.stat()
            with os.scandir(directory) as scanner:
                entries = sorted(scanner, key=lambda entry: entry.name)
        except OSError:
            result.coverage.mark("io")
            return
        identity = (stat.st_dev, stat.st_ino)
        if identity in visited:
            result.coverage.mark("symlink_cycle")
            return
        visited.add(identity)
        result.coverage.directories_visited += 1
        for entry in entries:
            if result._exhausted or not result.check_time():
                result._exhausted = True
                break
            relative = normalize_rel_posix(prefix + entry.name)
            symlink = entry.is_symlink()
            if symlink and not effective.follow_symlinks:
                result.coverage.symlinks_skipped += 1
                continue
            if is_forbidden_secret_name(entry.name):
                try:
                    secret_is_dir = entry.is_dir(follow_symlinks=False)
                except OSError:
                    secret_is_dir = False
                if secret_name_handler is not None:
                    secret_name_handler(relative, secret_is_dir)
                if secret_is_dir:
                    result.coverage.ignored_directories += 1
                else:
                    result.coverage.ignored_files += 1
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=effective.follow_symlinks)
                is_file = entry.is_file(follow_symlinks=effective.follow_symlinks)
            except OSError:
                result.coverage.mark("io")
                continue
            if fallback and fallback.ignored(relative, is_dir):
                if is_dir:
                    result.coverage.ignored_directories += 1
                else:
                    result.coverage.ignored_files += 1
                continue
            if symlink and not _safe_symlink(Path(entry.path), resolved):
                result.coverage.symlinks_skipped += 1
                continue
            if is_dir:
                if entry.name in DEFAULT_SKIP_DIRS or (Path(entry.path) / "pyvenv.cfg").is_file():
                    result.coverage.generated_skipped += 1
                    continue
                if depth + 1 > effective.max_depth:
                    result.coverage.mark("depth")
                    continue
                visit(Path(entry.path), relative + "/", depth + 1)
                continue
            if not is_file:
                continue
            result.coverage.files_visited += 1
            if _generated_file(entry.name):
                result.coverage.generated_skipped += 1
                continue
            path = Path(entry.path)
            if include_file is not None and not include_file(relative, path):
                continue
            try:
                size = entry.stat(follow_symlinks=effective.follow_symlinks).st_size
            except OSError:
                result.coverage.mark("io")
                continue
            if effective.max_file_bytes is not None and size > effective.max_file_bytes:
                result.coverage.mark("file_bytes")
                continue
            if len(result.files) >= effective.max_files:
                stop("files")
                break
            if result.coverage.bytes_selected + size > effective.max_bytes:
                stop("bytes")
                break
            result.files.append(RepositoryFile(relative, path, size))
            result.coverage.bytes_selected += size
            result.coverage.files_included += 1

    visit(resolved, "", 0)
    if mode == "git":
        _apply_git_ignore(result)
    elif mode == "unavailable":
        result.files.clear()
        _resync_selection_coverage(result)
    result.check_time()
    return result
