# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression test verifying qpu_qualification works offline without NumPy (CI parity)."""

from __future__ import annotations

import math
import os
import subprocess
import sys
from pathlib import Path

import pytest

from horus.research import qpu_qualification as qq


def test_qpu_qualification_and_heavy_hex_mps_without_numpy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "numpy", None)
    assert qq._np().__name__ == "PureNumPy"

    est = qq.estimate_bluequbit_batch(
        device="cpu", num_qubits=18, shots_per_circuit=1024, circuit_count=2
    )
    assert est["billing_tier"] == "FREE_TIER"
    assert est["estimated_total_usd"] == 0.0

    # 3-qubit little-endian canary without NumPy
    canary = qq.HeavyHexMPS.from_operations(
        3, [qq.HeavyHexOp("x", (2,))]
    )
    probs = canary.evaluate_probabilities(["100", "001", "000"])
    assert math.isclose(probs["100"], 1.0, abs_tol=1e-11)
    assert math.isclose(probs["001"], 0.0, abs_tol=1e-11)

    # Non-adjacent CZ + rz phase circuit without NumPy (exercises SVD + QR + tensordot + einsum)
    ops = [
        qq.HeavyHexOp("h", (0,)),
        qq.HeavyHexOp("rz", (0,), param=0.25),
        qq.HeavyHexOp("h", (4,)),
        qq.HeavyHexOp("cz", (0, 4)),
        qq.HeavyHexOp("h", (4,)),
        qq.HeavyHexOp("sx", (2,)),
        qq.HeavyHexOp("z", (1,)),
    ]
    mps = qq.HeavyHexMPS.from_operations(5, ops)
    p5 = mps.evaluate_probabilities(["00000", "10001", "10101", "00100"])
    total_support = p5["00000"] + p5["10001"] + p5["10101"] + p5["00100"]
    assert math.isclose(total_support, 1.0, rel_tol=1e-10)
    assert math.isclose(p5["00000"], 0.25, abs_tol=1e-10)
    assert math.isclose(p5["10101"], 0.25, abs_tol=1e-10)


def test_fresh_interpreter_import_without_numpy_succeeds() -> None:
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    script = (
        "import math, sys; "
        "sys.modules['numpy'] = None; "
        "from horus.research import qpu_qualification as qq; "
        "assert qq._np().__name__ == 'PureNumPy'; "
        "mps = qq.HeavyHexMPS.from_operations(3, [qq.HeavyHexOp('h', (0,)), qq.HeavyHexOp('cz', (0, 2))]); "
        "p = mps.evaluate_probabilities(['000', '001']); "
        "assert math.isclose(p['000'], 0.5, abs_tol=1e-11) and math.isclose(p['001'], 0.5, abs_tol=1e-11)"
    )
    env = {**os.environ, "PYTHONPATH": src_dir}
    proc = subprocess.run(
        [sys.executable, "-c", script],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
