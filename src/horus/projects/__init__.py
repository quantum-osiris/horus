# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS persistent project lifecycle, event detection, bounded scheduler, and intent tracking (S4)."""

from horus.projects.service import (
    cancel_task,
    enqueue_gap_proposal,
    enqueue_operator_task,
    inspect_queue,
    list_operator_intents,
    list_projects,
    manual_assign_task,
    pause_project,
    pause_task,
    poll_project_events,
    record_operator_intent,
    register_project,
    resume_project,
    select_qualified_employee,
    tick_scheduler,
)

__all__ = [
    "cancel_task",
    "enqueue_gap_proposal",
    "enqueue_operator_task",
    "inspect_queue",
    "list_operator_intents",
    "list_projects",
    "manual_assign_task",
    "pause_project",
    "pause_task",
    "poll_project_events",
    "record_operator_intent",
    "register_project",
    "resume_project",
    "select_qualified_employee",
    "tick_scheduler",
]
