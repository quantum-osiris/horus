# SPDX-License-Identifier: Apache-2.0
import json
import unittest
from dataclasses import FrozenInstanceError

from horus.quality.team_plan import compile_plan


class TestPlan(unittest.TestCase):
    def setUp(self):
        self.args = dict(
            parent_id="mission1", baseline="a"*64, planner="pi", reviewer="vibe",
            eligible_writers={"opencode", "aider"}, required_checks={"bits", "counts"},
            exact_writes={"src/bit_order.py", "src/histogram.py"},
            protected={"tests/", "src/report.py"},
        )
        self.a = dict(id="bits", objective="Correct output bit order", engine="opencode",
                      files=["src/bit_order.py"], after=[], checks=["bits"])
        self.b = dict(id="counts", objective="Sum shots", engine="aider",
                      files=["src/histogram.py"], after=["bits"], checks=["counts"])
        self.body = dict(parent_id="mission1", baseline="a"*64, parts=[self.a, self.b])

    def compile(self):
        return compile_plan(json.dumps(self.body).encode(), **self.args)

    def reject(self):
        with self.assertRaises(ValueError):
            self.compile()

    def test_relay(self):
        plan = self.compile()
        self.assertEqual(plan.layers, (("bits",), ("counts",)))
        self.assertEqual((plan.planner, *[p.engine for p in plan.parts], plan.reviewer),
                         ("pi", "opencode", "aider", "vibe"))
        with self.assertRaises(FrozenInstanceError):
            plan.parts[0].engine = "vibe"

    def test_independent(self):
        self.b["after"] = []
        self.assertEqual(self.compile().layers, (("bits", "counts"),))

    def test_stable_digest(self):
        before = self.compile().digest
        self.assertEqual(len(before), 64)
        self.body["parts"].reverse()
        self.assertEqual(self.compile().digest, before)
        self.a["objective"] = "Second proposal"
        self.assertNotEqual(self.compile().digest, before)

    def test_wrong_parent(self):
        self.body["parent_id"] = "different"
        self.reject()

    def test_stale_baseline(self):
        self.body["baseline"] = "b"*64
        self.reject()

    def test_no_model_acceptance(self):
        self.a["verdict"] = "VERIFIED_SUCCESS"
        self.reject()

    def test_no_approval(self):
        self.body["approval"] = True
        self.reject()

    def test_unknown_dependency(self):
        self.b["after"] = ["missing"]
        self.reject()

    def test_cycle(self):
        self.a["after"] = ["counts"]
        self.reject()

    def test_duplicate_node(self):
        self.b["id"] = "bits"
        self.reject()

    def test_overlapping_writes(self):
        self.b["files"] = self.a["files"]
        self.reject()

    def test_case_alias(self):
        self.b["files"] = ["src/BIT_ORDER.py"]
        self.args["exact_writes"].add(self.b["files"][0])
        self.reject()

    def test_invalid_paths(self):
        for bad in ("", "tests/changed.py", ".git/HEAD", ".env", "../x", "./file",
                    "/tmp/x", "c:\\temp", "src//x", "src/report.py", "pyproject.toml"):
            with self.subTest(bad=bad):
                self.a["files"] = [bad]
                self.args["exact_writes"].add(bad)
                self.reject()

    def test_ungranted(self):
        self.a["files"] = ["src/other.py"]
        self.reject()

    def test_review_conflict(self):
        self.args["reviewer"] = "aider"
        self.reject()

    def test_unknown_engine(self):
        self.args["eligible_writers"].add("nemo")
        self.a["engine"] = "nemo"
        self.reject()

    def test_not_qualified(self):
        self.args["eligible_writers"].remove("aider")
        self.reject()

    def test_missing_coverage(self):
        self.a["checks"] = ["counts"]
        self.reject()

    def test_unapproved_check(self):
        self.a["checks"] = ["different"]
        self.reject()

    def test_over_budget(self):
        self.args["max_parts"] = 1
        self.reject()

    def test_invalid_wire_format(self):
        for bad in (b'{"a":1,"a":2}', b'[]', b'\xff', b'{'*66000, b'{"a":NaN}', b'null'):
            with self.subTest(prefix=bad[:12]), self.assertRaises(ValueError):
                compile_plan(bad, **self.args)


if __name__ == "__main__":
    unittest.main()
