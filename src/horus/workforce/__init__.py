# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS Milestone H4: Computational Workforce & Qualification-Dependent Hiring."""

from horus.workforce.models import (
    LIFECYCLE_STAGES,
    VALID_CREDENTIAL_TIERS,
    VALID_HIRE_TIERS,
    VALID_PERMISSION_SCOPES,
    Agent,
    Assessment,
    Assignment,
    Competency,
    Evaluation,
    ExecutionPermission,
    Hire,
    Position,
)
from horus.workforce.permissions import (
    PermissionDeniedError,
    grant_permission,
    list_permissions,
    require_permission,
    revoke_permission,
)
from horus.workforce.service import (
    assess_agent,
    assign_agent,
    create_position,
    educate_agent,
    evaluate_assignment,
    examine_agent,
    get_status,
    hire_agent,
    improve_agent,
    qualify_agent,
    recruit_agent,
    synthesize_agent,
)

__all__ = [
    "LIFECYCLE_STAGES",
    "VALID_CREDENTIAL_TIERS",
    "VALID_HIRE_TIERS",
    "VALID_PERMISSION_SCOPES",
    "Agent",
    "Assessment",
    "Assignment",
    "Competency",
    "Evaluation",
    "ExecutionPermission",
    "Hire",
    "PermissionDeniedError",
    "Position",
    "assess_agent",
    "assign_agent",
    "create_position",
    "educate_agent",
    "evaluate_assignment",
    "examine_agent",
    "get_status",
    "grant_permission",
    "hire_agent",
    "improve_agent",
    "list_permissions",
    "qualify_agent",
    "recruit_agent",
    "require_permission",
    "revoke_permission",
    "synthesize_agent",
]
