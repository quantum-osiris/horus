# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Preregistered HORUS empirical evaluations (S5)."""

from horus.experiments.memory_transfer import (
    CLEAN_SMOKE_TASKS,
    run_memory_transfer_smoke,
    verify_clean_corpus,
)

__all__ = [
    "CLEAN_SMOKE_TASKS",
    "run_memory_transfer_smoke",
    "verify_clean_corpus",
]
