# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Cohesive SQLite persistence, FTS5 search, and anti-fixture-laundering triggers."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from horus.config import default_db_path

SCHEMA_SQL = """
-- ---------------------------------------------------------------------------
-- 5.1 Inference Receipts & Capability Provenance
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS inference_receipts (
    receipt_id TEXT PRIMARY KEY,
    provider TEXT NOT NULL CHECK (provider IN ('ollama','litert_lm','fixture','deterministic')),
    model TEXT NOT NULL,
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    prompt_sha256 TEXT NOT NULL,
    response_sha256 TEXT NOT NULL,
    request_json TEXT NOT NULL,
    response_text TEXT NOT NULL,
    latency_ms INTEGER NOT NULL CHECK (latency_ms >= 0),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    CHECK ((capability_class = 'fixture_driven' AND is_fixture = 1) OR (capability_class != 'fixture_driven' AND is_fixture = 0)),
    CHECK ((provider = 'fixture' AND capability_class = 'fixture_driven' AND is_fixture = 1) OR provider != 'fixture')
);

CREATE TRIGGER IF NOT EXISTS trg_receipt_block_provenance_update
BEFORE UPDATE ON inference_receipts
BEGIN
    SELECT RAISE(ABORT, 'inference_receipts provenance fields (provider, capability_class, is_fixture) are immutable')
    WHERE OLD.provider != NEW.provider
       OR OLD.capability_class != NEW.capability_class
       OR OLD.is_fixture != NEW.is_fixture;
END;

CREATE TRIGGER IF NOT EXISTS trg_receipt_block_content_update
BEFORE UPDATE ON inference_receipts
BEGIN
    SELECT RAISE(ABORT, 'inference_receipts content fields (model, hashes, request, response, metadata) are immutable')
    WHERE OLD.model != NEW.model
       OR OLD.prompt_sha256 != NEW.prompt_sha256
       OR OLD.response_sha256 != NEW.response_sha256
       OR OLD.request_json != NEW.request_json
       OR OLD.response_text != NEW.response_text
       OR OLD.metadata_json != NEW.metadata_json;
END;

-- INSERT OR REPLACE deletes the existing row and inserts a new one, so BEFORE UPDATE
-- triggers never fire, and DELETE triggers fire only under PRAGMA recursive_triggers.
-- These two triggers do not depend on any per-connection pragma: a receipt_id can never
-- be written twice, and a receipt row can never be deleted (and re-inserted).
CREATE TRIGGER IF NOT EXISTS trg_receipt_block_rewrite_insert
BEFORE INSERT ON inference_receipts
WHEN EXISTS (SELECT 1 FROM inference_receipts r WHERE r.receipt_id = NEW.receipt_id)
BEGIN
    SELECT RAISE(ABORT, 'inference_receipts rows are immutable; an existing receipt_id cannot be rewritten (INSERT OR REPLACE)');
END;

CREATE TRIGGER IF NOT EXISTS trg_receipt_block_delete
BEFORE DELETE ON inference_receipts
BEGIN
    SELECT RAISE(ABORT, 'inference_receipts rows cannot be deleted');
END;

-- ---------------------------------------------------------------------------
-- 5.2 THOTH Educational Progression Tables
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS thoth_knowledge (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    domain TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS thoth_skills (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    knowledge_id TEXT NOT NULL REFERENCES thoth_knowledge(id),
    level TEXT NOT NULL,
    description TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS thoth_courses (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    description TEXT NOT NULL,
    compiled_digest TEXT NOT NULL DEFAULT '',
    manifest_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS thoth_lessons (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES thoth_courses(id),
    slug TEXT NOT NULL,
    title TEXT NOT NULL,
    order_index INTEGER NOT NULL,
    skill_id TEXT NOT NULL REFERENCES thoth_skills(id),
    content TEXT NOT NULL,
    UNIQUE(course_id, slug)
);

CREATE TABLE IF NOT EXISTS thoth_laboratories (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES thoth_courses(id),
    lesson_id TEXT NOT NULL REFERENCES thoth_lessons(id),
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    instruction_md TEXT NOT NULL,
    starter_code TEXT NOT NULL,
    test_suite_code TEXT NOT NULL,
    held_out_test_code TEXT NOT NULL,
    reference_solution TEXT NOT NULL,
    bundle_dir TEXT NOT NULL DEFAULT '',
    bundle_digest TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS thoth_lab_runs (
    id TEXT PRIMARY KEY,
    lab_id TEXT NOT NULL REFERENCES thoth_laboratories(id),
    subject_id TEXT NOT NULL,
    submission_code TEXT NOT NULL,
    submission_sha256 TEXT NOT NULL,
    passed INTEGER NOT NULL CHECK (passed IN (0,1)),
    tests_passed INTEGER NOT NULL CHECK (tests_passed >= 0),
    tests_total INTEGER NOT NULL CHECK (tests_total >= 0),
    stdout TEXT NOT NULL DEFAULT '',
    stderr TEXT NOT NULL DEFAULT '',
    duration_ms INTEGER NOT NULL CHECK (duration_ms >= 0),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    receipt_id TEXT NOT NULL REFERENCES inference_receipts(receipt_id),
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    CHECK ((capability_class = 'fixture_driven' AND is_fixture = 1) OR (capability_class != 'fixture_driven' AND is_fixture = 0))
);

CREATE TRIGGER IF NOT EXISTS trg_lab_run_receipt_insert
BEFORE INSERT ON thoth_lab_runs
BEGIN
    SELECT RAISE(ABORT, 'fixture receipt cannot be laundered into non-fixture lab run')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND (r.is_fixture = 1 OR r.capability_class = 'fixture_driven')
    )
    AND (NEW.is_fixture = 0 OR NEW.capability_class != 'fixture_driven');

    SELECT RAISE(ABORT, 'unverified receipt cannot back verified lab run')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND r.capability_class = 'unverified'
    )
    AND NEW.capability_class IN ('deterministic_verification', 'live_inference');
END;

CREATE TRIGGER IF NOT EXISTS trg_lab_run_receipt_update
BEFORE UPDATE ON thoth_lab_runs
BEGIN
    SELECT RAISE(ABORT, 'fixture receipt cannot be laundered into non-fixture lab run')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND (r.is_fixture = 1 OR r.capability_class = 'fixture_driven')
    )
    AND (NEW.is_fixture = 0 OR NEW.capability_class != 'fixture_driven');

    SELECT RAISE(ABORT, 'unverified receipt cannot back verified lab run')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND r.capability_class = 'unverified'
    )
    AND NEW.capability_class IN ('deterministic_verification', 'live_inference');
END;

CREATE TABLE IF NOT EXISTS thoth_examinations (
    id TEXT PRIMARY KEY,
    course_id TEXT NOT NULL REFERENCES thoth_courses(id),
    slug TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    pass_threshold REAL NOT NULL CHECK (pass_threshold >= 0.0 AND pass_threshold <= 1.0),
    held_out_lab_ids_json TEXT NOT NULL DEFAULT '[]'
);

CREATE TABLE IF NOT EXISTS thoth_exam_attempts (
    id TEXT PRIMARY KEY,
    exam_id TEXT NOT NULL REFERENCES thoth_examinations(id),
    subject_id TEXT NOT NULL,
    score REAL NOT NULL CHECK (score >= 0.0 AND score <= 1.0),
    passed INTEGER NOT NULL CHECK (passed IN (0,1)),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    receipt_id TEXT NOT NULL REFERENCES inference_receipts(receipt_id),
    grading_report_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    CHECK ((capability_class = 'fixture_driven' AND is_fixture = 1) OR (capability_class != 'fixture_driven' AND is_fixture = 0))
);

CREATE TRIGGER IF NOT EXISTS trg_exam_attempt_receipt_insert
BEFORE INSERT ON thoth_exam_attempts
BEGIN
    SELECT RAISE(ABORT, 'fixture receipt provenance cannot be laundered to non-fixture exam attempt')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND (r.is_fixture = 1 OR r.capability_class = 'fixture_driven')
    )
    AND (NEW.is_fixture = 0 OR NEW.capability_class != 'fixture_driven');

    SELECT RAISE(ABORT, 'unverified receipt cannot back verified exam attempt')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND r.capability_class = 'unverified'
    )
    AND NEW.capability_class IN ('deterministic_verification', 'live_inference');
END;

CREATE TRIGGER IF NOT EXISTS trg_exam_attempt_receipt_update
BEFORE UPDATE ON thoth_exam_attempts
BEGIN
    SELECT RAISE(ABORT, 'fixture receipt provenance cannot be laundered to non-fixture exam attempt')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND (r.is_fixture = 1 OR r.capability_class = 'fixture_driven')
    )
    AND (NEW.is_fixture = 0 OR NEW.capability_class != 'fixture_driven');

    SELECT RAISE(ABORT, 'unverified receipt cannot back verified exam attempt')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND r.capability_class = 'unverified'
    )
    AND NEW.capability_class IN ('deterministic_verification', 'live_inference');
END;

CREATE TABLE IF NOT EXISTS thoth_exam_receipt_bindings (
    receipt_id TEXT PRIMARY KEY REFERENCES inference_receipts(receipt_id),
    exam_attempt_id TEXT NOT NULL REFERENCES thoth_exam_attempts(id),
    exam_slug TEXT NOT NULL,
    lab_slug TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    model TEXT NOT NULL,
    model_digest TEXT NOT NULL DEFAULT '',
    submission_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS thoth_qualifications (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    skill_id TEXT NOT NULL REFERENCES thoth_skills(id),
    exam_attempt_id TEXT NOT NULL REFERENCES thoth_exam_attempts(id),
    credential_tier TEXT NOT NULL CHECK (credential_tier IN ('verified_credential','non_credentialed_fixture')),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    score REAL NOT NULL CHECK (score >= 0.0 AND score <= 1.0),
    awarded_at TEXT NOT NULL,
    CHECK ((capability_class = 'fixture_driven' AND is_fixture = 1) OR (capability_class != 'fixture_driven' AND is_fixture = 0))
);

CREATE TRIGGER IF NOT EXISTS trg_qual_block_fixture_insert
BEFORE INSERT ON thoth_qualifications
WHEN NEW.credential_tier = 'verified_credential'
BEGIN
    SELECT RAISE(ABORT, 'fixture_driven or unverified run cannot award verified_credential qualification')
    WHERE NEW.is_fixture = 1
       OR NEW.capability_class IN ('fixture_driven', 'unverified');

    SELECT RAISE(ABORT, 'verified_credential qualification requires passed non-fixture exam attempt for subject')
    WHERE NOT EXISTS (
        SELECT 1 FROM thoth_exam_attempts a
        WHERE a.id = NEW.exam_attempt_id
          AND a.subject_id = NEW.subject_id
          AND a.passed = 1
          AND a.is_fixture = 0
          AND a.capability_class IN ('deterministic_verification', 'live_inference')
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_qual_block_fixture_update
BEFORE UPDATE ON thoth_qualifications
WHEN NEW.credential_tier = 'verified_credential'
BEGIN
    SELECT RAISE(ABORT, 'fixture_driven or unverified run cannot award verified_credential qualification')
    WHERE NEW.is_fixture = 1
       OR NEW.capability_class IN ('fixture_driven', 'unverified');

    SELECT RAISE(ABORT, 'verified_credential qualification requires passed non-fixture exam attempt for subject')
    WHERE NOT EXISTS (
        SELECT 1 FROM thoth_exam_attempts a
        WHERE a.id = NEW.exam_attempt_id
          AND a.subject_id = NEW.subject_id
          AND a.passed = 1
          AND a.is_fixture = 0
          AND a.capability_class IN ('deterministic_verification', 'live_inference')
    );
END;

CREATE TABLE IF NOT EXISTS thoth_degrees (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    course_id TEXT NOT NULL REFERENCES thoth_courses(id),
    exam_attempt_id TEXT NOT NULL REFERENCES thoth_exam_attempts(id),
    qualification_ids_json TEXT NOT NULL,
    title TEXT NOT NULL,
    credential_tier TEXT NOT NULL CHECK (credential_tier IN ('verified_credential','non_credentialed_fixture')),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    awarded_at TEXT NOT NULL,
    CHECK ((capability_class = 'fixture_driven' AND is_fixture = 1) OR (capability_class != 'fixture_driven' AND is_fixture = 0))
);

CREATE TRIGGER IF NOT EXISTS trg_degree_block_fixture_insert
BEFORE INSERT ON thoth_degrees
BEGIN
    SELECT RAISE(ABORT, 'degree qualification_ids_json must be a non-empty JSON array')
    WHERE json_valid(NEW.qualification_ids_json) != 1
       OR json_type(NEW.qualification_ids_json) != 'array'
       OR json_array_length(NEW.qualification_ids_json) = 0;

    SELECT RAISE(ABORT, 'every qualification_id in degree must resolve to a qualification for subject')
    WHERE EXISTS (
        SELECT 1 FROM json_each(NEW.qualification_ids_json) j
        WHERE NOT EXISTS (
            SELECT 1 FROM thoth_qualifications q
            WHERE q.id = j.value
              AND q.subject_id = NEW.subject_id
        )
    );

    SELECT RAISE(ABORT, 'fixture_driven or unverified run cannot award verified_credential degree')
    WHERE NEW.credential_tier = 'verified_credential'
      AND (
          NEW.is_fixture = 1
          OR NEW.capability_class IN ('fixture_driven', 'unverified')
      );

    SELECT RAISE(ABORT, 'verified_credential degree requires passed non-fixture exam attempt for subject')
    WHERE NEW.credential_tier = 'verified_credential'
      AND NOT EXISTS (
          SELECT 1 FROM thoth_exam_attempts a
          WHERE a.id = NEW.exam_attempt_id
            AND a.subject_id = NEW.subject_id
            AND a.passed = 1
            AND a.is_fixture = 0
            AND a.capability_class IN ('deterministic_verification', 'live_inference')
      );

    SELECT RAISE(ABORT, 'verified_credential degree requires all referenced qualifications to be verified_credential')
    WHERE NEW.credential_tier = 'verified_credential'
      AND EXISTS (
          SELECT 1 FROM json_each(NEW.qualification_ids_json) j
          WHERE NOT EXISTS (
              SELECT 1 FROM thoth_qualifications q
              WHERE q.id = j.value
                AND q.subject_id = NEW.subject_id
                AND q.credential_tier = 'verified_credential'
                AND q.is_fixture = 0
          )
      );
END;

CREATE TRIGGER IF NOT EXISTS trg_degree_block_fixture_update
BEFORE UPDATE ON thoth_degrees
BEGIN
    SELECT RAISE(ABORT, 'degree qualification_ids_json must be a non-empty JSON array')
    WHERE json_valid(NEW.qualification_ids_json) != 1
       OR json_type(NEW.qualification_ids_json) != 'array'
       OR json_array_length(NEW.qualification_ids_json) = 0;

    SELECT RAISE(ABORT, 'every qualification_id in degree must resolve to a qualification for subject')
    WHERE EXISTS (
        SELECT 1 FROM json_each(NEW.qualification_ids_json) j
        WHERE NOT EXISTS (
            SELECT 1 FROM thoth_qualifications q
            WHERE q.id = j.value
              AND q.subject_id = NEW.subject_id
        )
    );

    SELECT RAISE(ABORT, 'fixture_driven or unverified run cannot award verified_credential degree')
    WHERE NEW.credential_tier = 'verified_credential'
      AND (
          NEW.is_fixture = 1
          OR NEW.capability_class IN ('fixture_driven', 'unverified')
      );

    SELECT RAISE(ABORT, 'verified_credential degree requires passed non-fixture exam attempt for subject')
    WHERE NEW.credential_tier = 'verified_credential'
      AND NOT EXISTS (
          SELECT 1 FROM thoth_exam_attempts a
          WHERE a.id = NEW.exam_attempt_id
            AND a.subject_id = NEW.subject_id
            AND a.passed = 1
            AND a.is_fixture = 0
            AND a.capability_class IN ('deterministic_verification', 'live_inference')
      );

    SELECT RAISE(ABORT, 'verified_credential degree requires all referenced qualifications to be verified_credential')
    WHERE NEW.credential_tier = 'verified_credential'
      AND EXISTS (
          SELECT 1 FROM json_each(NEW.qualification_ids_json) j
          WHERE NOT EXISTS (
              SELECT 1 FROM thoth_qualifications q
              WHERE q.id = j.value
                AND q.subject_id = NEW.subject_id
                AND q.credential_tier = 'verified_credential'
                AND q.is_fixture = 0
          )
      );
END;

-- ---------------------------------------------------------------------------
-- 5.3 Workforce Lifecycle Tables
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS workforce_agents (
    agent_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    role_specialization TEXT NOT NULL,
    base_model TEXT NOT NULL,
    provider_hint TEXT NOT NULL DEFAULT 'auto',
    synthesis_config_json TEXT NOT NULL DEFAULT '{}',
    lifecycle_stage TEXT NOT NULL,
    identity_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workforce_assessments (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES workforce_agents(agent_id),
    assessment_type TEXT NOT NULL,
    score REAL NOT NULL CHECK (score >= 0.0 AND score <= 1.0),
    passed INTEGER NOT NULL CHECK (passed IN (0,1)),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    receipt_id TEXT NOT NULL REFERENCES inference_receipts(receipt_id),
    details_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    CHECK ((capability_class = 'fixture_driven' AND is_fixture = 1) OR (capability_class != 'fixture_driven' AND is_fixture = 0))
);

CREATE TRIGGER IF NOT EXISTS trg_assessment_receipt_insert
BEFORE INSERT ON workforce_assessments
BEGIN
    SELECT RAISE(ABORT, 'fixture receipt provenance cannot be laundered to non-fixture assessment')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND (r.is_fixture = 1 OR r.capability_class = 'fixture_driven')
    )
    AND (NEW.is_fixture = 0 OR NEW.capability_class != 'fixture_driven');

    SELECT RAISE(ABORT, 'unverified receipt cannot back verified assessment')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND r.capability_class = 'unverified'
    )
    AND NEW.capability_class IN ('deterministic_verification', 'live_inference');
END;

CREATE TRIGGER IF NOT EXISTS trg_assessment_receipt_update
BEFORE UPDATE ON workforce_assessments
BEGIN
    SELECT RAISE(ABORT, 'fixture receipt provenance cannot be laundered to non-fixture assessment')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND (r.is_fixture = 1 OR r.capability_class = 'fixture_driven')
    )
    AND (NEW.is_fixture = 0 OR NEW.capability_class != 'fixture_driven');

    SELECT RAISE(ABORT, 'unverified receipt cannot back verified assessment')
    WHERE EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND r.capability_class = 'unverified'
    )
    AND NEW.capability_class IN ('deterministic_verification', 'live_inference');
END;

CREATE TABLE IF NOT EXISTS workforce_competencies (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES workforce_agents(agent_id),
    skill_slug TEXT NOT NULL,
    proficiency REAL NOT NULL CHECK (proficiency >= 0.0 AND proficiency <= 1.0),
    qualification_id TEXT NOT NULL REFERENCES thoth_qualifications(id),
    credential_tier TEXT NOT NULL CHECK (credential_tier IN ('verified_credential','non_credentialed_fixture')),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    established_at TEXT NOT NULL,
    UNIQUE(agent_id, skill_slug, credential_tier),
    CHECK ((capability_class = 'fixture_driven' AND is_fixture = 1) OR (capability_class != 'fixture_driven' AND is_fixture = 0))
);

CREATE TRIGGER IF NOT EXISTS trg_comp_block_fixture_insert
BEFORE INSERT ON workforce_competencies
BEGIN
    SELECT RAISE(ABORT, 'workforce competency qualification_id must belong to NEW.agent_id')
    WHERE NOT EXISTS (
        SELECT 1 FROM thoth_qualifications q
        WHERE q.id = NEW.qualification_id
          AND q.subject_id = NEW.agent_id
    );

    SELECT RAISE(ABORT, 'fixture_driven or unverified competency cannot be verified_credential')
    WHERE NEW.credential_tier = 'verified_credential'
      AND (
          NEW.is_fixture = 1
          OR NEW.capability_class IN ('fixture_driven', 'unverified')
      );

    SELECT RAISE(ABORT, 'verified_credential competency requires verified_credential qualification owned by agent')
    WHERE NEW.credential_tier = 'verified_credential'
      AND NOT EXISTS (
          SELECT 1 FROM thoth_qualifications q
          WHERE q.id = NEW.qualification_id
            AND q.subject_id = NEW.agent_id
            AND q.credential_tier = 'verified_credential'
            AND q.is_fixture = 0
      );
END;

CREATE TRIGGER IF NOT EXISTS trg_comp_block_fixture_update
BEFORE UPDATE ON workforce_competencies
BEGIN
    SELECT RAISE(ABORT, 'workforce competency qualification_id must belong to NEW.agent_id')
    WHERE NOT EXISTS (
        SELECT 1 FROM thoth_qualifications q
        WHERE q.id = NEW.qualification_id
          AND q.subject_id = NEW.agent_id
    );

    SELECT RAISE(ABORT, 'fixture_driven or unverified competency cannot be verified_credential')
    WHERE NEW.credential_tier = 'verified_credential'
      AND (
          NEW.is_fixture = 1
          OR NEW.capability_class IN ('fixture_driven', 'unverified')
      );

    SELECT RAISE(ABORT, 'verified_credential competency requires verified_credential qualification owned by agent')
    WHERE NEW.credential_tier = 'verified_credential'
      AND NOT EXISTS (
          SELECT 1 FROM thoth_qualifications q
          WHERE q.id = NEW.qualification_id
            AND q.subject_id = NEW.agent_id
            AND q.credential_tier = 'verified_credential'
            AND q.is_fixture = 0
      );
END;

CREATE TABLE IF NOT EXISTS workforce_positions (
    position_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    required_skills_json TEXT NOT NULL,
    min_proficiency REAL NOT NULL CHECK (min_proficiency >= 0.0 AND min_proficiency <= 1.0),
    allow_fixture_hire INTEGER NOT NULL DEFAULT 0 CHECK (allow_fixture_hire IN (0,1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workforce_hires (
    hire_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES workforce_agents(agent_id),
    position_id TEXT NOT NULL REFERENCES workforce_positions(position_id),
    hire_tier TEXT NOT NULL CHECK (hire_tier IN ('production_qualified','fixture_sandbox_only')),
    matched_competencies_json TEXT NOT NULL,
    hired_at TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_hire_block_fixture_insert
BEFORE INSERT ON workforce_hires
BEGIN
    SELECT RAISE(ABORT, 'position requires production_qualified hire when allow_fixture_hire=0')
    WHERE EXISTS (
        SELECT 1 FROM workforce_positions p
        WHERE p.position_id = NEW.position_id
          AND p.allow_fixture_hire = 0
    )
    AND NEW.hire_tier != 'production_qualified';

    SELECT RAISE(ABORT, 'matched_competencies_json must be a non-empty JSON array')
    WHERE json_valid(NEW.matched_competencies_json) != 1
       OR json_type(NEW.matched_competencies_json) != 'array'
       OR json_array_length(NEW.matched_competencies_json) = 0;

    SELECT RAISE(ABORT, 'every matched competency ID must belong to the hired agent')
    WHERE EXISTS (
        SELECT 1 FROM json_each(NEW.matched_competencies_json) j
        WHERE NOT EXISTS (
            SELECT 1 FROM workforce_competencies c
            WHERE c.id = j.value
              AND c.agent_id = NEW.agent_id
        )
    );

    SELECT RAISE(ABORT, 'production_qualified hire requires verified_credential non-fixture competencies')
    WHERE NEW.hire_tier = 'production_qualified'
      AND EXISTS (
          SELECT 1 FROM json_each(NEW.matched_competencies_json) j
          WHERE NOT EXISTS (
              SELECT 1 FROM workforce_competencies c
              WHERE c.id = j.value
                AND c.agent_id = NEW.agent_id
                AND c.credential_tier = 'verified_credential'
                AND c.is_fixture = 0
          )
      );
END;

CREATE TRIGGER IF NOT EXISTS trg_hire_block_fixture_update
BEFORE UPDATE ON workforce_hires
BEGIN
    SELECT RAISE(ABORT, 'position requires production_qualified hire when allow_fixture_hire=0')
    WHERE EXISTS (
        SELECT 1 FROM workforce_positions p
        WHERE p.position_id = NEW.position_id
          AND p.allow_fixture_hire = 0
    )
    AND NEW.hire_tier != 'production_qualified';

    SELECT RAISE(ABORT, 'matched_competencies_json must be a non-empty JSON array')
    WHERE json_valid(NEW.matched_competencies_json) != 1
       OR json_type(NEW.matched_competencies_json) != 'array'
       OR json_array_length(NEW.matched_competencies_json) = 0;

    SELECT RAISE(ABORT, 'every matched competency ID must belong to the hired agent')
    WHERE EXISTS (
        SELECT 1 FROM json_each(NEW.matched_competencies_json) j
        WHERE NOT EXISTS (
            SELECT 1 FROM workforce_competencies c
            WHERE c.id = j.value
              AND c.agent_id = NEW.agent_id
        )
    );

    SELECT RAISE(ABORT, 'production_qualified hire requires verified_credential non-fixture competencies')
    WHERE NEW.hire_tier = 'production_qualified'
      AND EXISTS (
          SELECT 1 FROM json_each(NEW.matched_competencies_json) j
          WHERE NOT EXISTS (
              SELECT 1 FROM workforce_competencies c
              WHERE c.id = j.value
                AND c.agent_id = NEW.agent_id
                AND c.credential_tier = 'verified_credential'
                AND c.is_fixture = 0
          )
      );
END;

CREATE TABLE IF NOT EXISTS workforce_execution_permissions (
    permission_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL REFERENCES workforce_agents(agent_id),
    hire_id TEXT NOT NULL REFERENCES workforce_hires(hire_id),
    scope TEXT NOT NULL CHECK (scope IN ('read_workspace','run_lab_sandbox','propose_patch','execute_assignment','none')),
    granted_by TEXT NOT NULL,
    is_active INTEGER NOT NULL CHECK (is_active IN (0,1)),
    granted_at TEXT NOT NULL,
    revoked_at TEXT
);

CREATE TRIGGER IF NOT EXISTS trg_perm_block_fixture_insert
BEFORE INSERT ON workforce_execution_permissions
BEGIN
    SELECT RAISE(ABORT, 'execution permission hire_id must belong to NEW.agent_id')
    WHERE NOT EXISTS (
        SELECT 1 FROM workforce_hires h
        WHERE h.hire_id = NEW.hire_id
          AND h.agent_id = NEW.agent_id
    );

    SELECT RAISE(ABORT, 'fixture_sandbox_only hire cannot hold propose_patch or execute_assignment permission')
    WHERE NEW.scope IN ('propose_patch', 'execute_assignment')
      AND EXISTS (
          SELECT 1 FROM workforce_hires h
          WHERE h.hire_id = NEW.hire_id
            AND h.hire_tier = 'fixture_sandbox_only'
      );
END;

CREATE TRIGGER IF NOT EXISTS trg_perm_block_fixture_update
BEFORE UPDATE ON workforce_execution_permissions
BEGIN
    SELECT RAISE(ABORT, 'execution permission hire_id must belong to NEW.agent_id')
    WHERE NOT EXISTS (
        SELECT 1 FROM workforce_hires h
        WHERE h.hire_id = NEW.hire_id
          AND h.agent_id = NEW.agent_id
    );

    SELECT RAISE(ABORT, 'fixture_sandbox_only hire cannot hold propose_patch or execute_assignment permission')
    WHERE NEW.scope IN ('propose_patch', 'execute_assignment')
      AND EXISTS (
          SELECT 1 FROM workforce_hires h
          WHERE h.hire_id = NEW.hire_id
            AND h.hire_tier = 'fixture_sandbox_only'
      );
END;

CREATE TABLE IF NOT EXISTS workforce_assignments (
    assignment_id TEXT PRIMARY KEY,
    hire_id TEXT NOT NULL REFERENCES workforce_hires(hire_id),
    agent_id TEXT NOT NULL REFERENCES workforce_agents(agent_id),
    project_slug TEXT NOT NULL,
    task_description TEXT NOT NULL,
    task_id TEXT NOT NULL DEFAULT '',
    candidate_workspace TEXT NOT NULL DEFAULT '',
    required_new_tests_json TEXT NOT NULL DEFAULT '[]',
    permitted_files_json TEXT NOT NULL DEFAULT '[]',
    pre_work_memory_ids_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL,
    assigned_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS workforce_evaluations (
    eval_id TEXT PRIMARY KEY,
    assignment_id TEXT NOT NULL REFERENCES workforce_assignments(assignment_id),
    agent_id TEXT NOT NULL REFERENCES workforce_agents(agent_id),
    passed INTEGER NOT NULL CHECK (passed IN (0,1)),
    score REAL NOT NULL CHECK (score >= 0.0 AND score <= 1.0),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    feedback TEXT NOT NULL DEFAULT '',
    improvement_action TEXT NOT NULL DEFAULT '',
    artifact_digest TEXT NOT NULL DEFAULT '',
    verification_receipt_id TEXT,
    evaluated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS thoth_professional_experience (
    id TEXT PRIMARY KEY,
    subject_id TEXT NOT NULL,
    project_name TEXT NOT NULL,
    role_title TEXT NOT NULL,
    outcome TEXT NOT NULL,
    artifact_digest TEXT NOT NULL DEFAULT '',
    verified_by_eval_id TEXT REFERENCES workforce_evaluations(eval_id),
    recorded_at TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- 5.4 Institutional Memory & Experience Tables
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS memory_entries (
    id TEXT PRIMARY KEY,
    category TEXT NOT NULL CHECK (category IN (
        'repository_architecture',
        'operator_objectives',
        'engineering_decisions',
        'successful_solutions',
        'failed_approaches',
        'scientific_knowledge',
        'educational_material',
        'professional_experience'
    )),
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    source_ref TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    confidence REAL NOT NULL DEFAULT 1.0 CHECK (confidence >= 0.0 AND confidence <= 1.0),
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','stale','superseded','deleted')),
    stale_after_s INTEGER CHECK (stale_after_s IS NULL OR stale_after_s >= 0),
    revalidated_at TEXT,
    capability_class TEXT NOT NULL DEFAULT 'unverified' CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL DEFAULT 0 CHECK (is_fixture IN (0,1)),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
    entry_id UNINDEXED,
    category UNINDEXED,
    title,
    content,
    tags,
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS trg_memory_fts_insert
AFTER INSERT ON memory_entries
WHEN NEW.status IN ('active', 'stale')
BEGIN
    INSERT INTO memory_fts(entry_id, category, title, content, tags)
    VALUES (NEW.id, NEW.category, NEW.title, NEW.content, NEW.tags_json);
END;

CREATE TRIGGER IF NOT EXISTS trg_memory_fts_update
AFTER UPDATE ON memory_entries
BEGIN
    DELETE FROM memory_fts WHERE entry_id = OLD.id;
    INSERT INTO memory_fts(entry_id, category, title, content, tags)
    SELECT NEW.id, NEW.category, NEW.title, NEW.content, NEW.tags_json
    WHERE NEW.status IN ('active', 'stale');
END;

CREATE TRIGGER IF NOT EXISTS trg_memory_fts_delete
AFTER DELETE ON memory_entries
BEGIN
    DELETE FROM memory_fts WHERE entry_id = OLD.id;
END;

CREATE TABLE IF NOT EXISTS memory_history (
    id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL,
    old_content TEXT,
    new_content TEXT,
    event TEXT NOT NULL,
    actor_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    is_deleted INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0,1)),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS experience_records (
    id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    task_type TEXT NOT NULL,
    context_summary TEXT NOT NULL,
    action_summary TEXT NOT NULL,
    outcome TEXT NOT NULL,
    score REAL NOT NULL CHECK (score >= 0.0 AND score <= 1.0),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    lesson_learned TEXT NOT NULL,
    promoted_memory_id TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verification_receipts (
    receipt_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    workspace_path TEXT NOT NULL,
    command_argv_json TEXT NOT NULL,
    returncode INTEGER NOT NULL,
    signal_num INTEGER,
    timed_out INTEGER NOT NULL CHECK (timed_out IN (0,1)),
    output_truncated INTEGER NOT NULL DEFAULT 0 CHECK (output_truncated IN (0,1)),
    observed_output_bytes INTEGER NOT NULL DEFAULT 0 CHECK (observed_output_bytes >= 0),
    retained_output_bytes INTEGER NOT NULL DEFAULT 0 CHECK (retained_output_bytes >= 0),
    process_cleanup_incomplete INTEGER NOT NULL DEFAULT 0 CHECK (process_cleanup_incomplete IN (0,1)),
    collected_tests INTEGER NOT NULL CHECK (collected_tests >= 0),
    passed_tests INTEGER NOT NULL CHECK (passed_tests >= 0),
    failed_tests INTEGER NOT NULL CHECK (failed_tests >= 0),
    error_tests INTEGER NOT NULL CHECK (error_tests >= 0),
    required_new_tests_json TEXT NOT NULL DEFAULT '[]',
    protected_tests_before_json TEXT NOT NULL DEFAULT '{}',
    protected_tests_after_json TEXT NOT NULL DEFAULT '{}',
    protected_test_tampered INTEGER NOT NULL CHECK (protected_test_tampered IN (0,1)),
    source_diff_sha256 TEXT NOT NULL,
    sandbox_mode TEXT NOT NULL,
    outcome_class TEXT NOT NULL CHECK (outcome_class IN (
        'passed','test_failed','collection_error','zero_tests_collected',
        'timed_out','protected_test_tampered','command_nonzero_error'
    )),
    stdout_sha256 TEXT NOT NULL,
    stderr_sha256 TEXT NOT NULL,
    verifier_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    receipt_sha256 TEXT NOT NULL
);

CREATE TRIGGER IF NOT EXISTS trg_verif_receipt_immutable
BEFORE UPDATE ON verification_receipts
BEGIN
    SELECT RAISE(ABORT, 'verification_receipts rows are append-only and immutable');
END;

CREATE TRIGGER IF NOT EXISTS trg_verif_receipt_no_delete
BEFORE DELETE ON verification_receipts
BEGIN
    SELECT RAISE(ABORT, 'verification_receipts rows cannot be deleted');
END;

CREATE TABLE IF NOT EXISTS provenance_quarantine (
    id TEXT PRIMARY KEY,
    target_table TEXT NOT NULL CHECK (target_table IN (
        'workforce_evaluations',
        'thoth_professional_experience',
        'experience_records',
        'memory_entries',
        'thoth_qualifications',
        'thoth_degrees',
        'workforce_competencies'
    )),
    target_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    quarantined_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(target_table, target_id)
);

-- ---------------------------------------------------------------------------
-- 5.5 Model-Authorship Credential Gates (defense in depth)
-- Credentials require model-authored work: a verified_credential qualification or
-- degree must reference an exam attempt whose capability_class is live_inference, and
-- a live_inference attempt must be backed by a non-fixture live_inference receipt from
-- a live local inference provider. Deterministic GRADING never attests AUTHORSHIP.
-- Separately named IF NOT EXISTS triggers so re-running init_db upgrades existing DBs.
-- ---------------------------------------------------------------------------
CREATE TRIGGER IF NOT EXISTS trg_exam_attempt_live_authorship_insert
BEFORE INSERT ON thoth_exam_attempts
WHEN NEW.capability_class = 'live_inference'
BEGIN
    SELECT RAISE(ABORT, 'live_inference exam attempt requires a live_inference authorship receipt (ollama/litert_lm)')
    WHERE NOT EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND r.provider IN ('ollama', 'litert_lm')
          AND r.capability_class = 'live_inference'
          AND r.is_fixture = 0
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_exam_attempt_live_authorship_update
BEFORE UPDATE ON thoth_exam_attempts
WHEN NEW.capability_class = 'live_inference'
BEGIN
    SELECT RAISE(ABORT, 'live_inference exam attempt requires a live_inference authorship receipt (ollama/litert_lm)')
    WHERE NOT EXISTS (
        SELECT 1 FROM inference_receipts r
        WHERE r.receipt_id = NEW.receipt_id
          AND r.provider IN ('ollama', 'litert_lm')
          AND r.capability_class = 'live_inference'
          AND r.is_fixture = 0
    );
END;

-- Mirrors the metadata half of grader.verify_receipt_attestation in SQLite. The response
-- hash and code-match checks need SHA-256 and code extraction, so they stay in Python.
CREATE TRIGGER IF NOT EXISTS trg_exam_attempt_live_attestation_insert
BEFORE INSERT ON thoth_exam_attempts
WHEN NEW.capability_class = 'live_inference'
BEGIN
    SELECT RAISE(ABORT, 'live_inference exam attempt requires a runtime-attested authorship receipt (attested=true, no mock header, 64-hex model digest)')
    WHERE NOT EXISTS (
        SELECT 1 FROM (
            SELECT r.metadata_json AS m FROM inference_receipts r
            WHERE r.receipt_id = NEW.receipt_id AND json_valid(r.metadata_json)
        ) x
        WHERE json_type(x.m, '$.runtime_attestation') = 'object'
          AND json_type(x.m, '$.runtime_attestation.attested') = 'true'
          AND COALESCE(json_type(x.m, '$.runtime_attestation.mock_header_detected'), 'false') IN ('false', 'null')
          AND length(lower(trim(COALESCE(NULLIF(CAST(json_extract(x.m, '$.runtime_attestation.model_digest') AS TEXT), ''), CAST(json_extract(x.m, '$.model_digest') AS TEXT), '')))) = 64
          AND lower(trim(COALESCE(NULLIF(CAST(json_extract(x.m, '$.runtime_attestation.model_digest') AS TEXT), ''), CAST(json_extract(x.m, '$.model_digest') AS TEXT), ''))) NOT GLOB '*[^0-9a-f]*'
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_exam_attempt_live_attestation_update
BEFORE UPDATE ON thoth_exam_attempts
WHEN NEW.capability_class = 'live_inference'
BEGIN
    SELECT RAISE(ABORT, 'live_inference exam attempt requires a runtime-attested authorship receipt (attested=true, no mock header, 64-hex model digest)')
    WHERE NOT EXISTS (
        SELECT 1 FROM (
            SELECT r.metadata_json AS m FROM inference_receipts r
            WHERE r.receipt_id = NEW.receipt_id AND json_valid(r.metadata_json)
        ) x
        WHERE json_type(x.m, '$.runtime_attestation') = 'object'
          AND json_type(x.m, '$.runtime_attestation.attested') = 'true'
          AND COALESCE(json_type(x.m, '$.runtime_attestation.mock_header_detected'), 'false') IN ('false', 'null')
          AND length(lower(trim(COALESCE(NULLIF(CAST(json_extract(x.m, '$.runtime_attestation.model_digest') AS TEXT), ''), CAST(json_extract(x.m, '$.model_digest') AS TEXT), '')))) = 64
          AND lower(trim(COALESCE(NULLIF(CAST(json_extract(x.m, '$.runtime_attestation.model_digest') AS TEXT), ''), CAST(json_extract(x.m, '$.model_digest') AS TEXT), ''))) NOT GLOB '*[^0-9a-f]*'
    );
END;

CREATE TRIGGER IF NOT EXISTS trg_qual_require_live_attempt_insert
BEFORE INSERT ON thoth_qualifications
WHEN NEW.credential_tier = 'verified_credential'
BEGIN
    SELECT RAISE(ABORT, 'verified_credential qualification requires a live_inference (model-authored) exam attempt')
    WHERE NEW.capability_class != 'live_inference'
       OR NOT EXISTS (
           SELECT 1 FROM thoth_exam_attempts a
           WHERE a.id = NEW.exam_attempt_id
             AND a.capability_class = 'live_inference'
             AND a.is_fixture = 0
       );
END;

CREATE TRIGGER IF NOT EXISTS trg_qual_require_live_attempt_update
BEFORE UPDATE ON thoth_qualifications
WHEN NEW.credential_tier = 'verified_credential'
BEGIN
    SELECT RAISE(ABORT, 'verified_credential qualification requires a live_inference (model-authored) exam attempt')
    WHERE NEW.capability_class != 'live_inference'
       OR NOT EXISTS (
           SELECT 1 FROM thoth_exam_attempts a
           WHERE a.id = NEW.exam_attempt_id
             AND a.capability_class = 'live_inference'
             AND a.is_fixture = 0
       );
END;

CREATE TRIGGER IF NOT EXISTS trg_degree_require_live_attempt_insert
BEFORE INSERT ON thoth_degrees
WHEN NEW.credential_tier = 'verified_credential'
BEGIN
    SELECT RAISE(ABORT, 'verified_credential degree requires a live_inference (model-authored) exam attempt')
    WHERE NEW.capability_class != 'live_inference'
       OR NOT EXISTS (
           SELECT 1 FROM thoth_exam_attempts a
           WHERE a.id = NEW.exam_attempt_id
             AND a.capability_class = 'live_inference'
             AND a.is_fixture = 0
       );
END;

CREATE TRIGGER IF NOT EXISTS trg_degree_require_live_attempt_update
BEFORE UPDATE ON thoth_degrees
WHEN NEW.credential_tier = 'verified_credential'
BEGIN
    SELECT RAISE(ABORT, 'verified_credential degree requires a live_inference (model-authored) exam attempt')
    WHERE NEW.capability_class != 'live_inference'
       OR NOT EXISTS (
           SELECT 1 FROM thoth_exam_attempts a
           WHERE a.id = NEW.exam_attempt_id
             AND a.capability_class = 'live_inference'
             AND a.is_fixture = 0
       );
END;

CREATE TRIGGER IF NOT EXISTS trg_comp_require_live_capability_insert
BEFORE INSERT ON workforce_competencies
WHEN NEW.credential_tier = 'verified_credential'
BEGIN
    SELECT RAISE(ABORT, 'verified_credential competency requires live_inference (model-authored) provenance')
    WHERE NEW.capability_class != 'live_inference';
END;

CREATE TRIGGER IF NOT EXISTS trg_comp_require_live_capability_update
BEFORE UPDATE ON workforce_competencies
WHEN NEW.credential_tier = 'verified_credential'
BEGIN
    SELECT RAISE(ABORT, 'verified_credential competency requires live_inference (model-authored) provenance')
    WHERE NEW.capability_class != 'live_inference';
END;

CREATE TABLE IF NOT EXISTS gap_proposals (
    gap_id TEXT PRIMARY KEY,
    dedup_key TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL,
    classification TEXT NOT NULL,
    severity TEXT NOT NULL CHECK (severity IN ('P0','P1','P2','P3')),
    affected_paths_json TEXT NOT NULL DEFAULT '[]',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    required_competencies_json TEXT NOT NULL DEFAULT '[]',
    acceptance_criteria_json TEXT NOT NULL DEFAULT '[]',
    upstream_candidates_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL CHECK (status IN ('open','in_progress','resolved','dismissed')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS managed_projects (
    project_id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    repo_path TEXT NOT NULL,
    standing_actions_json TEXT NOT NULL DEFAULT '[]',
    required_competencies_json TEXT NOT NULL DEFAULT '[]',
    max_turns_budget INTEGER NOT NULL DEFAULT 15 CHECK (max_turns_budget >= 1),
    max_concurrent_tasks INTEGER NOT NULL DEFAULT 1 CHECK (max_concurrent_tasks >= 1),
    baseline_head_sha TEXT NOT NULL DEFAULT '',
    baseline_tree_hash TEXT NOT NULL DEFAULT '',
    last_observed_head_sha TEXT NOT NULL DEFAULT '',
    last_observed_tree_hash TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('active','paused','archived')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project_events (
    event_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES managed_projects(project_id),
    event_type TEXT NOT NULL CHECK (event_type IN ('git_head_changed','worktree_changed','gap_proposal','ci_failure','operator_request')),
    dedup_key TEXT NOT NULL UNIQUE,
    revision_sha TEXT NOT NULL DEFAULT '',
    changed_paths_json TEXT NOT NULL DEFAULT '[]',
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL CHECK (status IN ('pending','queued','ignored_noop','processed')),
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scheduled_tasks (
    task_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES managed_projects(project_id),
    event_id TEXT REFERENCES project_events(event_id),
    gap_id TEXT REFERENCES gap_proposals(gap_id),
    dedup_key TEXT NOT NULL UNIQUE,
    priority INTEGER NOT NULL DEFAULT 50,
    intent_class TEXT NOT NULL CHECK (intent_class IN ('explicit_requirement','change_impact','gap_remediation','inferred_proposal')),
    authorization_state TEXT NOT NULL CHECK (authorization_state IN ('standing_authorized','operator_required','denied')),
    title TEXT NOT NULL,
    objective TEXT NOT NULL,
    write_targets_json TEXT NOT NULL DEFAULT '[]',
    required_competencies_json TEXT NOT NULL DEFAULT '[]',
    assigned_agent_id TEXT REFERENCES workforce_agents(agent_id),
    assignment_id TEXT REFERENCES workforce_assignments(assignment_id),
    status TEXT NOT NULL CHECK (status IN ('queued','claimed','running','paused','completed','failed','cancelled','escalated_to_thoth','blocked_no_change')),
    claim_owner TEXT,
    claim_lease_expires_at TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
    failure_signature TEXT NOT NULL DEFAULT '',
    candidate_worktree TEXT NOT NULL DEFAULT '',
    verification_receipt_id TEXT,
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS operator_intents (
    intent_id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES managed_projects(project_id),
    intent_type TEXT NOT NULL CHECK (intent_type IN ('explicit_requirement','long_term_objective','inferred_intent','constraint','unresolved_decision')),
    authorization_level TEXT NOT NULL CHECK (authorization_level IN ('authorized_reversible','operator_approval_required','informational')),
    summary TEXT NOT NULL,
    uncertainty_notes TEXT NOT NULL DEFAULT '',
    source_ref TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK (status IN ('active','resolved','superseded')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS eqd_requirements (
    req_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES scheduled_tasks(task_id),
    req_key TEXT NOT NULL,
    behavior TEXT NOT NULL,
    mandatory INTEGER NOT NULL DEFAULT 1 CHECK (mandatory IN (0,1)),
    status TEXT NOT NULL CHECK (status IN ('pending','verified','failed')),
    evidence_receipt_id TEXT,
    updated_at TEXT NOT NULL,
    UNIQUE(task_id, req_key)
);

CREATE TABLE IF NOT EXISTS eqd_reviews (
    review_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES scheduled_tasks(task_id),
    project_id TEXT NOT NULL REFERENCES managed_projects(project_id),
    reviewer_agent_id TEXT NOT NULL,
    source_revision TEXT NOT NULL DEFAULT '',
    diff_sha256 TEXT NOT NULL DEFAULT '',
    verdict TEXT NOT NULL CHECK (verdict IN ('accepted','rejected','needs_evidence')),
    findings_json TEXT NOT NULL DEFAULT '[]',
    deterministic_checks_json TEXT NOT NULL DEFAULT '{}',
    verifier_receipt_id TEXT,
    created_at TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).isoformat()


def sha256_text(text: str) -> str:
    """Compute SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def resolve_db_path(db_path: str | Path | None = None) -> Path | str:
    """Resolve database path, preserving ':memory:' if supplied."""
    if db_path is None:
        return default_db_path()
    if str(db_path) == ":memory:":
        return ":memory:"
    return Path(db_path).expanduser().resolve()


@contextmanager
def admission_savepoint(conn: sqlite3.Connection) -> Iterator[None]:
    """Atomically bind an admission step without committing or losing a caller's edits."""
    cursor = conn.execute("SAVEPOINT horus_admission")
    try:
        yield
        conn.execute("RELEASE horus_admission")
    except BaseException:
        # RAISE(ROLLBACK) in a trigger already removed the savepoint. The
        # cursor also exposes the underlying transaction for fenced writers.
        if cursor.connection.in_transaction:
            conn.execute("ROLLBACK TO horus_admission")
            conn.execute("RELEASE horus_admission")
        raise


def connect(db_path: str | Path | None = None) -> sqlite3.Connection:
    """Open a SQLite connection with mandatory foreign_keys and busy_timeout pragmas."""
    resolved = resolve_db_path(db_path)
    if isinstance(resolved, Path):
        resolved.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(resolved), timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    return conn


def _ensure_schema_upgrades(conn: sqlite3.Connection) -> None:
    """Apply additive idempotent column upgrades for pre-H6 SQLite databases."""
    upgrades: tuple[tuple[str, str, str], ...] = (
        (
            "memory_entries",
            "capability_class",
            "TEXT NOT NULL DEFAULT 'unverified' CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified'))",
        ),
        (
            "memory_entries",
            "is_fixture",
            "INTEGER NOT NULL DEFAULT 0 CHECK (is_fixture IN (0,1))",
        ),
        (
            "workforce_evaluations",
            "artifact_digest",
            "TEXT NOT NULL DEFAULT ''",
        ),
        (
            "workforce_evaluations",
            "verification_receipt_id",
            "TEXT",
        ),
        (
            "workforce_assignments",
            "task_id",
            "TEXT NOT NULL DEFAULT ''",
        ),
        (
            "workforce_assignments",
            "candidate_workspace",
            "TEXT NOT NULL DEFAULT ''",
        ),
        (
            "workforce_assignments",
            "required_new_tests_json",
            "TEXT NOT NULL DEFAULT '[]'",
        ),
        (
            "workforce_assignments",
            "permitted_files_json",
            "TEXT NOT NULL DEFAULT '[]'",
        ),
        (
            "verification_receipts",
            "output_truncated",
            "INTEGER NOT NULL DEFAULT 0 CHECK (output_truncated IN (0,1))",
        ),
        (
            "verification_receipts",
            "observed_output_bytes",
            "INTEGER NOT NULL DEFAULT 0 CHECK (observed_output_bytes >= 0)",
        ),
        (
            "verification_receipts",
            "retained_output_bytes",
            "INTEGER NOT NULL DEFAULT 0 CHECK (retained_output_bytes >= 0)",
        ),
        (
            "verification_receipts",
            "process_cleanup_incomplete",
            "INTEGER NOT NULL DEFAULT 0 CHECK (process_cleanup_incomplete IN (0,1))",
        ),
    )
    for table_name, col_name, col_ddl in upgrades:
        cols = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
        if col_name not in cols:
            conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_ddl}")


def init_db(db_path: str | Path | None = None) -> Path | str:
    """Initialize SQLite schema with WAL journaling and integrity triggers."""
    resolved = resolve_db_path(db_path)
    conn = connect(resolved)
    try:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.executescript(SCHEMA_SQL)
        _ensure_schema_upgrades(conn)
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        conn.commit()
    finally:
        conn.close()
    return resolved


def record_inference_receipt(
    conn: sqlite3.Connection,
    *,
    provider: str,
    model: str,
    capability_class: str,
    is_fixture: bool,
    request_payload: dict[str, Any],
    response_text: str,
    latency_ms: int,
    metadata: dict[str, Any] | None = None,
    receipt_id: str | None = None,
    created_at: str | None = None,
) -> str:
    """Persist an inference or deterministic verification receipt row."""
    rid = receipt_id or f"rcpt_{uuid.uuid4().hex[:16]}"
    req_json = json.dumps(request_payload, sort_keys=True)
    prompt_src = str(request_payload.get("prompt", req_json))
    prompt_hash = sha256_text(prompt_src)
    resp_hash = sha256_text(response_text)
    meta_json = json.dumps(metadata or {}, sort_keys=True)
    ts = created_at or utc_now_iso()

    conn.execute(
        """
        INSERT INTO inference_receipts (
            receipt_id, provider, model, capability_class, is_fixture,
            prompt_sha256, response_sha256, request_json, response_text,
            latency_ms, metadata_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rid,
            provider,
            model,
            capability_class,
            1 if is_fixture else 0,
            prompt_hash,
            resp_hash,
            req_json,
            response_text,
            max(0, int(latency_ms)),
            meta_json,
            ts,
        ),
    )
    conn.commit()
    return rid


def record_verification_receipt(conn: sqlite3.Connection, receipt: Any) -> str:
    """Persist an immutable independent VerificationReceipt row."""
    data = receipt.to_dict() if hasattr(receipt, "to_dict") else dict(receipt)
    rid = str(data["receipt_id"])
    conn.execute(
        """
        INSERT INTO verification_receipts (
            receipt_id, task_id, workspace_path, command_argv_json,
            returncode, signal_num, timed_out, output_truncated,
            observed_output_bytes, retained_output_bytes, process_cleanup_incomplete,
            collected_tests, passed_tests, failed_tests, error_tests,
            required_new_tests_json, protected_tests_before_json,
            protected_tests_after_json, protected_test_tampered,
            source_diff_sha256, sandbox_mode, outcome_class,
            stdout_sha256, stderr_sha256, verifier_version,
            created_at, receipt_sha256
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rid,
            str(data["task_id"]),
            str(data["workspace_path"]),
            json.dumps(data.get("command_argv") or [], sort_keys=True),
            int(data["returncode"]),
            int(data["signal_num"]) if data.get("signal_num") is not None else None,
            1 if data.get("timed_out") else 0,
            1 if data.get("output_truncated") else 0,
            int(data.get("observed_output_bytes") or 0),
            int(data.get("retained_output_bytes") or 0),
            1 if data.get("process_cleanup_incomplete") else 0,
            int(data["collected_tests"]),
            int(data["passed_tests"]),
            int(data["failed_tests"]),
            int(data["error_tests"]),
            json.dumps(data.get("required_new_tests") or [], sort_keys=True),
            json.dumps(data.get("protected_tests_before") or {}, sort_keys=True),
            json.dumps(data.get("protected_tests_after") or {}, sort_keys=True),
            1 if data.get("protected_test_tampered") else 0,
            str(data["source_diff_sha256"]),
            str(data["sandbox_mode"]),
            str(data["outcome_class"]),
            str(data["stdout_sha256"]),
            str(data["stderr_sha256"]),
            str(data["verifier_version"]),
            str(data["created_at"]),
            str(data["receipt_sha256"]),
        ),
    )
    conn.commit()
    return rid


def get_quarantined_ids(conn: sqlite3.Connection, target_table: str) -> set[str]:
    """Return all quarantined primary keys recorded for target_table."""
    try:
        rows = conn.execute(
            "SELECT target_id FROM provenance_quarantine WHERE target_table = ?",
            (target_table,),
        ).fetchall()
    except sqlite3.OperationalError:
        return set()
    return {str(row["target_id"]) for row in rows}
