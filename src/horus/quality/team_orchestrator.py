# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Collaborative multi-engine TEAM orchestrator inside HORUS S10 EQD.

Coordinates Pi (read-only planner), disjoint scoped writers (OpenCode, Aider,
Native HORUS, Pi), Mistral Vibe (fresh read-only peer reviewer), THOTH competency
selection, persistent SQLite handoff tables, and HORUS Independent Verification.
"""

from __future__ import annotations

import ast
import hashlib
import json
import os
import re
import sqlite3
import tempfile
import threading
import time
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

from horus.db import record_verification_receipt, utc_now_iso
from horus.engine.bridge_receipts import jcs_dumps
from horus.engine.ollama_chat import OllamaChat
from horus.engines.base import EngineOutcome, EngineProvider, EngineTaskSpec
from horus.engines.registry import discover_all_engines, get_engine
from horus.missions.authorization import MissionStore
from horus.missions.capabilities import CAPABILITY_DENIED, NO_QUALIFIED_ENGINE
from horus.quality.acceptance import (
    AcceptanceLifecycleState,
    LifecycleTracker,
    OperatorAcceptanceTests,
    compute_live_workspace_digest,
    finalize_repository_acceptance,
    independent_evidence_gap,
)
from horus.quality.diagnostics import is_adapter_pollution_path
from horus.quality.pqe import compute_workspace_tree_sha256, run_static_analysis_procedure
from horus.quality.procedures import (
    TransactionalWorkspaceGuard,
    _snapshot_hashes,
    _snapshot_workspace_bytes,
    extract_requirement_checklist,
    index_repository,
    run_baseline_reproduction,
)
from horus.quality.state_machine import EngineeringProcedureEngine, ProcedureState, TransitionEvidence
from horus.quality.team_plan import Part, TeamPlan, compile_plan
from horus.quality.verifier import run_deterministic_quality_checks
from horus.security import normalize_rel_posix
from horus.thoth.team_qualification import (
    _extract_json_object,
    recommended_model_for_engine,
    select_team_roster,
)
from horus.workforce.service import (
    HOST_OLLAMA_ENVELOPE,
    ensure_persistent_workforce_roster,
    record_workforce_mission_completion,
)
from horus.workspace_scan import WorkspaceScan, copy_workspace

_HEAVY_LAYER_MODEL_TOKENS = ("70b", "34b", "32b", "27b", "22b", "14b")


def order_layer_for_resident_model(
    layer_pids: Sequence[str],
    part_by_id: Mapping[str, Part],
    engine_models: Mapping[str, str],
    resident_model: str | None,
) -> tuple[str, ...]:
    """Order independent parts inside one DAG layer to preserve Ollama's 1-resident-model VRAM slot.

    All parts in `layer_pids` have satisfied dependencies and disjoint file ownership, so any
    within-layer permutation is dependency-valid. Parts sharing `resident_model` run first with
    zero model unload/reload; remaining parts are grouped by model tag with <=10 GB models before
    heavy models to avoid VRAM thrash.
    """
    if len(layer_pids) <= 1:
        return tuple(layer_pids)
    res_clean = (resident_model or "").strip()

    def _key(idx_pid: tuple[int, str]) -> tuple[int, int, str, int]:
        idx, pid = idx_pid
        part = part_by_id[pid]
        model = str(engine_models.get(part.engine) or "")
        is_resident = 0 if (res_clean and model == res_clean) else 1
        is_heavy = 1 if any(tok in model.lower() for tok in _HEAVY_LAYER_MODEL_TOKENS) else 0
        return (is_resident, is_heavy, model.lower(), idx)

    ordered = [pid for _idx, pid in sorted(enumerate(layer_pids), key=_key)]
    return tuple(ordered)

# Single inference slot for local Ollama so engines never contend for GPU VRAM.
_OLLAMA_GPU_LOCK = threading.Lock()
_BACKTICK_FILE_RE = re.compile(r"`([A-Za-z0-9_./-]+\.[A-Za-z0-9]+)`")

TEAM_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS team_plans (
    parent_task_id TEXT PRIMARY KEY,
    resumes_task_id TEXT NOT NULL DEFAULT '',
    plan_digest TEXT NOT NULL,
    baseline_sha256 TEXT NOT NULL,
    baseline_hashes_json TEXT NOT NULL,
    planner TEXT NOT NULL,
    reviewer TEXT NOT NULL,
    proposal_json TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    check_map_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_part_runs (
    run_id TEXT PRIMARY KEY,
    parent_task_id TEXT NOT NULL,
    plan_digest TEXT NOT NULL,
    part_id TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    engine_id TEXT NOT NULL,
    model TEXT NOT NULL,
    model_digest TEXT NOT NULL DEFAULT '',
    input_sha256 TEXT NOT NULL,
    candidate_sha256 TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL,
    changed_files_json TEXT NOT NULL DEFAULT '[]',
    owned_hashes_json TEXT NOT NULL DEFAULT '{}',
    checks_passed INTEGER NOT NULL DEFAULT 0 CHECK (checks_passed IN (0,1)),
    wall_s REAL NOT NULL DEFAULT 0.0,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    corrective_order_json TEXT,
    error TEXT NOT NULL DEFAULT '',
    recorded_at TEXT NOT NULL,
    UNIQUE(parent_task_id, plan_digest, part_id, attempt)
);

CREATE TABLE IF NOT EXISTS team_reviews (
    review_id TEXT PRIMARY KEY,
    parent_task_id TEXT NOT NULL,
    plan_digest TEXT NOT NULL,
    cycle INTEGER NOT NULL,
    reviewer TEXT NOT NULL,
    model TEXT NOT NULL,
    model_digest TEXT NOT NULL DEFAULT '',
    candidate_sha256 TEXT NOT NULL,
    verdict TEXT NOT NULL,
    findings_json TEXT NOT NULL DEFAULT '[]',
    summary TEXT NOT NULL DEFAULT '',
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    completion_tokens INTEGER NOT NULL DEFAULT 0,
    wall_s REAL NOT NULL DEFAULT 0.0,
    recorded_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS team_mission_runs (
    task_id TEXT PRIMARY KEY,
    plan_digest TEXT NOT NULL,
    objective TEXT NOT NULL,
    outcome TEXT NOT NULL,
    accepted INTEGER NOT NULL CHECK (accepted IN (0,1)),
    capability_class TEXT NOT NULL DEFAULT 'live_inference',
    is_fixture INTEGER NOT NULL DEFAULT 0 CHECK (is_fixture IN (0,1)),
    verification_receipt_id TEXT,
    acceptance_receipt_id TEXT,
    participants_json TEXT NOT NULL DEFAULT '[]',
    changed_files_json TEXT NOT NULL DEFAULT '[]',
    summary_text TEXT NOT NULL DEFAULT '',
    wall_s REAL NOT NULL DEFAULT 0.0,
    recorded_at TEXT NOT NULL
);
"""


def ensure_team_tables(conn: sqlite3.Connection | None) -> None:
    if conn is None:
        return
    conn.executescript(TEAM_SCHEMA_SQL)
    conn.commit()


def _emit(
    on_event: Callable[[dict[str, Any]], None] | None,
    event_type: str,
    payload: Mapping[str, Any],
    *,
    producer: str = "horus.team",
) -> None:
    if on_event is not None:
        on_event({"event_type": event_type, "producer": producer, "payload": dict(payload)})


def _derive_plan_constraints(
    ws: Path,
    objective: str,
    *,
    protected_tests: Sequence[str] = (),
    permitted_files: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Build host-trusted check IDs, exact writable paths, and protected path prefixes."""
    all_files = sorted(
        p.relative_to(ws).as_posix()
        for p in WorkspaceScan(ws).files(project=True)
        if "__pycache__" not in p.parts
    )
    test_files = [
        f
        for f in all_files
        if f.endswith(".py")
        and (Path(f).name.startswith("test_") or Path(f).name.endswith("_test.py"))
    ]
    src_files = [
        f
        for f in all_files
        if f not in test_files
        and not f.startswith("tests/")
        and not Path(f).name.startswith("__init__.")
        and Path(f).name != "conftest.py"
        and f not in {"pyproject.toml", "setup.py", "setup.cfg"}
    ]

    check_map: dict[str, tuple[str, ...]] = {}
    for tf in test_files:
        stem = Path(tf).stem.removeprefix("test_")
        cid = re.sub(r"[^a-zA-Z0-9_.-]+", "_", stem).strip("_") or "check"
        if not cid[0].isalnum():
            cid = f"c_{cid}"
        base_cid = cid
        idx = 2
        while cid in check_map:
            cid = f"{base_cid}_{idx}"
            idx += 1
        check_map[cid] = (tf,)
    if not check_map:
        check_map["repo_checks"] = ()

    prot_set = {normalize_rel_posix(p) for p in protected_tests if str(p).strip()}
    if test_files or (ws / "tests").is_dir():
        prot_set.add("tests/")
    for tf in test_files:
        prot_set.add(tf)
    for pf in all_files:
        if pf.startswith("tests/"):
            prot_set.add(pf)

    if permitted_files is not None:
        exact_writes = sorted(
            {
                normalize_rel_posix(p)
                for p in permitted_files
                if normalize_rel_posix(p) and normalize_rel_posix(p) not in prot_set
            }
        )
    else:
        mentioned = []
        edit_section = objective.split("Keep all other", 1)[0]
        for match in _BACKTICK_FILE_RE.findall(edit_section):
            norm = normalize_rel_posix(match)
            if norm in all_files and norm not in prot_set:
                mentioned.append(norm)
        if mentioned and (
            "edit only" in objective.lower()
            or "keep all other" in objective.lower()
            or "only edit" in objective.lower()
        ):
            exact_writes = sorted(dict.fromkeys(mentioned))
        else:
            exact_writes = sorted(src_files)

    exact_set = set(exact_writes)
    for sf in all_files:
        if sf not in exact_set and sf not in prot_set:
            prot_set.add(sf)

    return {
        "all_files": all_files,
        "test_files": test_files,
        "src_files": src_files,
        "check_map": check_map,
        "required_checks": tuple(sorted(check_map)),
        "exact_writes": tuple(exact_writes),
        "protected": tuple(sorted(prot_set)),
    }


def _snapshot_context_for_planner(ws: Path, constraints: Mapping[str, Any]) -> str:
    lines: list[str] = ["Repository files (bounded read-only snapshot):"]
    for rel in constraints["all_files"][:24]:
        fp = ws / rel
        if not fp.is_file():
            continue
        txt = fp.read_text(encoding="utf-8", errors="replace")
        role_tag = "EDITABLE" if rel in constraints["exact_writes"] else "PROTECTED/READ-ONLY"
        lines.append(f"\n--- {rel} ({role_tag}) ---")
        lines.append(txt[:1600])
    return "\n".join(lines)


def _extract_plan_proposal_bytes(stdout_text: str) -> bytes:
    parsed = _extract_json_object(stdout_text)
    if parsed is None:
        raise ValueError("planner did not output a JSON plan object")
    return json.dumps(parsed, sort_keys=False).encode("utf-8")


def _execute_engine_once(
    provider: EngineProvider,
    spec: EngineTaskSpec,
    *,
    use_gpu_lock: bool,
) -> Any:
    if use_gpu_lock:
        with _OLLAMA_GPU_LOCK:
            return provider.execute(spec)
    return provider.execute(spec)


def _run_planner(
    *,
    ws: Path,
    parent_id: str,
    baseline: str,
    objective: str,
    roster: Mapping[str, Any],
    constraints: Mapping[str, Any],
    factory: Callable[[str], EngineProvider],
    use_gpu_lock: bool,
    timeout_s: int,
    use_os_sandbox: bool,
) -> tuple[TeamPlan, dict[str, Any], int, int]:
    """Run the read-only planner and compile the bounded proposal via compile_plan."""
    planner_id = str(roster["planner"])
    reviewer_id = str(roster["reviewer"])
    writers = tuple(roster["eligible_writers"])
    p_model = str(roster["engine_models"].get(planner_id) or "qwen25c-7b-16k:latest")

    snapshot_txt = _snapshot_context_for_planner(ws, constraints)
    check_ids_list = list(constraints["required_checks"])
    check_desc = "; ".join(
        f"{cid} maps to test file(s) {list(paths)}" for cid, paths in sorted(constraints["check_map"].items())
    )
    base_prompt = (
        f"Plan a modular multi-engine execution DAG for this repository.\n"
        f"Return STRICT JSON ONLY (no markdown, no explanation outside JSON) with EXACT top-level keys:\n"
        f'{{"parent_id": "{parent_id}", "baseline": "{baseline}", "parts": [...]}}\n\n'
        f"Each element in parts MUST have EXACT keys:\n"
        f'{{"id": "<id>", "objective": "<single-line objective without newlines>", '
        f'"engine": "<writer>", "after": ["<dep_id>"], "files": ["<path>"], "checks": ["<check_id>"]}}\n\n'
        f"Hard constraints:\n"
        f"- Eligible writers ONLY (YOU MUST assign distinct writers in order across multi-part plans: "
        f"part 1 -> {writers[0]!r}"
        + (f", part 2 -> {writers[1]!r}" if len(writers) >= 2 else "")
        + f"; NEVER assign {planner_id!r} unless it is the only writer): {list(writers)}\n"
        f"- Planner ({planner_id}) and Reviewer ({reviewer_id}) rules: DO NOT set engine to {reviewer_id}.\n"
        f"- Exact writable files pool (disjoint ownership, zero overlaps across parts): {list(constraints['exact_writes'])}\n"
        f"- Protected files (do NOT put in any part files): {list(constraints['protected'])}\n"
        f"- Required check IDs (use ONLY these exact identifier tokens in `checks`; NEVER put file paths or slashes in `checks` or `id`): {check_ids_list}\n"
        f"- Check ID descriptions (reference only): {check_desc}\n"
        f"- Every element in `id`, `after`, and `checks` must match ^[a-zA-Z0-9][a-zA-Z0-9_.-]{{0,63}}$ (`after` is `[]` or earlier part IDs).\n"
        f"- Each part `objective` MUST be single-line printable ASCII (<2000 chars, no newline characters) AND MUST copy all concrete behavioral rules and edge cases from the operator objective for that part's file(s).\n"
        f"- If file B imports from file A, put A's part id in B's `after` list.\n\n"
        f"Operator objective (data):\n{objective.strip()}\n\n{snapshot_txt}"
    )

    last_err = ""
    last_raw = ""
    fallback_plan: tuple[TeamPlan, dict[str, Any]] | None = None
    ptok = 0
    ctok = 0
    for attempt in (1, 2):
        prompt = base_prompt
        if attempt == 2 and last_err:
            prompt += (
                f"\n\nYour previous JSON failed validation with: {last_err}.\n"
                f"Remember: `checks` must contain ONLY tokens from {check_ids_list} (NO slashes or filenames), "
                f"`id` and `after` must be alphanumeric identifiers (`[]` if no dependency). Previous draft: {last_raw[:600]}"
            )
        spec = EngineTaskSpec(
            task_id=f"{parent_id}_plan_{attempt}",
            workspace=ws,
            objective=prompt,
            model=p_model,
            timeout_s=min(180, max(30, timeout_s // 2)),
            max_turns=5,
            expect_no_change=True,
            use_os_sandbox=use_os_sandbox,
        )
        res = _execute_engine_once(factory(planner_id), spec, use_gpu_lock=use_gpu_lock)
        ptok += int(res.prompt_tokens)
        ctok += int(res.completion_tokens)
        raw_stdout = str(res.metadata.get("stdout") or res.stdout_tail or "")
        if res.outcome != EngineOutcome.INTERNAL_CHECKS_PASSED and not raw_stdout.strip():
            last_err = res.error or res.outcome.value
            continue
        try:
            proposal_bytes = _extract_plan_proposal_bytes(raw_stdout)
            last_raw = proposal_bytes.decode("utf-8", errors="replace")
            plan = compile_plan(
                proposal_bytes,
                parent_id=parent_id,
                baseline=baseline,
                planner=planner_id,
                reviewer=reviewer_id,
                eligible_writers=writers,
                exact_writes=constraints["exact_writes"],
                required_checks=constraints["required_checks"],
                protected=constraints["protected"],
            )
            meta = {"wall_s": res.wall_s, "model": p_model, "proposal_bytes": proposal_bytes}
            if len(plan.parts) >= 2 and len(writers) >= 2 and len({p.engine for p in plan.parts}) < 2 and attempt == 1:
                fallback_plan = (plan, meta)
                last_err = (
                    f"multi-part plan assigned every part to {plan.parts[0].engine!r}; "
                    f"assign distinct writers across parts from {list(writers[:len(plan.parts)])}"
                )
                continue
            return plan, meta, ptok, ctok
        except ValueError as exc:
            last_err = str(exc)

    if fallback_plan is not None:
        return fallback_plan[0], fallback_plan[1], ptok, ctok
    raise ValueError(f"Planner {planner_id} failed compile_plan: {last_err}")


def _team_plan_from_json(raw_json: str) -> TeamPlan:
    obj = json.loads(raw_json)
    parts = tuple(
        Part(
            id=str(p["id"]),
            objective=str(p["objective"]),
            engine=str(p["engine"]),
            after=tuple(p.get("after") or ()),
            files=tuple(p.get("files") or ()),
            checks=tuple(p.get("checks") or ()),
        )
        for p in obj["parts"]
    )
    layers = tuple(tuple(str(x) for x in layer) for layer in obj["layers"])
    return TeamPlan(
        parent_id=str(obj["parent_id"]),
        baseline=str(obj["baseline"]),
        planner=str(obj["planner"]),
        parts=parts,
        layers=layers,
        reviewer=str(obj["reviewer"]),
    )


def _format_plan_summary(plan: TeamPlan, roster: Mapping[str, Any], check_map: Mapping[str, Sequence[str]]) -> str:
    lines = [
        f"TEAM Plan digest={plan.digest[:12]} planner={plan.planner} reviewer={plan.reviewer} layers={len(plan.layers)}",
    ]
    part_by_id = {p.id: p for p in plan.parts}
    for idx, layer in enumerate(plan.layers):
        lines.append(f"  Layer {idx}:")
        for pid in layer:
            part = part_by_id[pid]
            model = roster["engine_models"].get(part.engine, "-")
            deps = list(part.after) or ["none"]
            chk_files = [check_map.get(c, ()) for c in part.checks]
            lines.append(
                f"    - {part.id}: engine={part.engine}:{model} deps={deps} files={list(part.files)} checks={list(part.checks)}->{chk_files}"
            )
    return "\n".join(lines)


def preview_team_plan(
    objective: str,
    *,
    workspace: str | Path,
    model: str = "qwen25c-7b-16k:latest",
    planner_engine: str = "pi",
    conn: sqlite3.Connection | None = None,
    available_engines: Sequence[dict[str, Any]] | None = None,
    engine_factory: Callable[[str], EngineProvider] | None = None,
    use_os_sandbox: bool = True,
) -> dict[str, Any]:
    """Read-only TEAM plan preview (`/plan --team`) without invoking writers or modifying files."""
    ws = Path(workspace).expanduser().resolve()
    constraints = _derive_plan_constraints(ws, objective)
    baseline_bytes = _snapshot_workspace_bytes(ws)
    baseline_sha = compute_workspace_tree_sha256(ws)
    tags, _ = OllamaChat(timeout_s=5.0).probe_tags_detailed() if engine_factory is None else ({}, None)
    roster = select_team_roster(
        conn,
        available_engines=available_engines,
        installed_tags=tags,
        default_model=model,
    )
    if planner_engine and planner_engine in roster["engine_models"]:
        roster["planner"] = planner_engine
    if not roster.get("ok"):
        return {
            "ok": False,
            "summary": f"TEAM roster unavailable (planner={roster.get('planner')}, reviewer={roster.get('reviewer')}, writers={roster.get('eligible_writers')}, unavailable={roster.get('unavailable_engines')})",
            "roster": roster,
        }
    parent_id = f"plan_{uuid.uuid4().hex[:10]}"
    try:
        plan, meta, pt, ct = _run_planner(
            ws=ws,
            parent_id=parent_id,
            baseline=baseline_sha,
            objective=objective,
            roster=roster,
            constraints=constraints,
            factory=engine_factory or get_engine,
            use_gpu_lock=engine_factory is None,
            timeout_s=90,
            use_os_sandbox=use_os_sandbox,
        )
    except ValueError as exc:
        return {"ok": False, "summary": f"TEAM planning failed: {exc}", "roster": roster}
    _ = baseline_bytes
    return {
        "ok": True,
        "plan_digest": plan.digest,
        "plan": asdict(plan),
        "check_map": {k: list(v) for k, v in constraints["check_map"].items()},
        "roster": roster,
        "prompt_tokens": pt,
        "completion_tokens": ct,
        "summary": _format_plan_summary(plan, roster, constraints["check_map"]),
        "plan_meta": {"wall_s": meta["wall_s"], "model": meta["model"]},
    }


def _render_candidate_diff(before_bytes: Mapping[str, bytes], ws: Path, files: Sequence[str]) -> str:
    import difflib

    chunks: list[str] = []
    for rel in sorted(files):
        old = (before_bytes.get(rel) or b"").decode("utf-8", errors="replace").splitlines(keepends=True)
        fp = ws / rel
        new = (fp.read_bytes() if fp.is_file() else b"").decode("utf-8", errors="replace").splitlines(keepends=True)
        diff = "".join(difflib.unified_diff(old, new, fromfile=f"a/{rel}", tofile=f"b/{rel}"))
        if diff:
            chunks.append(diff)
    return "\n".join(chunks)


def _check_part_candidate(
    ws_copy: Path,
    *,
    part: Part,
    before_copy_hashes: Mapping[str, str],
    protected: Collection[str],
) -> tuple[bool, str, dict[str, bytes]]:
    """Verify strictly that ONLY non-symlink part.files changed in ws_copy."""
    owned = set(part.files)
    after_copy_bytes = _snapshot_workspace_bytes(ws_copy)
    after_copy_hashes = _snapshot_hashes(after_copy_bytes)
    changed = sorted(
        k
        for k in set(before_copy_hashes) | set(after_copy_hashes)
        if before_copy_hashes.get(k) != after_copy_hashes.get(k)
        and not is_adapter_pollution_path(k)
    )
    for rel in owned:
        target = ws_copy / rel
        if target.is_symlink() or target.parent.is_symlink():
            return False, f"Symlink detected on owned target `{rel}`", {}
    unauthorized = [c for c in changed if c not in owned]
    if unauthorized:
        return False, f"Worker modified files outside owned scope {list(owned)}: {unauthorized}", {}
    prot_lower = {p.rstrip("/").casefold() for p in protected}
    for rel in changed:
        rk = rel.casefold()
        if any(rk == p or rk.startswith(p + "/") for p in prot_lower):
            return False, f"Worker touched protected file `{rel}`", {}
    payload: dict[str, bytes] = {}
    for rel in part.files:
        fp = ws_copy / rel
        if not fp.is_file():
            return False, f"Owned output `{rel}` is missing", {}
        payload[rel] = fp.read_bytes()
    return True, "", payload


def _check_stale_baseline(
    ws: Path,
    *,
    expected_hashes: Mapping[str, str],
    editable_exempt: Collection[str] = (),
) -> tuple[bool, list[str]]:
    live_hashes = _snapshot_hashes(_snapshot_workspace_bytes(ws))
    exempt = set(editable_exempt)
    drifted = sorted(
        rel
        for rel in set(expected_hashes) | set(live_hashes)
        if rel not in exempt
        and not is_adapter_pollution_path(rel)
        and expected_hashes.get(rel) != live_hashes.get(rel)
    )
    return len(drifted) == 0, drifted


def _integrate_part_files(ws: Path, owned_payload: Mapping[str, bytes]) -> dict[str, str]:
    new_hashes: dict[str, str] = {}
    for rel, content in sorted(owned_payload.items()):
        dest = (ws / rel).resolve()
        if not dest.is_relative_to(ws) or dest.is_symlink():
            raise ValueError(f"Refused unsafe integration target {rel}")
        dest.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=dest.parent, prefix=".horus_part_", delete=False) as tf:
            tf.write(content)
            tf.flush()
            tmp_name = tf.name
        try:
            os.replace(tmp_name, dest)
        except Exception:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        new_hashes[rel] = hashlib.sha256(content).hexdigest()
    return new_hashes


def _scope_objective_for_part(
    ws: Path,
    objective: str,
    part_files: Sequence[str],
    all_editable_files: Sequence[str],
) -> str:
    """Filter parent objective lines to remove sibling-file directives and whole-repo test commands."""
    owned_set = set(part_files)
    sibling_set = set(all_editable_files) - owned_set

    def _top_defs(rel_paths: Iterable[str]) -> set[str]:
        names: set[str] = set()
        for rel in rel_paths:
            fp = ws / rel
            if not fp.is_file():
                continue
            try:
                tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"))
            except (OSError, SyntaxError):
                continue
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    names.add(node.name)
        return names

    owned_defs = _top_defs(owned_set)
    sibling_defs = _top_defs(sibling_set) - owned_defs
    sib_subj = (
        re.compile(
            r"\b(?:in|def|class|function|method)\s+`?(?:"
            + "|".join(re.escape(s) for s in sorted(sibling_defs))
            + r")\b",
            re.I,
        )
        if sibling_defs
        else None
    )
    own_subj = (
        re.compile(
            r"\b(?:in|def|class|function|method)\s+`?(?:"
            + "|".join(re.escape(s) for s in sorted(owned_defs))
            + r")\b",
            re.I,
        )
        if owned_defs
        else None
    )

    kept: list[str] = []
    for raw_line in (objective or "").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        if "unittest discover" in low or "pytest " in low:
            continue
        if sibling_set and any(sf in line for sf in sibling_set):
            if any(of in line for of in owned_set):
                sents = re.split(r"(?<=[.!?])\s+", line)
                clean_sents = [
                    s
                    for s in sents
                    if s and not any(sf in s for sf in sibling_set) and "unittest discover" not in s.lower()
                ]
                if clean_sents:
                    line = " ".join(clean_sents)
                else:
                    continue
            else:
                continue
        if sib_subj is not None and sib_subj.search(line) and not (own_subj is not None and own_subj.search(line)):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def _run_part_attempt(
    *,
    ws: Path,
    part: Part,
    engine_id: str,
    model: str,
    attempt: int,
    parent_task_id: str,
    objective: str,
    check_map: Mapping[str, Sequence[str]],
    protected: Collection[str],
    all_files: Sequence[str],
    factory: Callable[[str], EngineProvider],
    use_gpu_lock: bool,
    timeout_s: int,
    use_os_sandbox: bool,
    corrective_instructions: str = "",
) -> dict[str, Any]:
    scoped_tests = tuple(
        sorted({tf for chk in part.checks for tf in (check_map.get(chk) or ()) if (ws / tf).is_file()})
    )
    editable_pool = [f for f in all_files if f not in set(protected)]
    scoped_req = _scope_objective_for_part(ws, objective, part.files, editable_pool)
    part_protected = sorted(
        (set(protected) | {f for f in all_files if f not in set(part.files)})
    )
    prior_bytes_note = (
        f"TEAM PART ASSIGNMENT `{part.id}` — EDIT ONLY {list(part.files)} and keep all other files byte-identical.\n"
        f"Apply the required code changes directly to {list(part.files)} now (do NOT edit any file outside {list(part.files)}; "
        f"HORUS automatically runs scoped verification {list(scoped_tests)} in an isolated sandbox after your edit).\n\n"
        f"Part objective: {part.objective}\n"
        + (f"\nScoped requirements for {list(part.files)}:\n{scoped_req}\n" if scoped_req else "")
    )
    with tempfile.TemporaryDirectory(prefix=f"horus_part_{part.id}_") as tmp:
        part_ws = Path(tmp) / "repo"
        copy_workspace(ws, part_ws, ignore=(".git", "__pycache__", ".venv", "venv", "node_modules"))
        before_copy_hashes = _snapshot_hashes(_snapshot_workspace_bytes(part_ws))
        spec = EngineTaskSpec(
            task_id=f"{parent_task_id}_{part.id}_att{attempt}",
            workspace=part_ws,
            objective=prior_bytes_note,
            model=model,
            timeout_s=timeout_s,
            max_turns=10,
            protected_tests=tuple(part_protected),
            permitted_files=part.files,
            scoped_test_files=scoped_tests,
            corrective_instructions=corrective_instructions,
            use_os_sandbox=use_os_sandbox,
        )
        res = _execute_engine_once(factory(engine_id), spec, use_gpu_lock=use_gpu_lock)
        scope_ok, scope_err, payload = _check_part_candidate(
            part_ws, part=part, before_copy_hashes=before_copy_hashes, protected=part_protected
        )
        passed = bool(res.outcome == EngineOutcome.INTERNAL_CHECKS_PASSED and scope_ok)
        err_msg = scope_err or res.error or ("" if passed else res.outcome.value)
        return {
            "passed": passed,
            "res": res,
            "payload": payload if passed else {},
            "scoped_tests": scoped_tests,
            "error": err_msg,
        }


def _persist_part_attempt(
    conn: sqlite3.Connection | None,
    *,
    parent_task_id: str,
    plan_digest: str,
    part_id: str,
    attempt: int,
    engine_id: str,
    model: str,
    model_digest: str,
    input_sha: str,
    candidate_sha: str,
    status: str,
    changed_files: Sequence[str],
    owned_hashes: Mapping[str, str],
    checks_passed: bool,
    wall_s: float,
    prompt_tokens: int,
    completion_tokens: int,
    corrective_order: dict[str, Any] | None = None,
    error: str = "",
) -> None:
    if conn is None:
        return
    conn.execute(
        """
        INSERT OR REPLACE INTO team_part_runs (
            run_id, parent_task_id, plan_digest, part_id, attempt, engine_id, model,
            model_digest, input_sha256, candidate_sha256, status, changed_files_json,
            owned_hashes_json, checks_passed, wall_s, prompt_tokens, completion_tokens,
            corrective_order_json, error, recorded_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"tpr_{uuid.uuid4().hex[:12]}",
            parent_task_id,
            plan_digest,
            part_id,
            attempt,
            engine_id,
            model,
            model_digest,
            input_sha,
            candidate_sha,
            status,
            json.dumps(list(changed_files), sort_keys=True),
            json.dumps(dict(owned_hashes), sort_keys=True),
            1 if checks_passed else 0,
            float(wall_s),
            int(prompt_tokens),
            int(completion_tokens),
            json.dumps(corrective_order, sort_keys=True) if corrective_order else None,
            error[:500],
            utc_now_iso(),
        ),
    )
    conn.commit()


def _run_peer_review(
    *,
    ws: Path,
    plan: TeamPlan,
    cycle: int,
    objective: str,
    initial_bytes: Mapping[str, bytes],
    changed_files: Sequence[str],
    roster: Mapping[str, Any],
    factory: Callable[[str], EngineProvider],
    use_gpu_lock: bool,
    timeout_s: int,
    use_os_sandbox: bool,
    conn: sqlite3.Connection | None,
) -> dict[str, Any]:
    reviewer_id = plan.reviewer
    r_model = str(roster["engine_models"].get(reviewer_id) or "qwen25c-7b-16k:latest")
    r_digest = str(roster["model_digests"].get(reviewer_id) or "")
    cand_sha = compute_workspace_tree_sha256(ws)
    diff_txt = _render_candidate_diff(before_bytes=initial_bytes, ws=ws, files=changed_files)
    current_files_txt = "\n\n".join(
        f"--- {rel} (current candidate) ---\n{(ws / rel).read_text(encoding='utf-8', errors='replace')[:2400]}"
        for rel in changed_files
        if (ws / rel).is_file()
    )
    prompt = (
        f"You are the independent read-only peer reviewer ({reviewer_id}). DO NOT modify any files.\n"
        f"Audit every requirement in the objective against the modified files and diff below.\n"
        f"Verify edge cases carefully (leading zeros, empty inputs, zero counts, multi-batch sums, input immutability, single-pass iterables).\n"
        f"Respond with STRICT JSON ONLY:\n"
        f'{{"verdict": "approved" | "rejected", "findings": [{{"file": "...", "requirement": "...", "input": "...", "observed": "...", "expected": "..."}}], "summary": "..."}}\n\n'
        f"Objective:\n{objective.strip()}\n\nChanged files: {list(changed_files)}\n\nCombined diff:\n{diff_txt[:6000]}"
        + (f"\n\nCurrent modified file contents:\n{current_files_txt}" if current_files_txt else "")
    )
    with tempfile.TemporaryDirectory(prefix=f"horus_review_c{cycle}_") as tmp:
        rev_ws = Path(tmp) / "repo"
        copy_workspace(ws, rev_ws, ignore=(".git", "__pycache__", ".venv", "venv", "node_modules"))
        spec = EngineTaskSpec(
            task_id=f"{plan.parent_id}_review_c{cycle}",
            workspace=rev_ws,
            objective=prompt,
            model=r_model,
            timeout_s=min(180, max(30, timeout_s // 2)),
            max_turns=5,
            expect_no_change=True,
            use_os_sandbox=use_os_sandbox,
        )
        res = _execute_engine_once(factory(reviewer_id), spec, use_gpu_lock=use_gpu_lock)
    raw_stdout = str(res.metadata.get("stdout") or res.stdout_tail or "")
    parsed = _extract_json_object(raw_stdout) or {}
    raw_verdict = str(parsed.get("verdict") or "").strip().lower()
    findings = parsed.get("findings") if isinstance(parsed.get("findings"), list) else []
    summary = str(parsed.get("summary") or "").strip()

    if res.outcome != EngineOutcome.INTERNAL_CHECKS_PASSED and raw_verdict not in {"approved", "rejected"}:
        verdict = "indeterminate"
        summary = summary or f"Reviewer {reviewer_id} failed ({res.error or res.outcome.value})"
    elif raw_verdict == "rejected" or (findings and raw_verdict != "approved"):
        verdict = "rejected"
    elif raw_verdict == "approved":
        verdict = "approved"
    else:
        verdict = "approved" if not res.changed_files and res.exit_code == 0 else "indeterminate"

    if conn is not None:
        conn.execute(
            """
            INSERT INTO team_reviews (
                review_id, parent_task_id, plan_digest, cycle, reviewer, model, model_digest,
                candidate_sha256, verdict, findings_json, summary, prompt_tokens,
                completion_tokens, wall_s, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                f"trev_{uuid.uuid4().hex[:12]}",
                plan.parent_id,
                plan.digest,
                cycle,
                reviewer_id,
                r_model,
                r_digest,
                cand_sha,
                verdict,
                json.dumps(findings, sort_keys=True),
                summary[:500],
                int(res.prompt_tokens),
                int(res.completion_tokens),
                float(res.wall_s),
                utc_now_iso(),
            ),
        )
        conn.commit()
    return {
        "cycle": cycle,
        "reviewer": reviewer_id,
        "model": r_model,
        "verdict": verdict,
        "findings": findings,
        "summary": summary,
        "changed_files": list(res.changed_files),
        "wall_s": res.wall_s,
        "prompt_tokens": int(res.prompt_tokens),
        "completion_tokens": int(res.completion_tokens),
    }


def run_team_engineering_task(
    *,
    workspace: Path,
    task_id: str,
    objective: str,
    baseline_idx: dict[str, Any],
    baseline_rep: dict[str, Any],
    baseline_tree_sha: str,
    initial_jcs_workspace_sha: str,
    proc_engine: EngineeringProcedureEngine,
    proc_id: str,
    reqs: Sequence[dict[str, Any]],
    protected_tests: Sequence[str] = (),
    required_new_tests: Sequence[str] = (),
    permitted_files: Sequence[str] | None = None,
    available_engines: Sequence[dict[str, Any]] | None = None,
    available_models: Sequence[str] | None = None,
    preferred_engine: str | None = None,
    preferred_model: str | None = None,
    allowed_engines: Sequence[str] | None = None,
    timeout_s: int = 300,
    use_os_sandbox: bool = True,
    conn: sqlite3.Connection | None = None,
    engine_factory: Callable[[str], EngineProvider] | None = None,
    reviewer_chat_fn: Callable[..., dict[str, Any]] | None = None,
    operator_tests: OperatorAcceptanceTests | None = None,
    external_verification_required: bool = False,
    cancel_event: threading.Event | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    original_files: Mapping[str, bytes] | None = None,
    resumes_task_id: str | None = None,
) -> dict[str, Any]:
    """Execute collaborative TEAM workflow with persistent plan, isolated part runs, Vibe review & QCA acceptance."""
    from horus.quality.orchestrator import CorrectiveWorkOrder, build_localized_defect, run_s10_independent_qca

    t0 = time.monotonic()
    ws = Path(workspace).expanduser().resolve()
    ensure_team_tables(conn)
    factory = engine_factory or get_engine
    use_gpu_lock = engine_factory is None
    tags, _ = OllamaChat(timeout_s=5.0).probe_tags_detailed() if engine_factory is None else ({}, None)

    eff_model = preferred_model or (list(available_models)[0] if available_models else "qwen25c-7b-16k:latest")
    if conn is not None:
        ensure_persistent_workforce_roster(
            conn,
            available_engines=available_engines,
            installed_tags=tags,
            default_model=eff_model,
        )
    live_ps = OllamaChat(timeout_s=2.0).probe_ps_live() if engine_factory is None else None
    active_resident_model: str | None = (
        str(live_ps[0]["name"]) if (live_ps and live_ps[0].get("name")) else eff_model
    )
    model_switches = 0

    def _note_model_use(model_name: str) -> None:
        nonlocal active_resident_model, model_switches
        clean_m = (model_name or "").strip()
        if not clean_m:
            return
        if active_resident_model and active_resident_model != clean_m:
            model_switches += 1
        active_resident_model = clean_m

    roster = select_team_roster(
        conn,
        available_engines=available_engines,
        preferred_model=preferred_model,
        preferred_engine=None if preferred_engine == "native_horus" else preferred_engine,
        allowed_engines=allowed_engines,
        installed_tags=tags,
        default_model=eff_model,
    )
    if not roster.get("ok"):
        proc_engine.transition(
            proc_id,
            ProcedureState.BLOCKED,
            evidence=TransitionEvidence(
                producer="horus.team.roster",
                checks_passed=False,
                artifacts={"roster": roster},
                notes="required team roles unavailable",
            ),
        )
        return {
            "task_id": task_id,
            "procedure_id": proc_id,
            "procedure_state": proc_engine.load(proc_id).current_state.value,
            "outcome": EngineOutcome.ENGINE_UNAVAILABLE.value,
            "accepted": False,
            "roster": roster,
            "participants": [],
            "changed_files": [],
            "error": f"Team roster unavailable without substitution: {roster.get('unavailable_engines')}",
            "wall_s": round(time.monotonic() - t0, 2),
        }

    # Check if an earlier plan exists for this task_id (or resumed parent task).
    saved_plan_row = None
    if conn is not None:
        lookup_keys = [k for k in (resumes_task_id, task_id) if k]
        for key in lookup_keys:
            saved_plan_row = conn.execute(
                "SELECT * FROM team_plans WHERE parent_task_id = ?", (key,)
            ).fetchone()
            if saved_plan_row is not None:
                break

    constraints = _derive_plan_constraints(
        ws, objective, protected_tests=protected_tests, permitted_files=permitted_files
    )
    initial_bytes = _snapshot_workspace_bytes(ws)
    initial_hashes = _snapshot_hashes(initial_bytes)
    total_ptok = 0
    total_ctok = 0
    participants: dict[str, dict[str, Any]] = {}

    def _mark_participant(eid: str, role: str, model: str, status: str) -> None:
        participants[f"{role}:{eid}"] = {"engine_id": eid, "role": role, "model": model, "status": status}

    if saved_plan_row is not None:
        plan = _team_plan_from_json(str(saved_plan_row["plan_json"]))
        saved_base_hashes = json.loads(str(saved_plan_row["baseline_hashes_json"]))
        check_map = {k: tuple(v) for k, v in json.loads(str(saved_plan_row["check_map_json"])).items()}
        # Determine owned hashes already integrated on disk so resume skips completed parts
        integrated_owned: dict[str, dict[str, str]] = {}
        if conn is not None:
            int_rows = conn.execute(
                """
                SELECT part_id, owned_hashes_json, changed_files_json, engine_id, model, wall_s
                FROM team_part_runs
                WHERE parent_task_id = ? AND plan_digest = ? AND status = 'INTEGRATED'
                """,
                (plan.parent_id, plan.digest),
            ).fetchall()
            for r in int_rows:
                integrated_owned[str(r["part_id"])] = json.loads(str(r["owned_hashes_json"] or "{}"))
        accounted_hashes = dict(saved_base_hashes)
        for p_id, h_map in integrated_owned.items():
            accounted_hashes.update(h_map)
        clean_resume, drifted = _check_stale_baseline(ws, expected_hashes=accounted_hashes)
        if not clean_resume:
            proc_engine.transition(
                proc_id,
                ProcedureState.BLOCKED,
                evidence=TransitionEvidence(
                    producer="horus.team.resume",
                    checks_passed=False,
                    artifacts={"drifted_files": drifted},
                    notes="stale baseline on team resume",
                ),
            )
            return {
                "task_id": task_id,
                "procedure_id": proc_id,
                "procedure_state": proc_engine.load(proc_id).current_state.value,
                "outcome": EngineOutcome.BLOCKED.value,
                "code": "STALE_BASELINE",
                "accepted": False,
                "drifted_files": drifted,
                "changed_files": [],
                "participants": [],
                "error": f"Stale baseline: files changed outside HORUS session ({drifted}); preserving outside edits.",
                "wall_s": round(time.monotonic() - t0, 2),
            }
        expected_hashes = accounted_hashes
        plan_parent_id = plan.parent_id
    else:
        try:
            plan, plan_meta, p_pt, p_ct = _run_planner(
                ws=ws,
                parent_id=task_id,
                baseline=baseline_tree_sha,
                objective=objective,
                roster=roster,
                constraints=constraints,
                factory=factory,
                use_gpu_lock=use_gpu_lock,
                timeout_s=timeout_s,
                use_os_sandbox=use_os_sandbox,
            )
        except ValueError as exc:
            proc_engine.transition(
                proc_id,
                ProcedureState.BLOCKED,
                evidence=TransitionEvidence(
                    producer="horus.team.planner",
                    checks_passed=False,
                    artifacts={"error": str(exc)},
                    notes="team plan compilation failed",
                ),
            )
            return {
                "task_id": task_id,
                "procedure_id": proc_id,
                "procedure_state": proc_engine.load(proc_id).current_state.value,
                "outcome": EngineOutcome.ENGINEERING_FAILURE.value,
                "accepted": False,
                "changed_files": [],
                "participants": [],
                "error": str(exc),
                "wall_s": round(time.monotonic() - t0, 2),
            }
        total_ptok += p_pt
        total_ctok += p_ct
        _note_model_use(str(plan_meta["model"]))
        check_map = dict(constraints["check_map"])
        plan_parent_id = task_id
        expected_hashes = dict(initial_hashes)
        _mark_participant(plan.planner, "planner", plan_meta["model"], "PLANNED")
        if conn is not None:
            conn.execute(
                """
                INSERT OR REPLACE INTO team_plans (
                    parent_task_id, resumes_task_id, plan_digest, baseline_sha256,
                    baseline_hashes_json, planner, reviewer, proposal_json, plan_json,
                    check_map_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task_id,
                    resumes_task_id or "",
                    plan.digest,
                    baseline_tree_sha,
                    json.dumps(initial_hashes, sort_keys=True),
                    plan.planner,
                    plan.reviewer,
                    plan_meta["proposal_bytes"].decode("utf-8", errors="replace"),
                    json.dumps(asdict(plan), sort_keys=True),
                    json.dumps({k: list(v) for k, v in check_map.items()}, sort_keys=True),
                    utc_now_iso(),
                ),
            )
            conn.commit()

    part_by_id = {p.id: p for p in plan.parts}
    _emit(
        on_event,
        "team.planned",
        {
            "parent_id": plan_parent_id,
            "plan_digest": plan.digest,
            "planner": plan.planner,
            "reviewer": plan.reviewer,
            "layers": [list(layer) for layer in plan.layers],
            "parts": [
                {
                    "id": p.id,
                    "engine": p.engine,
                    "model": roster["engine_models"].get(p.engine, eff_model),
                    "after": list(p.after),
                    "files": list(p.files),
                    "checks": list(p.checks),
                    "status": "PLANNED",
                }
                for p in plan.parts
            ],
        },
    )

    outer_guard = TransactionalWorkspaceGuard(
        ws,
        protected_tests=tuple(constraints["protected"]),
        permitted_files=tuple(constraints["exact_writes"]),
    )
    outer_guard.snapshot()

    proc_engine.transition(
        proc_id,
        ProcedureState.IMPLEMENTATION,
        evidence=TransitionEvidence(
            producer="horus.team.dispatcher",
            checks_passed=True,
            artifacts={
                "target_files": list(constraints["exact_writes"]),
                "expect_no_change": False,
                "plan_digest": plan.digest,
                "layers": [list(l) for l in plan.layers],
            },
        ),
    )

    team_part_results: dict[str, dict[str, Any]] = {}
    work_orders: list[dict[str, Any]] = []
    worker_history: list[dict[str, Any]] = []

    def _run_one_part(part: Part, *, extra_wo: CorrectiveWorkOrder | None = None) -> tuple[bool, str, EngineOutcome]:
        nonlocal total_ptok, total_ctok
        if cancel_event is not None and cancel_event.is_set():
            return False, "cancelled", EngineOutcome.ENGINEERING_FAILURE

        # Check persisted INTEGRATED state for resume skip without re-running completed parts.
        if extra_wo is None and conn is not None:
            done_row = conn.execute(
                """
                SELECT * FROM team_part_runs
                WHERE parent_task_id = ? AND plan_digest = ? AND part_id = ? AND status = 'INTEGRATED'
                ORDER BY attempt DESC LIMIT 1
                """,
                (plan_parent_id, plan.digest, part.id),
            ).fetchone()
            if done_row is not None:
                recorded_hashes = json.loads(str(done_row["owned_hashes_json"] or "{}"))
                live_ok = all(
                    (ws / rel).is_file()
                    and hashlib.sha256((ws / rel).read_bytes()).hexdigest() == recorded_hashes.get(rel)
                    for rel in part.files
                )
                if live_ok:
                    info = {
                        "part_id": part.id,
                        "engine": str(done_row["engine_id"]),
                        "model": str(done_row["model"]),
                        "files": list(part.files),
                        "after": list(part.after),
                        "checks": list(part.checks),
                        "status": "INTEGRATED",
                        "reused_completed": True,
                        "attempt": int(done_row["attempt"]),
                        "wall_s": 0.0,
                    }
                    team_part_results[part.id] = info
                    _emit(on_event, "team.part.updated", info)
                    return True, "", EngineOutcome.INTERNAL_CHECKS_PASSED

        base_ok, drifted = _check_stale_baseline(ws, expected_hashes=expected_hashes)
        if not base_ok:
            return False, f"Stale baseline before `{part.id}`: {drifted}", EngineOutcome.BLOCKED

        # Determine writer sequence (primary + bounded qualified fallback excluding reviewer).
        fallbacks = [w for w in roster["eligible_writers"] if w != part.engine and w != plan.reviewer]
        engines_to_try = [part.engine, *(fallbacks[:1] if fallbacks else [part.engine])]
        corr_inst = extra_wo.to_instructions() if extra_wo is not None else ""
        attempt_offset = 0
        if conn is not None:
            mx = conn.execute(
                "SELECT COALESCE(MAX(attempt), 0) FROM team_part_runs WHERE parent_task_id=? AND plan_digest=? AND part_id=?",
                (plan_parent_id, plan.digest, part.id),
            ).fetchone()
            attempt_offset = int(mx[0] or 0)

        last_err = ""
        last_outcome = EngineOutcome.ENGINEERING_FAILURE
        for idx, eng_id in enumerate(engines_to_try, start=1):
            if cancel_event is not None and cancel_event.is_set():
                return False, "cancelled", EngineOutcome.ENGINEERING_FAILURE
            att_num = attempt_offset + idx
            eng_model = str(roster["engine_models"].get(eng_id) or eff_model)
            eng_digest = str(roster["model_digests"].get(eng_id) or "")
            _emit(
                on_event,
                "team.part.updated",
                {
                    "part_id": part.id,
                    "engine": eng_id,
                    "model": eng_model,
                    "after": list(part.after),
                    "files": list(part.files),
                    "checks": list(part.checks),
                    "status": "RUNNING",
                    "attempt": att_num,
                },
            )
            in_sha = compute_workspace_tree_sha256(ws)
            att_res = _run_part_attempt(
                ws=ws,
                part=part,
                engine_id=eng_id,
                model=eng_model,
                attempt=att_num,
                parent_task_id=plan_parent_id,
                objective=objective,
                check_map=check_map,
                protected=constraints["protected"],
                all_files=constraints["all_files"],
                factory=factory,
                use_gpu_lock=use_gpu_lock,
                timeout_s=max(30, timeout_s // max(1, len(plan.parts))),
                use_os_sandbox=use_os_sandbox,
                corrective_instructions=corr_inst,
            )
            res_obj = att_res["res"]
            total_ptok += int(res_obj.prompt_tokens)
            total_ctok += int(res_obj.completion_tokens)
            if res_obj.outcome != EngineOutcome.ENGINE_UNAVAILABLE:
                _mark_participant(eng_id, f"implementer:{part.id}", eng_model, res_obj.outcome.value)
            worker_history.append(
                {
                    "part_id": part.id,
                    "attempt": att_num,
                    "engine_id": eng_id,
                    "model": eng_model,
                    "engine_outcome": res_obj.outcome.value,
                    "wall_s": res_obj.wall_s,
                    "changed_files": list(res_obj.changed_files),
                    "passed": att_res["passed"],
                }
            )
            if cancel_event is not None and cancel_event.is_set():
                return False, "cancelled", EngineOutcome.ENGINEERING_FAILURE
            if att_res["passed"]:
                # Re-verify baseline has not drifted concurrently outside HORUS before integrating.
                base_ok2, drifted2 = _check_stale_baseline(ws, expected_hashes=expected_hashes)
                if not base_ok2:
                    return False, f"Stale baseline during integration of `{part.id}`: {drifted2}", EngineOutcome.BLOCKED
                new_owned = _integrate_part_files(ws, att_res["payload"])
                expected_hashes.update(new_owned)
                cand_sha = compute_workspace_tree_sha256(ws)
                _persist_part_attempt(
                    conn,
                    parent_task_id=plan_parent_id,
                    plan_digest=plan.digest,
                    part_id=part.id,
                    attempt=att_num,
                    engine_id=eng_id,
                    model=eng_model,
                    model_digest=eng_digest,
                    input_sha=in_sha,
                    candidate_sha=cand_sha,
                    status="INTEGRATED",
                    changed_files=list(part.files),
                    owned_hashes=new_owned,
                    checks_passed=True,
                    wall_s=res_obj.wall_s,
                    prompt_tokens=res_obj.prompt_tokens,
                    completion_tokens=res_obj.completion_tokens,
                    corrective_order=asdict(extra_wo) if extra_wo else None,
                )
                diff_prev = _render_candidate_diff(initial_bytes, ws, part.files)[:400]
                info = {
                    "part_id": part.id,
                    "engine": eng_id,
                    "model": eng_model,
                    "after": list(part.after),
                    "files": list(part.files),
                    "checks": list(part.checks),
                    "status": "INTEGRATED",
                    "attempt": att_num,
                    "wall_s": res_obj.wall_s,
                    "diff_preview": diff_prev,
                    "reused_completed": False,
                }
                team_part_results[part.id] = info
                _emit(on_event, "team.part.updated", info)
                return True, "", EngineOutcome.INTERNAL_CHECKS_PASSED

            last_err = str(att_res["error"] or res_obj.outcome.value)
            last_outcome = res_obj.outcome
            wo = CorrectiveWorkOrder(
                work_order_id=f"cwo_{uuid.uuid4().hex[:10]}",
                iteration=att_num,
                verdict="rejected",
                defects=[
                    build_localized_defect(
                        ws,
                        requirement_id=part.checks[0] if part.checks else part.id,
                        requirement_text=part.objective,
                        source_file=part.files[0],
                        observed_behavior=last_err,
                        expected_behavior=f"Pass scoped checks {list(att_res['scoped_tests'])} modifying only {list(part.files)}",
                        authorized_modification_scope=list(part.files),
                    )
                ],
                authorized_modification_scope=list(part.files),
                recommended_worker_escalation=engines_to_try[idx] if idx < len(engines_to_try) else None,
                summary=f"Part `{part.id}` failed under `{eng_id}`: {last_err}",
            )
            work_orders.append(asdict(wo))
            corr_inst = wo.to_instructions()
            _persist_part_attempt(
                conn,
                parent_task_id=plan_parent_id,
                plan_digest=plan.digest,
                part_id=part.id,
                attempt=att_num,
                engine_id=eng_id,
                model=eng_model,
                model_digest=eng_digest,
                input_sha=in_sha,
                candidate_sha="",
                status="FAILED",
                changed_files=list(res_obj.changed_files),
                owned_hashes={},
                checks_passed=False,
                wall_s=res_obj.wall_s,
                prompt_tokens=res_obj.prompt_tokens,
                completion_tokens=res_obj.completion_tokens,
                corrective_order=asdict(wo),
                error=last_err,
            )
        return False, last_err, last_outcome

    # Execute DAG layers in topological order, ordering independent parts per layer to minimize VRAM swaps.
    scheduled_layers: list[list[str]] = []
    for layer in plan.layers:
        ordered_layer = order_layer_for_resident_model(
            layer,
            part_by_id,
            roster["engine_models"],
            active_resident_model,
        )
        scheduled_layers.append(list(ordered_layer))
        for pid in ordered_layer:
            part = part_by_id[pid]
            ok_part, p_err, p_out = _run_one_part(part)
            if pid in team_part_results:
                _note_model_use(str(team_part_results[pid].get("model") or ""))
            if not ok_part:
                if cancel_event is not None and cancel_event.is_set():
                    outer_guard.rollback_all()
                    proc_engine.transition(
                        proc_id,
                        ProcedureState.CANCELLED,
                        evidence=TransitionEvidence(producer="horus.team", checks_passed=False, notes="cancelled"),
                    )
                    return {
                        "task_id": task_id,
                        "procedure_id": proc_id,
                        "procedure_state": ProcedureState.CANCELLED.value,
                        "outcome": EngineOutcome.ENGINEERING_FAILURE.value,
                        "accepted": False,
                        "changed_files": [],
                        "team_plan": asdict(plan),
                        "team_parts": team_part_results,
                        "participants": list(participants.values()),
                        "work_orders": work_orders,
                        "error": "Team execution cancelled; workspace rolled back.",
                        "wall_s": round(time.monotonic() - t0, 2),
                    }
                if p_out == EngineOutcome.BLOCKED:
                    return {
                        "task_id": task_id,
                        "procedure_id": proc_id,
                        "procedure_state": ProcedureState.BLOCKED.value,
                        "outcome": EngineOutcome.BLOCKED.value,
                        "code": "STALE_BASELINE",
                        "accepted": False,
                        "changed_files": [c for c in outer_guard.verify_and_enforce(rollback_on_violation=False)["changed_files"]],
                        "team_plan": asdict(plan),
                        "team_parts": team_part_results,
                        "participants": list(participants.values()),
                        "work_orders": work_orders,
                        "error": p_err,
                        "wall_s": round(time.monotonic() - t0, 2),
                    }
                outer_guard.rollback_all()
                proc_engine.transition(
                    proc_id,
                    ProcedureState.FAILED,
                    evidence=TransitionEvidence(producer="horus.team.part", checks_passed=False, notes=p_err[:200]),
                )
                return {
                    "task_id": task_id,
                    "procedure_id": proc_id,
                    "procedure_state": ProcedureState.FAILED.value,
                    "outcome": p_out.value,
                    "accepted": False,
                    "changed_files": [],
                    "team_plan": asdict(plan),
                    "team_parts": team_part_results,
                    "participants": list(participants.values()),
                    "work_orders": work_orders,
                    "worker_history": worker_history,
                    "error": p_err,
                    "wall_s": round(time.monotonic() - t0, 2),
                }

    # Stage 3: Independent read-only peer review (max 1 corrective repair cycle).
    clean_changed = sorted({f for p in plan.parts for f in p.files})
    review_res: dict[str, Any] = {}
    for cycle in (1, 2):
        review_res = _run_peer_review(
            ws=ws,
            plan=plan,
            cycle=cycle,
            objective=objective,
            initial_bytes=initial_bytes,
            changed_files=clean_changed,
            roster=roster,
            factory=factory,
            use_gpu_lock=use_gpu_lock,
            timeout_s=timeout_s,
            use_os_sandbox=use_os_sandbox,
            conn=conn,
        )
        total_ptok += review_res["prompt_tokens"]
        total_ctok += review_res["completion_tokens"]
        _note_model_use(str(review_res["model"]))
        _mark_participant(plan.reviewer, "reviewer", review_res["model"], review_res["verdict"])
        _emit(on_event, "team.review.completed", review_res)
        if review_res["verdict"] == "approved" or cycle == 2:
            break
        # Map reviewer findings to owning parts.
        findings = review_res.get("findings") or []
        target_parts: list[Part] = []
        for f in findings:
            if not isinstance(f, Mapping):
                continue
            try:
                fpath = normalize_rel_posix(str(f.get("file") or ""))
            except ValueError:
                fpath = ""
            for p in plan.parts:
                if fpath in p.files and p not in target_parts:
                    target_parts.append(p)
        if not target_parts:
            target_parts = list(plan.parts)
        repair_ok = True
        for tp in target_parts:
            wo = CorrectiveWorkOrder(
                work_order_id=f"cwo_rev_{uuid.uuid4().hex[:10]}",
                iteration=cycle,
                verdict="rejected",
                defects=[
                    build_localized_defect(
                        ws,
                        requirement_id=str(f.get("requirement") or "REVIEW"),
                        source_file=str(f.get("file") or tp.files[0]),
                        observed_behavior=str(f.get("observed") or review_res.get("summary") or "Review rejected"),
                        expected_behavior=str(f.get("expected") or tp.objective),
                        authorized_modification_scope=list(tp.files),
                    )
                    for f in (findings or [{"file": tp.files[0], "observed": review_res.get("summary")}])
                ],
                authorized_modification_scope=list(tp.files),
                summary=review_res.get("summary") or "Peer review requested targeted repair",
            )
            work_orders.append(asdict(wo))
            ok_rep, _, _ = _run_one_part(tp, extra_wo=wo)
            if not ok_rep:
                repair_ok = False
                break
        if not repair_ok:
            break

    # Stage 4: Independent static analysis, deterministic verification, QCA, and acceptance receipt.
    val_after = outer_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
    clean_changed = [c for c in val_after["changed_files"] if not is_adapter_pollution_path(c)]
    baseline_symbols = dict(baseline_idx.get("python_symbols") or {})
    static_rep = run_static_analysis_procedure(
        ws,
        baseline_symbols=baseline_symbols,
        tx_guard=outer_guard,
        target_files=list(constraints["exact_writes"]),
        required_new_tests=required_new_tests,
        check_required_tests=True,
        allow_stubs=False,
    )
    cur_tree_sha_stage4 = compute_workspace_tree_sha256(ws)
    proc_engine.transition(
        proc_id,
        ProcedureState.STATIC_ANALYSIS,
        evidence=TransitionEvidence(
            producer="horus.team.static",
            checks_passed=True,
            artifacts={"tree_sha256": cur_tree_sha_stage4, "expect_no_change": False, "changed_files": clean_changed},
        ),
    )
    det = run_deterministic_quality_checks(
        ws,
        task_id=task_id,
        protected_tests=constraints["protected"],
        required_new_tests=required_new_tests,
        use_os_sandbox=use_os_sandbox,
        permitted_files=constraints["exact_writes"],
    )
    if conn is not None and det.get("receipt_obj") is not None:
        try:
            record_verification_receipt(conn, det["receipt_obj"])
        except sqlite3.IntegrityError:
            pass
    vrcpt_id = str((det.get("receipt") or {}).get("receipt_id") or "")
    det["all_passed"] = bool(
        det.get("all_passed")
        and val_after["ok"]
        and static_rep["syntax_clean"]
        and static_rep["symbols_intact"]
        and static_rep["scope_clean"]
    )
    if static_rep["syntax_clean"] and static_rep["symbols_intact"] and static_rep["scope_clean"] and static_rep["protected_intact"]:
        proc_engine.transition(
            proc_id,
            ProcedureState.REGRESSION_TESTING,
            evidence=TransitionEvidence(
                producer="horus.team.tests",
                checks_passed=True,
                artifacts={
                    "syntax_clean": True,
                    "symbols_intact": True,
                    "scope_clean": True,
                    "protected_intact": True,
                },
            ),
        )
        if det["all_passed"]:
            proc_engine.transition(
                proc_id,
                ProcedureState.INDEPENDENT_VERIFICATION,
                evidence=TransitionEvidence(
                    producer="horus.team.qca",
                    checks_passed=True,
                    receipt_id=vrcpt_id or None,
                    artifacts={"pytest_passed": True, "required_tests_ok": True},
                ),
            )

    qca_ok, qca_wo, (q_pt, q_ct) = run_s10_independent_qca(
        ws,
        objective=objective,
        requirements=reqs,
        deterministic_report=det,
        changed_files=clean_changed,
        expect_no_change=False,
        iteration=1,
        model=None,
        reviewer_chat_fn=reviewer_chat_fn,
    )
    total_ptok += q_pt
    total_ctok += q_ct
    review_passed = review_res.get("verdict") == "approved"
    advisory_ok = bool(qca_ok and review_passed)
    if review_passed and qca_wo.verdict == "accepted":
        qca_wo.advisory_model_audit = True
    qca_wo.reproducible_evidence = {
        **dict(qca_wo.reproducible_evidence or {}),
        "receipt_id": vrcpt_id,
        "audited_requirements": max(
            1,
            int((qca_wo.reproducible_evidence or {}).get("audited_requirements") or len(reqs) or 1),
        ),
    }
    work_orders.append(asdict(qca_wo))
    worker_history.append(
        {
            "attempt": int(qca_wo.iteration),
            "engine_id": f"team:{plan.planner}+{'+'.join(p.engine for p in plan.parts)}+{plan.reviewer}",
            "verification_receipt_id": vrcpt_id,
            "det_all_passed": bool(det.get("all_passed")),
            "qca_verdict": qca_wo.verdict,
        }
    )

    accepted = False
    auth_rcpt: dict[str, Any] | None = None
    acceptance_receipt_id: str | None = None
    verification_note = ""
    lifecycle = LifecycleTracker(task_id=task_id)
    lifecycle.transition(AcceptanceLifecycleState.IMPLEMENTING, actor="horus.team", reason="layers_complete")

    if advisory_ok and det["all_passed"] and proc_engine.load(proc_id).current_state == ProcedureState.INDEPENDENT_VERIFICATION:
        lifecycle.transition(AcceptanceLifecycleState.CANDIDATE_READY, actor="horus.team", reason="candidate_ready")
        lifecycle.transition(AcceptanceLifecycleState.INTERNAL_CHECKS_PASSED, actor="horus.team", reason="internal_passed")
        lifecycle.transition(AcceptanceLifecycleState.INDEPENDENT_VERIFICATION_PENDING, actor="horus.team", reason="awaiting_authority")
        gap = (
            "external verifier required"
            if external_verification_required
            else independent_evidence_gap(
                protected_tests=constraints["protected"],
                operator_tests=operator_tests,
                changed_files=clean_changed,
            )
        )
        if not gap:
            decision, auth_rcpt, det = finalize_repository_acceptance(
                ws,
                task_id=task_id,
                objective=objective,
                requirements=reqs,
                initial_workspace_sha256=initial_jcs_workspace_sha,
                protected_tests=constraints["protected"],
                required_new_tests=required_new_tests,
                permitted_files=constraints["exact_writes"],
                expect_no_change=False,
                deterministic_report=det,
                advisory_audit_passed=True,
                use_os_sandbox=use_os_sandbox,
                conn=conn,
                operator_tests=operator_tests,
                changed_files=clean_changed,
                original_files=original_files if original_files is not None else outer_guard.before_bytes,
            )
            op_run = det.get("operator_acceptance")
            if op_run is not None:
                verification_note = f"{op_run['passed_tests']} of {op_run['collected_tests']} acceptance tests passed in a separate process"
            if decision == AcceptanceLifecycleState.VERIFIED_SUCCESS:
                accepted = True
                acceptance_receipt_id = str(auth_rcpt["receipt_id"])
                lifecycle.transition(
                    AcceptanceLifecycleState.VERIFIED_SUCCESS,
                    actor="horus.authority.independent_repo_verifier",
                    reason="authoritative_receipt_verified",
                    validated_receipt=auth_rcpt,
                )
                proc_engine.transition(
                    proc_id,
                    ProcedureState.ACCEPTANCE,
                    evidence=TransitionEvidence(
                        producer="horus.authority.independent_repo_verifier",
                        checks_passed=True,
                        receipt_id=acceptance_receipt_id,
                        artifacts={
                            "qca_verdict": "accepted",
                            "deterministic_all_passed": True,
                            "protected_intact": not bool(val_after["protected_tampered"]),
                            "verification_receipt_id": acceptance_receipt_id,
                            "vrcpt_id": vrcpt_id,
                            "team_plan_digest": plan.digest,
                        },
                    ),
                )
            else:
                lifecycle.transition(
                    AcceptanceLifecycleState.REJECTED,
                    actor="horus.authority.independent_repo_verifier",
                    reason="acceptance_rejected",
                )
        else:
            verification_note = gap

    if not accepted and proc_engine.load(proc_id).current_state not in {
        ProcedureState.FAILED,
        ProcedureState.BLOCKED,
        ProcedureState.CANCELLED,
        ProcedureState.ACCEPTANCE,
    }:
        proc_engine.transition(
            proc_id,
            ProcedureState.FAILED,
            evidence=TransitionEvidence(producer="horus.team.finalizer", checks_passed=False, notes=verification_note or "verification_failed"),
        )

    final_outcome = (
        EngineOutcome.VERIFIED_SUCCESS
        if accepted
        else (
            EngineOutcome.INDEPENDENT_VERIFICATION_PENDING
            if (det["all_passed"] and advisory_ok and external_verification_required)
            else EngineOutcome.VERIFICATION_FAILURE
        )
    )
    used_models = [str(roster["engine_models"].get(k) or "") for k in (plan.planner, plan.reviewer, *(p.engine for p in plan.parts))]
    is_fix = any("fixture" in m.lower() for m in used_models)
    cap_class = "fixture_driven" if is_fix else ("live_inference" if accepted else "unverified")
    wall_s = round(time.monotonic() - t0, 2)
    summary_txt = _format_plan_summary(plan, roster, check_map) + f"\nReview ({plan.reviewer}): verdict={review_res.get('verdict')} changed={clean_changed}"

    if conn is not None:
        conn.execute(
            """
            INSERT OR REPLACE INTO team_mission_runs (
                task_id, plan_digest, objective, outcome, accepted, capability_class, is_fixture,
                verification_receipt_id, acceptance_receipt_id, participants_json,
                changed_files_json, summary_text, wall_s, recorded_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                plan.digest,
                objective.strip()[:1200],
                final_outcome.value,
                1 if accepted else 0,
                cap_class,
                1 if is_fix else 0,
                vrcpt_id or None,
                acceptance_receipt_id,
                json.dumps(list(participants.values()), sort_keys=True),
                json.dumps(clean_changed, sort_keys=True),
                summary_txt,
                wall_s,
                utc_now_iso(),
            ),
        )
        if accepted and not is_fix:
            conn.execute(
                """
                INSERT INTO experience_records (
                    id, agent_id, task_type, context_summary, action_summary, outcome,
                    score, capability_class, lesson_learned, promoted_memory_id, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    f"exp_team_{uuid.uuid4().hex[:12]}",
                    f"team:{plan.planner}+{'+'.join(p.engine for p in plan.parts)}+{plan.reviewer}",
                    "team_collaboration",
                    objective.strip()[:400],
                    f"plan={plan.digest[:12]} changed={clean_changed} receipt={vrcpt_id}",
                    final_outcome.value,
                    1.0,
                    "live_inference",
                    f"Disjoint team DAG + read-only review verified under {vrcpt_id}",
                    utc_now_iso(),
                ),
            )
        conn.commit()
        record_workforce_mission_completion(
            conn,
            task_id=task_id,
            participants=list(participants.values()),
            accepted=accepted,
        )

    return {
        "task_id": task_id,
        "procedure_id": proc_id,
        "procedure_state": proc_engine.load(proc_id).current_state.value,
        "lifecycle_state": lifecycle.state.value,
        "procedure_transitions": len(proc_engine.load(proc_id).transitions),
        "acceptance_receipt_id": acceptance_receipt_id,
        "acceptance_receipt": auth_rcpt,
        "verification_receipt_id": vrcpt_id,
        "outcome": final_outcome.value,
        "accepted": accepted,
        "verification_note": verification_note,
        "changed_files": clean_changed,
        "rolled_back": val_after["rolled_back"],
        "work_orders": work_orders,
        "worker_history": worker_history,
        "prompt_tokens": total_ptok,
        "completion_tokens": total_ctok,
        "wall_s": wall_s,
        "team_plan_digest": plan.digest,
        "team_plan": asdict(plan),
        "team_parts": team_part_results,
        "team_review": review_res,
        "participants": list(participants.values()),
        "roster": roster,
        "schedule_envelope": {
            **HOST_OLLAMA_ENVELOPE,
            "scheduled_layers": scheduled_layers,
            "model_switches": model_switches,
            "final_resident_model": active_resident_model,
        },
    }
