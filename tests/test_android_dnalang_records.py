# SPDX-License-Identifier: Apache-2.0
"""Records written by the Android workbench (Kotlin) read with HORUS's own checker."""

import hashlib
import json
import os
import re
import shutil
from pathlib import Path

import pytest

from horus.research import evidence, experiments, local_sim

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = Path(__file__).parent / "fixtures" / "android_records"
IDEAL, RERUN, NOISY, QASM, ANGLES = (f"exp_20261227040000_{n:06}" for n in range(1, 6))


@pytest.fixture
def records(tmp_path, monkeypatch):
    """The checked-in samples, or fresh ones when the Android CI job names a folder the Kotlin tests just wrote."""
    source = Path(os.environ.get("HORUS_ANDROID_RECORDS") or SAMPLES)
    monkeypatch.setenv("HORUS_HOME", str(tmp_path))
    shutil.copytree(source, tmp_path / "experiments")
    return tmp_path / "experiments"


def test_python_accepts_the_phones_records_and_repeats_its_counts(records):
    for exp_id in (IDEAL, RERUN, QASM, ANGLES):
        m = experiments.load_experiment(exp_id)
        assert (m["status"], m["execution_tier"], m["execution_environment"]["hardware"]) == ("completed", "IDEAL SIM", False)
        _, width, ops = evidence.read_operations(m["artifacts"]["openqasm3"])
        assert local_sim.run(ops, width, m["shots"], m["seed"]) == m["results"]["counts"]
    assert experiments.load_experiment(IDEAL)["results"]["counts"] == {"00": 537, "11": 463}
    assert experiments.load_experiment(RERUN)["replay_status"] == "REPRODUCED"
    assert "not quantum hardware" in experiments.export_markdown(IDEAL).read_text()


def test_a_noisy_record_is_labelled_and_bound_to_its_noise(records):
    m = experiments.load_experiment(NOISY)
    assert m["execution_tier"] == "NOISY SIM"
    assert m["execution_environment"]["noise"]["two_qubit"] == "0.01"
    assert experiments.compare(IDEAL, NOISY)["comparison"] == "NEW_COMPARISON"


@pytest.mark.parametrize("tier", ["IDEAL SIM", "HARDWARE", None])
def test_a_noisy_record_cannot_pass_as_anything_else(records, tier):
    path = records / f"{NOISY}.json"
    m = json.loads(path.read_text())
    if tier is None:
        del m["execution_tier"]
    else:
        m["execution_tier"] = tier
    m["receipt_sha256"] = evidence.receipt(m)
    path.write_text(json.dumps(m))
    with pytest.raises(experiments.ExperimentError, match="simulation label"):
        experiments.load_experiment(NOISY)


def test_the_source_pin_in_the_app_names_the_code_in_this_tree():
    folder = ROOT / "android/dnalang-adapter/src/main/kotlin/org/horus/dnalang"
    files = [p for p in folder.glob("*.kt") if p.name != "SourcePin.kt"]
    assert len(files) >= 20
    pin = re.search(r'SHA256 = "([0-9a-f]{64})"', (folder / "SourcePin.kt").read_text())[1]
    assert pin == evidence.digest({p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files})
