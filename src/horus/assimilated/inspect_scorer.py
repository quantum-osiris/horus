# SPDX-FileCopyrightText: Copyright (c) 2024 UK AI Security Institute
# SPDX-FileCopyrightText: Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
#
# Adapted for Project HORUS from UKGovernmentBEIS/inspect_ai (commit 5b0fd593b6977e9a2ef33915256254cabd96cf79):
#   - src/inspect_ai/scorer/_metric.py (Score, CORRECT/INCORRECT/PARTIAL/NOANSWER, value_to_float)
#   - src/inspect_ai/scorer/_target.py (Target)
#   - src/inspect_ai/scorer/_common.py (no_response, match_str, _parse_number)
#   - src/inspect_ai/scorer/_match.py (match)
# Modifications for HORUS:
#   - Replaced pydantic BaseModel and async TaskState with stdlib synchronous dataclasses.
#   - Normalized all scalar scores to [0.0, 1.0] floats per HORUS database/grading invariants.
#   - Added numeric_tolerance() and functional_unittest_scorer() for THOTH held-out grading.

"""Inspect-AI-derived scoring primitives normalized to [0.0, 1.0]."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from typing import Any, Sequence, overload

CORRECT = "C"
INCORRECT = "I"
PARTIAL = "P"
NOANSWER = "N"

ScoreValue = float | int | str | bool


class Target(Sequence[str]):
    """Expected target sequence for scoring against an output."""

    def __init__(self, target: str | Sequence[str]) -> None:
        if isinstance(target, Sequence) and not isinstance(target, str):
            self.target = [str(item) for item in target]
        else:
            self.target = [str(target)]

    @overload
    def __getitem__(self, index: int) -> str: ...

    @overload
    def __getitem__(self, index: slice) -> Sequence[str]: ...

    def __getitem__(self, index: int | slice) -> str | Sequence[str]:
        return self.target[index]

    def __len__(self) -> int:
        return len(self.target)

    @property
    def text(self) -> str:
        return "".join(self.target)


def value_to_float(value: ScoreValue) -> float:
    """Convert Inspect-style ScoreValue into a normalized [0.0, 1.0] float."""
    if isinstance(value, bool):
        return 1.0 if value else 0.0
    if isinstance(value, (int, float)):
        num = float(value)
        if not math.isfinite(num):
            return 0.0
        return max(0.0, min(1.0, num))
    if isinstance(value, str):
        norm = value.strip().lower()
        if value == CORRECT or norm in {"c", "yes", "true", "pass", "passed"}:
            return 1.0
        if value == PARTIAL or norm == "p":
            return 0.5
        if value in {INCORRECT, NOANSWER} or norm in {"i", "n", "no", "false", "fail", "failed"}:
            return 0.0
        try:
            num = float(norm)
            if math.isfinite(num):
                return max(0.0, min(1.0, num))
        except ValueError:
            pass
    return 0.0


@dataclass
class Score:
    """Normalized evaluation score modeled on inspect_ai.scorer.Score."""

    value: float
    answer: str | None = None
    explanation: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    reason: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.value, (int, float)) or isinstance(self.value, bool):
            self.value = value_to_float(self.value)
        else:
            num = float(self.value)
            if not math.isfinite(num):
                raise ValueError(f"Score.value must be finite, got {self.value!r}")
            if num < 0.0 or num > 1.0:
                raise ValueError(f"Score.value must be in [0.0, 1.0], got {num!r}")
            self.value = num

    def as_float(self) -> float:
        return float(self.value)

    def as_bool(self) -> bool:
        return self.value >= 1.0 - 1e-9

    def as_str(self) -> str:
        return f"{self.value:.4f}"


def _no_response(completion: str) -> bool:
    return not completion.strip()


def _coerce_target(target: Target | str | Sequence[str]) -> Target:
    if isinstance(target, Target):
        return target
    return Target(target)


def exact_match(
    output: str,
    target: Target | str | Sequence[str],
    *,
    ignore_case: bool = True,
    strip_whitespace: bool = True,
    metadata: dict[str, Any] | None = None,
) -> Score:
    """Score exact string match against one or more Target entries, returning 1.0 or 0.0."""
    tgt = _coerce_target(target)
    raw = output or ""
    empty = _no_response(raw)
    candidate = raw.strip() if strip_whitespace else raw
    norm_cand = candidate.casefold() if ignore_case else candidate

    for expected in tgt:
        exp = expected.strip() if strip_whitespace else expected
        norm_exp = exp.casefold() if ignore_case else exp
        if norm_cand == norm_exp:
            return Score(
                value=1.0,
                answer=candidate,
                explanation=f"Exact match with target {expected!r}",
                metadata=dict(metadata or {}),
                reason="no_response" if empty else None,
            )

    return Score(
        value=0.0,
        answer=candidate,
        explanation=f"Output {candidate!r} did not match target(s) {list(tgt)!r}",
        metadata=dict(metadata or {}),
        reason="no_response" if empty else None,
    )


_NUM_TOKEN_RE = re.compile(r"[-+]?(?:\d+(?:_\d+)*(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?")


def _extract_finite_float(text: str) -> float | None:
    cleaned = text.strip().replace(",", "")
    if not cleaned:
        return None
    try:
        val = float(cleaned)
        return val if math.isfinite(val) else None
    except ValueError:
        pass
    matches = _NUM_TOKEN_RE.findall(cleaned)
    if not matches:
        return None
    try:
        val = float(matches[-1].replace("_", ""))
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def numeric_tolerance(
    output: str | float | int,
    target: Target | str | float | int | Sequence[str],
    *,
    abs_tol: float = 1e-6,
    rel_tol: float = 1e-4,
    metadata: dict[str, Any] | None = None,
) -> Score:
    """Score finite numeric agreement within (rel_tol, abs_tol), returning 1.0 or 0.0."""
    if isinstance(output, (int, float)) and not isinstance(output, bool):
        cand_val = float(output) if math.isfinite(float(output)) else None
        cand_str = repr(output)
    else:
        cand_str = str(output or "")
        cand_val = _extract_finite_float(cand_str)

    if cand_val is None:
        return Score(
            value=0.0,
            answer=cand_str.strip(),
            explanation="Could not parse finite numeric value from output",
            metadata=dict(metadata or {}),
            reason="no_response" if _no_response(cand_str) else "invalid_response_format",
        )

    if isinstance(target, (int, float)) and not isinstance(target, bool):
        tgt = Target(repr(target))
    else:
        tgt = _coerce_target(target)

    for item in tgt:
        exp_val = _extract_finite_float(item)
        if exp_val is None:
            continue
        if math.isclose(cand_val, exp_val, rel_tol=rel_tol, abs_tol=abs_tol):
            return Score(
                value=1.0,
                answer=repr(cand_val),
                explanation=f"{cand_val} matches {exp_val} within rel_tol={rel_tol}, abs_tol={abs_tol}",
                metadata=dict(metadata or {}),
            )

    return Score(
        value=0.0,
        answer=repr(cand_val),
        explanation=f"{cand_val} outside tolerance of target(s) {list(tgt)!r}",
        metadata=dict(metadata or {}),
    )


def functional_unittest_scorer(
    passed_count: int,
    total_count: int,
    *,
    answer: str | None = None,
    explanation: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> Score:
    """Compute normalized [0.0, 1.0] score from deterministic functional test counts."""
    if total_count <= 0:
        return Score(
            value=0.0,
            answer=answer,
            explanation=explanation or "No functional test cases executed (total_count <= 0)",
            metadata={"passed_count": 0, "total_count": total_count, **dict(metadata or {})},
            reason="scoring_failed",
        )
    clamped_passed = max(0, min(int(passed_count), int(total_count)))
    score_val = clamped_passed / int(total_count)
    return Score(
        value=score_val,
        answer=answer,
        explanation=explanation or f"Passed {clamped_passed}/{total_count} functional tests",
        metadata={
            "passed_count": clamped_passed,
            "total_count": int(total_count),
            **dict(metadata or {}),
        },
    )
