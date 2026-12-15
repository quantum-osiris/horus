# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""THOTH native computational education pilot for Project HORUS."""

from __future__ import annotations

from horus.thoth.catalog import (
    PYTHON_FOUNDATIONS_COURSE_SLUG,
    PYTHON_FOUNDATIONS_EXAM_SLUG,
    list_catalog,
    load_manifest_file,
    python_foundations_manifest,
    seed_python_foundations,
)
from horus.thoth.compiler import compile_course_bundles, upsert_manifest
from horus.thoth.grader import grade_examination
from horus.thoth.models import (
    Course,
    Degree,
    ExamAttempt,
    Examination,
    Knowledge,
    Laboratory,
    LabRun,
    Lesson,
    ProfessionalExperience,
    Qualification,
    Skill,
)
from horus.thoth.sandbox import SandboxExecutionResult, run_in_sandbox
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    award_degree,
    compile_course,
    create_course,
    grade_exam,
    issue_course_qualifications,
    issue_qualification,
    list_credentials,
    record_professional_experience,
    run_lab,
)

__all__ = [
    "Course",
    "Degree",
    "ExamAttempt",
    "Examination",
    "FixtureCredentialBlockedError",
    "Knowledge",
    "LabRun",
    "Laboratory",
    "Lesson",
    "PYTHON_FOUNDATIONS_COURSE_SLUG",
    "PYTHON_FOUNDATIONS_EXAM_SLUG",
    "ProfessionalExperience",
    "Qualification",
    "SandboxExecutionResult",
    "Skill",
    "award_degree",
    "compile_course",
    "compile_course_bundles",
    "create_course",
    "grade_exam",
    "grade_examination",
    "issue_course_qualifications",
    "issue_qualification",
    "list_catalog",
    "list_credentials",
    "load_manifest_file",
    "python_foundations_manifest",
    "record_professional_experience",
    "run_in_sandbox",
    "run_lab",
    "seed_python_foundations",
    "upsert_manifest",
]
