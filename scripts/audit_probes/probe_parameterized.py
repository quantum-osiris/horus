# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Parameterized HORUS evidence & dispatch audit probe for WSL and CI checkouts.

Preserves every fixture, negative control, reviewer check, 9 invalid histogram
cases, 3 false replay cases, and live seeded Bell 00=90/11=110 expectation from
the original audit probe while parameterizing repository root, expected Git
HEADs, and dirty-worktree policy instead of hard-coding a frozen Cloud SHA.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
import tempfile
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any
from unittest.mock import patch


def require(condition: bool, reason: str) -> None:
    if not condition:
        raise ValueError(reason)


def verify_repo_pin(
    path: Path,
    expected_head: str | None,
    *,
    allow_dirty: bool,
) -> dict[str, Any]:
    head = subprocess.check_output(
        ["git", "-C", str(path), "rev-parse", "HEAD"], text=True
    ).strip()
    if expected_head is not None:
        require(head == expected_head, f"HEAD mismatch for {path}: {head} != {expected_head}")
    dirty = subprocess.check_output(
        ["git", "-C", str(path), "status", "--porcelain"], text=True
    ).splitlines()
    if not allow_dirty:
        require(not dirty, f"dirty worktree for {path}: {len(dirty)} entries")
    return {"head": head, "dirty_count": len(dirty), "allow_dirty": allow_dirty}


def run_probe(
    work: Path,
    root: Path,
    core: Path,
    *,
    expected_horus_head: str | None = None,
    expected_core_head: str | None = None,
    allow_dirty: bool = False,
) -> dict[str, Any]:
    horus_pin = verify_repo_pin(root, expected_horus_head, allow_dirty=allow_dirty)
    core_pin = verify_repo_pin(core, expected_core_head, allow_dirty=allow_dirty)

    src_root = str(root / "src")
    if src_root not in sys.path:
        sys.path.insert(0, src_root)

    prev_home = os.environ.get("HORUS_HOME")
    os.environ["HORUS_HOME"] = str(work / "state")
    try:
        from horus.quality.orchestrator import validate_structured_qca_audit
        from horus.research import experiments as ex
        from horus.research.toolchain import discover

        src = Path(ex.__file__).resolve()
        require(src == (root / "src/horus/research/experiments.py").resolve(), f"wrong package: {src}")
        digest = sha256(src.read_bytes()).hexdigest()

        result: dict[str, Any] = {
            "horus_pin": horus_pin,
            "dnalang_pin": core_pin,
            "experiments_sha256": digest,
        }

        calls: dict[str, Any] = {}
        tree = ast.parse((root / "src/horus/tui/runtime.py").read_bytes())
        for fn in ast.walk(tree):
            if not isinstance(fn, ast.FunctionDef):
                continue
            if fn.name in ("_run_chat_task", "_dispatch_procedure_work"):
                delegated = [
                    c
                    for c in ast.walk(fn)
                    if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Attribute)
                    and c.func.attr == "_dispatch_assignment"
                ]
                require(len(delegated) == 1 and ast.unparse(delegated[0].args[0]) == "binding", fn.name)
                calls[fn.name] = {"line": delegated[0].lineno, "delegates": "_dispatch_assignment(binding)"}
            if fn.name == "_dispatch_assignment":
                endpoints = [
                    c
                    for c in ast.walk(fn)
                    if isinstance(c, ast.Call)
                    and isinstance(c.func, ast.Name)
                    and c.func.id == "orchestrate_engineering_task"
                ]
                require(len(endpoints) == 1, "dispatch endpoint")
                call = endpoints[0]
                calls[fn.name] = {"line": call.lineno, "kwargs": [kw.arg for kw in call.keywords]}
        require(len(calls) == 3, "two entry points and a shared dispatcher")
        require(
            {"mission_id", "mission_store", "session_assignment"} <= set(calls["_dispatch_assignment"]["kwargs"]),
            "missing mission dispatch kwargs",
        )
        result["static_calls"] = calls

        (work / "fixture.py").write_text("x = 3\n", encoding="utf-8")
        reqs = [
            {"id": "R1", "text": "set x to three"},
            {"id": "R2", "text": "x is an integer"},
        ]
        audits = [
            {
                "requirement_id": req["id"],
                "met": True,
                "path": "fixture.py",
                "observed": "x = 3",
                "expected": "",
            }
            for req in reqs
        ]
        result["reviewer"] = {}
        for name, num in [("empty", 0), ("partial", 1), ("complete", 2)]:
            a = validate_structured_qca_audit(
                json.dumps({"verdict": "accepted", "requirement_audit": audits[:num]}),
                reqs,
                workspace=work,
                authorized_scope=["fixture.py"],
            )
            result["reviewer"][name] = {
                k: a[k] for k in ("verdict", "valid", "advisory_only", "rejection_codes")
            }
            require(
                a["verdict"] == ("accepted" if num == 2 else "indeterminate") and a["advisory_only"],
                f"reviewer check failed for {name}",
            )

        tc = discover("")
        require(
            tc.available and Path(tc.dnalang_source).resolve() == core.resolve() and bool(tc.simulator),
            f"unavailable dnalang simulator for {core}: {tc}",
        )
        source = core / "examples/bell.dna"
        cases = {
            "valid": '{"00":489,"11":511}',
            "short": '{"00":489,"11":510}',
            "negative": '{"00":1001,"11":-1}',
            "empty": "{}",
            "bool": '{"00":true,"11":999}',
            "fraction": '{"00":489.9,"11":511}',
            "duplicate": '{"00":2,"00":489,"11":511}',
            "bad_bit": '{"00":489,"1X":511}',
            "mixed_width": '{"0":489,"11":511}',
            "wrong_width": '{"0":489,"1":511}',
            "non_json": "?",
        }
        qasm = (
            'OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[2] q;\nbit[2] c;\n'
            "h q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\nc[1] = measure q[1];\n"
        )
        tc_fake = replace(tc, simulator="fake", dnalang_revision="fixture-a")
        emitted = qasm
        counts = cases["valid"]

        def fake(_t: Any, cmd: str, *_args: Any) -> tuple[int, str, str, str]:
            if cmd == "ir":
                ops = [
                    ["x" if "x q[0];" in emitted else "h", [0], [], None, None],
                    ["cx", [0, 1], [], None, None],
                    ["measure", [0], [], None, 0],
                    ["measure", [1], [], None, 1],
                ]
                ir = sha256(json.dumps(ops, separators=(",", ":")).encode()).hexdigest()
                return 0, json.dumps({"circuit": {"n_qubits": 2, "ops": 4, "sha256": ir}}), "", "mock"
            return (0, emitted if cmd == "qasm" else counts, "", "mock")

        with patch.object(ex, "run_dnalang", fake):
            result["mock_counts"] = {}
            original = ""
            for name, counts in cases.items():
                m = ex.simulate(source, shots=1000, seed=7, toolchain=tc_fake)
                if name == "valid":
                    original = m["experiment_id"]
                result["mock_counts"][name] = {
                    "status": m["status"],
                    "expected": "completed" if name == "valid" else "failed",
                    "returned_total": (m["results"] or {}).get("total_shots"),
                }
            counts = cases["valid"]
            result["mock_replay"] = {}
            for name, emitted, toolchain in [
                ("identical", qasm, tc_fake),
                ("changed_revision", qasm, replace(tc_fake, dnalang_revision="fixture-b")),
                ("changed_gates", qasm.replace("h q[0];", "x q[0];"), tc_fake),
                (
                    "changed_both",
                    qasm.replace("h q[0];", "x q[0];"),
                    replace(tc_fake, dnalang_revision="fixture-b"),
                ),
            ]:
                m = ex.rerun(original, toolchain=toolchain)
                result["mock_replay"][name] = {
                    "reproduced": m["reproduced"],
                    "expected": name == "identical",
                }

        first = ex.simulate(source, shots=200, seed=7, toolchain=tc)
        result["live_local"] = {
            k: first[k]
            for k in (
                "execution_mode",
                "execution_environment",
                "versions",
                "results",
                "artifacts",
                "status",
                "shots",
                "seed",
                "error",
            )
        }
        result["live_local"].update(
            {k: v for k, v in first["dataset_provenance"].items() if k.endswith("sha256")}
        )
        if first["status"] == "completed":
            repeat = ex.rerun(first["experiment_id"], toolchain=tc)
            result["live_local"]["repeat_counts"] = (repeat.get("results") or {}).get("counts")
            result["live_local"]["reproduced"] = repeat["reproduced"]

        contradictions = [
            name
            for name, entry in result["mock_counts"].items()
            if entry["status"] != entry["expected"]
        ] + [
            name
            for name, entry in result["mock_replay"].items()
            if entry["reproduced"] != entry["expected"]
        ]
        result["contradictions"] = contradictions
        require(result["live_local"]["results"]["counts"] == {"00": 90, "11": 110}, "seeded Bell mismatch")
        require(result["live_local"]["reproduced"] is True, "live Bell reproduction failed")
        return result
    finally:
        if prev_home is None:
            os.environ.pop("HORUS_HOME", None)
        else:
            os.environ["HORUS_HOME"] = prev_home


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parameterized HORUS evidence and dispatch probe.")
    parser.add_argument("--horus-root", type=Path, required=True)
    parser.add_argument("--dnalang-root", type=Path, required=True)
    parser.add_argument("--expected-horus-head", default=None)
    parser.add_argument("--expected-core-head", default=None)
    parser.add_argument("--allow-dirty-worktree", action="store_true")
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory() as d:
        report = run_probe(
            Path(d),
            args.horus_root.resolve(),
            args.dnalang_root.resolve(),
            expected_horus_head=args.expected_horus_head,
            expected_core_head=args.expected_core_head,
            allow_dirty=args.allow_dirty_worktree,
        )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(text + "\n", encoding="utf-8")
    print(text)
    if report["contradictions"]:
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
