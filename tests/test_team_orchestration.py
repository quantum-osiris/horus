# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression suite for unified policy/engine routing, THOTH team roster, and collaborative TEAM orchestration."""

from __future__ import annotations

import json
import sqlite3
import subprocess
import threading
from pathlib import Path
from typing import Any, Callable, Sequence

import pytest

from horus.cli import _console_policy, _console_worker
from horus.configuration.settings import update_settings
from horus.datasets.exporter import export_dataset
from horus.db import connect, init_db
from horus.engines.base import EngineCapabilities, EngineOutcome, EngineProvider, EngineRunResult, EngineTaskSpec
from horus.quality.orchestrator import orchestrate_engineering_task
from horus.quality.team_orchestrator import preview_team_plan
from horus.sessions import SessionService
from horus.tui.commands.registry import COMMAND_SPECS, QAL_COMMAND_SPECS, execute_slash_command
from horus.tui.input.composer import ComposerState, parse_input_chunk
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.runtime import HorusRuntimeController
from horus.tui.views.dashboard import render_dashboard_frame


def _make_case_repo(root: Path) -> tuple[Path, Path]:
    repo = root / "project"
    (repo / "src").mkdir(parents=True)
    (repo / "tests").mkdir(parents=True)
    (repo / "src" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "src" / "bit_order.py").write_text(
        'def reorder(bits: str, order: tuple[int, ...]) -> str:\n'
        '    return "".join(bits[order.index(i)] for i in range(len(bits)))\n',
        encoding="utf-8",
    )
    (repo / "src" / "histogram.py").write_text(
        "from .bit_order import reorder\n\n"
        "def aggregate(batches):\n"
        "    out = {}\n"
        "    for cid, order, counts in batches:\n"
        "        t = out.setdefault(cid, {})\n"
        "        for k, v in counts.items():\n"
        "            t[reorder(k, order)] = v\n"
        "    return out\n",
        encoding="utf-8",
    )
    (repo / "src" / "report.py").write_text(
        "def shot_totals(hist):\n    return {c: sum(v.values()) for c, v in hist.items()}\n",
        encoding="utf-8",
    )
    (repo / "tests" / "__init__.py").write_text("", encoding="utf-8")
    (repo / "tests" / "test_bit_order.py").write_text(
        "from src.bit_order import reorder\n\n"
        "def test_reorder():\n"
        '    assert reorder("100", (2, 0, 1)) == "010"\n',
        encoding="utf-8",
    )
    (repo / "tests" / "test_histogram.py").write_text(
        "from src.histogram import aggregate\n\n"
        "def test_aggregate():\n"
        '    data = [("c1", (1, 0), {"10": 2}), ("c1", (1, 0), {"10": 3})]\n'
        '    assert aggregate(data) == {"c1": {"01": 5}}\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "-C", str(repo), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@local"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "tester"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "init"], check=True)

    ext = root / "operator_only"
    ext.mkdir(parents=True)
    op_test = ext / "test_operator.py"
    op_test.write_text(
        "from src.bit_order import reorder\n"
        "from src.histogram import aggregate\n"
        "from src.report import shot_totals\n\n"
        "def test_zero_preserved():\n"
        '    res = aggregate([("z", (2, 0, 1), {"100": 0})])\n'
        '    assert res == {"z": {"010": 0}}\n'
        "    assert shot_totals(res) == {\"z\": 0}\n",
        encoding="utf-8",
    )
    return repo, op_test


def _team_engines(unavailable: Sequence[str] = ()) -> list[dict[str, Any]]:
    down = set(unavailable)
    return [
        {"engine_id": eid, "available": eid not in down, "status": "ENGINE_UNAVAILABLE" if eid in down else "AVAILABLE", "unavailable_reason": "disabled in test" if eid in down else ""}
        for eid in ("pi", "opencode", "aider", "vibe", "native_horus")
    ]


class _FakeTeamEngine(EngineProvider):
    def __init__(self, eid: str, handler: Callable[[EngineTaskSpec], EngineRunResult], *, available: bool = True) -> None:
        self.engine_id = eid
        self.display_name = f"Fake {eid}"
        self._handler = handler
        self._available = available

    def probe_capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=self._available,
            status="AVAILABLE" if self._available else "ENGINE_UNAVAILABLE",
            unavailable_reason="" if self._available else f"{self.engine_id} unavailable",
        )

    def execute(
        self,
        spec: EngineTaskSpec,
        *,
        on_event: Any = None,
        cancel_event: Any = None,
        run_id: str | None = None,
    ) -> EngineRunResult:
        return self._handler(spec)


GOOD_BITS = (
    'def reorder(bits: str, order: tuple[int, ...]) -> str:\n'
    '    return "".join(bits[i] for i in order)\n'
)
BUGGY_HIST_NO_ZERO = (
    "from .bit_order import reorder\n\n"
    "def aggregate(batches):\n"
    "    out = {}\n"
    "    for cid, order, counts in batches:\n"
    "        t = out.setdefault(cid, {})\n"
    "        for k, v in counts.items():\n"
    "            if v:\n"
    "                rk = reorder(k, order)\n"
    "                t[rk] = t.get(rk, 0) + v\n"
    "    return out\n"
)
GOOD_HIST = (
    "from .bit_order import reorder\n\n"
    "def aggregate(batches):\n"
    "    out = {}\n"
    "    for cid, order, counts in batches:\n"
    "        t = out.setdefault(cid, {})\n"
    "        for k, v in counts.items():\n"
    "            rk = reorder(k, order)\n"
    "            t[rk] = t.get(rk, 0) + v\n"
    "    return out\n"
)


def _good_plan_json(spec: EngineTaskSpec) -> str:
    # Extract exact parent_id and baseline injected into planner prompt.
    import re
    m = re.search(r'"parent_id": "([^"]+)", "baseline": "([0-9a-f]{64})"', spec.objective)
    assert m is not None
    return json.dumps({
        "parent_id": m.group(1),
        "baseline": m.group(2),
        "parts": [
            {
                "id": "bits",
                "objective": "Fix reorder index mapping in src/bit_order.py",
                "engine": "opencode",
                "after": [],
                "files": ["src/bit_order.py"],
                "checks": ["bit_order"],
            },
            {
                "id": "counts",
                "objective": "Sum histogram counts across batches in src/histogram.py",
                "engine": "aider",
                "after": ["bits"],
                "files": ["src/histogram.py"],
                "checks": ["histogram"],
            },
        ],
    })


def test_unified_policy_engine_f3_f4_and_scan_incomplete(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "hhome"))
    repo, _ = _make_case_repo(tmp_path)

    # Keep the original 46 entries intact. The local gateway added in dd2de17
    # must never become an alternate provider in the fixed-provider QAL terminal.
    original = set("""
        /plan /work /tasks /dispatch /diff /test /execute /verify /checkpoint /undo
        /model /provider /engine /agents /workforce /skills /thoth /qualifications
        /quantum /circuit /simulate /experiments /research /memory /permissions
        /approve /deny /proposal /audit /evidence /repo /mode /clear /mcp /status
        /nodes /route /context /compact /sessions /resume /settings /theme /help /pair /exit
    """.split())
    names = {spec.name for spec in COMMAND_SPECS}
    assert len(COMMAND_SPECS) == len(names) == 47
    assert names == original | {"/gateway"}
    assert "/gateway" not in {spec.name for spec in QAL_COMMAND_SPECS}
    assert _console_policy(None) == "single"
    assert _console_policy(None, team=True) == "team"
    with pytest.raises(ValueError, match="conflicts|cannot be combined"):
        _console_policy("single", team=True)
    update_settings({"engineering.policy": "team", "engineering.engine": "opencode"})
    assert _console_policy(None) == "team"
    assert _console_worker(None, None) == ("opencode", "qwen3-8b-16k:latest")

    # Reset for default check
    update_settings({"engineering.policy": None, "engineering.engine": None})
    ctrl = HorusRuntimeController(repo=repo, db_path=tmp_path / "r.db", use_os_sandbox=False)
    try:
        assert (ctrl.engine_id, ctrl.policy) == ("native_horus", "single")

        # F3 -> System, F4 -> Workforce match rendered labels in dashboard.py
        comp = ComposerState()
        ev_f3 = parse_input_chunk(comp, "\x1bOR")[0]
        ev_f4 = parse_input_chunk(comp, "\x1bOS")[0]
        assert ev_f3.panel == "Inference"
        assert ev_f4.panel == "Workforce"
        prof = detect_render_profile(force_plain=True, columns=100, rows=30)
        ctrl.state.active_tab = "Workforce"
        frame = render_dashboard_frame(ctrl, prof)
        assert "F3:System" in frame and "F4:Workforce" in frame and "F2:Console" in frame and "F5:Evidence" in frame

        # scan_incomplete gives specific scan message and allows `?` read-only
        ctrl.journal.emit(
            "session.reconcile_required",
            producer="horus.runtime",
            payload={"expected_sha": "a" * 64, "observed_sha": "incomplete"},
        )
        assert ctrl.state.reconcile_required and ctrl.state.scan_incomplete
        blocked = ctrl.run_conversational_objective("Fix src/bit_order.py")
        assert not blocked["ok"] and "scan incomplete" in blocked["error"].lower()

        # Verify unified dispatch_procedure_work forwards controller policy & engine
        captured: list[tuple[str, str]] = []
        monkeypatch.setattr(
            ctrl,
            "_dispatch_assignment",
            lambda binding, *, engine, policy, **kw: (captured.append((engine, policy)) or {"outcome": "VERIFIED_SUCCESS", "changed_files": []}),
        )
        ctrl.reconcile_workspace_baseline()
        ctrl.switch_engine("native_horus")
        ctrl.switch_policy("team")
        execute_slash_command("/work Fix src/bit_order.py", ctrl, prof, transport_provenance="typed")
        execute_slash_command("/dispatch --policy single Fix src/bit_order.py", ctrl, prof, transport_provenance="typed")
        ctrl._run_chat_task("Fix src/bit_order.py", "Fix src/bit_order.py", "c1", lambda _: None, [], [], binding=ctrl._claim("Fix", "chat", "req_c1", None, False))
        assert captured == [("native_horus", "team"), ("native_horus", "single"), ("native_horus", "team")]
    finally:
        ctrl.close()

    # SessionService inherits and forwards engineering.policy / per-session policy
    update_settings({"engineering.policy": "team"})
    svc = SessionService([repo], db_path=tmp_path / "svc.db")
    try:
        sess = svc.create_session({"repo": str(repo)})
        assert sess["policy"] == "team"
    finally:
        svc.close()


def test_team_adverse_cases_and_nemo_export(tmp_path: Path) -> None:
    db_path = tmp_path / "team.db"
    init_db(db_path)
    conn = connect(db_path)

    # 1. Overlapping files rejected cleanly by planner/compile_plan
    repo1, _ = _make_case_repo(tmp_path / "c_overlap")
    def overlap_factory(eid: str) -> EngineProvider:
        def handle(spec: EngineTaskSpec) -> EngineRunResult:
            if eid == "pi":
                import re
                m = re.search(r'"parent_id": "([^"]+)", "baseline": "([0-9a-f]{64})"', spec.objective)
                bad = json.dumps({
                    "parent_id": m.group(1),
                    "baseline": m.group(2),
                    "parts": [
                        {"id": "a", "objective": "fix a", "engine": "opencode", "after": [], "files": ["src/bit_order.py"], "checks": ["bit_order"]},
                        {"id": "b", "objective": "fix b", "engine": "aider", "after": [], "files": ["src/bit_order.py", "src/histogram.py"], "checks": ["histogram"]},
                    ],
                })
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, metadata={"stdout": bad})
            raise AssertionError("writer must not execute on rejected plan")
        return _FakeTeamEngine(eid, handle)

    res_ov = orchestrate_engineering_task(
        workspace=repo1, task_id="task_overlap", objective="Repair repo",
        policy="team", available_engines=_team_engines(), available_models=["mock-qwen25c"],
        conn=conn, engine_factory=overlap_factory, use_os_sandbox=False,
    )
    assert not res_ov["accepted"] and "overlapping" in res_ov["error"].lower()

    # 2. Unavailable engine never substituted or counted in participants
    repo_unavail, _ = _make_case_repo(tmp_path / "c_unavail")
    res_un = orchestrate_engineering_task(
        workspace=repo_unavail, task_id="task_unavail", objective="Repair repo",
        policy="team", preferred_engine="goose",
        available_engines=_team_engines(), available_models=["mock-qwen25c"],
        conn=conn, engine_factory=overlap_factory, use_os_sandbox=False,
    )
    assert res_un["outcome"] == "ENGINE_UNAVAILABLE" and res_un["participants"] == []

    # 3. Mid-run cancellation rolls back workspace cleanly
    repo2, _ = _make_case_repo(tmp_path / "c_cancel")
    cancel_ev = threading.Event()
    def cancel_factory(eid: str) -> EngineProvider:
        def handle(spec: EngineTaskSpec) -> EngineRunResult:
            if eid == "pi":
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, metadata={"stdout": _good_plan_json(spec)})
            (spec.workspace / "src/bit_order.py").write_text(GOOD_BITS, encoding="utf-8")
            cancel_ev.set()
            return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, changed_files=["src/bit_order.py"])
        return _FakeTeamEngine(eid, handle)

    res_can = orchestrate_engineering_task(
        workspace=repo2, task_id="task_cancel", objective="Repair repo",
        policy="team", available_engines=_team_engines(), available_models=["mock-qwen25c"],
        conn=conn, engine_factory=cancel_factory, cancel_event=cancel_ev, use_os_sandbox=False,
    )
    assert not res_can["accepted"] and res_can["procedure_state"] == "CANCELLED"
    assert "order.index(i)" in (repo2 / "src/bit_order.py").read_text(encoding="utf-8")

    # 4. Unauthorized write outside part.files is blocked and repo protected file remains untouched
    repo3, _ = _make_case_repo(tmp_path / "c_unauth")
    orig_report = (repo3 / "src/report.py").read_text(encoding="utf-8")
    def unauth_factory(eid: str) -> EngineProvider:
        def handle(spec: EngineTaskSpec) -> EngineRunResult:
            if eid == "pi":
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, metadata={"stdout": _good_plan_json(spec)})
            (spec.workspace / "src/bit_order.py").write_text(GOOD_BITS, encoding="utf-8")
            (spec.workspace / "src/report.py").write_text("# tampered\n", encoding="utf-8")
            return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, changed_files=["src/bit_order.py", "src/report.py"])
        return _FakeTeamEngine(eid, handle)

    res_ua = orchestrate_engineering_task(
        workspace=repo3, task_id="task_unauth",
        objective="Edit only `src/bit_order.py` and `src/histogram.py`. Keep all other files byte-identical.",
        policy="team", available_engines=_team_engines(), available_models=["mock-qwen25c"],
        conn=conn, engine_factory=unauth_factory, use_os_sandbox=False,
    )
    assert not res_ua["accepted"]
    assert (repo3 / "src/report.py").read_text(encoding="utf-8") == orig_report

    # 5. Stale baseline / outside edit preserved without clobbering user edit
    repo4, _ = _make_case_repo(tmp_path / "c_stale")
    def stale_factory(eid: str) -> EngineProvider:
        def handle(spec: EngineTaskSpec) -> EngineRunResult:
            if eid == "pi":
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, metadata={"stdout": _good_plan_json(spec)})
            if eid == "opencode":
                (spec.workspace / "src/bit_order.py").write_text(GOOD_BITS, encoding="utf-8")
                # Simulate an outside edit on the live repo between part start and integration.
                (repo4 / "src/report.py").write_text(orig_report + "\n# user edit\n", encoding="utf-8")
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, changed_files=["src/bit_order.py"])
            return EngineRunResult(eid, spec.model, EngineOutcome.ENGINEERING_FAILURE)
        return _FakeTeamEngine(eid, handle)

    res_st = orchestrate_engineering_task(
        workspace=repo4, task_id="task_stale", objective="Repair repo",
        policy="team", available_engines=_team_engines(), available_models=["mock-qwen25c"],
        conn=conn, engine_factory=stale_factory, use_os_sandbox=False,
    )
    assert res_st["outcome"] == "BLOCKED" and res_st.get("code") == "STALE_BASELINE"
    assert "# user edit" in (repo4 / "src/report.py").read_text(encoding="utf-8")

    # 6. Restart/resume between Layer 0 and Layer 1 skips already-INTEGRATED Layer 0 (call_count == 1)
    repo5, op_test5 = _make_case_repo(tmp_path / "c_resume")
    bits_calls = 0
    calls_second_run = {"opencode": 0}
    phase_resumed = False
    fail_counts = True
    def resume_factory(eid: str) -> EngineProvider:
        def handle(spec: EngineTaskSpec) -> EngineRunResult:
            nonlocal bits_calls
            if eid == "pi":
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, metadata={"stdout": _good_plan_json(spec)})
            if "_bits_" in spec.task_id:
                bits_calls += 1
                if phase_resumed:
                    calls_second_run["opencode"] += 1
                (spec.workspace / "src/bit_order.py").write_text(GOOD_BITS, encoding="utf-8")
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, changed_files=["src/bit_order.py"])
            if "_counts_" in spec.task_id:
                if fail_counts:
                    raise SystemExit("simulated crash mid-layer1")
                (spec.workspace / "src/histogram.py").write_text(GOOD_HIST, encoding="utf-8")
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, changed_files=["src/histogram.py"])
            if eid == "vibe":
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, metadata={"stdout": json.dumps({"verdict": "approved", "findings": [], "summary": "all good"})})
            return EngineRunResult(eid, spec.model, EngineOutcome.ENGINE_UNAVAILABLE)
        return _FakeTeamEngine(eid, handle)

    with pytest.raises(SystemExit, match="simulated crash mid-layer1"):
        orchestrate_engineering_task(
            workspace=repo5, task_id="task_res_1", objective="Repair repo",
            policy="team", available_engines=_team_engines(), available_models=["mock-qwen25c"],
            acceptance_tests=[op_test5], conn=conn, engine_factory=resume_factory, use_os_sandbox=False,
        )
    assert bits_calls == 1
    assert 'bits[i]' in (repo5 / "src/bit_order.py").read_text(encoding="utf-8")

    fail_counts = False
    phase_resumed = True
    second = orchestrate_engineering_task(
        workspace=repo5, task_id="task_res_2", resumes_task_id="task_res_1", objective="Repair repo",
        policy="team", available_engines=_team_engines(), available_models=["mock-qwen25c"],
        acceptance_tests=[op_test5], conn=conn, engine_factory=resume_factory, use_os_sandbox=False,
    )
    assert second["accepted"] and second["outcome"] == "VERIFIED_SUCCESS"
    assert bits_calls == 1 and calls_second_run["opencode"] == 0  # Already-INTEGRATED Layer 0 was skipped cleanly!
    assert second["team_parts"]["bits"]["reused_completed"] is True

    # 7 & 8. Timeout reassignment + Reviewer rejection -> CorrectiveWorkOrder -> Repair -> Acceptance + NeMo export
    repo6, op_test6 = _make_case_repo(tmp_path / "c_review_timeout")
    hist_round = {"n": 0, "opencode_timed_out": 0}
    def rev_timeout_factory(eid: str) -> EngineProvider:
        def handle(spec: EngineTaskSpec) -> EngineRunResult:
            if eid == "pi":
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, metadata={"stdout": _good_plan_json(spec)})
            if eid == "opencode":
                if "bits" in spec.task_id and hist_round["opencode_timed_out"] == 0:
                    hist_round["opencode_timed_out"] = 1
                    return EngineRunResult(eid, spec.model, EngineOutcome.EXECUTION_TIMEOUT, error="timeout on opencode")
                (spec.workspace / "src/bit_order.py").write_text(GOOD_BITS, encoding="utf-8")
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, changed_files=["src/bit_order.py"])
            if eid == "aider":
                if "Work Order" in spec.corrective_instructions and "src/bit_order.py" in (spec.permitted_files or ()):
                    (spec.workspace / "src/bit_order.py").write_text(GOOD_BITS, encoding="utf-8")
                    return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, changed_files=["src/bit_order.py"])
                hist_round["n"] += 1
                code = BUGGY_HIST_NO_ZERO if hist_round["n"] == 1 else GOOD_HIST
                (spec.workspace / "src/histogram.py").write_text(code, encoding="utf-8")
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, changed_files=["src/histogram.py"])
            if eid == "vibe":
                if "_review_c1" in spec.task_id:
                    rep = {
                        "verdict": "rejected",
                        "findings": [{
                            "file": "src/histogram.py",
                            "requirement": "zero-count",
                            "input": "[('z', (2, 0, 1), {'100': 0})]",
                            "observed": "zero dropped",
                            "expected": "zero preserved",
                        }],
                        "summary": "Zero-count entries dropped in src/histogram.py",
                    }
                else:
                    rep = {"verdict": "approved", "findings": [], "summary": "All requirements satisfied."}
                return EngineRunResult(eid, spec.model, EngineOutcome.INTERNAL_CHECKS_PASSED, metadata={"stdout": json.dumps(rep)})
            return EngineRunResult(eid, spec.model, EngineOutcome.ENGINE_UNAVAILABLE)
        return _FakeTeamEngine(eid, handle)

    events_seen: list[str] = []
    res_full = orchestrate_engineering_task(
        workspace=repo6, task_id="task_full_loop",
        objective="Edit only `src/bit_order.py` and `src/histogram.py`. Keep all other files byte-identical.",
        policy="team", available_engines=_team_engines(), available_models=["mock-qwen25c"],
        acceptance_tests=[op_test6], conn=conn, engine_factory=rev_timeout_factory,
        on_event=lambda ev: events_seen.append(str(ev.get("event_type"))),
        use_os_sandbox=False,
    )
    assert res_full["accepted"] and res_full["outcome"] == "VERIFIED_SUCCESS"
    assert res_full["team_parts"]["bits"]["engine"] == "aider"  # reassigned after opencode timeout!
    assert any("Work Order" in str(wo) or "timeout" in str(wo) for wo in res_full["work_orders"])
    assert "team.planned" in events_seen and "team.part.updated" in events_seen and "team.review.completed" in events_seen
    assert res_full["team_review"]["verdict"] == "approved" and res_full["team_review"]["cycle"] == 2

    from horus.tui.runtime import _verification_evidence

    ev_meta = _verification_evidence(res_full)
    assert ev_meta["outcome"] == "VERIFIED_SUCCESS" and ev_meta["qca_verdict"] == "accepted"

    # Insert an unverified failed team_mission_runs row and confirm NeMo exporter keeps verified only
    conn.execute(
        "INSERT INTO team_mission_runs (task_id, plan_digest, objective, outcome, accepted, capability_class, is_fixture, verification_receipt_id, participants_json, changed_files_json, summary_text, wall_s, recorded_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("task_failed_unverified", "f" * 64, "Failed run", "VERIFICATION_FAILURE", 0, "live_inference", 0, None, "[]", "[]", "failed", 1.0, "2026-12-23T00:00:00Z"),
    )
    conn.commit()
    out_jsonl = tmp_path / "nemo_rollouts.jsonl"
    exp_stats = export_dataset(conn, out_jsonl, mode="sft_rl", include_fixtures=False)
    lines = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
    exported_ids = {r["task_id"] for r in lines}
    assert "team_mission:task_full_loop" in exported_ids
    assert "team_mission:task_failed_unverified" not in exported_ids
    assert exp_stats["weights_downloaded"] is False and exp_stats["training_executed"] is False

    # Check read-only preview_team_plan works cleanly without modifying files
    prev = preview_team_plan("Repair repo", workspace=repo6, engine_factory=rev_timeout_factory, available_engines=_team_engines(), use_os_sandbox=False)
    assert prev["ok"] and prev["plan_digest"]
    conn.close()


def test_team_protocol_events_journal_and_reduce(tmp_path: Path) -> None:
    from horus.protocol.events import SessionEventJournal
    from horus.tui.state.store import TuiState, reduce_event

    journal = SessionEventJournal(tmp_path / "team_events.jsonl", session_id="hsess_team_ev")
    e1 = journal.emit(
        "team.planned",
        producer="horus.team",
        task_id="task_1",
        payload={
            "plan_digest": "a" * 64,
            "planner": "pi",
            "reviewer": "vibe",
            "layers": [["bits"], ["hist"]],
            "parts": [
                {"id": "bits", "engine": "opencode", "files": ["src/bit_order.py"], "checks": ["bit_order"], "status": "PLANNED"},
                {"id": "hist", "engine": "aider", "files": ["src/histogram.py"], "checks": ["histogram"], "status": "PLANNED"},
            ],
        },
    )
    e2 = journal.emit(
        "team.part.updated",
        producer="horus.team",
        task_id="task_1",
        payload={"part_id": "bits", "engine": "opencode", "status": "INTEGRATED"},
    )
    e3 = journal.emit(
        "team.review.completed",
        producer="horus.team",
        task_id="task_1",
        payload={"cycle": 1, "reviewer": "vibe", "verdict": "approved", "summary": "OK"},
    )
    replayed = SessionEventJournal(tmp_path / "team_events.jsonl", session_id="hsess_team_ev").load_durable_events()
    assert [ev.event_type for ev in replayed] == ["team.planned", "team.part.updated", "team.review.completed"]
    st = TuiState(session_id="hsess_team_ev", repo_path=str(tmp_path), engine_id="native_horus", model="qwen25c-7b-16k:latest")
    for ev in replayed:
        reduce_event(st, ev)
    assert st.policy == "team"
    assert st.team_plan is not None and st.team_plan["plan_digest"] == "a" * 64
    assert st.team_parts["bits"]["status"] == "INTEGRATED"
    assert st.team_review is not None and st.team_review["verdict"] == "approved"

    from horus.thoth.competencies import record_model_engine_competency
    from horus.thoth.team_qualification import TEAM_ROLE_COMPETENCIES, select_team_roster

    roster = select_team_roster(None, available_engines=_team_engines())
    assert roster["ok"] is True
    assert roster["planner"] == "pi"
    assert roster["reviewer"] == "vibe"
    assert roster["eligible_writers"] == ("opencode", "aider", "native_horus")

    q_db = connect(tmp_path / "thoth_roster.db")
    init_db(tmp_path / "thoth_roster.db")
    for eid, mod, dig in (
        ("opencode", "qwen3-8b-16k:latest", "d2"),
        ("aider", "qwen25c-7b-16k:latest", "d1"),
    ):
        for comp in TEAM_ROLE_COMPETENCIES["implementer"]:
            record_model_engine_competency(
                q_db,
                engine_id=eid,
                model=mod,
                model_digest=dig,
                competency=comp,
                trials_passed=1,
                trials_total=1,
                capability_class="live_inference",
                verification_receipt_id="vrcpt_test",
            )
    roster_db = select_team_roster(
        q_db,
        available_engines=_team_engines(),
        preferred_model="qwen25c-7b-16k:latest",
        installed_tags={"qwen25c-7b-16k:latest": {"digest": "d1"}, "qwen3-8b-16k:latest": {"digest": "d2"}},
    )
    q_db.close()
    assert roster_db["engine_models"]["opencode"] == "qwen3-8b-16k:latest"
    assert roster_db["engine_models"]["aider"] == "qwen25c-7b-16k:latest"
    assert roster_db["eligible_writers"][:2] == ("opencode", "aider")

    from horus.quality.team_orchestrator import _scope_objective_for_part

    scope_repo, _ = _make_case_repo(tmp_path / "scope_check")
    full_obj = (
        "Repair the binary measurement histogram. Edit only `src/bit_order.py` and `src/histogram.py`. Keep all other files byte-identical.\n\n"
        "- In `reorder(bits, order)`, output position j reads input position order[j].\n"
        "- In `aggregate(batches)`, sum the counts across batches. Use `reorder` for each raw key.\n\n"
        "Run `python3 -B -m unittest discover -s tests -v` before and after."
    )
    bits_scoped = _scope_objective_for_part(
        scope_repo, full_obj, ["src/bit_order.py"], ["src/bit_order.py", "src/histogram.py"]
    )
    assert "reorder(bits, order)" in bits_scoped
    assert "src/histogram.py" not in bits_scoped
    assert "aggregate(batches)" not in bits_scoped
    assert "unittest discover" not in bits_scoped

    hist_scoped = _scope_objective_for_part(
        scope_repo, full_obj, ["src/histogram.py"], ["src/bit_order.py", "src/histogram.py"]
    )
    assert "aggregate(batches)" in hist_scoped
    assert "Use `reorder` for each raw key" in hist_scoped
    assert "src/bit_order.py" not in hist_scoped
    assert "reorder(bits, order)" not in hist_scoped
    assert "unittest discover" not in hist_scoped
