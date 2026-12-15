# SPDX-FileCopyrightText: Copyright Harbor Framework Contributors
# SPDX-FileCopyrightText: Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
#
# Adapted for Project HORUS from harbor-framework/harbor (commit 0832e03731e1d6976a4ef9efad523b7fdb3a9ebe):
#   - src/harbor/models/task/paths.py (TaskPaths -> TaskDirectory layout)
#   - src/harbor/models/verifier/result.py (VerifierResult)
#   - src/harbor/verifier/verifier.py (reward.txt / reward.json strict finite-float parsing)
# Modifications for HORUS:
#   - Replaced pydantic BaseModel with stdlib dataclasses for zero external runtime dependencies.
#   - Added normalized_reward() helper for HORUS's normalized [0.0, 1.0] scale and strict bool rejection.

"""Harbor-compatible task directory contract and strict verifier reward parsing."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path


class VerifierError(Exception):
    """Base error for Harbor-style verification failures."""


class VerifierOutputParseError(VerifierError):
    """Raised when reward.txt or reward.json contains malformed or non-finite values."""


class RewardFileNotFoundError(FileNotFoundError, VerifierError):
    """Raised when neither reward.txt nor reward.json is present."""


class RewardFileEmptyError(VerifierError):
    """Raised when a reward file exists but is empty."""


@dataclass(frozen=True)
class VerifierResult:
    """Normalized verifier reward payload adapted from Harbor VerifierResult."""

    rewards: dict[str, float | int] | None = None
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def primary_reward(self) -> float | None:
        if not self.rewards:
            return None
        if "reward" in self.rewards:
            return float(self.rewards["reward"])
        first_val = next(iter(self.rewards.values()))
        return float(first_val)


class TaskDirectory:
    """Canonical Harbor task layout (`instruction.md`, `tests/`, `solution/`, `environment/`)."""

    CONFIG_FILENAME = "task.toml"

    def __init__(self, task_dir: Path | str) -> None:
        self.task_dir = Path(task_dir).resolve()

    @property
    def instruction_path(self) -> Path:
        return self.task_dir / "instruction.md"

    @property
    def config_path(self) -> Path:
        return self.task_dir / self.CONFIG_FILENAME

    @property
    def environment_dir(self) -> Path:
        return self.task_dir / "environment"

    @property
    def solution_dir(self) -> Path:
        return self.task_dir / "solution"

    @property
    def tests_dir(self) -> Path:
        return self.task_dir / "tests"

    @property
    def solve_script_path(self) -> Path:
        return self.solution_dir / "solve.sh"

    @property
    def test_script_path(self) -> Path:
        return self.tests_dir / "test.sh"

    @property
    def verifier_dir(self) -> Path:
        return self.task_dir / "verifier"

    @property
    def reward_text_path(self) -> Path:
        return self.verifier_dir / "reward.txt"

    @property
    def reward_json_path(self) -> Path:
        return self.verifier_dir / "reward.json"

    def validate_layout(self, *, require_config: bool = False) -> list[str]:
        """Return list of layout errors if required task files/directories are missing."""
        errors: list[str] = []
        if not self.task_dir.is_dir():
            return [f"task directory does not exist: {self.task_dir}"]
        if not self.instruction_path.is_file():
            errors.append("missing instruction.md")
        if not self.tests_dir.is_dir():
            errors.append("missing tests/ directory")
        if not self.solution_dir.is_dir():
            errors.append("missing solution/ directory")
        if require_config and not self.config_path.is_file():
            errors.append(f"missing {self.CONFIG_FILENAME}")
        return errors


def parse_reward_text(path: Path | str) -> dict[str, float]:
    """Parse scalar finite float from Harbor reward.txt, failing on empty or non-finite values."""
    p = Path(path)
    if not p.exists():
        raise RewardFileNotFoundError(f"Reward text file not found: {p}")
    raw = p.read_text(encoding="utf-8")
    if p.stat().st_size == 0 or not raw.strip():
        raise RewardFileEmptyError(f"Reward file is empty at {p}")

    try:
        value = float(raw.strip())
    except (ValueError, TypeError) as exc:
        raise VerifierOutputParseError(f"Failed to parse rewards from text file {p}") from exc

    if not math.isfinite(value):
        raise VerifierOutputParseError(f"Non-finite reward {value!r} in text file {p}")
    return {"reward": value}


def parse_reward_json(path: Path | str) -> dict[str, float | int]:
    """Parse rewards from Harbor reward.json, rejecting empty, non-numeric, bool, or non-finite values."""
    p = Path(path)
    if not p.exists():
        raise RewardFileNotFoundError(f"Reward JSON file not found: {p}")
    raw = p.read_text(encoding="utf-8")
    if p.stat().st_size == 0 or not raw.strip():
        raise RewardFileEmptyError(f"Reward file is empty at {p}")

    try:
        rewards = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise VerifierOutputParseError(f"Failed to parse rewards from JSON file {p}") from exc

    if not isinstance(rewards, dict) or not rewards:
        raise VerifierOutputParseError(f"Reward JSON must be a non-empty object in {p}")

    validated: dict[str, float | int] = {}
    for key, value in rewards.items():
        if not isinstance(key, str) or not key:
            raise VerifierOutputParseError(f"Invalid reward key {key!r} in JSON file {p}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise VerifierOutputParseError(f"Non-numeric reward {value!r} in JSON file {p}")
        if isinstance(value, float) and not math.isfinite(value):
            raise VerifierOutputParseError(f"Non-finite reward {value!r} in JSON file {p}")
        validated[key] = value
    return validated


def parse_verifier_rewards(verifier_dir: Path | str) -> VerifierResult:
    """Resolve and parse Harbor reward.json (preferred) or reward.txt into VerifierResult."""
    vdir = Path(verifier_dir)
    json_path = vdir / "reward.json"
    text_path = vdir / "reward.txt"

    if json_path.exists():
        return VerifierResult(rewards=parse_reward_json(json_path), metadata={"source": "reward.json"})
    if text_path.exists():
        return VerifierResult(rewards=parse_reward_text(text_path), metadata={"source": "reward.txt"})
    raise RewardFileNotFoundError(f"No reward file found at {text_path} or {json_path}")


def normalized_reward(result: VerifierResult, key: str = "reward") -> float:
    """Extract a [0.0, 1.0] normalized reward from VerifierResult, raising if invalid."""
    if not result.rewards:
        raise VerifierOutputParseError("VerifierResult contains no rewards")
    val = result.rewards.get(key) if key in result.rewards else next(iter(result.rewards.values()))
    num = float(val)
    if not math.isfinite(num):
        raise VerifierOutputParseError(f"Non-finite reward value: {num!r}")
    if num < 0.0 or num > 1.0:
        raise VerifierOutputParseError(f"Reward {num!r} out of normalized [0.0, 1.0] range")
    return num
