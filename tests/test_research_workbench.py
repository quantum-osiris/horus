# SPDX-License-Identifier: Apache-2.0
"""Research workbench: circuits compile and simulate locally, and every run is kept (directive 23)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from horus.research import commands as rc
from horus.research import experiments as ex
from horus.research.toolchain import Toolchain, discover

BELL = "organism Bell {\n  genome { }\n}\n"


@pytest.fixture()
def tc(tmp_path: Path) -> Toolchain:
    src = tmp_path / "dnalang-core"
    (src / "examples").mkdir(parents=True)
    (src / "dnalang").mkdir()
    (src / "dnalang/__init__.py").write_text("# mock compiler")
    (src / "examples" / "bell.dna").write_text(BELL, encoding="utf-8")
    return Toolchain(True, "", "/usr/bin/python3", "0.4.0", str(src), "abc1234", "3.14.4", "qiskit-aer 0.18.4", "/v", "/usr")


def _fake_runs(monkeypatch: pytest.MonkeyPatch, *, compile_rc: int = 0, counts: dict | None = None) -> list:
    calls: list = []

    def fake(_tc, command, circuit, options=None, *, timeout_s=300):
        calls.append((command, Path(circuit).name, list(options or [])))
        if command == "qasm":
            qasm = ('OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[2] q;\nbit[2] c;\n'
                    'h q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\nc[1] = measure q[1];\n')
            return (compile_rc, qasm if compile_rc == 0 else "", "error: 1:1: expected 'organism'", "bwrap_isolated")
        if command == "ir":
            ir = {"n_qubits": 2, "ops": 4, "sha256": "d79d986602a3599873eb71c5305b391911c7c9e8e4adaac29eee7ed64159c4de"}
            return 0, json.dumps({"circuit": ir}), "", "bwrap_isolated"
        return 0, json.dumps(counts if counts is not None else {"00": 52, "11": 48}), "", "bwrap_isolated"

    monkeypatch.setattr(ex, "run_dnalang", fake)
    monkeypatch.setattr(rc, "run_dnalang", fake)
    return calls


def test_simulate_arguments() -> None:
    assert rc._parse_simulate('bell 500 7 question="Is it correlated?" expect="P(01)=0"') == (
        "bell", {"shots": 500, "seed": 7, "question": "Is it correlated?", "acceptance_criteria": "P(01)=0"})
    assert rc._parse_simulate("bell shots=64 seed=3")[1] == {"shots": 64, "seed": 3}
    for bad in ("", "bell lots", "bell shots=many", 'bell question="unclosed'):
        with pytest.raises(ex.ExperimentError):
            rc._parse_simulate(bad)


def test_circuits_come_from_the_repository_first_then_the_examples(tmp_path: Path, tc: Toolchain) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    assert rc.resolve_circuit("bell", repo, tc) == Path(tc.dnalang_source, "examples", "bell.dna").resolve()
    (repo / "bell.dna").write_text(BELL, encoding="utf-8")
    assert rc.resolve_circuit("bell", repo, tc) == (repo / "bell.dna").resolve()
    (repo / "notes.txt").write_text("x", encoding="utf-8")
    for bad in ("notes.txt", "nothing-here", ""):
        with pytest.raises(ex.ExperimentError):
            rc.resolve_circuit(bad, repo, tc)


def test_a_completed_run_keeps_every_manifest_field(tmp_path: Path, tc: Toolchain, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _fake_runs(monkeypatch)
    circuit = Path(tc.dnalang_source, "examples", "bell.dna")
    m = ex.simulate(circuit, shots=100, seed=7, question="Correlated?", hypothesis="only 00 and 11",
                    acceptance_criteria="P(01)+P(10)=0", disconfirming_outcomes="any 01 or 10", toolchain=tc)
    assert calls == [("qasm", "bell.dna", []), ("ir", "bell.dna", []), ("run", "bell.dna", ["--shots", "100", "--seed", "7"])]
    for field in ("experiment_id", "research_question", "hypothesis", "baseline", "independent_variables",
                  "dependent_variables", "controls", "experimental_unit", "randomization", "seed", "shots",
                  "execution_environment", "versions", "dataset_provenance", "acceptance_criteria",
                  "disconfirming_outcomes", "results", "limitations"):
        assert field in m, field
    assert m["status"] == "completed" and m["execution_mode"] == "CLASSICAL_SIMULATION"
    assert m["execution_environment"]["hardware"] is False and m["execution_environment"]["sandbox"] == "bwrap_isolated"
    assert m["results"]["probabilities"] == {"00": 0.52, "11": 0.48}
    assert m["versions"]["dnalang_revision"] == "abc1234" and len(m["dataset_provenance"]["circuit_sha256"]) == 64
    assert json.loads(Path(m["path"]).read_text(encoding="utf-8"))["experiment_id"] == m["experiment_id"]


def test_a_failed_run_is_kept_too(tc: Toolchain, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_runs(monkeypatch, compile_rc=1)
    m = ex.simulate(Path(tc.dnalang_source, "examples", "bell.dna"), shots=10, seed=1, toolchain=tc)
    assert m["status"] == "failed" and "expected 'organism'" in m["error"] and m["results"] is None
    assert [r["status"] for r in ex.list_experiments()] == ["failed"]


def test_rerun_says_whether_it_reproduced(tc: Toolchain, monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_runs(monkeypatch)
    circuit = Path(tc.dnalang_source, "examples", "bell.dna")
    first = ex.simulate(circuit, shots=100, seed=7, toolchain=tc)
    again = ex.rerun(first["experiment_id"], toolchain=tc)
    assert again["reproduced"] is True and again["reproduces"] == first["experiment_id"] and again["seed"] == 7
    circuit.write_text(BELL + "// edited\n", encoding="utf-8")  # same counts, different circuit: not a reproduction
    assert ex.rerun(first["experiment_id"], toolchain=tc)["reproduced"] is False


def test_compare_and_export(tc: Toolchain, monkeypatch: pytest.MonkeyPatch) -> None:
    circuit = Path(tc.dnalang_source, "examples", "bell.dna")
    _fake_runs(monkeypatch, counts={"00": 50, "11": 50})
    a = ex.simulate(circuit, shots=100, seed=1, toolchain=tc)
    _fake_runs(monkeypatch, counts={"00": 30, "11": 50, "01": 20})
    b = ex.simulate(circuit, shots=100, seed=2, toolchain=tc)
    c = ex.compare(a["experiment_id"], b["experiment_id"])
    assert c["total_variation_distance"] == pytest.approx(0.2) and c["same_circuit"]
    md = ex.export_markdown(a["experiment_id"]).read_text(encoding="utf-8")
    assert "CLASSICAL_SIMULATION" in md and "not quantum hardware" in md and "| `00` | 50 | 0.5000 |" in md


def test_without_dna_lang_the_console_says_how_to_point_at_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(rc, "discover", lambda **_k: Toolchain(False, "/nowhere/bin/python: not found"))
    ok, code, text, _ = rc.quantum("")
    assert not ok and code == "UNAVAILABLE" and "/settings research.dnalang_env" in text
    assert rc.simulate("bell", "/tmp")[1] == "UNAVAILABLE"


def test_console_commands_are_registered_and_complete(tmp_path: Path, tc: Toolchain, monkeypatch: pytest.MonkeyPatch) -> None:
    from horus.tui import runtime
    from horus.tui.commands.registry import command_arguments, execute_slash_command
    from horus.tui.rendering.theme import detect_render_profile

    _fake_runs(monkeypatch)
    monkeypatch.setattr(rc, "discover", lambda **_k: tc)
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    ctrl = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
                                          chat_fn=lambda **_k: {"content": "x"})
    try:
        prof = detect_render_profile(force_plain=True, columns=100, rows=30)
        res = execute_slash_command("/simulate bell 100 7", ctrl, prof)
        assert res.ok and "LOCAL SIMULATION" in res.text and "not a hardware run" in res.text
        exp_id = res.data["experiment"]["experiment_id"]
        assert execute_slash_command(f"/experiments {exp_id}", ctrl, prof).ok
        assert exp_id in command_arguments("/experiments", ctrl)
        assert execute_slash_command("/circuit bell", ctrl, prof).data["openqasm3"].startswith("OPENQASM 3.0")
        assert execute_slash_command("/circuit nothing", ctrl, prof).code == "INVALID_ARGS"
    finally:
        ctrl.close()


_LIVE = discover("")


@pytest.mark.skipif(not (_LIVE.available and _LIVE.simulator and _LIVE.examples), reason="no local DNA-Lang + qiskit-aer here")
def test_live_bell_simulation_through_the_real_toolchain() -> None:
    m = ex.simulate(_LIVE.examples / "bell.dna", shots=200, seed=7, toolchain=_LIVE)
    assert m["status"] == "completed", m["error"]
    counts = m["results"]["counts"]
    assert sum(counts.values()) == 200 and set(counts) <= {"00", "11"}  # ideal Bell pair: correlated outcomes only
    assert m["artifacts"]["openqasm3"].startswith("OPENQASM 3.0")
    assert ex.rerun(m["experiment_id"], toolchain=_LIVE)["reproduced"] is True
