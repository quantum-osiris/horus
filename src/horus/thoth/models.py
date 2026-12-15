# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Dataclasses representing the THOTH computational education progression chain."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Knowledge:
    """Foundational domain knowledge node."""

    id: str
    slug: str
    title: str
    domain: str
    content: str
    created_at: str


@dataclass(frozen=True)
class Skill:
    """Discrete measurable skill anchored to a Knowledge node."""

    id: str
    slug: str
    name: str
    knowledge_id: str
    level: str
    description: str


@dataclass(frozen=True)
class Lesson:
    """Ordered instructional unit targeting one Skill within a Course."""

    id: str
    course_id: str
    slug: str
    title: str
    order_index: int
    skill_id: str
    content: str


@dataclass(frozen=True)
class Course:
    """Compiled curriculum container of lessons, laboratories, and examinations."""

    id: str
    slug: str
    title: str
    description: str
    compiled_digest: str
    manifest_json: str
    created_at: str


@dataclass(frozen=True)
class Laboratory:
    """Executable programming laboratory separating public lab files from held-out tests."""

    id: str
    course_id: str
    lesson_id: str
    slug: str
    title: str
    instruction_md: str
    starter_code: str
    test_suite_code: str
    held_out_test_code: str
    reference_solution: str
    bundle_dir: str = ""
    bundle_digest: str = ""


@dataclass(frozen=True)
class LabRun:
    """Recorded execution of candidate code in the isolated THOTH lab sandbox."""

    id: str
    lab_id: str
    subject_id: str
    submission_code: str
    submission_sha256: str
    passed: bool
    tests_passed: int
    tests_total: int
    stdout: str
    stderr: str
    duration_ms: int
    capability_class: str
    is_fixture: bool
    receipt_id: str
    metadata_json: str
    created_at: str


@dataclass(frozen=True)
class Examination:
    """Held-out functional examination bound to one or more course laboratories."""

    id: str
    course_id: str
    slug: str
    title: str
    pass_threshold: float
    held_out_lab_ids_json: str


@dataclass(frozen=True)
class ExamAttempt:
    """Independent held-out grading outcome with strict provenance classification."""

    id: str
    exam_id: str
    subject_id: str
    score: float
    passed: bool
    capability_class: str
    is_fixture: bool
    receipt_id: str
    grading_report_json: str
    created_at: str


@dataclass(frozen=True)
class Qualification:
    """Skill qualification credential backed by a passed non-fixture exam attempt."""

    id: str
    subject_id: str
    skill_id: str
    exam_attempt_id: str
    credential_tier: str
    capability_class: str
    is_fixture: bool
    score: float
    awarded_at: str


@dataclass(frozen=True)
class Degree:
    """Course completion credential backed by verified skill qualifications and exam."""

    id: str
    subject_id: str
    course_id: str
    exam_attempt_id: str
    qualification_ids_json: str
    title: str
    credential_tier: str
    capability_class: str
    is_fixture: bool
    awarded_at: str


@dataclass(frozen=True)
class ProfessionalExperience:
    """Recorded applied engineering outcome optionally linked to workforce evaluation."""

    id: str
    subject_id: str
    project_name: str
    role_title: str
    outcome: str
    artifact_digest: str = ""
    verified_by_eval_id: str | None = None
    recorded_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)
