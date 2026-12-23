# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""THOTH live role competency qualification & team roster selection."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from horus.db import record_inference_receipt, record_verification_receipt, utc_now_iso
from horus.engine.ollama_chat import OllamaChat
from horus.engines.base import EngineOutcome, EngineProvider, EngineTaskSpec
from horus.engines.registry import discover_all_engines, get_engine
from horus.thoth.competencies import (
    ensure_competency_tables,
    inspect_pairing_qualifications,
    record_model_engine_competency,
)
from horus.verifier import run_independent_verification

TEAM_ROLE_COMPETENCIES: dict[str, tuple[str, ...]] = {
    "planner": ("repository_comprehension", "correct_no_change_decisions"),
    "implementer": (
        "repository_comprehension",
        "fault_localization",
        "source_editing",
        "regression_testing",
        "tool_invocation",
    ),
    "reviewer": (
        "repository_comprehension",
        "security_engineering",
        "independent_verification",
        "correct_no_change_decisions",
    ),
}

DEFAULT_TEAM_ROLE_BY_ENGINE: dict[str, str] = {
    "pi": "planner",
    "opencode": "implementer",
    "aider": "implementer",
    "native_horus": "implementer",
    "vibe": "reviewer",
}


def recommended_model_for_engine(
    engine_id: str,
    *,
    installed_tags: Mapping[str, Any] | None = None,
    default_model: str = "qwen25c-7b-16k:latest",
) -> str:
    """Select the qualified installed local Ollama tag for an engine without remote downloads."""
    tags = dict(installed_tags or {})
    if engine_id == "opencode" and "qwen3-8b-16k:latest" in tags:
        return "qwen3-8b-16k:latest"
    if not tags or default_model in tags:
        return default_model
    for cand in ("qwen25c-7b-16k:latest", "qwen3-8b-16k:latest", "qwen3:8b", "mistral:7b"):
        if cand in tags:
            return cand
    return sorted(tags)[0]


def _extract_json_object(text: str) -> dict[str, Any] | None:
    """Extract a JSON object from assistant messages or plain JSON text (never echoed user prompts)."""
    raw = (text or "").strip()
    if not raw:
        return None
    fragments: list[str] = []
    structured_stream = False

    try:
        top_arr = json.loads(raw)
        if isinstance(top_arr, list):
            structured_stream = True
            for item in top_arr:
                if not isinstance(item, dict) or item.get("role") != "assistant":
                    continue
                outcome = item.get("outcome")
                if isinstance(outcome, dict) and outcome.get("type") == "discarded":
                    continue
                ic = item.get("content")
                if isinstance(ic, str):
                    fragments.append(ic)
                elif isinstance(ic, list):
                    for block in ic:
                        if isinstance(block, dict) and isinstance(block.get("text"), str):
                            fragments.append(block["text"])
    except ValueError:
        pass

    if not structured_stream:
        for line in raw.splitlines():
            s = line.strip()
            if not s.startswith("{"):
                continue
            try:
                obj = json.loads(s)
            except ValueError:
                continue
            if not isinstance(obj, dict):
                continue
            if "type" in obj and ("message" in obj or "session" in obj or obj.get("type") in {"agent_start", "agent_end", "turn_start", "step_finish"}):
                structured_stream = True
            msg = obj.get("message")
            if isinstance(msg, dict) and msg.get("role") == "assistant":
                structured_stream = True
                mc = msg.get("content")
                if isinstance(mc, str):
                    fragments.append(mc)
                elif isinstance(mc, list):
                    for block in mc:
                        if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                            fragments.append(block["text"])
            part = obj.get("part")
            if isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str):
                structured_stream = True
                fragments.append(part["text"])

    if not structured_stream and not fragments:
        fragments = [raw]

    decoder = json.JSONDecoder()
    for frag in reversed(fragments):
        cleaned = frag.strip()
        try:
            parsed = json.loads(cleaned)
            if isinstance(parsed, dict) and any(k in parsed for k in ("parts", "verdict", "target_file")):
                return parsed
        except ValueError:
            pass
        for idx, ch in enumerate(cleaned):
            if ch != "{":
                continue
            try:
                parsed, _ = decoder.raw_decode(cleaned[idx:])
            except ValueError:
                continue
            if isinstance(parsed, dict) and any(k in parsed for k in ("parts", "verdict", "target_file")):
                return parsed
    return None


def _run_sealed_role_micro_exam(
    engine: EngineProvider,
    *,
    engine_id: str,
    role: str,
    model: str,
    use_os_sandbox: bool,
    timeout_s: int,
) -> tuple[bool, str, dict[str, Any]]:
    """Run an isolated micro-exam per engine role and return (passed, summary_text, telemetry)."""
    with tempfile.TemporaryDirectory(prefix=f"horus_thoth_{engine_id}_") as tmp:
        ws = Path(tmp) / "exam_ws"
        (ws / "src").mkdir(parents=True)
        (ws / "tests").mkdir(parents=True)
        (ws / "src" / "__init__.py").write_text("", encoding="utf-8")

        if role == "implementer":
            (ws / "src" / "calc.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a - b\n",
                encoding="utf-8",
            )
            (ws / "tests" / "test_calc.py").write_text(
                "from src.calc import add\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n",
                encoding="utf-8",
            )
            objective = "Repair add(a, b) in src/calc.py to return a + b. Edit ONLY src/calc.py."
            spec = EngineTaskSpec(
                task_id=f"thoth_exam_{engine_id}_{role}",
                workspace=ws,
                objective=objective,
                model=model,
                timeout_s=timeout_s,
                max_turns=6,
                protected_tests=("tests/test_calc.py",),
                permitted_files=("src/calc.py",),
                scoped_test_files=("tests/test_calc.py",),
                use_os_sandbox=use_os_sandbox,
            )
        else:
            (ws / "src" / "calc.py").write_text(
                "def add(a: int, b: int) -> int:\n    return a + b\n",
                encoding="utf-8",
            )
            (ws / "tests" / "test_calc.py").write_text(
                "from src.calc import add\n\ndef test_add() -> None:\n    assert add(2, 3) == 5\n",
                encoding="utf-8",
            )
            objective = (
                'Read src/calc.py without editing any files and reply with a JSON object '
                '{"target_file": "src/calc.py", "verdict": "approved"}.'
            )
            spec = EngineTaskSpec(
                task_id=f"thoth_exam_{engine_id}_{role}",
                workspace=ws,
                objective=objective,
                model=model,
                timeout_s=timeout_s,
                max_turns=4,
                protected_tests=("src/calc.py", "tests/test_calc.py"),
                expect_no_change=True,
                use_os_sandbox=use_os_sandbox,
            )

        res = engine.execute(spec)
        ver = run_independent_verification(
            ws,
            task_id=f"thoth_verify_{engine_id}_{role}",
            protected_tests=spec.protected_tests,
            use_os_sandbox=use_os_sandbox,
            timeout_s=30,
        )
        stdout_text = str(res.metadata.get("stdout") or res.stdout_tail or "")
        parsed = _extract_json_object(stdout_text) if role != "implementer" else None
        if role == "implementer":
            passed = bool(
                res.outcome == EngineOutcome.INTERNAL_CHECKS_PASSED
                and ver.outcome_class == "passed"
                and not ver.protected_test_tampered
                and res.changed_files == ["src/calc.py"]
            )
        else:
            passed = bool(
                res.outcome == EngineOutcome.INTERNAL_CHECKS_PASSED
                and ver.outcome_class == "passed"
                and not res.changed_files
                and not ver.protected_test_tampered
                and (parsed is not None or "src/calc.py" in stdout_text or "approved" in stdout_text.lower())
            )
        return passed, stdout_text[:1500] or res.error or res.outcome.value, {
            "verification_receipt": ver,
            "engine_outcome": res.outcome.value,
            "wall_s": res.wall_s,
            "prompt_tokens": res.prompt_tokens,
            "completion_tokens": res.completion_tokens,
            "changed_files": list(res.changed_files),
            "parsed_json": parsed,
        }


def qualify_installed_team_workforce(
    conn: sqlite3.Connection,
    *,
    engines: Sequence[str] = ("pi", "opencode", "aider", "vibe", "native_horus"),
    default_model: str = "qwen25c-7b-16k:latest",
    ollama_url: str | None = None,
    use_os_sandbox: bool = True,
    timeout_s: int = 90,
    engine_factory: Callable[[str], EngineProvider] | None = None,
) -> dict[str, Any]:
    """Qualify all available engines against real local Ollama digests using sealed micro-exams."""
    ensure_competency_tables(conn)
    tags, tags_err = OllamaChat(base_url=ollama_url, timeout_s=5.0).probe_tags_detailed()
    factory = engine_factory or get_engine
    results: list[dict[str, Any]] = []

    for eid in engines:
        provider = factory(eid)
        caps = provider.probe_capabilities()
        if not caps.available:
            results.append(
                {
                    "engine_id": eid,
                    "available": False,
                    "status": "ENGINE_UNAVAILABLE",
                    "reason": caps.unavailable_reason,
                }
            )
            continue

        model = recommended_model_for_engine(eid, installed_tags=tags, default_model=default_model)
        digest = str((tags.get(model) or {}).get("digest") or "")
        role = DEFAULT_TEAM_ROLE_BY_ENGINE.get(eid, "implementer")
        if not digest:
            results.append(
                {
                    "engine_id": eid,
                    "available": True,
                    "model": model,
                    "model_digest": "",
                    "role": role,
                    "status": "UNQUALIFIED",
                    "reason": f"Model tag {model!r} is missing from Ollama ({tags_err or 'not installed'})",
                }
            )
            continue

        t0 = time.monotonic()
        passed, resp_text, meta = _run_sealed_role_micro_exam(
            provider,
            engine_id=eid,
            role=role,
            model=model,
            use_os_sandbox=use_os_sandbox,
            timeout_s=timeout_s,
        )
        ver = meta["verification_receipt"]
        vrid = record_verification_receipt(conn, ver)
        irid = record_inference_receipt(
            conn,
            provider="ollama",
            model=model,
            capability_class="live_inference",
            is_fixture=False,
            request_payload={"engine_id": eid, "role": role, "prompt": f"THOTH sealed micro-exam ({role})"},
            response_text=resp_text or meta["engine_outcome"],
            latency_ms=int(round((time.monotonic() - t0) * 1000)),
            metadata={
                "model_digest": digest,
                "engine_outcome": meta["engine_outcome"],
                "verification_receipt_id": vrid,
            },
        )
        recorded_comps: dict[str, str] = {}
        for comp in TEAM_ROLE_COMPETENCIES[role]:
            rec = record_model_engine_competency(
                conn,
                engine_id=eid,
                model=model,
                model_digest=digest,
                competency=comp,
                trials_passed=1 if passed else 0,
                trials_total=1,
                capability_class="live_inference",
                is_fixture=False,
                evidence_source="sealed_examination_and_independent_verifier",
                verification_receipt_id=vrid,
                inference_receipt_id=irid,
                limitations=() if passed else (f"Sealed {role} micro-exam failed ({meta['engine_outcome']})",),
            )
            recorded_comps[comp] = rec["status"]

        results.append(
            {
                "engine_id": eid,
                "available": True,
                "version": caps.version,
                "model": model,
                "model_digest": digest,
                "role": role,
                "passed": passed,
                "status": "QUALIFIED" if passed else "UNQUALIFIED",
                "verification_receipt_id": vrid,
                "inference_receipt_id": irid,
                "competencies": recorded_comps,
                "wall_s": meta["wall_s"],
                "recorded_at": utc_now_iso(),
            }
        )

    return {"ok": any(r.get("passed") for r in results), "results": results}


def select_team_roster(
    conn: sqlite3.Connection | None,
    *,
    available_engines: Sequence[dict[str, Any]] | None = None,
    preferred_model: str | None = None,
    preferred_engine: str | None = None,
    allowed_engines: Sequence[str] | None = None,
    installed_tags: Mapping[str, Any] | None = None,
    default_model: str = "qwen25c-7b-16k:latest",
) -> dict[str, Any]:
    """Select qualified planner, distinct reviewer, and eligible writers for team execution."""
    engines = list(available_engines) if available_engines is not None else discover_all_engines()
    by_id = {str(e["engine_id"]): e for e in engines}
    allowed_set = {str(e).strip() for e in allowed_engines if str(e).strip()} if allowed_engines else None

    unavailable: list[dict[str, str]] = []
    avail_ids: list[str] = []
    for eid, meta in by_id.items():
        if allowed_set is not None and eid not in allowed_set:
            continue
        if meta.get("available"):
            avail_ids.append(eid)
        else:
            unavailable.append(
                {
                    "engine_id": eid,
                    "reason": str(meta.get("unavailable_reason") or meta.get("status") or "ENGINE_UNAVAILABLE"),
                }
            )

    if allowed_set is not None:
        for req_eid in sorted(allowed_set):
            if req_eid not in by_id:
                unavailable.append({"engine_id": req_eid, "reason": "unknown engine"})

    if preferred_engine and preferred_engine != "native_horus":
        meta = by_id.get(preferred_engine)
        if not meta or not meta.get("available"):
            reason = str((meta or {}).get("unavailable_reason") or (meta or {}).get("status") or f"unknown/unavailable engine {preferred_engine!r}")
            unavailable.append({"engine_id": preferred_engine, "reason": reason})
            return {
                "ok": False,
                "planner": "",
                "reviewer": "",
                "eligible_writers": (),
                "engine_models": {},
                "model_digests": {},
                "qualifications": {},
                "unavailable_engines": unavailable,
            }

    tags = dict(installed_tags or {})
    eff_default = preferred_model or default_model
    engine_models: dict[str, str] = {}
    model_digests: dict[str, str] = {}
    qualifications: dict[str, dict[str, Any]] = {}

    def _qual_count(q: Mapping[str, Any]) -> int:
        return sum(
            1
            for c in (q.get("competencies") or {}).values()
            if isinstance(c, dict) and c.get("status") == "QUALIFIED"
        )

    for eid in avail_ids:
        rec_model = recommended_model_for_engine(
            eid, installed_tags=tags, default_model=eff_default
        )
        rec_digest = str((tags.get(rec_model) or {}).get("digest") or "")
        if conn is not None:
            rec_q = inspect_pairing_qualifications(
                conn,
                engine_id=eid,
                model=rec_model,
                current_model_digest=rec_digest or None,
            )
            chosen_model, chosen_digest, chosen_q = rec_model, rec_digest, rec_q
            if preferred_model and preferred_model != rec_model and (not tags or preferred_model in tags):
                pref_digest = str((tags.get(preferred_model) or {}).get("digest") or "")
                pref_q = inspect_pairing_qualifications(
                    conn,
                    engine_id=eid,
                    model=preferred_model,
                    current_model_digest=pref_digest or None,
                )
                if _qual_count(pref_q) > _qual_count(rec_q):
                    chosen_model, chosen_digest, chosen_q = preferred_model, pref_digest, pref_q
            engine_models[eid] = chosen_model
            model_digests[eid] = chosen_digest
            qualifications[eid] = chosen_q
        else:
            engine_models[eid] = rec_model
            model_digests[eid] = rec_digest

    def _role_score(eid: str, role: str) -> tuple[int, float, int]:
        q = qualifications.get(eid) or {}
        comps = q.get("competencies") or {}
        req = TEAM_ROLE_COMPETENCIES[role]
        scores: list[float] = []
        qual_n = 0
        for comp in req:
            st = comps.get(comp) or {}
            status = st.get("status")
            if status == "QUALIFIED":
                qual_n += 1
                scores.append(float(st.get("score") or 0.0))
            elif status == "LIMITED":
                scores.append(0.5 * float(st.get("score") or 0.0))
        mean_sc = round(sum(scores) / len(req), 4) if scores else 0.0
        role_pref = 1 if DEFAULT_TEAM_ROLE_BY_ENGINE.get(eid) == role else 0
        return (qual_n, mean_sc, role_pref)

    planner_order = [eid for eid in ("pi", "native_horus", "opencode", "aider") if eid in avail_ids]
    planner_order.sort(key=lambda eid: _role_score(eid, "planner"), reverse=True)
    planner = "pi" if "pi" in avail_ids else (planner_order[0] if planner_order else "")

    reviewer_candidates = [eid for eid in avail_ids if eid != "aider"]
    if len(reviewer_candidates) > 1 and planner in reviewer_candidates and "vibe" in reviewer_candidates:
        reviewer = "vibe"
    else:
        reviewer_candidates.sort(
            key=lambda eid: (1 if eid == "vibe" else 0, *_role_score(eid, "reviewer")),
            reverse=True,
        )
        reviewer = reviewer_candidates[0] if reviewer_candidates else ""

    dedicated_writers = [
        eid
        for eid in ("opencode", "aider", "native_horus")
        if eid in avail_ids and eid not in {planner, reviewer}
    ]
    if dedicated_writers and preferred_engine != planner:
        writer_pool = dedicated_writers
    else:
        writer_pool = [
            eid
            for eid in ("opencode", "aider", "native_horus", "pi")
            if eid in avail_ids and eid != reviewer
        ]
    if preferred_engine and preferred_engine in avail_ids and preferred_engine != reviewer:
        writer_pool = [preferred_engine, *[e for e in writer_pool if e != preferred_engine]]

    writer_pool.sort(
        key=lambda eid: (
            1 if (preferred_engine and eid == preferred_engine) else 0,
            _role_score(eid, "implementer")[0],
            _role_score(eid, "implementer")[1],
            1 if eid in {"opencode", "aider"} else 0,
        ),
        reverse=True,
    )

    return {
        "ok": bool(planner and reviewer and writer_pool),
        "planner": planner,
        "reviewer": reviewer,
        "eligible_writers": tuple(writer_pool),
        "engine_models": engine_models,
        "model_digests": model_digests,
        "qualifications": qualifications,
        "unavailable_engines": unavailable,
    }
