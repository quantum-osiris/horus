# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-FileCopyrightText: Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
#
# Adapted for Project HORUS from NVlabs/Skill2Env (commit a99ad513b438021ed384c60b0a6bdf650afe0a2a):
#   - skill2env/models.py (FileRecord, SkillBundle, ContractError)
#   - skill2env/bundle.py (load_skill_bundle, symlink-safe inventory & SHA-256 provenance)
#   - skill2env/validation.py (TaskPostChecker, PRIVILEGED_NAMES, FORBIDDEN_PUBLIC_NAMES, PostCheckReport)
# Modifications for HORUS:
#   - Replaced PyYAML dependency with stdlib YAML-subset frontmatter parser for zero-dep Python 3.12+ runtime.
#   - Added validate_agent_lab_dir() for Python CPU sandbox anti-leakage verification without Docker.

"""Skill bundle SHA-256 provenance packaging and anti-leakage task post-checker."""

from __future__ import annotations

import hashlib
import io
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Iterable

from horus.workspace_scan import ScanError, WorkspaceScan

ENTRY_DOCUMENTS: tuple[str, ...] = ("SKILL.md", "AGENTS.md", "skill-card.md")

# Names the agent environment / lab sandbox must never ingest: doing so leaks
# the held-out verifier, reference solution, or private creator state.
PRIVILEGED_NAMES: frozenset[str] = frozenset(
    {
        "instruction.md",
        "rubric.md",
        "task.toml",
        "tests",
        "solution",
        "reference_solution.py",
        "held_out_tests.py",
        "creator-result.json",
    }
)

# Public names that would corrupt grading or leak private creator state.
FORBIDDEN_PUBLIC_NAMES: frozenset[str] = frozenset(
    {
        "creator-result.json",
        "reward.txt",
        "reward.json",
        "reference_solution.py",
        "held_out_tests.py",
    }
)

DEFAULT_LAB_BLOCKED_NAMES: frozenset[str] = frozenset(
    {
        "solution",
        "reference_solution.py",
        "held_out_tests.py",
        "held_out_test.py",
        "creator-result.json",
        "reward.txt",
        "reward.json",
        "rubric.md",
    }
)


class ContractError(ValueError):
    """Raised when bundle or task packaging violates Skill2Env-derived contracts."""


class BundleError(ContractError):
    """Raised when loading or hashing a SkillBundle fails."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


class PostCheckError(ContractError):
    """Raised when anti-leakage post-checks fail."""

    def __init__(self, errors: Iterable[str]) -> None:
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class FileRecord:
    """Immutable SHA-256 file provenance record."""

    path: str
    size: int
    sha256: str
    kind: str
    line_count: int = 0


@dataclass
class SkillBundle:
    """Packaged skill directory with deterministic SHA-256 provenance digest."""

    id: str
    provider: str
    source_path: str
    root: Path
    entry_document: str
    name: str
    description: str
    license: str
    files: list[FileRecord]
    digest: str

    def provenance(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "provider": self.provider,
            "path": self.source_path,
            "entry_document": self.entry_document,
            "license": self.license,
            "bundle_digest": self.digest,
            "files": [asdict(item) for item in self.files],
        }


@dataclass
class PostCheckReport:
    """Result of static task/lab anti-leakage verification."""

    ok: bool
    checks: dict[str, bool] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_skill_bundle(skill_path: Path | str) -> SkillBundle:
    """Inventory a skill directory with symlink-escape protection and SHA-256 digest."""
    skill_root = Path(skill_path).expanduser().resolve()
    if not skill_root.is_dir():
        raise BundleError("skill_not_found", f"skill directory not found: {skill_root}")

    scan = WorkspaceScan(skill_root)
    records: list[FileRecord] = []
    aggregate = hashlib.sha256()
    aliases: dict[Path, Path] = {}

    def check_link(path: Path, reason: str) -> None:
        if reason != "skipped_symlink":
            raise BundleError("file_unreadable", f"special file in skill: {path.name}")
        try:
            target = path.resolve(strict=True)
            target.relative_to(skill_root)
        except (OSError, RuntimeError, ValueError) as exc:
            raise BundleError("symlink_escape", f"unsafe or escaping skill symlink: {path.name}") from exc
        if target.is_file():
            aliases[path] = target

    try:
        paths = list(scan.files(on_skip=check_link))
        if not set(aliases.values()) <= scan.info.keys():
            raise BundleError("file_unreadable", "unverified skill symlink target")
        paths.extend(aliases)
        paths.sort(key=lambda path: path.relative_to(skill_root).as_posix())
        entries = [path for path in paths if path.name in ENTRY_DOCUMENTS]
        if not entries:
            raise BundleError("entry_missing", f"no supported entry document under {skill_root}")
        entry_document = min(entries, key=lambda p: (p.parent != skill_root, ENTRY_DOCUMENTS.index(p.name), p))
        entry_rel = entry_document.relative_to(skill_root).as_posix()
        metadata: dict[str, Any] = {}
        for file_path in paths:
            relative = file_path.relative_to(skill_root).as_posix()
            content = scan.read(aliases.get(file_path, file_path))
            digest = hashlib.sha256(content).digest()
            try:
                text = content.decode("utf-8") if b"\x00" not in content else None
            except UnicodeDecodeError:
                text = None
            if file_path == entry_document:
                if text is None:
                    raise BundleError("entry_not_text", f"entry document is not UTF-8 text: {entry_rel}")
                metadata = _parse_frontmatter(text)
            kind = "text" if text is not None else "binary"
            lines = sum(1 for _ in io.StringIO(text, newline=None)) if text is not None else 0
            aggregate.update(relative.encode("utf-8"))
            aggregate.update(b"\0")
            aggregate.update(digest)
            records.append(FileRecord(relative, len(content), digest.hex(), kind, lines))
    except ScanError as exc:
        raise BundleError("file_unreadable", f"cannot load complete skill: {exc}") from exc

    skill_id = str(metadata.get("name") or skill_root.name or "skill").strip() or "skill"
    return SkillBundle(
        id=skill_id,
        provider="local",
        source_path=str(skill_root),
        root=skill_root,
        entry_document=entry_rel,
        name=skill_id,
        description=str(metadata.get("description") or "").strip(),
        license=_normalise_license(metadata.get("license")),
        files=records,
        digest=aggregate.hexdigest(),
    )


def package_files_digest(files: dict[str, str]) -> tuple[list[FileRecord], str]:
    """Compute FileRecord list and aggregate SHA-256 digest for in-memory bundle files."""
    records: list[FileRecord] = []
    aggregate = hashlib.sha256()
    for rel_path in sorted(files):
        content = files[rel_path]
        encoded = content.encode("utf-8")
        digest = hashlib.sha256(encoded).hexdigest()
        line_count = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
        aggregate.update(rel_path.encode("utf-8"))
        aggregate.update(b"\0")
        aggregate.update(bytes.fromhex(digest))
        records.append(
            FileRecord(
                path=rel_path,
                size=len(encoded),
                sha256=digest,
                kind="text",
                line_count=line_count,
            )
        )
    return records, aggregate.hexdigest()


class TaskPostChecker:
    """Validate task bundles and agent lab directories against leakage boundaries."""

    REQUIRED_FILES: tuple[str, ...] = (
        "instruction.md",
        "tests/test.sh",
        "solution/solve.sh",
    )
    REQUIRED_DIRECTORIES: tuple[str, ...] = ("tests", "solution")

    def check_task_bundle(
        self,
        task_dir: Path | str,
        *,
        bundle: SkillBundle | None = None,
        require_dockerfile: bool = False,
    ) -> PostCheckReport:
        """Check Harbor/Skill2Env task structure, symlink containment, and privacy."""
        root = Path(task_dir).resolve()
        report = PostCheckReport(ok=False)
        errors: list[str] = []

        if not root.is_dir():
            report.errors = [f"task directory missing: {root}"]
            report.checks["structure"] = False
            return report

        required_files = list(self.REQUIRED_FILES)
        required_dirs = list(self.REQUIRED_DIRECTORIES)
        if require_dockerfile:
            required_files.append("environment/Dockerfile")
            required_dirs.append("environment")

        for relative in required_files:
            path = root / relative
            if not path.is_file() or path.is_symlink():
                errors.append(f"required regular file missing: {relative}")
        if (root / "rubric.md").exists():
            errors.append("root rubric.md is not allowed; use tests/rubric.md")
        for directory in required_dirs:
            path = root / directory
            if not path.is_dir() or path.is_symlink():
                errors.append(f"required regular directory missing: {directory}")

        scan = self._walk_and_check_tree(root, FORBIDDEN_PUBLIC_NAMES, errors, subtree_mode=True)
        report.checks["structure"] = not errors
        if scan is None:
            report.errors = errors
            report.checks["privacy"] = False
            return report

        before = len(errors)
        dockerfile_path = root / "environment" / "Dockerfile"
        if dockerfile_path.is_file():
            dockerfile = _read_text(scan, dockerfile_path, errors)
            self._check_dockerfile_privacy(dockerfile, errors)
        if bundle is not None:
            self._check_bundle_provenance_leak(scan, bundle, errors)
        self._check_credential_artifacts(scan, errors)
        report.checks["privacy"] = len(errors) == before

        report.errors = errors
        report.ok = not errors
        return report

    def check_agent_lab_dir(
        self,
        lab_dir: Path | str,
        *,
        blocked_names: Iterable[str] = DEFAULT_LAB_BLOCKED_NAMES,
        forbidden_substrings: Iterable[str] = (),
    ) -> PostCheckReport:
        """Ensure a staged agent lab workspace contains zero privileged solution/test leaks."""
        root = Path(lab_dir).resolve()
        report = PostCheckReport(ok=False)
        errors: list[str] = []

        if not root.is_dir():
            report.errors = [f"agent lab directory missing: {root}"]
            report.checks["structure"] = False
            report.checks["privacy"] = False
            return report

        blocked = frozenset(name.casefold() for name in blocked_names)
        scan = self._walk_and_check_tree(root, blocked, errors, subtree_mode=False)
        report.checks["structure"] = not errors
        if scan is None:
            report.errors = errors
            report.checks["privacy"] = False
            return report

        before = len(errors)
        self._check_credential_artifacts(scan, errors)
        patterns = [
            (tok, re.compile(re.escape(tok), re.I))
            for tok in forbidden_substrings
            if tok
        ]
        if patterns:
            for path in scan.info:
                text = _read_text(scan, path, errors, allow_binary=True)
                if any(pat.search(text) for _, pat in patterns):
                    errors.append(f"agent lab leaks forbidden token: {path.relative_to(root)}")
        report.checks["privacy"] = len(errors) == before

        report.errors = errors
        report.ok = not errors
        return report

    @staticmethod
    def _walk_and_check_tree(
        root: Path,
        forbidden_names: frozenset[str],
        errors: list[str],
        *,
        subtree_mode: bool,
    ) -> WorkspaceScan | None:
        scan = WorkspaceScan(root)

        def check_name(path: Path) -> None:
            if path.name.casefold() in forbidden_names:
                errors.append(f"privileged/forbidden artifact exposed: {path.relative_to(root)}")

        def check_skip(path: Path, reason: str) -> None:
            check_name(path)
            relative = path.relative_to(root)
            if reason != "skipped_symlink":
                errors.append(f"unexpected special file: {relative}")
                return
            try:
                anchor = root / relative.parts[0] if subtree_mode else root
                path.resolve(strict=True).relative_to(anchor)
            except (OSError, RuntimeError, ValueError):
                errors.append(f"symlink escapes boundary or is broken: {relative}")

        try:
            for path in scan.files(on_skip=check_skip):
                check_name(path)
            for directory in scan.directories[1:]:
                check_name(directory)
        except ScanError as exc:
            errors.append(f"cannot verify complete tree: {exc}")
            return None
        return scan

    @staticmethod
    def _check_dockerfile_privacy(dockerfile: str, errors: list[str]) -> None:
        for line in _dockerfile_logical_lines(dockerfile):
            if not re.match(r"^\s*(COPY|ADD)\b", line, re.I):
                continue
            lowered = line.casefold()
            if ".." in line:
                errors.append("Dockerfile COPY/ADD cannot use parent paths")
            if any(
                re.search(
                    rf"(?:^|[/\s\[\"']){re.escape(name.casefold())}(?:[/\s\]\"']|$)",
                    lowered,
                )
                for name in PRIVILEGED_NAMES
            ):
                errors.append(f"Dockerfile may ingest privileged task material: {line.strip()}")

    @staticmethod
    def _check_bundle_provenance_leak(
        scan: WorkspaceScan, bundle: SkillBundle, errors: list[str]
    ) -> None:
        private_patterns = [
            re.compile(re.escape(token), re.I)
            for token in (bundle.source_path, bundle.digest)
            if token
        ]
        for path in scan.info:
            if path.name != "task.toml":
                text = _read_text(scan, path, errors, allow_binary=True)
                if any(pattern.search(text) for pattern in private_patterns):
                    errors.append(f"task contains private source provenance: {path.relative_to(scan.root)}")

    @staticmethod
    def _check_credential_artifacts(scan: WorkspaceScan, errors: list[str]) -> None:
        for path in scan.info:
            relative = path.relative_to(scan.root)
            if (
                path.name.casefold() == "auth.json"
                or ".codex" in path.parts
                or path.name.casefold().startswith(".env")
            ):
                errors.append(f"workspace may contain credentials: {relative}")


def _parse_frontmatter(text: str) -> dict[str, Any]:
    """Minimal zero-dependency YAML-subset frontmatter parser for SKILL.md metadata."""
    lines: list[str] = []
    with io.StringIO(text, newline=None) as handle:
        if handle.readline().strip() != "---":
            return {}
        for line in handle:
            if line.strip() == "---":
                break
            lines.append(line)
        else:
            return {}

    parsed: dict[str, Any] = {}
    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or ":" not in stripped:
            continue
        key, val = stripped.split(":", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            parsed[key] = val
    return parsed


def _normalise_license(value: Any) -> str:
    if value is None:
        return "unknown"
    if isinstance(value, str):
        return value.strip() or "unknown"
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _read_text(scan: WorkspaceScan, path: Path, errors: list[str], *, allow_binary: bool = False) -> str:
    try:
        return scan.read(path).decode("utf-8")
    except (ScanError, UnicodeDecodeError) as exc:
        if not (allow_binary and isinstance(exc, UnicodeDecodeError)):
            errors.append(f"cannot read {path.name}: {exc}")
        return ""


def _dockerfile_logical_lines(value: str) -> list[str]:
    logical: list[str] = []
    current = ""
    for line in value.splitlines():
        stripped = line.rstrip()
        current += stripped[:-1] + " " if stripped.endswith("\\") else stripped
        if not stripped.endswith("\\"):
            logical.append(current)
            current = ""
    if current:
        logical.append(current)
    return logical
