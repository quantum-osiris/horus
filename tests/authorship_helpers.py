# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Test-only helpers that construct live_inference authorship receipts.

Every receipt created here is TEST-CONSTRUCTED: it mimics the row InferenceRouter records
after a live Ollama generation so that credential-issuing paths can be exercised offline,
with no model, network, or GPU involved. Receipts carry ``test_constructed: true`` in their
request and metadata JSON. Never use these helpers outside the test suite.
"""

from __future__ import annotations

import sqlite3

from horus.db import record_inference_receipt


DEFAULT_TEST_DIGEST = "b" * 64


def record_test_live_receipt(
    conn: sqlite3.Connection,
    code: str,
    *,
    lab_slug: str,
    model: str = "gemma3:1b",
    subject_id: str | None = None,
    exam_slug: str | None = None,
    model_digest: str = DEFAULT_TEST_DIGEST,
) -> str:
    """Insert a TEST-CONSTRUCTED attested live_inference receipt whose output is ``code``."""
    meta: dict[str, object] = {
        "test_constructed": True,
        "lab_slug": lab_slug,
        "model_digest": model_digest,
        "runtime_attestation": {
            "attested": True,
            "attestation_tier": "attested_local_runtime",
            "endpoint": "http://127.0.0.1:11434",
            "is_default_port": True,
            "ollama_version": "0.40.21-test",
            "model_digest": model_digest,
            "response_model": model,
            "done": True,
            "total_duration_ns": 12_000_000,
            "mock_header_detected": False,
            "failure_reasons": [],
        },
    }
    if subject_id is not None:
        meta["subject_id"] = subject_id
    if exam_slug is not None:
        meta["exam_slug"] = exam_slug
    return record_inference_receipt(
        conn,
        provider="ollama",
        model=model,
        capability_class="live_inference",
        is_fixture=False,
        request_payload={
            "prompt": f"TEST-CONSTRUCTED live authorship receipt for {lab_slug}",
            "test_constructed": True,
        },
        response_text=code,
        latency_ms=1,
        metadata=meta,
    )


def live_receipts_for(
    conn: sqlite3.Connection,
    code_by_lab: dict[str, str],
    *,
    model: str = "gemma3:1b",
    subject_id: str | None = None,
    exam_slug: str | None = None,
    model_digest: str = DEFAULT_TEST_DIGEST,
) -> dict[str, str]:
    """Return {lab_slug: receipt_id} of TEST-CONSTRUCTED live receipts binding each lab's code."""
    return {
        lab: record_test_live_receipt(
            conn,
            code,
            lab_slug=lab,
            model=model,
            subject_id=subject_id,
            exam_slug=exam_slug,
            model_digest=model_digest,
        )
        for lab, code in code_by_lab.items()
    }
