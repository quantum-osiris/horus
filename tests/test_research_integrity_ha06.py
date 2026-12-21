# SPDX-License-Identifier: Apache-2.0
"""Offline adapter conformance tests. All observations are synthetic."""
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from horus.research import experiments as ex
from horus.research.toolchain import Toolchain


class ResearchIntegrityTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"HORUS_HOME": tmp}))
        self.circuit = Path(tmp) / "bell.dna"
        self.circuit.write_text("fixture", encoding="utf-8")
        self.tc = Toolchain(True, dnalang_version="0.4", dnalang_revision="rev-a",
                            simulator="fixture-a", python_version="3.12")
        self.qasm = "OPENQASM 3.0;\nqubit[2] q;\nbit[2] c;\nc[0] = measure q[0];\n"
        self.raw = '{"00":489,"11":511}'
        self.inputs = []
        self.edit = False
        self.enterContext(patch.object(ex, "run_dnalang", self.adapter))

    def adapter(self, tc, command, path, options=None):
        self.inputs.append(path.read_bytes())
        if self.edit and command == "qasm":
            self.circuit.write_bytes(b"external edit")
        return 0, self.qasm if command == "qasm" else self.raw, "", "fixture"

    def simulate(self):
        return ex.simulate(self.circuit, shots=1000, seed=7, toolchain=self.tc)

    def test_controls(self):
        first = self.simulate()
        self.assertEqual(first["status"], "completed")
        self.assertEqual(first["results"]["total_shots"], 1000)
        self.assertFalse(first["execution_environment"]["hardware"])
        self.assertTrue(ex.rerun(first["experiment_id"], toolchain=self.tc)["reproduced"])

    def test_invalid_histograms_are_preserved_as_failures(self):
        for raw in ('{"00":489,"11":510}', '{"00":1001,"11":-1}', '{}',
                    '{"00":true,"11":999}', '{"00":489.9,"11":511}',
                    '{"00":2,"00":489,"11":511}', '{"00":489,"1X":511}',
                    '{"0":489,"11":511}', '{"0":1000}', '{"00":"1000"}',
                    '{"00":null}', '{"00":NaN}', '[]', 'bad-json'):
            with self.subTest(raw=raw):
                self.raw = raw
                result = self.simulate()
                saved = ex.load_experiment(result["experiment_id"])
                self.assertEqual(saved["status"], "failed")
                self.assertIsNone(saved["results"])
                self.assertTrue(saved["error"])

    def test_missing_or_ambiguous_classical_register(self):
        for declarations in ("", "bit[0] c;", "bit[2] c;\nbit[2] other;"):
            with self.subTest(declarations=declarations):
                self.qasm = "OPENQASM 3.0;\n" + declarations
                self.assertEqual(self.simulate()["status"], "failed")

    def test_matching_counts_cannot_hide_changes(self):
        first = self.simulate()["experiment_id"]
        for change in ({"dnalang_revision": "rev-b"}, {"simulator": "fixture-b"},
                       {"python_version": "3.13"}, {"dnalang_version": "0.5"}):
            with self.subTest(change=change):
                again = ex.rerun(first, toolchain=replace(self.tc, **change))
                self.assertFalse(again["reproduced"])
        self.qasm += "// different output\n"
        self.assertFalse(ex.rerun(first, toolchain=self.tc)["reproduced"])

    def test_legacy_counts_with_invalid_types_do_not_match(self):
        self.raw = '{"00":1,"11":999}'
        first = self.simulate()
        path = Path(first["path"])
        old = json.loads(path.read_text(encoding="utf-8"))
        old["results"]["counts"]["00"] = True
        path.write_text(json.dumps(old), encoding="utf-8")
        self.assertFalse(ex.rerun(first["experiment_id"], toolchain=self.tc)["reproduced"])

    def test_compile_and_run_share_the_source_snapshot(self):
        self.edit = True
        first = self.simulate()
        self.assertEqual(first["status"], "completed")
        self.assertEqual(self.inputs, [b"fixture", b"fixture"])
        self.assertEqual(self.circuit.read_bytes(), b"external edit")
        self.assertFalse(ex.rerun(first["experiment_id"], toolchain=self.tc)["reproduced"])
