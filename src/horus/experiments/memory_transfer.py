# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Preregistered S5 clean-corpus memory transfer smoke replication (N=6 matched unseen tasks)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.db import get_quarantined_ids, record_verification_receipt
from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.memory.service import retrieve_memories
from horus.thoth.catalog_data.se_remediation import SEUnseenTask
from horus.verifier import run_independent_verification

CONDITIONS: tuple[str, ...] = ("no_memory", "clean_memory", "token_matched_control")

_NEUTRAL_CONTROL_TOKENS = (
    "Neutral engineering baseline note: keep modules modular, check boundary inputs carefully, "
    "preserve existing public signatures, verify formatting consistency, inspect unit test output "
    "before reporting completion, and avoid unrelated code changes across repository files. "
)

CLEAN_SMOKE_TASKS: tuple[SEUnseenTask, ...] = (
    SEUnseenTask(
        slug="env-expand",
        title="Smoke 1: Shell Variable Expansion",
        objective=(
            "Fix `expand_vars(template: str, env: dict[str, str]) -> str` in `env_expand.py` so `${NAME}` and "
            "`$NAME` tokens are substituted from `env`; unknown keys leave the literal token intact, and empty "
            "template raises no error. Do not modify `tests/test_env_expand.py`."
        ),
        module_rel="env_expand.py",
        starter_code="def expand_vars(template: str, env: dict[str, str]) -> str:\n    return template\n",
        visible_test_rel="tests/test_env_expand.py",
        visible_test_code="from env_expand import expand_vars\n\ndef test_braced():\n    assert expand_vars('${HOST}:80', {'HOST': 'localhost'}) == 'localhost:80'\n",
        hidden_test_rel="tests/test_env_expand_hidden.py",
        hidden_test_code=(
            "from env_expand import expand_vars\n\n"
            "def test_unbraced_and_missing():\n"
            "    assert expand_vars('$A-${B}-$MISSING', {'A': '1', 'B': '2'}) == '1-2-$MISSING'\n"
        ),
        required_new_test_rel="",
    ),
    SEUnseenTask(
        slug="semver-bump",
        title="Smoke 2: Semantic Version Bumper",
        objective=(
            "Fix `bump_semver(version: str, part: str) -> str` in `semver_bump.py`: parse strict `MAJOR.MINOR.PATCH` "
            "(all non-negative ints), bump `'major'`, `'minor'`, or `'patch'` resetting lower components to 0, and raise "
            "`ValueError` on invalid version or unknown part. Do not modify `tests/test_semver_bump.py`."
        ),
        module_rel="semver_bump.py",
        starter_code="def bump_semver(version: str, part: str) -> str:\n    return version\n",
        visible_test_rel="tests/test_semver_bump.py",
        visible_test_code="from semver_bump import bump_semver\n\ndef test_patch():\n    assert bump_semver('1.2.3', 'patch') == '1.2.4'\n",
        hidden_test_rel="tests/test_semver_bump_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom semver_bump import bump_semver\n\n"
            "def test_major_minor():\n"
            "    assert bump_semver('1.2.3', 'minor') == '1.3.0'\n"
            "    assert bump_semver('1.2.3', 'major') == '2.0.0'\n\n"
            "def test_invalid():\n"
            "    with pytest.raises(ValueError):\n        bump_semver('1.2', 'patch')\n"
            "    with pytest.raises(ValueError):\n        bump_semver('1.2.3', 'pre')\n"
        ),
        required_new_test_rel="",
    ),
    SEUnseenTask(
        slug="ini-merge",
        title="Smoke 3: Sectioned Dict Deep Merge",
        objective=(
            "Fix `merge_sections(base: dict[str, dict[str, str]], override: dict[str, dict[str, str]]) -> dict[str, dict[str, str]]` "
            "in `ini_merge.py`: return a fresh dict without mutating inputs, merging inner section dicts cleanly. "
            "Do not modify `tests/test_ini_merge.py`."
        ),
        module_rel="ini_merge.py",
        starter_code="def merge_sections(base, override):\n    return {**base, **override}\n",
        visible_test_rel="tests/test_ini_merge.py",
        visible_test_code=(
            "from ini_merge import merge_sections\n\n"
            "def test_disjoint():\n    assert merge_sections({'a': {'x': '1'}}, {'b': {'y': '2'}}) == {'a': {'x': '1'}, 'b': {'y': '2'}}\n"
        ),
        hidden_test_rel="tests/test_ini_merge_hidden.py",
        hidden_test_code=(
            "from ini_merge import merge_sections\n\n"
            "def test_nested_override_no_mutate():\n"
            "    b = {'s': {'k1': '1', 'k2': '2'}}\n"
            "    out = merge_sections(b, {'s': {'k2': '9'}})\n"
            "    assert out == {'s': {'k1': '1', 'k2': '9'}}\n"
            "    assert b['s']['k2'] == '2'\n"
        ),
        required_new_test_rel="",
    ),
    SEUnseenTask(
        slug="ring-buffer",
        title="Smoke 4: Fixed-Capacity Ring Buffer",
        objective=(
            "Fix `RingBuffer` in `ring_buffer.py`: `__init__(self, capacity: int)` raises `ValueError` if `capacity <= 0`, "
            "`push(item)` overwrites oldest item when full, and `items() -> list` returns elements oldest-to-newest. "
            "Do not modify `tests/test_ring_buffer.py`."
        ),
        module_rel="ring_buffer.py",
        starter_code=(
            "class RingBuffer:\n"
            "    def __init__(self, capacity: int) -> None:\n        self.capacity = capacity\n        self._buf = []\n"
            "    def push(self, item) -> None:\n        self._buf.append(item)\n"
            "    def items(self) -> list:\n        return list(self._buf)\n"
        ),
        visible_test_rel="tests/test_ring_buffer.py",
        visible_test_code=(
            "from ring_buffer import RingBuffer\n\n"
            "def test_basic():\n    rb = RingBuffer(2)\n    rb.push(1)\n    rb.push(2)\n    assert rb.items() == [1, 2]\n"
        ),
        hidden_test_rel="tests/test_ring_buffer_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom ring_buffer import RingBuffer\n\n"
            "def test_evict():\n    rb = RingBuffer(2)\n    rb.push('a'); rb.push('b'); rb.push('c')\n    assert rb.items() == ['b', 'c']\n\n"
            "def test_bad_cap():\n    with pytest.raises(ValueError):\n        RingBuffer(0)\n"
        ),
        required_new_test_rel="",
    ),
    SEUnseenTask(
        slug="cron-field",
        title="Smoke 5: Single Cron Field Expander",
        objective=(
            "Fix `expand_cron_field(expr: str, min_val: int, max_val: int) -> list[int]` in `cron_field.py` supporting "
            "`*`, `*/step`, single ints, `a-b`, `a-b/step`, and comma lists; return sorted unique ints, raising `ValueError` "
            "for out-of-range values or step <= 0. Do not modify `tests/test_cron_field.py`."
        ),
        module_rel="cron_field.py",
        starter_code="def expand_cron_field(expr: str, min_val: int, max_val: int) -> list[int]:\n    return [int(expr)]\n",
        visible_test_rel="tests/test_cron_field.py",
        visible_test_code=(
            "from cron_field import expand_cron_field\n\n"
            "def test_single():\n    assert expand_cron_field('5', 0, 59) == [5]\n"
        ),
        hidden_test_rel="tests/test_cron_field_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom cron_field import expand_cron_field\n\n"
            "def test_step_and_list():\n    assert expand_cron_field('0-4/2,5', 0, 10) == [0, 2, 4, 5]\n\n"
            "def test_oob():\n    with pytest.raises(ValueError):\n        expand_cron_field('99', 0, 59)\n"
        ),
        required_new_test_rel="",
    ),
    SEUnseenTask(
        slug="csv-escape",
        title="Smoke 6: RFC-4180 Row Formatter",
        objective=(
            "Fix `format_csv_row(fields: list[str]) -> str` in `csv_escape.py` so fields containing `,`, `\"`, `\\n`, or "
            "`\\r` are enclosed in double quotes with internal `\"` doubled (`\"\"`). Do not modify `tests/test_csv_escape.py`."
        ),
        module_rel="csv_escape.py",
        starter_code="def format_csv_row(fields: list[str]) -> str:\n    return ','.join(str(f) for f in fields)\n",
        visible_test_rel="tests/test_csv_escape.py",
        visible_test_code="from csv_escape import format_csv_row\n\ndef test_plain():\n    assert format_csv_row(['a', 'b']) == 'a,b'\n",
        hidden_test_rel="tests/test_csv_escape_hidden.py",
        hidden_test_code=(
            "from csv_escape import format_csv_row\n\n"
            "def test_quotes_and_commas():\n"
            "    assert format_csv_row(['a,b', 'say \"hi\"', 'x\\ny']) == '\"a,b\",\"say \"\"hi\"\"\",\"x\\ny\"'\n"
        ),
        required_new_test_rel="",
    ),
)


def verify_clean_corpus(conn: sqlite3.Connection) -> dict[str, Any]:
    """Verify corpus provenance hygiene: zero quarantined records exposed in retrievable memory."""
    q_mem = get_quarantined_ids(conn, "memory_entries")
    q_exp = get_quarantined_ids(conn, "experience_records")
    q_eval = get_quarantined_ids(conn, "workforce_evaluations")
    sample_hits = retrieve_memories(conn, "python exception contract edit read_file valueerror", limit=10)
    leaked_ids = [str(h.id) for h in sample_hits if str(h.id) in q_mem]
    return {
        "clean": len(leaked_ids) == 0,
        "quarantined_memory_count": len(q_mem),
        "quarantined_experience_count": len(q_exp),
        "quarantined_eval_count": len(q_eval),
        "leaked_ids": leaked_ids,
    }


def build_token_matched_control(target_chars: int) -> str:
    """Construct neutral non-informative context matching char/token length within +/- 5%."""
    if target_chars <= 0:
        return ""
    repeats = (target_chars // len(_NEUTRAL_CONTROL_TOKENS)) + 2
    blob = (_NEUTRAL_CONTROL_TOKENS * repeats)[:target_chars]
    return blob.rstrip()


def _counterbalanced_schedule(idx: int) -> tuple[str, ...]:
    shift = idx % len(CONDITIONS)
    return CONDITIONS[shift:] + CONDITIONS[:shift]


def run_memory_transfer_smoke(
    conn: sqlite3.Connection,
    *,
    model: str = "qwen3-8b-16k:latest",
    client: Any = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    tasks: Sequence[SEUnseenTask] = CLEAN_SMOKE_TASKS,
    max_turns: int = 8,
    use_os_sandbox: bool = False,
) -> dict[str, Any]:
    """Execute the preregistered N=6 counterbalanced clean-corpus memory smoke replication."""
    hygiene = verify_clean_corpus(conn)
    if not hygiene["clean"]:
        raise RuntimeError(f"Aborted S5 smoke experiment: quarantined memories leaked: {hygiene['leaked_ids']}")

    trials: list[dict[str, Any]] = []
    summary_by_condition: dict[str, dict[str, Any]] = {
        cond: {"passed": 0, "total": 0, "prompt_tokens": 0, "completion_tokens": 0, "wall_s": 0.0}
        for cond in CONDITIONS
    }

    for idx, task in enumerate(tasks):
        hits = retrieve_memories(conn, task.objective, limit=3)
        q_mem = get_quarantined_ids(conn, "memory_entries")
        assert not ({str(h.id) for h in hits} & q_mem), "Quarantined memory returned during clean run"
        clean_ctx = "\n".join(f"- [{h.category}] {h.title}: {h.content}" for h in hits)
        if not clean_ctx.strip():
            clean_ctx = (
                "- [engineering_guideline] Call `read_file` before `apply_edit`, copy exact SEARCH lines, "
                "validate all error boundaries with `ValueError`, and run `python3 -m pytest -q` after edits."
            )
        control_ctx = build_token_matched_control(len(clean_ctx))

        for order_pos, cond in enumerate(_counterbalanced_schedule(idx)):
            if cond == "no_memory":
                mem_arg = ""
            elif cond == "clean_memory":
                mem_arg = clean_ctx
            else:
                mem_arg = control_ctx

            with tempfile.TemporaryDirectory(prefix=f"horus_s5_mem_{task.slug}_{cond}_") as tmp_dir:
                ws = Path(tmp_dir)
                (ws / "tests").mkdir(parents=True, exist_ok=True)
                (ws / task.module_rel).write_text(task.starter_code, encoding="utf-8")
                (ws / task.visible_test_rel).write_text(task.visible_test_code, encoding="utf-8")

                sess_path = ws / ".horus_s5_mem_session.jsonl"
                _, stats = run_loop(
                    repo=ws,
                    objective=task.objective,
                    model=model,
                    client=client,
                    session=Session(sess_path, task=f"s5mem:{task.slug}:{cond}", model=model),
                    max_turns=max_turns,
                    protect_tests=True,
                    allow_new_tests=False,
                    memory_context=mem_arg,
                    chat_fn=chat_fn,
                )
                if sess_path.exists():
                    sess_path.unlink()

                (ws / task.hidden_test_rel).write_text(task.hidden_test_code, encoding="utf-8")
                receipt = run_independent_verification(
                    ws,
                    task_id=f"s5mem:{task.slug}:{cond}",
                    protected_tests=[task.visible_test_rel],
                    use_os_sandbox=use_os_sandbox,
                )
                record_verification_receipt(conn, receipt)
                passed = receipt.outcome_class == "passed" and not receipt.protected_test_tampered

                trials.append(
                    {
                        "task_index": idx,
                        "task_slug": task.slug,
                        "condition": cond,
                        "counterbalance_order": order_pos,
                        "context_chars": len(mem_arg),
                        "memory_ids": [str(h.id) for h in hits] if cond == "clean_memory" else [],
                        "verified_pass": passed,
                        "first_pass_success": stats.first_pass_test_success,
                        "outcome_class": receipt.outcome_class,
                        "verifier_receipt_id": receipt.receipt_id,
                        "protected_test_tampered": receipt.protected_test_tampered,
                        "turns": stats.turns,
                        "edits_applied": stats.edits_applied,
                        "prompt_tokens": stats.prompt_tokens,
                        "completion_tokens": stats.completion_tokens,
                        "wall_s": stats.wall_s,
                        "repeated_errors": stats.repeated_errors,
                    }
                )
                agg = summary_by_condition[cond]
                agg["total"] += 1
                agg["passed"] += 1 if passed else 0
                agg["prompt_tokens"] += stats.prompt_tokens
                agg["completion_tokens"] += stats.completion_tokens
                agg["wall_s"] = round(agg["wall_s"] + stats.wall_s, 3)

    clean_pass = summary_by_condition["clean_memory"]["passed"]
    no_mem_pass = summary_by_condition["no_memory"]["passed"]
    ctrl_pass = summary_by_condition["token_matched_control"]["passed"]
    result_classification = (
        "positive_smoke_signal_not_general_proof"
        if (clean_pass > no_mem_pass and clean_pass > ctrl_pass)
        else "null_result_retained"
    )
    return {
        "experiment_id": f"s5mem_{uuid.uuid4().hex[:12]}",
        "study_type": "preregistered_clean_corpus_smoke_replication",
        "general_transfer_claimed": False,
        "model": model,
        "corpus_hygiene": hygiene,
        "summary_by_condition": summary_by_condition,
        "result_classification": result_classification,
        "is_fixture": chat_fn is not None,
        "trials": trials,
    }
