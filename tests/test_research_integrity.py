# SPDX-License-Identifier: Apache-2.0
"""Fail-closed count ingestion and replay checks at the real experiment boundary."""

import json
from dataclasses import replace
from hashlib import sha256
from pathlib import Path

import pytest

from horus.research import experiments as ex
from horus.research.toolchain import Toolchain

BELL = """OPENQASM 3.0;
include "stdgates.inc";
qubit[2] q;
bit[2] c;
h q[0];
cx q[0], q[1];
c[0] = measure q[0];
c[1] = measure q[1];
"""
BELL_IR = "d79d986602a3599873eb71c5305b391911c7c9e8e4adaac29eee7ed64159c4de"
X_IR = "2dd1b0a9ee1209e9f52b8c7e080ae908f584f00c107e78c4fa2d53330c016215"


@pytest.fixture()
def adapter(tmp_path, monkeypatch):
    root = tmp_path / "core"
    (root / "dnalang").mkdir(parents=True)
    (root / "dnalang/__init__.py").write_text("# compiler fixture\n")
    source = tmp_path / "case.dna"
    source.write_text("// original\n")
    tc = Toolchain(
        True, "", "/usr/bin/python3", "0.4.0", str(root), "fixture-revision", "3.12", "local fixture"
    )
    outputs = {
        "qasm": BELL,
        "run": '{"00":489,"11":511}',
        "ir": json.dumps({"circuit": {"n_qubits": 2, "ops": 4, "sha256": BELL_IR}}),
    }

    def run(_toolchain, command, path, *args):
        return (0, outputs[command], "", "sandbox")

    monkeypatch.setattr(ex, "run_dnalang", run)
    return source, tc, outputs


@pytest.mark.parametrize(
    "reply",
    [
        '{"00":489,"11":510}',
        '{"00":1001,"11":-1}',
        "{}",
        '{"00":true,"11":999}',
        '{"00":489.9,"11":511}',
        '{"00":2,"00":489,"11":511}',
        '{"00":489,"1X":511}',
        '{"0":489,"11":511}',
        '{"0":489,"1":511}',
        "bad-json",
        '{"00":null}',
        '{"00":1000.0}',
        '{"00":"1000"}',
        '{"00":NaN}',
        '{"00":Infinity}',
        "[1000]",
        '{"00":1000,"００":0}',
        '{"00":1,"\\u0030\\u0030":1000}',
    ],
)
def test_invalid_counts_persist_as_failures(adapter, reply):
    source, tc, outputs = adapter
    outputs["run"] = reply
    result = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    assert result["status"] == "failed"
    assert result["results"] is None
    persisted = ex.load_experiment(result["experiment_id"])
    assert persisted["status"] == "failed" and persisted["error"]
    assert persisted["artifacts"]["counts_output_sha256"] == sha256(reply.encode()).hexdigest()
    assert ex.list_experiments()[0]["top_outcome"] == ""


@pytest.mark.parametrize("field", ["dnalang_revision", "simulator", "python_version", "dnalang_version"])
def test_toolchain_changes_are_comparisons(adapter, field):
    source, tc, _ = adapter
    first = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    second = ex.rerun(first["experiment_id"], toolchain=replace(tc, **{field: "changed"}))
    assert second["reproduced"] is False
    assert second["replay_status"] == "NEW_COMPARISON"


def test_changed_lowering_same_counts_is_not_a_reproduction(adapter):
    source, tc, outputs = adapter
    first = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    outputs["qasm"] = BELL.replace("h q[0];", "x q[0];")
    outputs["ir"] = outputs["ir"].replace(BELL_IR, X_IR)
    replay = ex.rerun(first["experiment_id"], toolchain=tc)
    assert replay["reproduced"] is False
    assert replay["replay_status"] == "NEW_COMPARISON"
    assert (
        ex.rerun(first["experiment_id"], toolchain=replace(tc, dnalang_revision="other"))["reproduced"] is False
    )


@pytest.mark.parametrize(
    "key,value",
    [
        ("shots", True),
        ("shots", 2.5),
        ("shots", "1000"),
        ("shots", 0),
        ("seed", False),
        ("seed", 5.9),
        ("seed", -1),
    ],
)
def test_invalid_settings_rejected_before_execution(adapter, key, value):
    source, tc, _ = adapter
    with pytest.raises(ex.ExperimentError):
        ex.simulate(source, toolchain=tc, **{key: value})


def test_same_input_different_result_or_settings(adapter):
    source, tc, outputs = adapter
    first = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    parent = first["experiment_id"]
    repeat = ex.rerun(parent, toolchain=tc)
    assert repeat["reproduced"] and repeat["replay_status"] == "REPRODUCED"
    assert repeat["parent_identity_sha256"] == first["execution_identity_sha256"]
    modified = ex.simulate(source, shots=1000, seed=8, toolchain=tc, reproduces=parent)
    assert not modified["reproduced"] and modified["replay_status"] == "NEW_COMPARISON"
    outputs["run"] = '{"00":500,"11":500}'
    novel = ex.rerun(parent, toolchain=tc)
    assert not novel["reproduced"] and novel["replay_status"] == "COUNTS_DIFFER"
    outputs["run"] = '{"00":499,"11":500}'
    fewer = ex.simulate(source, shots=999, seed=7, toolchain=tc, reproduces=parent)
    assert not fewer["reproduced"] and fewer["replay_status"] == "NEW_COMPARISON"
    outputs["run"] = "{}"
    failed = ex.rerun(parent, toolchain=tc)
    assert failed["reproduced"] is False and failed["status"] == "failed"


def test_local_compiler_delta_and_snapshot_race(adapter, monkeypatch):
    source, tc, _ = adapter
    extra = Path(tc.dnalang_source) / "dnalang/parameter.py"
    extra.write_text("A = 5")
    first = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    extra.write_text("A = 6")
    changed = ex.rerun(first["experiment_id"], toolchain=tc)
    assert changed["replay_status"] == "NEW_COMPARISON" and not changed["reproduced"]
    run = ex.run_dnalang

    def mutate(toolchain, mode, snapshot, *args):
        assert snapshot != source and snapshot.read_text() == "// original\n"
        if mode == "qasm":
            source.write_text("// edited elsewhere\n")
        if mode == "run":
            extra.write_text("A = 7")
        return run(toolchain, mode, snapshot, *args)

    monkeypatch.setattr(ex, "run_dnalang", mutate)
    race = ex.rerun(first["experiment_id"], toolchain=tc)
    assert race["status"] == "failed" and "changed during execution" in race["error"]
    assert source.read_text() == "// edited elsewhere\n"


@pytest.mark.parametrize(
    "key,reply",
    [
        ("ir", "{}"),
        ("ir", '{"circuit":null}'),
        ("ir", '{"circuit":{"ops":4,"n_qubits":2,"sha256":"' + X_IR + '"}}'),
        ("qasm", BELL.replace("bit[2] c;", "bit[1] c;")),
        ("qasm", BELL.replace("bit[2] c;", "bit[3] c;")),
        ("qasm", BELL.replace("c[1]", "c[0]")),
        ("qasm", BELL.replace("q[1]", "q[2]")),
        ("qasm", BELL.replace("h q[0];", "unknown q[0];")),
        ("qasm", BELL.replace("h q[0];", "h q[1];")),
        ("qasm", "OPENQASM 3.0;\nh q[0];\n"),
    ],
)
def test_missing_damaged_or_inconsistent_ir_is_not_promoted(adapter, key, reply):
    source, tc, outputs = adapter
    outputs[key] = reply
    record = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    assert record["status"] == "failed" and record["results"] is None


@pytest.mark.parametrize(
    "key",
    [
        "dataset_provenance.circuit_sha256",
        "dataset_provenance.openqasm3_sha256",
        "artifacts.openqasm3",
        "dataset_provenance.compiler_pin.working_tree_sha256",
        "dataset_provenance.compiler_pin.git_head",
        "dataset_provenance.circuit_profile.ir.sha256",
        "dataset_provenance.circuit_profile.measurement_map",
        "dataset_provenance.circuit_profile.schedule",
        "versions.dnalang_revision",
        "versions.qiskit",
        "execution_environment.simulator",
        "execution_mode",
        "shots",
        "seed",
        "results.counts",
        "results.total_shots",
        "results.probabilities",
        "results.counts_sha256",
        "execution_identity_sha256",
        "reproduced",
        "artifacts.counts_output_sha256",
    ],
)
def test_reopening_mutated_record_fails_closed(adapter, key):
    source, tc, _ = adapter
    m = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    path = Path(m["path"])
    raw = json.loads(path.read_bytes())
    cursor = raw
    *steps, final = key.split(".")
    for step in steps:
        cursor = cursor[step]
    cursor[final] = "edited"
    path.write_text(json.dumps(raw))
    with pytest.raises(ex.ExperimentError):
        ex.rerun(m["experiment_id"], toolchain=tc)


def test_legacy_record_preserved_as_unverified(adapter):
    source, tc, _ = adapter
    m = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    path = Path(m["path"])
    old = json.loads(path.read_bytes())
    old.pop("execution_identity_sha256")
    old.pop("receipt_sha256", None)
    old["reproduced"] = True
    path.write_text(json.dumps(old))
    before = path.read_bytes()
    view = ex.load_experiment(m["experiment_id"])
    assert view["status"] == "legacy_unverified" and not view["reproduced"]
    replay = ex.rerun(m["experiment_id"], toolchain=tc)
    assert not replay["reproduced"] and replay["replay_status"] == "PARENT_UNVERIFIED"
    assert before == path.read_bytes()


def test_timing_and_order_are_preserved_exactly(adapter):
    source, tc, outputs = adapter
    outputs["qasm"] = """OPENQASM 3.0;
include "stdgates.inc";
qubit[5] q;
bit[2] c;
delay[1437.5ns] q[4];
barrier q[4], q[0];
c[0] = measure q[4];
c[1] = measure q[0];
"""
    canonical = '[["delay",[4],[],"0.0000014375",null],["barrier",[4,0],[],null,null],["measure",[4],[],null,0],["measure",[0],[],null,1]]'
    outputs["ir"] = json.dumps(
        {"circuit": {"n_qubits": 5, "ops": 4, "sha256": sha256(canonical.encode()).hexdigest()}}
    )
    m = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    p = m["dataset_provenance"]["circuit_profile"]
    assert p["num_bits"] == 2 and p["measurement_map"] == [[4, 0], [0, 1]]
    assert p["schedule"] == [[0, "delay", [4], "0.0000014375"], [1, "barrier", [4, 0], None]]
    outputs["qasm"] = outputs["qasm"].replace("1437.5ns", "1437.6ns")
    assert ex.rerun(m["experiment_id"], toolchain=tc)["status"] == "failed"


def test_collision_never_overwrites_original(adapter, monkeypatch):
    source, tc, _ = adapter
    first = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    previous = Path(first["path"]).read_bytes()
    monkeypatch.setattr(ex, "_new_id", lambda: first["experiment_id"])
    with pytest.raises(ex.ExperimentError, match="collision"):
        ex.simulate(source, shots=1000, seed=8, toolchain=tc)
    assert previous == Path(first["path"]).read_bytes()


@pytest.mark.parametrize("mutation", ["missing", "tamper", "replace", "self", "flag"])
def test_deep_parent_integrity_after_restart(adapter, mutation):
    source, tc, _ = adapter
    first = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    second = ex.rerun(first["experiment_id"], toolchain=tc)
    third = ex.rerun(second["experiment_id"], toolchain=tc)
    assert ex.load_experiment(third["experiment_id"])["reproduced"] is True
    target = third if mutation in {"self", "flag"} else first
    path = Path(target["path"])
    raw = json.loads(path.read_bytes())
    if mutation == "missing":
        path.rename(path.with_suffix(".offline"))
    else:
        if mutation == "self":
            raw["reproduces"] = raw["experiment_id"]
        elif mutation == "flag":
            raw["reproduced"] = False
        else:
            raw["research_question"] = "Changed after the fact"
        if mutation != "tamper":
            raw["receipt_sha256"] = ex.evidence.receipt(raw)
        path.write_text(json.dumps(raw))
    with pytest.raises(ex.ExperimentError):
        ex.load_experiment(third["experiment_id"])
    row = next(r for r in ex.list_experiments() if r["experiment_id"] == third["experiment_id"])
    assert row["status"] == "invalid" and row["top_outcome"] == ""


def test_changed_qasm_byte_only_shows_new_comparison(adapter):
    from horus.research import commands

    source, tc, outputs = adapter
    first = ex.simulate(source, shots=1000, seed=7, toolchain=tc)
    outputs["qasm"] += "\n"
    next_run = ex.rerun(first["experiment_id"], toolchain=tc)
    assert next_run["reproduced"] is False and next_run["status"] == "completed"
    name = next_run["experiment_id"]
    assert "NEW_COMPARISON" in ex.export_markdown(name).read_text()
    for query in ["", name, f"compare {first['experiment_id']} {name}"]:
        ok, _, message, _ = commands.experiments(query)
        assert ok and "NEW_COMPARISON" in message
    assert ex.compare(first["experiment_id"], name)["total_variation_distance"] == 0


def test_probabilities_checked_separately_from_integer_receipt(adapter):
    source, tc, outputs = adapter
    outputs["run"] = '{"00":1,"11":999999}'
    result = ex.simulate(source, shots=1_000_000, seed=0, toolchain=tc)
    path = Path(result["path"])
    raw = json.loads(path.read_bytes())
    assert raw["results"]["probabilities"]["00"] == 0.000001
    raw["results"]["probabilities"]["00"] = 0.1
    assert ex.evidence.receipt(raw) == result["receipt_sha256"]
    path.write_text(json.dumps(raw))
    with pytest.raises(ex.ExperimentError, match="probability"):
        ex.load_experiment(result["experiment_id"])


def test_receipt_is_canonical_with_external_rfc8785(adapter):
    rfc8785 = pytest.importorskip("rfc8785")
    source, tc, outputs = adapter
    outputs["run"] = '{"00":1,"11":999999}'
    result = ex.simulate(source, shots=1_000_000, seed=0, toolchain=tc, question="µs and Δ")
    body = json.loads(Path(result["path"]).read_bytes())
    receipt = body.pop("receipt_sha256")
    del body["results"]["probabilities"]
    assert sha256(rfc8785.dumps(body)).hexdigest() == receipt
