# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Regression coverage for Studio imports, redrafts and the installed capture entry point."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from horus import capture


NODE = shutil.which("node")
DNA = importlib.util.find_spec("dnalang") is not None
VERSIONED = b"""/* imported circuit */
lang dna 0.5;
organism Bell {
  gene pair() on a, b { helix a; bond a, b; cleave b -> cb; cleave a -> ca; }
  genome { pair() @ [0, 1]; }
}
"""


def cli(folder, *args, source=b"", status=0, no_node=False):
    env = dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, sys.path)))
    if no_node:
        env["PATH"] = str(folder)
    result = subprocess.run(
        [sys.executable, "-P", "-B", "-m", "horus.capture", *args],
        cwd=folder, env=env, input=source, capture_output=True, timeout=25, check=False,
    )
    assert result.returncode == status, result.stderr
    assert b"Traceback" not in result.stderr
    return result.stdout


@pytest.mark.parametrize(("name", "body"), [
    ("study.md", b"# Bell pair\r\n\r\nRecord assumptions.\r\n"),
    ("analysis.py", b'from pathlib import Path\nPath("ran").touch()\n'),
    ("custom.qasm", b"OPENQASM 3.0;\r\nqubit[1] q;\r\nx q[0];\r\n"),
    ("example.dna", VERSIONED),
])
def test_native_studio_import_is_inert_lossless_and_needs_no_node(tmp_path, name, body):
    (tmp_path / name).write_bytes(body)
    project = json.loads(cli(tmp_path, name, no_node=True))
    assert project["schema"] == "horus.studio/1"
    assert project["active"] == name
    assert project["files"] == {name: body.decode()} and project["source"] == body.decode()
    assert not project["messages"] and not (tmp_path / "ran").exists()


@pytest.mark.parametrize("metadata", [
    {"reference": None},
    {"reference": {"original": "z" * 64, "forSource": "0" * 64, "distribution": []}},
    {"reference": {"original": "a" * 64, "forSource": "x", "distribution": {}}},
    {"reference": {"original": "a" * 64, "forSource": "0" * 64, "distribution": "untyped"}},
    {"extra": 1e25},
])
def test_rejects_metadata_that_cannot_roundtrip_through_studio(tmp_path, metadata):
    circuit = tmp_path / "study.dna"
    circuit.write_bytes(VERSIONED)
    project = json.loads(cli(tmp_path, circuit))
    path = tmp_path / "study.horus.json"
    path.write_text(json.dumps({**project, **metadata}), encoding="utf-8")
    assert not cli(tmp_path, path, "--inspect", status=1)


@pytest.mark.skipif(not NODE, reason="requires local Node")
@pytest.mark.parametrize("body", [
    VERSIONED,
    VERSIONED.replace(b"0.5", b"9.9"),
    b"organism Bell { genome { } }",
])
def test_pasted_dna_never_becomes_a_generated_bell_template(tmp_path, body):
    project = json.loads(cli(tmp_path, "-", "--target", "circuit", source=body))
    assert project["active"].endswith(".dna")
    assert project["files"][project["active"]].encode() == body


@pytest.mark.skipif(not NODE, reason="requires local Node")
def test_redraft_drops_old_evidence_only_when_the_active_artifact_changes(tmp_path):
    project = json.loads(cli(tmp_path, "-", "--target", "circuit", source=b"Bell pair XX"))
    project["results"] = {"verified": True}
    project["reference"] = {"original": "a" * 64, "forSource": "0" * 64, "distribution": {}}
    path = tmp_path / "study.horus.json"
    path.write_text(json.dumps(project), encoding="utf-8")
    assert json.loads(cli(tmp_path, path, "--target", "circuit")) == project
    changed = json.loads(cli(tmp_path, path, "--target", "research"))
    assert changed["active"].endswith(".md")
    assert "results" not in changed and "reference" not in changed
    assert changed["id"] == project["id"] and changed["source"] == project["source"]
    assert changed["files"][project["active"]] == project["files"][project["active"]]
    assert changed["messages"][:-1] == project["messages"]


@pytest.mark.skipif(not (NODE and DNA), reason="requires local Node and dnalang-core")
def test_capture_cli_matches_local_dnalang_without_simulating(tmp_path):
    circuit = tmp_path / "reversed.dna"
    circuit.write_bytes(VERSIONED)
    expected = subprocess.run(
        [sys.executable, "-P", "-B", "-m", "dnalang.cli", "qasm", str(circuit)],
        cwd=tmp_path, timeout=25, check=True, capture_output=True,
    ).stdout
    project = tmp_path / "study.horus.json"
    cli(tmp_path, "-", "--out", project, source=VERSIONED)
    assert cli(tmp_path, project, "--qasm") == expected
    report = json.loads(cli(tmp_path, project, "--check"))
    assert report["dialect"] == "0.5"
    assert report["source_sha256"] == hashlib.sha256(VERSIONED).hexdigest()
    assert report["qasm_sha256"] == hashlib.sha256(expected).hexdigest()
    assert report["measurement_map"] == [{"qubit": 1, "bit": 0}, {"qubit": 0, "bit": 1}]
    assert report["hardware"] is False and report["simulated"] is False
    cli(tmp_path, "-", "--check", source=VERSIONED.replace(b"0.5", b"9.9"), status=1)
