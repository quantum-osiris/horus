"""Track A competitive benchmarking and local-model qualification for Project HORUS."""

from horus.benchmarks.competitive import (
    ALL_BENCHMARK_TASKS,
    DIAGNOSTIC_TASKS,
    HELDOUT_TASKS,
    list_diagnostic_tasks,
    list_tasks,
    qualify_local_models,
    run_track_a_benchmark,
)

__all__ = [
    "ALL_BENCHMARK_TASKS",
    "DIAGNOSTIC_TASKS",
    "HELDOUT_TASKS",
    "list_diagnostic_tasks",
    "list_tasks",
    "qualify_local_models",
    "run_track_a_benchmark",
]
