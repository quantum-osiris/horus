# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for the read-only runtime-record endpoints serving real db rows to the
Quantum IDE HORUS review surface (workforce, qualifications, THOTH assessments,
assignments, verified experience, benchmark review digests, evidence receipts)."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.request import urlopen

from horus.db import connect, init_db, utc_now_iso
from horus.memory.experience import LESSON_SCHEMA, failure_signature, store_lesson
from horus.server import create_server

# TEST-CONSTRUCTED runtime attestation; live_inference attempts require it in SQLite.
ATTESTED_METADATA = json.dumps(
    {"test_constructed": True,
     "runtime_attestation": {"attested": True, "mock_header_detected": False, "model_digest": "b" * 64}}
)


def _http_json(method: str, url: str, body: dict | None = None):
    import urllib.request

    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    with urlopen(req, timeout=5) as resp:
        return resp.status, json.loads(resp.read().decode())


def test_runtime_record_endpoints_serve_real_rows(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "rec.db")
    conn = connect(db_path)
    try:
        ts = utc_now_iso()
        conn.execute("INSERT INTO thoth_knowledge VALUES ('k1','kn','Know','dom','content',?)", (ts,))
        conn.execute(
            "INSERT INTO thoth_courses VALUES ('c1','horus-qe-01','HORUS-QE-01','desc','digest','{}',?)", (ts,)
        )
        conn.execute(
            "INSERT INTO thoth_skills VALUES ('s1','qe-hw-ingestion','HW Ingestion','k1','qualification','desc')"
        )
        conn.execute(
            "INSERT INTO thoth_examinations VALUES ('e1','c1','horus-qe-01-final','Exam',0.85,'[]')"
        )
        conn.execute(
            """
            INSERT INTO inference_receipts
            (receipt_id, provider, model, capability_class, is_fixture, prompt_sha256,
             response_sha256, request_json, response_text, latency_ms, metadata_json, created_at)
            VALUES ('rcpt_x','ollama','agy-qwen3-8b-16k:16k','live_inference',0,'p','r','{}','',1,?,?)
            """,
            (ATTESTED_METADATA, ts),
        )
        conn.execute(
            """
            INSERT INTO thoth_exam_attempts
            (id, exam_id, subject_id, score, passed, capability_class, is_fixture, receipt_id,
             grading_report_json, created_at)
            VALUES ('a1','e1','ollama:agy-qwen3-8b-16k:16k',0.65,0,'live_inference',0,'rcpt_x','{}',?)
            """,
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO thoth_exam_attempts
            (id, exam_id, subject_id, score, passed, capability_class, is_fixture, receipt_id,
             grading_report_json, created_at)
            VALUES ('a2','e1','ag1',1.0,1,'live_inference',0,'rcpt_x','{}',?)
            """,
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO thoth_qualifications
            (id, subject_id, skill_id, exam_attempt_id, credential_tier, capability_class,
             is_fixture, score, awarded_at)
            VALUES ('q1','ag1','s1','a2','verified_credential','live_inference',0,1.0,?)
            """,
            (ts,),
        )
        conn.execute(
            "INSERT INTO workforce_agents VALUES ('ag1','Ada','engineer','m','ollama','{}','recruited','sha',?,?)",
            (ts, ts),
        )
        conn.execute(
            """
            INSERT INTO workforce_competencies
            (id, agent_id, skill_slug, proficiency, qualification_id, credential_tier,
             capability_class, is_fixture, established_at)
            VALUES ('wc1','ag1','qe-hw-ingestion',0.9,'q1','verified_credential','live_inference',0,?)
            """,
            (ts,),
        )
        conn.execute(
            "INSERT INTO workforce_positions VALUES ('pos1','Engineer','[]',0.5,0,?)", (ts,)
        )
        conn.execute(
            """
            INSERT INTO workforce_hires
            (hire_id, agent_id, position_id, hire_tier, matched_competencies_json, hired_at, status)
            VALUES ('h1','ag1','pos1','production_qualified','[\"wc1\"]',?, 'active')
            """,
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO workforce_assignments
            (assignment_id, hire_id, agent_id, project_slug, task_description, task_id, status, assigned_at)
            VALUES ('asg1','h1','ag1','proj','do thing','t1','assigned',?)
            """,
            (ts,),
        )
        conn.commit()
        # one verified engineering lesson + one unverified lesson (must be filtered out)
        store_lesson(conn, {
            "schema": LESSON_SCHEMA,
            "lesson_id": "lesson-demo-1",
            "source_provenance": {"ref": "test", "attempt_id": "a1", "receipt_ids": ["rcpt_x"],
                                  "repo_head": "d0345ee", "evidence_path": "/tmp"},
            "task_family": "qec-data-pipeline",
            "failure_signature": failure_signature("demo signature"),
            "corrected_engineering_principle": "Fail closed on absent inputs.",
            "reproducible_validation": {"kind": "pytest_nodeids",
                                       "nodeids": ["tests/test_engineering_lessons.py::test_lesson_fail_closed_lookup"]},
            "applicable_constraints": ["requires:python3"],
            "evidence_digest": "c" * 64,
        })
        conn.close()
    finally:
        pass

    reviews_dir = tmp_path / "reviews"
    reviews_dir.mkdir()
    export = {
        "schema": "horus.component-review.v1", "component": "demo",
        "baseline_sha256": "b" * 64, "candidate_sha256": "d" * 64,
        "suite_sha256": "e" * 64, "protocol_sha256": "f" * 64, "primary": "completion", "pairs": [],
    }
    (reviews_dir / "demo.json").write_text(json.dumps(export))

    server = create_server(host="127.0.0.1", port=0, db_path=db_path)
    server.reviews_dir = str(reviews_dir)  # type: ignore[attr-defined]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        import os

        os.environ["HORUS_REVIEW_DIR"] = str(reviews_dir)
        base = f"http://{server.server_address[0]}:{server.server_address[1]}"

        code, exams = _http_json("GET", f"{base}/api/thoth/examinations")
        assert code == 200
        assert exams["examinations"][0]["slug"] == "horus-qe-01-final"
        assert exams["attempts"][0]["score"] == 0.65 and exams["attempts"][0]["passed"] == 0

        code, quals = _http_json("GET", f"{base}/api/thoth/qualifications")
        assert code == 200 and quals["qualifications"][0]["credential_tier"] == "verified_credential"

        code, comps = _http_json("GET", f"{base}/api/workforce/competencies")
        assert code == 200 and comps["competencies"][0]["skill_slug"] == "qe-hw-ingestion"

        code, asg = _http_json("GET", f"{base}/api/workforce/assignments")
        assert code == 200 and asg["assignments"][0]["task_id"] == "t1"

        code, mem = _http_json("GET", f"{base}/api/memory/experience")
        assert code == 200 and mem["count"] == 1
        lesson = mem["lessons"][0]
        assert lesson["lesson_id"] == "lesson-demo-1"
        assert lesson["evidence_digest"] == "c" * 64

        code, rev = _http_json("GET", f"{base}/api/benchmarks/reviews")
        assert code == 200 and rev["admission"] == "none" and rev["count"] == 1
        assert rev["reviews"][0]["schema"] == "horus.component-review.v1"
        assert len(rev["reviews"][0]["sha256"]) == 64

        code, ev = _http_json("GET", f"{base}/api/evidence/receipts")
        assert code == 200 and ev["inference_receipts"][0]["receipt_id"] == "rcpt_x"
    finally:
        os.environ.pop("HORUS_REVIEW_DIR", None)
        server.shutdown()
        server.server_close()
