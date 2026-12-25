"""Offline planning tests. Synthetic rows never count as product or personnel evidence."""
import ast
import json
from pathlib import Path
import shutil
import sqlite3
import sys
import tempfile
import unittest

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))
import plan


class Planning(unittest.TestCase):
    def setUp(self):
        self.cards, self.lock = plan.load()
        self.first = self.cards["HA-01"]
        self.spec = plan.decode((BASE/"Backlog/roadmap.json").read_bytes())
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_graph(self):
        seen = set()
        for key, c in self.cards.items():
            self.assertTrue(set(c["depends"]) <= seen)
            seen.add(key)
            self.assertEqual(plan.brief(c)["authority"], "NONE")

    def test_roadmap_table_matches(self):
        body = (BASE/"HORUS_AGILE_PLAN.md").read_text(encoding="utf-8")
        entries = [s for s in body.splitlines() if s.startswith("| HA-")]
        expected = []
        for key,c in self.cards.items():
            deps = ", ".join(x[3:] for x in c["depends"]) or "None"
            expected.append(f"| {key} · {c['priority']} | {c['sprint']} | {c['title']} | "
                            f"{c['owner']} · {chr(96)}{c['repo']}{chr(96)} | {deps} |")
        self.assertEqual(entries, expected)

    def test_dna_exhaustive(self):
        flags = ["conflict", "unobserved", "active", "hold", "waiting", "failed", "review_due", "evidence"]
        actions = ["RECONCILE", "INSPECT", "RESUME", "HOLD", "WAIT", "REPAIR", "REVIEW", "RECORDED"]
        for mask in range(256):
            values = {k:bool(mask & 1 << n) for n, k in enumerate(flags)}
            want = next((a for k, a in zip(flags, actions) if values[k]), "PROPOSE")
            self.assertEqual(plan.advise(self.lock, values), want)
        for bad in [{"active":1}, {"evidence":"false"}, {"approved":True}]:
            with self.assertRaises(ValueError):
                plan.advise(self.lock, bad)

    def test_prose_cannot_grant_authority(self):
        for k, value in (("approved", True), ("status", "completed"), ("grant", "anything"),
                         ("sprint", True), ("repo", "other"), ("depends", ["HA-01"]),
                         ("depends", ["HA-99"]), ("depends", ["HA-05"]), ("requirements", [])):
            doc = json.loads(json.dumps(self.spec))
            doc["stories"][0][k] = value
            with self.subTest(k=k), self.assertRaises(ValueError):
                plan.check(doc)

    def test_bad_scope(self):
        for path in ("../", "a/../x", "/a", "*", "", ".git/config", ".env", "a//b", "c:\\x"):
            self.spec["stories"][0]["scope"] = [path]
            with self.subTest(path=path), self.assertRaises(ValueError):
                plan.check(self.spec)

    def test_bad_json(self):
        for data in (b'{"a":1,"a":2}', b'NaN', b'Infinity', b'0.25'):
            with self.assertRaises(ValueError):
                plan.decode(data)

    def test_card_identity(self):
        c = dict(reversed(list(self.first.items())))
        self.assertEqual(plan.story_key(c), plan.story_key(self.first))
        c["outcome"] += " changed"
        self.assertNotEqual(plan.story_key(c), plan.story_key(self.first))

    def test_stale_lock_or_source(self):
        for f in ("triage.dna", "triage.lock.json"):
            tmp = self.tmp / (f + "-copy")
            tmp.mkdir()
            shutil.copytree(BASE/"Backlog",tmp/"Backlog")
            for artifact in ("triage.dna","triage.lock.json"):
                shutil.copy(BASE / artifact, tmp / artifact)
            with (tmp/f).open("ab") as h:
                h.write(b" ")
            with self.assertRaises(ValueError):
                plan.load(tmp)

    def test_missing_snapshot_never_creates_a_db(self):
        path = self.tmp/"gone.db"
        with self.assertRaises(OSError):
            plan.inspect(self.cards, self.lock, path)
        self.assertFalse(path.exists())
        self.assertEqual(plan.report(self.cards,self.lock)["rows"]["HA-01"]["signal"], "INSPECT")

    def test_untrusted_layout(self):
        p = self.tmp/"other.db"
        db = sqlite3.connect(p)
        db.execute("CREATE TABLE unrelated(x)")
        db.close()
        with self.assertRaises(ValueError):
            plan.inspect(self.cards,self.lock,p)
        Path(str(p)+"-wal").touch()
        with self.assertRaisesRegex(ValueError, "sidecars"):
            plan.inspect(self.cards,self.lock,p)

    def test_duplicate_card(self):
        self.spec["stories"].append(self.spec["stories"][0])
        with self.assertRaises(ValueError):
            plan.check(self.spec)


class ReviewLinks(unittest.TestCase):
    # Use the actual schema from the adjacent checkout without importing a live runtime.
    # For an unpacked documentation-only copy, use only the minimal synthetic row shapes.
    def setUp(self):
        self.cards, self.lock = plan.load()
        self.c = self.cards["HA-01"]
        self.key = plan.story_key(self.c)
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        self.real = BASE.parent / "src/horus/db.py"
        if self.real.exists():
            tree = ast.parse(self.real.read_text(encoding="utf-8"))
            expr = next(x.value for x in tree.body if isinstance(x, ast.Assign)
                        and getattr(x.targets[0], "id", "") == "SCHEMA_SQL")
            self.db.executescript(ast.literal_eval(expr))
        # No real agents or hires. Synthetic relations only.
        self.db.execute("PRAGMA foreign_keys=OFF")
        self.add("managed_projects", project_id="p",slug="horus",repo_path="/example",
                 status="active",created_at="t0",updated_at="t0")
        self.add("scheduled_tasks", task_id="task",project_id="p",dedup_key=self.key,
                 status="completed", intent_class="explicit_requirement",authorization_state="standing_authorized",
                 title="example",objective="example",assignment_id="a",assigned_agent_id="worker",
                 candidate_worktree="/fixture",verification_receipt_id="v",created_at="t0",updated_at="t0")
        for r in self.c["requirements"]:
            self.add("eqd_requirements",req_id=r["id"],task_id="task",req_key=r["id"],behavior=r["behavior"],
                     mandatory=1,status="verified",evidence_receipt_id="v",updated_at="t0")
        self.add("workforce_assignments", assignment_id="a",agent_id="worker",project_slug="horus",
                 task_id="task",candidate_workspace="/fixture",hire_id="h",task_description="fixture",
                 status="completed",assigned_at="t0")
        self.add("workforce_evaluations",eval_id="e",assignment_id="a",agent_id="worker",passed=1,
                 score=1.0,verification_receipt_id="v",capability_class="deterministic_verification",
                 artifact_digest="a"*64,evaluated_at="t0")
        self.add("verification_receipts",receipt_id="v",task_id="task",workspace_path="/fixture",
                 command_argv_json="[]",returncode=0,signal_num=None,timed_out=0,collected_tests=3,passed_tests=3,
                 failed_tests=0,error_tests=0,protected_test_tampered=0,source_diff_sha256="a"*64,
                 sandbox_mode="fixture_only",outcome_class="passed",receipt_sha256="b"*64,stdout_sha256="c"*64,
                 stderr_sha256="d"*64,verifier_version="fixture",created_at="t0")
        self.add("eqd_reviews",review_id="q",task_id="task",project_id="p",reviewer_agent_id="verifier",
                 source_revision="1"*40,diff_sha256="a"*64,verdict="accepted",verifier_receipt_id="v",created_at="t0")
        self.db.commit()

    def add(self, table, **kv):
        columns = ",".join(kv)
        if not self.real.exists():
            self.db.execute(f"CREATE TABLE IF NOT EXISTS {table} ({columns})")
        self.db.execute(f"INSERT INTO {table} ({columns}) VALUES ({','.join('?' for _ in kv)})",tuple(kv.values()))

    def view(self):
        return plan.report(self.cards,self.lock,self.db)

    def test_read_only_snapshot(self):
        p = self.tmp/"snapshot.db"
        out = sqlite3.connect(p)
        self.db.backup(out)
        out.close()
        before = p.read_bytes()
        r = plan.inspect(self.cards,self.lock,p)
        self.assertEqual(p.read_bytes(), before)
        self.assertEqual(r["authority"], "NONE")
        self.assertEqual(r["rows"]["HA-01"]["signal"], "RECORDED")
        self.assertEqual(r["focus"], "HA-02")
        self.assertEqual(r["rows"]["HA-03"]["signal"], "WAIT")

    def test_changes_invalidate_evidence(self):
        for sql in ("UPDATE eqd_requirements SET behavior='other'",
                    "UPDATE eqd_requirements SET mandatory=0",
                    "UPDATE eqd_requirements SET status='pending'",
                    "DELETE FROM eqd_requirements WHERE req_key='R2'",
                    "UPDATE eqd_reviews SET reviewer_agent_id='worker'",
                    "UPDATE eqd_reviews SET diff_sha256='wrong'",
                    "UPDATE eqd_reviews SET source_revision='not-a-commit'",
                    "UPDATE eqd_reviews SET reviewer_agent_id=' Worker '",
                    "UPDATE scheduled_tasks SET authorization_state='denied'",
                    "UPDATE eqd_reviews SET verdict='needs_evidence'",
                    "UPDATE eqd_reviews SET verifier_receipt_id='other'",
                    "UPDATE workforce_assignments SET status='cancelled'",
                    "UPDATE workforce_assignments SET status='running'",
                    "UPDATE scheduled_tasks SET intent_class='inferred_proposal'",
                    "UPDATE eqd_reviews SET reviewer_agent_id=x'80'",
                    "UPDATE eqd_reviews SET source_revision=x'80'",
                    "UPDATE workforce_assignments SET candidate_workspace='/other'",
                    "UPDATE workforce_evaluations SET capability_class='fixture_driven'",
                    "UPDATE workforce_evaluations SET passed=0",
                    "UPDATE scheduled_tasks SET verification_receipt_id='other'"):
            with self.subTest(sql=sql):
                self.db.execute(sql)
                r = self.view()
                self.assertEqual(r["rows"]["HA-01"]["signal"],"REVIEW")
                self.assertEqual(r["rows"]["HA-02"]["signal"],"WAIT")
                self.db.rollback()

    def test_newer_negative_review_wins(self):
        self.add("eqd_reviews",review_id="q2",task_id="task",project_id="p",reviewer_agent_id="verifier",
                 source_revision="1"*40,diff_sha256="a"*64,verdict="rejected",verifier_receipt_id="v",created_at="t1")
        self.assertEqual(self.view()["rows"]["HA-01"]["signal"],"REVIEW")

    def test_old_scope_reconciles(self):
        self.db.execute("UPDATE scheduled_tasks SET dedup_key=?", (self.key+"old",))
        self.assertEqual(self.view()["rows"]["HA-01"]["signal"],"RECONCILE")

    def test_owner_or_hold(self):
        for s,want in (("running","RESUME"),("claimed","RESUME"),("cancelled","HOLD"),
                       ("queued","HOLD"),("paused","HOLD"),("failed","REPAIR"),("escalated_to_thoth","HOLD")):
            self.db.execute("UPDATE scheduled_tasks SET status=?", (s,))
            self.assertEqual(self.view()["rows"]["HA-01"]["signal"],want)
            self.assertEqual(self.view()["rows"]["HA-02"]["signal"],"WAIT")

    def test_foreign_writer_blocks_new_focus(self):
        self.db.execute("UPDATE scheduled_tasks SET status='running',dedup_key='unrelated'")
        self.assertTrue(self.view()["observed_busy"])
        self.assertIsNone(self.view()["focus"])

    def test_double_evaluation(self):
        self.add("workforce_evaluations",eval_id="f",assignment_id="a",agent_id="worker",passed=1,score=1,
                 verification_receipt_id="v",capability_class="deterministic_verification",
                 artifact_digest="a"*64,evaluated_at="t1")
        self.assertEqual(self.view()["rows"]["HA-01"]["signal"],"REVIEW")


if __name__ == "__main__":
    unittest.main()
