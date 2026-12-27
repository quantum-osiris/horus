# SPDX-License-Identifier: Apache-2.0
"""The built-in simulator (used where qiskit-aer is missing) and records on storage without hard links."""

from __future__ import annotations

import cmath
import errno
import json
import math
import os
import random
import sys
from dataclasses import replace
from pathlib import Path

import pytest

from horus.research import commands as rc
from horus.research import evidence, local_sim
from horus.research import experiments as ex
from horus.research import toolchain as tcm
from horus.research.toolchain import Toolchain

R = math.sqrt(0.5)


def op(name, *wires, angle=None, cbit=None):
    return [name, list(wires), [] if angle is None else [angle], None, cbit]


def reference(ops, num_bits):
    """Independent and slow: a dict of amplitudes, with a branch per measurement outcome."""
    one = {
        "x": lambda _: [[0, 1], [1, 0]], "y": lambda _: [[0, -1j], [1j, 0]], "z": lambda _: [[1, 0], [0, -1]],
        "h": lambda _: [[R, R], [R, -R]], "s": lambda _: [[1, 0], [0, 1j]],
        "t": lambda _: [[1, 0], [0, cmath.exp(0.25j * math.pi)]],
        "sx": lambda _: [[(1 + 1j) / 2, (1 - 1j) / 2], [(1 - 1j) / 2, (1 + 1j) / 2]],
        "rx": lambda a: [[math.cos(a / 2), -1j * math.sin(a / 2)], [-1j * math.sin(a / 2), math.cos(a / 2)]],
        "ry": lambda a: [[math.cos(a / 2), -math.sin(a / 2)], [math.sin(a / 2), math.cos(a / 2)]],
        "rz": lambda a: [[cmath.exp(-0.5j * a), 0], [0, cmath.exp(0.5j * a)]],
    }
    branches = [({(): 1 + 0j}, {})]  # a basis state is the sorted tuple of qubits that are 1
    for name, wires, params, _, cbit in ops:
        after = []
        for state, bits in branches:
            if name in ("delay", "barrier"):
                after.append((state, bits))
                continue
            if name == "measure":
                for value in (0, 1):
                    kept = {k: a for k, a in state.items() if (wires[0] in k) == bool(value)}
                    if sum(abs(a) ** 2 for a in kept.values()) > 1e-15:
                        after.append((kept, {**bits, cbit: value}))
                continue
            new: dict = {}
            for key, amp in state.items():
                on = set(key)
                v = [int(q in on) for q in wires]
                if name in one:
                    m = one[name](params[0] if params else 0)
                    results = [(m[out][v[0]], [out]) for out in (0, 1)]
                elif name == "cx":
                    results = [(1, [v[0], v[1] ^ v[0]])]
                elif name == "cz":
                    results = [(-1 if v == [1, 1] else 1, v)]
                elif name == "swap":
                    results = [(1, v[::-1])]
                else:
                    results = [(cmath.exp((-0.5j if v[0] == v[1] else 0.5j) * params[0]), v)]
                for factor, out in results:
                    k = tuple(sorted((on - set(wires)) | {q for q, bit in zip(wires, out) if bit}))
                    new[k] = new.get(k, 0) + factor * amp
            after.append((new, bits))
        branches = after
    probs: dict = {}
    for state, bits in branches:
        text = "".join(str(bits[c]) for c in reversed(range(num_bits)))
        probs[text] = probs.get(text, 0) + sum(abs(a) ** 2 for a in state.values())
    return {k: p for k, p in sorted(probs.items()) if p > 1e-13}


def random_circuit(seed, qubits=5, gates=40, mid=2):
    r = random.Random(seed)
    ops, cbit = [], 0
    measure_at = set(r.sample(range(gates), mid))
    for i in range(gates):
        name = r.choice(["x", "y", "z", "h", "s", "t", "sx", "rx", "ry", "rz", "cx", "cz", "swap", "rzz"])
        wires = r.sample(range(qubits), 2 if name in ("cx", "cz", "swap", "rzz") else 1)
        ops.append(op(name, *wires, angle=r.uniform(-7, 7) if name in ("rx", "ry", "rz", "rzz") else None))
        if i in measure_at:
            ops.append(op("measure", r.randrange(qubits), cbit=cbit))
            cbit += 1
    for q in r.sample(range(qubits), qubits - 1):  # one qubit is never measured at the end
        ops.append(op("measure", q, cbit=cbit))
        cbit += 1
    return ops, cbit


@pytest.mark.parametrize("seed", range(25))
def test_probabilities_match_an_independent_reference(seed):
    ops, bits = random_circuit(seed, qubits=2 + seed % 5, mid=seed % 4)
    got, want = local_sim.probabilities(ops, bits), reference(ops, bits)
    assert set(got) == set(want)
    assert all(got[k] == pytest.approx(want[k], abs=1e-11) for k in want)
    assert sum(got.values()) == pytest.approx(1)


@pytest.mark.parametrize("name", ["cx", "cz", "swap", "rzz", "h", "ry"])
def test_every_wire_position_of_a_gate(name):
    """Slicing picks a different path for low and high qubits: cover each pair on 6 qubits."""
    two = name in ("cx", "cz", "swap", "rzz")
    for a in range(6):
        for b in range(6) if two else [None]:
            if a == b:
                continue
            ops = [op("ry", q, angle=0.3 + q) for q in range(6)]
            ops.append(op(name, *([a, b] if two else [a]), angle=0.7 if name in ("rzz", "ry") else None))
            ops += [op("rx", q, angle=0.2 + q) for q in range(6)] + [op("measure", q, cbit=q) for q in range(6)]
            # The preparation shares no gate, so link the qubits to keep them in one state vector.
            ops[6:6] = [op("cx", q, q + 1) for q in range(5)]
            got, want = local_sim.probabilities(ops, 6), reference(ops, 6)
            assert all(got.get(k, 0) == pytest.approx(p, abs=1e-11) for k, p in want.items()), (name, a, b)


def test_bit_order_is_c0_on_the_right():
    ops = [op("x", 3), op("measure", 3, cbit=0), op("measure", 1, cbit=1), op("measure", 0, cbit=2)]
    assert local_sim.run(ops, 3, 10, 1) == {"001": 10}


def test_a_qubit_used_after_its_measurement():
    # H, measure, H, measure: the first measurement makes the second one random again.
    ops = [op("h", 0), op("measure", 0, cbit=0), op("h", 0), op("measure", 0, cbit=1)]
    assert local_sim.probabilities(ops, 2) == pytest.approx({"00": 0.25, "01": 0.25, "10": 0.25, "11": 0.25})
    # Measured twice with nothing in between: always equal.
    ops = [op("h", 0), op("measure", 0, cbit=0), op("measure", 0, cbit=1)]
    assert local_sim.probabilities(ops, 2) == pytest.approx({"00": 0.5, "11": 0.5})


def test_counts_are_seeded_sum_to_shots_and_follow_the_distribution():
    ops, bits = random_circuit(3)
    first = local_sim.run(ops, bits, 50_000, 7)
    assert first == local_sim.run(ops, bits, 50_000, 7) != local_sim.run(ops, bits, 50_000, 8)
    evidence.validate_counts(first, bits, 50_000)
    exact = local_sim.probabilities(ops, bits)
    assert set(first) <= set(exact)
    chi2 = sum((first.get(k, 0) - 50_000 * p) ** 2 / (50_000 * p) for k, p in exact.items())
    assert chi2 < len(exact) + 6 * math.sqrt(2 * len(exact)) + 10


def test_a_known_seed_keeps_its_counts():
    """A replay on another day or Python version must give the same counts."""
    bell = [op("h", 0), op("cx", 0, 1), op("measure", 0, cbit=0), op("measure", 1, cbit=1)]
    assert local_sim.run(bell, 2, 1000, 7) == BELL_1000_7


def test_a_wide_circuit_of_small_groups_runs_and_an_entangled_one_is_refused():
    pairs = []
    for q in range(100, 160, 2):
        pairs += [op("h", q), op("cx", q, q + 1), op("measure", q, cbit=q - 100), op("measure", q + 1, cbit=q - 99)]
    counts = local_sim.run(pairs, 60, 200, 1)
    assert all(k[i] == k[i + 1] for k in counts for i in range(0, 60, 2)) and sum(counts.values()) == 200

    n = local_sim.MAX_QUBITS + 1
    ghz = [op("h", 0), *(op("cx", q, q + 1) for q in range(n - 1)), *(op("measure", q, cbit=q) for q in range(n))]
    with pytest.raises(local_sim.TooLarge, match=f"{n} qubits are entangled"):
        local_sim.run(ghz, n, 10, 1)
    deep = [op("cx", q % 19, q % 19 + 1) for q in range(5000)] + [op("measure", 0, cbit=0)]
    with pytest.raises(local_sim.TooLarge, match="too long"):
        local_sim.run(deep, 1, 10, 1)
    with pytest.raises(local_sim.TooLarge, match="shots"):
        local_sim.run(pairs, 60, 1_000_000, 1)


def test_against_aer():
    aer = pytest.importorskip("qiskit_aer")
    from qiskit import QuantumCircuit

    for seed in range(12):
        ops, bits = random_circuit(seed, qubits=3, gates=25, mid=seed % 3)
        qc = QuantumCircuit(3, bits)
        for name, wires, params, _, cbit in ops:
            qc.measure(wires[0], cbit) if name == "measure" else getattr(qc, name)(*params, *wires)
        shots = 40_000
        counts = aer.AerSimulator().run(qc, shots=shots, seed_simulator=11, optimization_level=0).result().get_counts()
        exact = local_sim.probabilities(ops, bits)
        assert set(counts) <= set(exact), seed
        distance = 0.5 * sum(abs(counts.get(k, 0) / shots - p) for k, p in exact.items())
        assert distance < 0.025, (seed, distance)


# --- through the experiment record -----------------------------------------------------------------

BELL_1000_7 = {"00": 537, "11": 463}  # Random(7): 537 of 1000 draws are below one half
QASM = ('OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[2] q;\nbit[2] c;\n'
        'h q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\nc[1] = measure q[1];\n')


def ghz_qasm(n):
    body = ["h q[0];", *(f"cx q[{i}], q[{i + 1}];" for i in range(n - 1)), *(f"c[{i}] = measure q[{i}];" for i in range(n))]
    return "\n".join(["OPENQASM 3.0;", 'include "stdgates.inc";', f"qubit[{n}] q;", f"bit[{n}] c;", *body]) + "\n"


@pytest.fixture()
def phone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """DNA-Lang without qiskit-aer. Only the compiler is faked; the simulator really runs as its own process."""
    src = tmp_path / "dnalang-core"
    (src / "examples").mkdir(parents=True)
    (src / "dnalang").mkdir()
    (src / "dnalang/__init__.py").write_text("# mock compiler")
    (src / "examples/bell.dna").write_text("organism Bell { }\n", encoding="utf-8")
    tc = Toolchain(True, "", sys.executable, "0.4.0", str(src), "abc1234", "3.13", local_sim.LABEL, sys.prefix, sys.base_prefix)
    box = {"qasm": QASM, "calls": []}

    def fake(_tc, command, _circuit, options=None, *, timeout_s=300):
        box["calls"].append(command)
        if command == "qasm":
            return 0, box["qasm"], "", "fixture"
        assert command == "ir", "without Aer the compiler must not be asked to run anything"
        n, _, ops = evidence.read_operations(box["qasm"])
        sha = evidence.hashlib.sha256(json.dumps(ops, separators=(",", ":")).encode()).hexdigest()
        return 0, json.dumps({"circuit": {"n_qubits": n, "ops": len(ops), "sha256": sha}}), "", "fixture"

    for module in (ex, rc):
        monkeypatch.setattr(module, "run_dnalang", fake)
        monkeypatch.setattr(module, "discover", lambda *_a, **_k: tc)
    return tc, box


def test_the_probe_falls_back_only_without_aer(tmp_path, monkeypatch):
    monkeypatch.setattr(tcm, "_CACHE", {})
    env = tmp_path / "venv/bin"
    env.mkdir(parents=True)
    python = env / "python"

    def probe(aer):
        info = {"dnalang": "0.4.0", "file": str(tmp_path / "dnalang/__init__.py"), "prefix": "/v", "base_prefix": "/usr",
                "python": "3.13", "aer": aer, "qiskit": "2.0" if aer else None}
        python.write_text(f"#!/bin/sh\ncat <<'E'\n{json.dumps(info)}\nE\n")
        python.chmod(0o755)
        return tcm.discover(str(tmp_path / "venv"), refresh=True)

    assert probe("0.17.1").simulator == "qiskit-aer 0.17.1" and not probe("0.17.1").uses_builtin_simulator
    assert probe(None).simulator == local_sim.LABEL and probe(None).uses_builtin_simulator


def test_every_console_command_works_without_aer(phone, tmp_path):
    tc, box = phone
    ok, _, text, _ = rc.quantum("")
    assert ok and "horus-statevector 1" in text and "qiskit-aer is not installed" in text and "Hardware execution: not enabled" in text
    assert rc.circuit("bell", tmp_path)[0]

    ok, code, text, data = rc.simulate("bell 1000 7", tmp_path)
    assert ok, text
    m = data["experiment"]
    assert "LOCAL SIMULATION · horus-statevector 1" in text and "not a hardware run" in text
    assert m["results"]["counts"] == BELL_1000_7 and "run" not in box["calls"]
    env = m["execution_environment"]
    assert m["execution_mode"] == "CLASSICAL_SIMULATION" and env["hardware"] is False
    assert env["simulator_sha256"] == tcm.builtin_simulator_sha256() and ex.BUILTIN_LIMITATION in m["limitations"]
    assert "aer" not in json.dumps([env, m["randomization"], m["versions"]]).lower()

    first = m["experiment_id"]
    ok, code, text, data = rc.experiments(f"rerun {first}")
    assert ok and text.startswith("REPRODUCED")
    second = data["experiment"]["experiment_id"]
    assert rc.experiments(f"compare {first} {second}")[2].startswith("REPRODUCED")
    assert first in rc.experiments("")[2]
    assert rc.experiments(f"export {first}")[0]
    assert "horus-statevector 1" in ex.export_markdown(first).read_text(encoding="utf-8")


def test_another_simulator_is_never_a_reproduction(phone, monkeypatch):
    tc, _ = phone
    circuit = tc.examples / "bell.dna"
    first = ex.simulate(circuit, shots=1000, seed=7, toolchain=tc)["experiment_id"]
    fake = ex.run_dnalang

    def same_counts(t, command, path, options=None, **kw):
        return (0, json.dumps(BELL_1000_7), "", "fixture") if command == "run" else fake(t, command, path, options, **kw)

    monkeypatch.setattr(ex, "run_dnalang", same_counts)
    with_aer = ex.rerun(first, toolchain=replace(tc, simulator="qiskit-aer 0.17.1"))
    assert with_aer["results"]["counts"] == BELL_1000_7
    assert with_aer["reproduced"] is False and with_aer["replay_status"] == "NEW_COMPARISON"
    assert "DIFFERENT simulators" in rc.experiments(f"compare {first} {with_aer['experiment_id']}")[2]
    back = ex.rerun(with_aer["experiment_id"], toolchain=tc)
    assert back["replay_status"] == "NEW_COMPARISON"
    monkeypatch.setattr(ex, "builtin_simulator_sha256", lambda: "0" * 64)  # an edited built-in simulator
    assert ex.rerun(first, toolchain=tc)["replay_status"] == "NEW_COMPARISON"


def test_a_circuit_too_large_is_refused_with_the_reason_and_kept(phone, tmp_path, monkeypatch):
    _, box = phone
    box["qasm"] = ghz_qasm(local_sim.MAX_QUBITS + 1)
    monkeypatch.setattr(tcm, "run_in_os_sandbox", lambda *_a, **_k: pytest.fail("must refuse before starting"))
    ok, code, text, data = rc.simulate("bell 100 1", tmp_path)
    assert not ok and code == "ERROR" and "21 qubits are entangled" in text
    assert ex.load_experiment(data["experiment"]["experiment_id"])["status"] == "failed"


def test_a_simulator_timeout_says_so(phone, monkeypatch):
    tc, _ = phone
    monkeypatch.setattr(tcm, "run_in_os_sandbox", lambda *_a, **_k: (-9, "", "", {"timed_out": True, "sandbox_mode": "x"}))
    m = ex.simulate(tc.examples / "bell.dna", shots=10, seed=1, toolchain=tc)
    assert m["status"] == "failed" and "stopped after 300 seconds" in m["error"]


# --- storage without hard links ---------------------------------------------------------------------

# os functions that Termux's Python lacks: its build.sh turns them off, or CPython's configure blocks them on Android.
TERMUX_LACKS = (
    "link", "getxattr", "setxattr", "listxattr", "removexattr", "getloadavg", "getlogin", "copy_file_range",
    "chroot", "initgroups", "setegid", "seteuid", "setgid", "setregid", "setresgid", "setresuid", "setreuid", "setuid",
)


@pytest.fixture(params=["no os.link", errno.EACCES, errno.EPERM, errno.ENOTSUP, errno.ENOSYS])
def no_links(request, monkeypatch):
    if request.param == "no os.link":
        for name in TERMUX_LACKS:
            monkeypatch.delattr(os, name, raising=False)
        return

    def refuse(*_a, **_k):
        raise OSError(request.param, os.strerror(request.param))

    monkeypatch.setattr(ex.os, "link", refuse)


def test_records_save_where_hard_links_are_refused(phone, no_links, monkeypatch):
    tc, _ = phone
    circuit = tc.examples / "bell.dna"
    first = ex.simulate(circuit, shots=1000, seed=7, toolchain=tc)
    again = ex.rerun(first["experiment_id"], toolchain=tc)
    assert again["reproduced"] is True
    files = sorted(p.name for p in ex.experiments_dir().iterdir())
    assert len(files) == 2 and all(f.startswith("exp_") and f.endswith(".json") for f in files)

    before = Path(first["path"]).read_bytes()
    monkeypatch.setattr(ex, "_new_id", lambda: first["experiment_id"])
    with pytest.raises(ex.ExperimentError, match="collision"):
        ex.simulate(circuit, shots=1000, seed=8, toolchain=tc)
    assert Path(first["path"]).read_bytes() == before
    assert sorted(p.name for p in ex.experiments_dir().iterdir()) == files

    for command in ("", first["experiment_id"], f"compare {first['experiment_id']} {again['experiment_id']}",
                    f"export {first['experiment_id']}"):
        assert rc.experiments(command)[0], command


def test_two_writers_of_one_id_keep_exactly_one_record(phone, no_links):
    import threading

    ex.experiments_dir().mkdir(parents=True)
    path = ex.experiments_dir() / "exp_20261227000000_abcdef.json"
    outcomes, barrier = [], threading.Barrier(8)

    def write(n):
        tmp = ex.experiments_dir() / f"tmp{n}"
        tmp.write_text(str(n) * 5000)
        barrier.wait()
        try:
            ex._publish(str(tmp), path)
            outcomes.append(n)
        except ex.ExperimentError:
            pass

    threads = [threading.Thread(target=write, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(outcomes) == 1 and path.read_text() == str(outcomes[0]) * 5000


def test_a_real_storage_error_is_not_hidden(phone, monkeypatch):
    def full(*_a, **_k):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(ex.os, "link", full)
    tc, _ = phone
    with pytest.raises(OSError, match="No space"):
        ex.simulate(tc.examples / "bell.dna", shots=10, seed=1, toolchain=tc)
    assert list(ex.experiments_dir().iterdir()) == []


def test_missing_dna_lang_says_how_to_install_it(monkeypatch):
    monkeypatch.setattr(rc, "discover", lambda **_k: Toolchain(False, "No module named 'dnalang'"))
    text = rc.simulate("bell", "/tmp")[2]
    assert "git clone https://github.com/quantum-osiris/dnalang-core" in text and f"{sys.executable} -m pip install -e" in text
