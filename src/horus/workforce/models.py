# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Dataclasses and domain constants for the HORUS Computational Workforce."""

from __future__ import annotations

from dataclasses import dataclass

LIFECYCLE_STAGES: tuple[str, ...] = (
    "recruited",
    "assessed",
    "synthesized",
    "educated",
    "examined",
    "qualified",
    "hired",
    "assigned",
    "evaluated",
    "improved",
)

VALID_CREDENTIAL_TIERS: tuple[str, ...] = (
    "verified_credential",
    "non_credentialed_fixture",
)

VALID_HIRE_TIERS: tuple[str, ...] = (
    "production_qualified",
    "fixture_sandbox_only",
)

VALID_PERMISSION_SCOPES: tuple[str, ...] = (
    "read_workspace",
    "run_lab_sandbox",
    "propose_patch",
    "execute_assignment",
    "none",
)

RESTRICTED_FIXTURE_SCOPES: frozenset[str] = frozenset(
    {
        "propose_patch",
        "execute_assignment",
    }
)


def validate_normalized_score(value: float, *, field_name: str = "score") -> float:
    """Validate that a score, threshold, or proficiency is a float within [0.0, 1.0]."""
    num = float(value)
    if num < 0.0 or num > 1.0:
        raise ValueError(f"{field_name} must be within [0.0, 1.0], got {value!r}")
    return num


@dataclass(frozen=True)
class Agent:
    """Persistent synthesized computational worker identity decoupled from base weights."""

    agent_id: str
    name: str
    role_specialization: str
    base_model: str
    provider_hint: str
    synthesis_config_json: str
    lifecycle_stage: str
    identity_sha256: str
    created_at: str
    updated_at: str


@dataclass(frozen=True)
class Assessment:
    """Baseline capability assessment recorded for a workforce agent."""

    id: str
    agent_id: str
    assessment_type: str
    score: float
    passed: bool
    capability_class: str
    is_fixture: bool
    receipt_id: str
    details_json: str
    created_at: str


@dataclass(frozen=True)
class Competency:
    """Agent skill competency backed by a THOTH qualification."""

    id: str
    agent_id: str
    skill_slug: str
    proficiency: float
    qualification_id: str
    credential_tier: str
    capability_class: str
    is_fixture: bool
    established_at: str


@dataclass(frozen=True)
class Position:
    """Workforce role specification with normalized skill proficiency thresholds."""

    position_id: str
    title: str
    required_skills_json: str
    min_proficiency: float
    allow_fixture_hire: bool
    created_at: str


@dataclass(frozen=True)
class Hire:
    """Competency-matched appointment of an agent to a workforce position."""

    hire_id: str
    agent_id: str
    position_id: str
    hire_tier: str
    matched_competencies_json: str
    hired_at: str
    status: str


@dataclass(frozen=True)
class ExecutionPermission:
    """Explicitly granted execution capability separated from hiring."""

    permission_id: str
    agent_id: str
    hire_id: str
    scope: str
    granted_by: str
    is_active: bool
    granted_at: str
    revoked_at: str | None = None


@dataclass(frozen=True)
class Assignment:
    """Project task assigned to a hired and authorized agent with pre-work memory refs."""

    assignment_id: str
    hire_id: str
    agent_id: str
    project_slug: str
    task_description: str
    pre_work_memory_ids_json: str
    status: str
    assigned_at: str
    completed_at: str | None = None


@dataclass(frozen=True)
class Evaluation:
    """Post-assignment evaluation driving professional experience and agent improvement."""

    eval_id: str
    assignment_id: str
    agent_id: str
    passed: bool
    score: float
    capability_class: str
    feedback: str
    improvement_action: str
    evaluated_at: str
