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


def record_test_live_receipt(
    conn: sqlite3.Connection,
    code: str,
    *,
    lab_slug: str,
    model: str = "gemma3:1b",
) -> str:
    """Insert a TEST-CONSTRUCTED live_inference receipt whose model output is ``code``."""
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
        metadata={"test_constructed": True, "lab_slug": lab_slug},
    )


def live_receipts_for(conn: sqlite3.Connection, code_by_lab: dict[str, str]) -> dict[str, str]:
    """Return {lab_slug: receipt_id} of TEST-CONSTRUCTED live receipts binding each lab's code."""
    return {lab: record_test_live_receipt(conn, code, lab_slug=lab) for lab, code in code_by_lab.items()}
