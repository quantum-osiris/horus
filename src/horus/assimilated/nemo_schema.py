# SPDX-FileCopyrightText: Copyright (c) 2025-2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-FileCopyrightText: Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
#
# Adapted for Project HORUS from NVIDIA-NeMo/Gym (commit 1aa406079731b482b0823b740a175a8983344fed):
#   - nemo_gym/artifacts/rollout_rows.py (_rollout_for_export, NG_NO_GENERATION_METADATA)
#   - nemo_gym/agents/agent_outcome.py (AgentOutcome provenance separation)
# Modifications for HORUS:
#   - Pure-Python stdlib dataclass representation with HORUS `capability_class` and
#     `is_fixture` provenance fields so M5 `datasets/exporter.py` excludes fixture/unverified
#     records from SFT/RL training exports by default.

"""NeMo-Gym-derived rollout/reward JSONL dataset record contract."""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

VALID_CAPABILITY_CLASSES = frozenset(
    {"live_inference", "deterministic_verification", "fixture_driven", "unverified"}
)
TRAINING_ELIGIBLE_CLASSES = frozenset({"live_inference", "deterministic_verification"})


@dataclass(frozen=True)
class NeMoRolloutRecord:
    """Normalized rollout + verifier reward row aligned with NeMo Gym export contracts."""

    task_id: str
    messages: list[dict[str, str]]
    verifier_reward: float
    capability_class: str
    is_fixture: bool
    provenance: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.task_id or not self.task_id.strip():
            raise ValueError("task_id must be a non-empty string")
        if self.capability_class not in VALID_CAPABILITY_CLASSES:
            raise ValueError(f"Unsupported capability_class: {self.capability_class!r}")
        if self.capability_class == "fixture_driven" and not self.is_fixture:
            raise ValueError("fixture_driven record must have is_fixture=True")
        if self.capability_class != "fixture_driven" and self.is_fixture:
            raise ValueError("non-fixture capability_class cannot have is_fixture=True")
        if not math.isfinite(self.verifier_reward):
            raise ValueError(f"verifier_reward must be finite, got {self.verifier_reward!r}")
        if self.verifier_reward < 0.0 or self.verifier_reward > 1.0:
            raise ValueError(f"verifier_reward must be in [0.0, 1.0], got {self.verifier_reward!r}")
        if not self.messages:
            raise ValueError("messages must contain at least one chat turn")

    @property
    def is_training_eligible(self) -> bool:
        """Return True iff record is non-fixture and backed by live or deterministic verification."""
        return (not self.is_fixture) and (self.capability_class in TRAINING_ELIGIBLE_CLASSES)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def filter_training_rollouts(
    records: list[NeMoRolloutRecord],
    *,
    include_fixtures: bool = False,
) -> list[NeMoRolloutRecord]:
    """Filter rollout records, excluding fixture_driven and unverified rows by default."""
    if include_fixtures:
        return list(records)
    return [rec for rec in records if rec.is_training_eligible]
