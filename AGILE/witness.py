"""Opt-in product characterization. Run inside an inspected HORUS checkout only.

These assertions describe target behavior. A red case at the baseline is evidence of
an open story. None of these functions runs a worker or touches a live database.
"""
import sqlite3
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if not (ROOT / "src/horus/db.py").is_file():
    sys.exit("BLOCKED install AGILE in the intended HORUS checkout first")
sys.path.insert(0, str(ROOT / "src"))
from horus.db import SCHEMA_SQL
from horus.projects.service import enqueue_operator_task
from horus.quality.service import bind_task_requirements, get_task_requirements, update_requirement_status


class ProductCases(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA_SQL)
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("""INSERT INTO managed_projects(project_id,slug,repo_path,status,created_at,updated_at)
            VALUES ('p','horus','/fixture/only','active','t0','t0')""")

    def submit(self, text="repair", **kwargs):
        return enqueue_operator_task(self.db, "p", title="fixture", objective=text,
                                     write_targets=["example.py"], **kwargs)

    def seed(self, key="story-1"):
        tid = self.submit(dedup_key=key)["task_id"]
        bind_task_requirements(self.db, tid, [{"id":"R1", "behavior":"old"}])
        update_requirement_status(self.db, tid, "R1", "verified", evidence_receipt_id="synthetic-A")
        return tid

    def test_HA01_identical_requirement_keeps_link(self):
        tid = self.seed()
        row = bind_task_requirements(self.db, tid, [{"id":"R1", "behavior":"old"}])[0]
        self.assertEqual((row["status"], row["evidence_receipt_id"]), ("verified", "synthetic-A"))

    def test_HA01_changed_requirement_cannot_inherit_verification(self):
        for edit in (dict(behavior="changed"), dict(behavior="old", mandatory=False)):
            with self.subTest(edit=edit):
                tid = self.seed(str(edit))
                conflict = False
                try:
                    result = bind_task_requirements(self.db, tid, [{"id":"R1", **edit}])
                    conflict = isinstance(result, dict) and result.get("conflict") is True
                except ValueError:
                    conflict = True
                row = get_task_requirements(self.db, tid)[0]
                old = (row["behavior"], row["mandatory"]) == ("old", True)
                if conflict:
                    self.assertTrue(old)
                    self.assertEqual((row["status"], row["evidence_receipt_id"]), ("verified", "synthetic-A"))
                else:
                    self.assertEqual((row["behavior"], row["mandatory"]),
                                     (edit["behavior"], edit.get("mandatory", True)))
                    self.assertEqual((row["status"], row["evidence_receipt_id"]), ("pending", None))

    def test_HA02_missing_intent_key_cannot_queue_duplicate_work(self):
        try:
            self.submit()
            self.submit()
        except ValueError:
            pass  # Rejecting unbound requests is also acceptable.
        n = self.db.execute("SELECT count(*) FROM scheduled_tasks").fetchone()[0]
        self.assertLessEqual(n, 1, "require an intent key or deduplicate transport retries")

    def test_HA02_identical_key_and_payload_reuse_one_row(self):
        first = self.submit(dedup_key="k")
        again = self.submit(dedup_key="k")
        self.assertEqual(first["task_id"], again["task_id"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM scheduled_tasks").fetchone()[0], 1)

    def test_HA02_same_key_changed_payload_must_conflict(self):
        self.submit("original", dedup_key="k")
        try:
            result = self.submit("new objective", dedup_key="k")
        except ValueError:
            pass
        else:
            self.assertIs(result.get("conflict"), True, "silently returning the original task masks a changed intent")
        self.assertEqual([r[0] for r in self.db.execute("SELECT objective FROM scheduled_tasks")], ["original"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
