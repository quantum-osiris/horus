"""Keep pytest evidence separate from judgments about a worker's reasoning."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from horus.engines.base import EngineOutcome, EngineRunResult
from horus.quality.diagnostics import CausalFailureMechanism, diagnose_execution_row
from horus.quality.orchestrator import orchestrate_engineering_task


def _diagnose(kind, rc, collected, passed=0, baseline=5):
    return diagnose_execution_row({
        "task_id": "sub",
        "outcome": "VERIFICATION_FAILURE",
        "changed_files": ["src/calc.py"],
        "grade": {
            "passed": False,
            "baseline_returncode": baseline,
            "receipt": {
                "outcome_class": kind, "returncode": rc,
                "collected_tests": collected, "passed_tests": passed,
            },
        },
    })


class ProcedureDiagnosticsTests(TestCase):
    def test_no_tests_at_baseline_and_after_edit(self):
        mechanism, contributing, code, note = _diagnose("zero_tests_collected", 5, 0)
        self.assertEqual(mechanism, CausalFailureMechanism.INDEPENDENT_VERIFICATION_FAILURE)
        self.assertEqual(contributing, [])
        self.assertEqual(code, "DIAG-PYTEST-NO-TESTS")
        self.assertIn("baseline", note)
        self.assertIn("--collect-only", note)

    def test_tests_disappear_only_after_edit(self):
        _, _, code, note = _diagnose("zero_tests_collected", 5, 0, baseline=0)
        self.assertEqual(code, "DIAG-PYTEST-NO-TESTS")
        self.assertNotIn("baseline", note)

    def test_skipped_only_is_distinct_from_empty(self):
        _, _, code, note = _diagnose("zero_tests_collected", 0, 3, baseline=0)
        self.assertEqual(code, "DIAG-PYTEST-NO-PASSES")
        self.assertIn("skip", note)

    def test_collection_traceback_is_not_proof_of_bad_edit(self):
        _, _, code, _ = diagnose_execution_row({
            "work_orders": [{"defects": [{"observed": "NameError importing conftest.py"}]}],
            "grade": {"receipt": {"outcome_class": "collection_error", "returncode": 2}},
        })
        self.assertEqual(code, "DIAG-PYTEST-COLLECTION")

    def test_unusable_counts_do_not_imply_an_empty_suite(self):
        for count in (None, "0", -1):
            with self.subTest(count=count):
                _, _, code, _ = _diagnose("zero_tests_collected", 5, count)
                self.assertFalse(code.startswith("DIAG-PYTEST-"))

    def test_collection_and_usage_errors(self):
        for kind, rc, expected in (
            ("collection_error", 2, "DIAG-PYTEST-COLLECTION"),
            ("command_nonzero_error", 4, "DIAG-PYTEST-USAGE"),
        ):
            with self.subTest(kind=kind):
                mechanism, contributing, code, _ = _diagnose(kind, rc, 0, baseline=rc)
                self.assertEqual(mechanism, CausalFailureMechanism.INDEPENDENT_VERIFICATION_FAILURE)
                self.assertEqual(contributing, [])
                self.assertEqual(code, expected)

    def test_failed_assertion_and_missing_required_test_are_not_empty_suites(self):
        for kind, rc, passed in (("test_failed", 1, 0), ("zero_tests_collected", 0, 1)):
            with self.subTest(kind=kind):
                _, _, code, _ = _diagnose(kind, rc, 1, passed, baseline=0)
                self.assertFalse(code.startswith("DIAG-PYTEST-"))

    def test_worker_text_cannot_report_a_collection_gap(self):
        _, _, code, _ = diagnose_execution_row({
            "error": "zero_tests_collected, exit 5, no tests ran",
            "outcome": "VERIFICATION_FAILURE",
        })
        self.assertFalse(code.startswith("DIAG-PYTEST-"))

    def test_procedure_reports_gap_and_does_not_issue_acceptance(self):
        # Supply runner output only. HORUS still computes the receipt, work order and verdict.
        empty = (5, "collected 0 items\nno tests ran", "", {"sandbox_mode": "fixture"})
        worker = Mock()

        def repair(spec):
            (spec.workspace / "calc.py").write_text("def sub(a, b):\n    return a - b\n")
            return EngineRunResult("native_horus", "fixture", EngineOutcome.CANDIDATE_READY,
                                   changed_files=["calc.py"])

        worker.execute.side_effect = repair
        with (
            TemporaryDirectory() as tmp,
            patch("horus.quality.procedures.run_in_os_sandbox", return_value=empty),
            patch("horus.verifier.run_in_os_sandbox", return_value=empty),
            patch("horus.quality.orchestrator.discover_all_engines",
                  return_value=[{"engine_id": "native_horus", "available": True}]),
        ):
            root = Path(tmp)
            (root / "calc.py").write_text("def sub(a, b):\n    return a + b\n")
            result = orchestrate_engineering_task(
                workspace=root, task_id="sub", objective="Fix subtraction in calc.py",
                preferred_engine="native_horus", preferred_model="fixture", policy="single",
                engine_factory=lambda _: worker, max_revisions=1, audit_model="",
            )

        self.assertEqual(result["outcome"], "VERIFICATION_FAILURE")
        self.assertFalse(result["accepted"])
        self.assertIsNone(result["acceptance_receipt_id"])
        self.assertIsNone(result["acceptance_receipt"])
        failure = result["dispatcher_state"]["prior_failures"][-1]
        self.assertEqual(failure["code"], "DIAG-PYTEST-NO-TESTS")
        self.assertEqual(result["verification_note"], failure["summary"])
        self.assertIn("protected", result["verification_note"])
        self.assertIn("--accept-with", result["verification_note"])
