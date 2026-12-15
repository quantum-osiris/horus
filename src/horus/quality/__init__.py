# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS-SES-001 Engineering Quality Directorate (EQD, SYS-031..SYS-040)."""

from horus.quality.context import build_project_context, format_prompt_context
from horus.quality.service import (
    EQD_PQE_EXAM_SLUG,
    EQD_QCA_EXAM_SLUG,
    bind_task_requirements,
    get_task_requirements,
    inspect_cross_repo_quality,
    list_quality_findings,
    list_quality_reviews,
    register_platform_tools,
    run_eqd_pipeline,
    run_independent_qc_review,
    seed_eqd_roles_and_qualifications,
    update_requirement_status,
)
from horus.quality.verifier import discover_verification_tools, run_deterministic_quality_checks

__all__ = [
    "EQD_PQE_EXAM_SLUG",
    "EQD_QCA_EXAM_SLUG",
    "bind_task_requirements",
    "build_project_context",
    "discover_verification_tools",
    "format_prompt_context",
    "get_task_requirements",
    "inspect_cross_repo_quality",
    "list_quality_findings",
    "list_quality_reviews",
    "register_platform_tools",
    "run_deterministic_quality_checks",
    "run_eqd_pipeline",
    "run_independent_qc_review",
    "seed_eqd_roles_and_qualifications",
    "update_requirement_status",
]
