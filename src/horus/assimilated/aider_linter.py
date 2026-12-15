# Copyright (c) 2023-2025 Aider-AI contributors (Apache-2.0)
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Python compile/AST & optional fatal-flake8 edit linter.

Directly adapted from ``Aider-AI/aider`` (commit ``5dc9490bb35f``,
``Apache-2.0``), ``aider/linter.py``.
Modifications for HORUS:
- Uses Python stdlib ``compile()`` / ``ast.parse()`` and ``find_filenames_and_linenums``
  with zero mandatory external dependencies (``flake8`` runs only when
  already installed on the active interpreter; ``tree-sitter`` omitted).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path
import re
import subprocess
import sys
import traceback

FATAL_FLAKE8_CODES = "E9,F821,F823,F831,F406,F407,F701,F702,F704,F706"


@dataclass(frozen=True)
class LintResult:
    text: str
    lines: list[int]


def lint_python_compile(fname: str | Path, code: str) -> LintResult | None:
    """Compile Python *code* and return formatted syntax/compile error + 0-based lines."""
    fname_str = str(fname)
    try:
        compile(code, fname_str, "exec")  # USE TRACEBACK BELOW HERE
        ast.parse(code, filename=fname_str)
        return None
    except Exception as err:
        lineno = getattr(err, "lineno", 1) or 1
        end_lineno = getattr(err, "end_lineno", lineno) or lineno
        line_numbers = list(range(max(0, lineno - 1), max(lineno, end_lineno)))

        tb_lines = traceback.format_exception(type(err), err, err.__traceback__)
        last_file_i = 0
        target = "# USE TRACEBACK" + " BELOW HERE"
        for i, tb_line in enumerate(tb_lines):
            if target in tb_line:
                last_file_i = i
                break
        tb_lines = tb_lines[:1] + tb_lines[last_file_i + 1 :]
        return LintResult(text="".join(tb_lines), lines=line_numbers)


def flake8_lint(rel_fname: str, *, root: Path) -> LintResult | None:
    """Run optional fatal-only flake8 diagnostics if installed in the active Python."""
    cmd = [
        sys.executable,
        "-m",
        "flake8",
        f"--select={FATAL_FLAKE8_CODES}",
        "--show-source",
        "--isolated",
        rel_fname,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            check=False,
            encoding="utf-8",
            errors="replace",
            cwd=str(root),
            timeout=15,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    output = (proc.stdout or "") + (proc.stderr or "")
    if "No module named flake8" in output or proc.returncode == 0 or not output.strip():
        return None
    found = find_filenames_and_linenums(output, [rel_fname])
    lines = sorted(found.get(rel_fname, ()))
    return LintResult(text=output.strip(), lines=lines)


def find_filenames_and_linenums(text: str, fnames: list[str]) -> dict[str, set[int]]:
    """Search *text* for ``<filename>:<linenum>`` occurrences."""
    if not fnames:
        return {}
    pattern = re.compile(
        r"((?:" + "|".join(re.escape(fname) for fname in fnames) + r"):\d+\b)"
    )
    result: dict[str, set[int]] = {}
    for match in pattern.findall(text):
        fname, linenum = match.rsplit(":", 1)
        result.setdefault(fname, set()).add(int(linenum))
    return result
