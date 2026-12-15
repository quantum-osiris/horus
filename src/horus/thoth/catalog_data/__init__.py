# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Self-contained THOTH curriculum datasets (zero runtime dependency on upstream/)."""

from __future__ import annotations

from horus.thoth.catalog_data.python_foundations import (
    EXERCISM_ATTRIBUTION,
    PYTHON_FOUNDATIONS_EXERCISES,
    ExercismExercisePayload,
    get_exercise_payload,
)

__all__ = [
    "EXERCISM_ATTRIBUTION",
    "PYTHON_FOUNDATIONS_EXERCISES",
    "ExercismExercisePayload",
    "get_exercise_payload",
]
