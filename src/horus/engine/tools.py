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

import json
import re
import subprocess
import uuid
from pathlib import Path
from typing import Any, Callable

from .edits import apply_edit_to_content, find_similar_lines

DANGEROUS_PATTERNS = [
    r"\brm\s+(-[a-zA-Z]*\s+)*-[a-zA-Z]*r[a-zA-Z]*f",  # rm -rf variants
    r"\bmkfs\b", r"\bdd\s+.*of=/dev/", r":\(\)\s*\{", r"\bshutdown\b", r"\breboot\b",
    r"\bchmod\s+(-R\s+)?777\b", r">\s*/dev/sd", r"\bmv\s+\S+\s+/dev/",
    r"\bgit\s+push\b", r"\bgit\s+reset\s+--hard\b", r"\bgit\s+clean\s+-f",
    r"\bcurl\b.*\|\s*(ba)?sh\b", r"\bwget\b.*\|\s*(ba)?sh\b",
    r"\bollama\s+(pull|run)\b",  # no weight downloads
]


class ToolError_(Exception):
    pass


class Toolbox:
    def __init__(self, workspace: Path, *, protect_tests: bool = True, cmd_timeout_s: int = 120):
        self.root = Path(workspace).resolve()
        self.protect_tests = protect_tests
        self.cmd_timeout_s = cmd_timeout_s

    def _resolve(self, rel: str) -> Path:
        p = (self.root / rel).resolve()
        if p != self.root and self.root not in p.parents:
            raise ToolError_(f"path escapes workspace: {rel!r}")
        return p

    def _protected(self, rel: str) -> None:
        if self.protect_tests and ("tests" in Path(rel).parts[:1] or Path(rel).parts[0] == "tests"):
            raise ToolError_(f"modifying test files is not allowed: {rel!r}")

    # --- tool implementations ---

    def list_files(self, pattern: str = "") -> str:
        from .repomap import iter_repo_files

        files = [p.relative_to(self.root).as_posix() for p in iter_repo_files(self.root)]
        if pattern:
            rx = re.compile(pattern)
            files = [f for f in files if rx.search(f)]
        return "\n".join(files[:500]) or "(no files)"

    def read_file(self, path: str, offset: int = 0, limit: int = 400) -> str:
        p = self._resolve(path)
        if not p.is_file():
            raise ToolError_(f"not a file: {path!r}")
        text = p.read_text(encoding="utf-8", errors="replace")
        lines = text.splitlines()
        chunk = lines[offset : offset + limit]
        header = f"{path} [{len(lines)} lines total, showing {offset + 1}-{offset + len(chunk)}]"
        return header + "\n" + "\n".join(chunk)

    def grep(self, pattern: str, path: str = ".") -> str:
        rx = re.compile(pattern)
        base = self._resolve(path)
        hits: list[str] = []
        paths = [base] if base.is_file() else sorted(base.rglob("*"))
        for p in paths:
            if not p.is_file() or p.suffix not in {".py", ".js", ".ts", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".sh", ".rs", ".go", ""} and p.suffix:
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
        self._protected(path)
        p = self._resolve(path)
        content = p.read_text(encoding="utf-8", errors="replace") if p.is_file() else ""
        try:
            new_content = apply_edit_to_content(content, search, replace)
        except ValueError as exc:
            similar = find_similar_lines(search, content)
            hint = (" Closest lines actually in the file:\n" + "\n".join(similar[:5])) if similar else ""
            raise ToolError_(
                f"edit failed for {path!r}: {exc}. Re-read the file with read_file and copy the "
                f"exact text into SEARCH.{hint}"
            )
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(new_content, encoding="utf-8")
        return f"applied edit to {path} ({len(content)} -> {len(new_content)} chars)"

    def write_file(self, path: str, content: str, overwrite: bool = False) -> str:
        self._protected(path)
        p = self._resolve(path)
        if p.exists() and not overwrite:
            old = p.read_text(encoding="utf-8", errors="replace")
            if len(content) < 0.5 * len(old):
                raise ToolError_(
                    f"refusing to overwrite {path!r}: new content ({len(content)} chars) is much "
                    f"shorter than the existing file ({len(old)} chars) — likely truncated. "
                    "Use apply_edit with exact SEARCH text instead, or pass overwrite=true only "
                    "if you really intend whole-file replacement."
                )
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"wrote {path} ({len(content)} chars)"

    def run_command(self, command: str) -> str:
        for pat in DANGEROUS_PATTERNS:
            if re.search(pat, command):
                raise ToolError_(f"command rejected by safety denylist: {command!r}")
        try:
            proc = subprocess.run(
                command,
                shell=True,
                cwd=str(self.root),
                capture_output=True,
                text=True,
                timeout=self.cmd_timeout_s,
            )
        except subprocess.TimeoutExpired:
            raise ToolError_(f"command timed out after {self.cmd_timeout_s}s: {command!r}")
        out = (proc.stdout + proc.stderr).strip()
        # deterministic recovery: bare `python` is often absent on minimal systems
        if proc.returncode == 127 and re.search(r"\bpython: not found\b", out):
            fixed = re.sub(r"\bpython\b(?!3)", "python3", command)
            if fixed != command:
                proc = subprocess.run(
                    fixed, shell=True, cwd=str(self.root), capture_output=True, text=True,
                    timeout=self.cmd_timeout_s,
                )
                out = (proc.stdout + proc.stderr).strip()
                return f"exit={proc.returncode} (auto-retried with python3)\n{out[-4000:]}"
        return f"exit={proc.returncode}\n{out[-4000:]}"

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
        raise ToolError_(f"unknown tool: {name!r}")


def tool_result_message(name: str, call_id: str, ok: bool, output: str) -> dict[str, Any]:
    return {
        "role": "tool",
        "name": name,
        "tool_call_id": call_id,
        "content": (output if ok else f"ERROR: {output}")[:8000],
    }


def parse_json_tool_calls(text: str) -> list[dict[str, Any]]:
    """Parse ```json {"name": ..., "arguments": {...}} ``` fenced tool calls from text.

    Several small local models (e.g. qwen2.5-coder via Ollama) emit tool calls this way
    instead of using the native tool_calls field.
    """
    calls: list[dict[str, Any]] = []
    for m in re.finditer(r"```(?:json)?\s*\n(\{.*?\})\s*```", text, re.DOTALL):
        try:
            obj = json.loads(m.group(1))
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("name") and "arguments" in obj:
            calls.append({"id": f"json-{uuid.uuid4().hex[:8]}",
                          "type": "function",
                          "function": {"name": obj["name"], "arguments": obj["arguments"]}})
    return calls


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
