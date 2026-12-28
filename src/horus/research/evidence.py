# SPDX-License-Identifier: Apache-2.0
"""Validate the flat dnalang circuit profile and bind local replay evidence."""

from __future__ import annotations

import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
from typing import Any

from horus.engine.bridge_receipts import jcs_dumps

_SHA = re.compile(r"[0-9a-f]{64}")
_MEASURE = re.compile(r"c\[([0-9]+)\] = measure q\[([0-9]+)\];")
_DELAY = re.compile(r"delay\[([0-9]+(?:\.[0-9]+)?)ns\] q\[([0-9]+)\];")
_GATE = re.compile(
    r"([a-z]+)(?:\((-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)\))? (q\[[0-9]+\](?:, q\[[0-9]+\])*);"
)
_ONE = {"x", "y", "z", "h", "s", "t", "sx", "rx", "ry", "rz"}
_TWO = {"cx", "cz", "swap", "rzz"}


def digest(value: Any) -> str:
    return hashlib.sha256(jcs_dumps(value)).hexdigest()


def _unique(items):
    obj = dict(items)
    if len(obj) != len(items):
        raise ValueError("duplicate JSON key")
    return obj


def _invalid_number(_value):
    raise ValueError("non-finite JSON number")


def decode(text: str) -> dict:
    obj = json.loads(text, object_pairs_hook=_unique, parse_constant=_invalid_number)
    if type(obj) is not dict:
        raise ValueError("expected a JSON object")
    return obj


def validate_counts(counts: dict, width: int, shots: int) -> None:
    if type(counts) is not dict or not counts:
        raise ValueError("empty or invalid histogram")
    for bits, count in counts.items():
        if len(bits) != width or not set(bits) <= {"0", "1"}:
            raise ValueError(f"expected outcomes of exactly {width} binary digits")
        if type(count) is not int or count < 0:
            raise ValueError("counts must be nonnegative integers")
    if sum(counts.values()) != shots:
        raise ValueError("counts do not sum to requested shots")


def compiler_pin(source: str) -> dict:
    """Pin HEAD and actual working package including staged, unstaged and untracked code.

    Installed wheels can have no Git metadata. Their exact package bytes are
    still pinned. Do not traverse the enclosing virtual environment or home.
    """
    root = Path(source)
    package = root / "dnalang"
    if not source or not (package / "__init__.py").is_file() or package.is_symlink():
        raise ValueError("cannot identify compiler package")
    head = None
    if (root / ".git").exists():
        head = subprocess.check_output(
            ["git", "-C", str(root), "rev-parse", "--verify", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
        ).strip()
        if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", head):
            raise ValueError("unknown compiler revision")
    files = {}
    # Fail on unreadable directories rather than silently omit a subtree.
    pending = [package]
    while pending:
        for path in pending.pop().iterdir():
            if path.name == "__pycache__":
                continue
            if path.is_symlink():
                raise ValueError("symlink in compiler package")
            if path.is_dir():
                pending.append(path)
            elif path.is_file():
                with path.open("rb") as stream:
                    files[path.relative_to(root).as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
            else:
                raise ValueError("irregular compiler package entry")
    return {"git_head": head, "working_tree_sha256": digest(files)}


def _seconds(ns: str) -> str:
    """Exact decimal shift to dnalang's canonical duration in seconds."""
    whole, _, frac = ns.partition(".")
    text = whole.zfill(10)
    left = text[:-9].lstrip("0") or "0"
    right = (text[-9:] + frac).rstrip("0")
    return left + ("." + right if right else "")


def read_operations(qasm: str) -> tuple[int, int, list[list]]:
    """Read the flat QASM into (qubits, classical bits, Circuit.canonical() rows).

    Width is the classical register size, which may differ from the qubit
    span. A future lowering dialect needs its own checked reader.
    """
    lines = [s.strip() for s in qasm.splitlines() if s.strip()]
    if len(lines) < 5 or lines[:2] != ["OPENQASM 3.0;", 'include "stdgates.inc";']:
        raise ValueError("missing flat OpenQASM header")
    qreg = re.fullmatch(r"qubit\[([1-9][0-9]*)\] q;", lines[2])
    creg = re.fullmatch(r"bit\[([1-9][0-9]*)\] c;", lines[3])
    if not qreg or not creg:
        raise ValueError("missing q or c register declaration")
    n, width = int(qreg[1]), int(creg[1])
    ops: list[list] = []
    assigned = set()
    for line in lines[4:]:
        params, duration, cbit = [], None, None
        if m := _MEASURE.fullmatch(line):
            name, wires, cbit = "measure", [int(m[2])], int(m[1])
            if cbit >= width or cbit in assigned:
                raise ValueError("invalid or duplicate classical destination")
            assigned.add(cbit)
        elif m := _DELAY.fullmatch(line):
            name, wires, duration = "delay", [int(m[2])], _seconds(m[1])
        elif m := _GATE.fullmatch(line):
            name = m[1]
            wires = [int(q) for q in re.findall(r"q\[([0-9]+)\]", m[3])]
            if name != "barrier" and not (
                (name in _ONE and len(wires) == 1) or (name in _TWO and len(wires) == 2)
            ):
                raise ValueError("unknown or malformed gate")
            if (m[2] is not None) != (name in {"rx", "ry", "rz", "rzz"}):
                raise ValueError("invalid gate parameter count")
            if m[2] is not None:
                angle = float(m[2])
                if not math.isfinite(angle):
                    raise ValueError("invalid rotation")
                params = [round(angle, 12)]
        else:
            raise ValueError("unsupported QASM statement")
        if max(wires) >= n or len(set(wires)) != len(wires):
            raise ValueError("invalid qubit binding")
        ops.append([name, wires, params, duration, cbit])
    if len(assigned) != width:
        raise ValueError("incomplete measurement map")
    return n, width, ops


def circuit_profile(qasm: str, info: dict) -> dict:
    """Rebuild Circuit.canonical() from the flat QASM and compare native CLI ir."""
    n, width, ops = read_operations(qasm)
    mapping = [[wires[0], cbit] for name, wires, _, _, cbit in ops if name == "measure"]
    schedule = [[index, name, wires, duration] for index, (name, wires, _, duration, _) in enumerate(ops)
                if name in ("delay", "barrier")]
    # This serialization is the compiler's native digest, separate from JCS.
    ir_sha = hashlib.sha256(json.dumps(ops, separators=(",", ":")).encode()).hexdigest()
    expected = {"n_qubits": n, "ops": len(ops), "sha256": ir_sha}
    if (
        type(info) is not dict
        or type(info.get("n_qubits")) is not int
        or type(info.get("ops")) is not int
        or info != expected
    ):
        raise ValueError("compiler IR does not match emitted OpenQASM")
    return {
        "ir": expected,
        "num_bits": width,
        "measurement_map": mapping,
        "schedule": schedule,
        "schedule_unit": "seconds",
        "timing_model": "ideal_idle",
    }


def identity(m: dict) -> str:
    """All fields that must match for a replay, excluding location of input and run ID."""
    prov = m["dataset_provenance"]
    return digest(
        {
            "schema": "horus.local-replay.v1",
            "source": prov["circuit_sha256"],
            "qasm": prov["openqasm3_sha256"],
            "profile": prov["circuit_profile"],
            "compiler": prov["compiler_pin"],
            "versions": m["versions"],
            "execution_mode": m["execution_mode"],
            "backend": m["execution_environment"],
            "shots": m["shots"],
            "seed": m["seed"],
        }
    )


def validate_record(m: dict) -> None:
    """Recheck persisted evidence before using a completed parent after restart."""
    prov = m["dataset_provenance"]
    pin = prov["compiler_pin"]
    if not all(
        _SHA.fullmatch(d)
        for d in (prov["circuit_sha256"], pin["working_tree_sha256"], m["artifacts"]["counts_output_sha256"])
    ):
        raise ValueError("invalid evidence digest")
    if pin["git_head"] is not None and not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", pin["git_head"]):
        raise ValueError("invalid compiler revision")
    env = m["execution_environment"]
    if (
        m["execution_mode"] != "CLASSICAL_SIMULATION"
        or env["hardware"] is not False
        or env["kind"] != "local_simulation"
        or not env["simulator"]
    ):
        raise ValueError("invalid local execution class")
    # Only records from the Android workbench state a tier or a noise model so far.
    if m.get("execution_tier", "IDEAL SIM") != ("NOISY SIM" if env.get("noise") is not None else "IDEAL SIM"):
        raise ValueError("simulation label does not match the noise model")
    qasm = m["artifacts"]["openqasm3"]
    if hashlib.sha256(qasm.encode()).hexdigest() != prov["openqasm3_sha256"]:
        raise ValueError("stored QASM digest mismatch")
    profile = prov["circuit_profile"]
    if circuit_profile(qasm, profile["ir"]) != profile:
        raise ValueError("stored circuit profile mismatch")
    if m["execution_identity_sha256"] != identity(m):
        raise ValueError("stored execution identity mismatch")
    inputs = m["independent_variables"]
    if (
        any(type(m[k]) is not int or type(inputs[k]) is not int or m[k] != inputs[k] for k in ("shots", "seed"))
        or type(m["randomization"]["seed"]) is not int
        or m["randomization"]["seed"] != m["seed"]
        or inputs["circuit"] != prov["circuit"]
        or not 0 <= m["seed"] < 2**53
        or m["shots"] < 1
    ):
        raise ValueError("inconsistent run settings")
    counts = m["results"]["counts"]
    validate_counts(counts, profile["num_bits"], m["shots"])
    total = m["results"]["total_shots"]
    if type(total) is not int or total != m["shots"] or digest(counts) != m["results"]["counts_sha256"]:
        raise ValueError("stored count digest or shot total mismatch")


def receipt(m: dict) -> str:
    """Integrity check for an immutable local record, not provider authentication.

    Derived probabilities are recomputed at read time. Exclude them here so
    every JCS number in the receipt is an exact safe integer.
    """
    body = {k: v for k, v in m.items() if k not in ("path", "receipt_sha256")}
    if body.get("results") is not None:
        body["results"] = {k: v for k, v in body["results"].items() if k != "probabilities"}
    return digest(body)


def replay_status(child: dict, parent: dict) -> str:
    if parent["status"] != "completed":
        return "PARENT_UNVERIFIED"
    if parent["execution_identity_sha256"] != child["execution_identity_sha256"]:
        return "NEW_COMPARISON"
    if parent["results"]["counts"] != child["results"]["counts"]:
        return "COUNTS_DIFFER"
    return "REPRODUCED"
