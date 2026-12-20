"""Read-only HORUS planning assistant. No database creation, dispatch or approval."""
from __future__ import annotations

import argparse
from contextlib import closing
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import sys

HOME = Path(__file__).resolve().parent
LOCK_SHA = "d6ffa7968f44c9e7d9661ad8ad0313397a12779f3f0da7be1ad0ffdbc3d56586"
REPOS = {"horus", "dnalang-core", "quantum-ide", "osiris-cli", "osiris-android", "quantumosiris-site"}
FIELDS = ["conflict", "unobserved", "active", "hold", "waiting", "failed", "review_due", "evidence"]
CARD = set("id sprint priority title owner repo depends scope outcome entry requirements rollback note".split())


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON member")
    return obj


def reject_number(s):
    raise ValueError(f"non-integer JSON number {s}")


def decode(data):
    return json.loads(data.decode("utf-8"), object_pairs_hook=unique,
                      parse_constant=reject_number, parse_float=reject_number)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def words(s):
    return type(s) is str and 0 < len(s) <= 1500 and s.strip() == s and s.isprintable()


def check(plan):
    require(type(plan) is dict and set(plan) == {"schema", "sprints", "stories"}
            and plan["schema"] == "horus.agile.roadmap.v1", "roadmap schema")
    names = plan["sprints"]
    require(isinstance(names, list) and names and all(map(words, names))
            and len(names) == len(set(names)), "sprint names")
    require(isinstance(plan["stories"], list) and plan["stories"], "empty roadmap")
    cards = {}
    for c in plan["stories"]:
        require(isinstance(c, dict) and set(c) == CARD, "unknown or missing card field")
        require(all(words(c[k]) for k in CARD - {"sprint", "depends", "scope", "requirements"}), "bad card text")
        key = c["id"]
        require(re.fullmatch(r"HA-[0-9]{2,4}", key) and key not in cards, "invalid or repeated story ID")
        require(c["repo"] in REPOS and c["priority"] in ("P0", "P1", "P2"), key + " owner/priority")
        require(type(c["sprint"]) is int and 1 <= c["sprint"] <= len(names), key + " sprint")
        for field in ("scope", "depends"):
            seq = c[field]
            require(type(seq) is list and all(map(words, seq)) and len(set(seq)) == len(seq), key + " " + field)
        # Dependencies must occur earlier. This is also the acyclicity check.
        require(all(d in cards and cards[d]["sprint"] <= c["sprint"] for d in c["depends"]),
                key + " missing, forward or cyclic dependency")
        require(c["scope"], key + " empty scope")
        for path in c["scope"]:
            parts = path.removesuffix("/").split("/")
            require(all(re.fullmatch(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*", p)
                        and p.lower() not in ("node_modules", "__pycache__") for p in parts), key + " unsafe path")
        reqs = c["requirements"]
        require(isinstance(reqs, list) and len(reqs) >= 3, key + " needs outcome, adverse case and proof")
        for n, r in enumerate(reqs, 1):
            require(isinstance(r, dict) and set(r) == {"id", "behavior"} and r["id"] == f"R{n}"
                    and words(r["behavior"]), key + " malformed requirement")
        require(len({r["behavior"] for r in reqs}) == len(reqs), key + " duplicate requirement")
        cards[key] = c
    require(set(range(1, len(names)+1)) == {c["sprint"] for c in cards.values()}, "empty sprint")
    return cards


def load(base=HOME):
    cards = check(decode((base / "Backlog/roadmap.json").read_bytes()))
    raw = (base / "triage.lock.json").read_bytes()
    require(digest(raw) == LOCK_SHA, "triage lock drift, replay check_dna.py")
    lock = decode(raw)
    require(lock["fields"] == FIELDS and len(lock["signals"]) == 256 and
            lock["source_sha256"] == digest((base / "triage.dna").read_bytes()), "policy source drift")
    return cards, lock


def advise(lock, flags):
    require(set(flags) <= set(FIELDS) and all(type(x) is bool for x in flags.values()), "invalid evidence flag")
    index = sum(1 << (7-i) for i, name in enumerate(FIELDS) if flags.get(name, False))
    return lock["signals"][index]


def story_key(c):
    # Local planning fingerprint. No JCS, signature, grant or idempotency claim.
    data = json.dumps(c, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    return "ha1/{}/{}/{}".format(c["repo"], c["id"], digest(data))


def brief(c):
    return {
        "schema": "horus.agile.proposal.v1", "authority": "NONE",
        "story_key": story_key(c), "story": c,
        "before_work": "Check TASKS.md, existing work and dependency evidence. Bind exact files, baseline and limits.",
        "destination": "local candidate and independent review only",
    }


def complete_links(db, c, t):
    # A structural consistency screen. This does not verify signatures or the underlying work.
    task, pid, agent = t["task_id"], t["project_id"], t["assigned_agent_id"]
    vr = t["verification_receipt_id"]
    if not vr or not agent or not agent.strip() or not t["assignment_id"] or not t["candidate_worktree"]:
        return False
    if db.execute("SELECT count(*) FROM scheduled_tasks WHERE verification_receipt_id=?", (vr,)).fetchone()[0] != 1:
        return False
    rows = db.execute("""SELECT req_key, behavior, mandatory, status, evidence_receipt_id
                         FROM eqd_requirements WHERE task_id=?""", (task,)).fetchall()
    want = {(x["id"], x["behavior"], 1, "verified", vr) for x in c["requirements"]}
    if len(rows) != len(want) or set(map(tuple, rows)) != want:
        return False
    v = db.execute("""SELECT source_diff_sha256, receipt_sha256 FROM verification_receipts
        WHERE receipt_id=? AND task_id=? AND workspace_path=? AND outcome_class='passed'
        AND timed_out=0 AND returncode=0 AND signal_num IS NULL AND protected_test_tampered=0
        AND failed_tests=0 AND error_tests=0 AND collected_tests>0 AND passed_tests>0
        AND passed_tests<=collected_tests""", (vr, task, t["candidate_worktree"])).fetchone()
    if not v or not all(re.fullmatch("[0-9a-f]{64}", k or "") for k in v):
        return False
    a = db.execute("""SELECT a.agent_id FROM workforce_assignments a
        JOIN workforce_evaluations e ON e.assignment_id=a.assignment_id AND e.agent_id=a.agent_id
        WHERE a.assignment_id=? AND a.task_id=? AND a.agent_id=? AND a.project_slug=?
        AND a.candidate_workspace=? AND e.verification_receipt_id=? AND e.passed=1
        AND e.artifact_digest=? AND e.capability_class IN ('live_inference','deterministic_verification')""",
        (t["assignment_id"], task, agent, c["repo"], t["candidate_worktree"], vr, v[0])).fetchall()
    if len(a) != 1 or db.execute("SELECT count(*) FROM workforce_evaluations WHERE verification_receipt_id=?",
                                 (vr,)).fetchone()[0] != 1:
        return False
    reviews = db.execute("""SELECT reviewer_agent_id, source_revision, diff_sha256, verdict,
        verifier_receipt_id, created_at, project_id FROM eqd_reviews WHERE task_id=?
        ORDER BY created_at DESC LIMIT 2""", (task,)).fetchall()
    if not reviews or (len(reviews) == 2 and reviews[0][5] == reviews[1][5]):
        return False
    reviewer, revision, diff, verdict, linked, created, project = reviews[0]
    return bool(reviewer and reviewer.strip() and reviewer.strip().casefold() != agent.strip().casefold() and
                re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision or "") and created and project == pid and
                linked == vr and verdict == "accepted" and diff == v[0])


def flags_for(db, c):
    if db is None:
        return {"unobserved": True}
    p = db.execute("SELECT project_id,status FROM managed_projects WHERE slug=?", (c["repo"],)).fetchone()
    if p is None:
        return {"unobserved": True}
    key = story_key(c)
    prefix = key.rsplit("/", 1)[0] + "/"
    rows = db.execute("""SELECT task_id,project_id,dedup_key,status,authorization_state,assigned_agent_id,
        assignment_id,candidate_worktree,verification_receipt_id FROM scheduled_tasks
        WHERE substr(dedup_key,1,?)=?""", (len(prefix), prefix)).fetchall()
    if not rows:
        return {"hold": p[1] != "active"}
    if len(rows) != 1 or rows[0]["dedup_key"] != key or rows[0]["project_id"] != p[0]:
        return {"conflict": True}
    t = rows[0]
    s = t["status"]
    if s == "completed":
        good = t["authorization_state"] == "standing_authorized" and complete_links(db, c, t)
        return {"evidence": good, "review_due": not good}
    if s in ("running", "claimed"):
        if p[1] != "active" or t["authorization_state"] != "standing_authorized":
            return {"conflict": True}
        return {"active": True}
    if p[1] != "active" or t["authorization_state"] != "standing_authorized":
        return {"hold": True}
    if s == "failed":
        return {"failed": True}
    if s in ("cancelled", "paused", "escalated_to_thoth", "blocked_no_change", "queued"):
        return {"hold": True}
    return {"conflict": True}


def report(cards, lock, db=None):
    result = {}
    for ident, c in cards.items():
        missing = [d for d in c["depends"] if result[d]["signal"] != "RECORDED"]
        flags = flags_for(db, c)
        if missing:
            flags["waiting"] = True
            if flags.get("evidence") or flags.get("active"):
                flags["conflict"] = True
        result[ident] = dict(signal=advise(lock, flags), missing=missing)
    busy = False
    if db is not None:
        busy = bool(db.execute("SELECT 1 FROM scheduled_tasks WHERE status IN ('running','claimed') LIMIT 1").fetchone())
    # Active work and unknown effects are inspected first. No assignment is made.
    rank = ("RECONCILE", "RESUME", "REVIEW", "REPAIR", "PROPOSE", "INSPECT")
    candidates = [k for k, row in result.items() if not row["missing"] and row["signal"] in rank]
    urgent = [k for k, r in result.items() if r["signal"] in ("RECONCILE", "RESUME")]
    if busy or urgent:
        candidates = urgent
    def order(k):
        return (rank.index(result[k]["signal"]), cards[k]["sprint"], cards[k]["priority"], k)
    focus = min(candidates, key=order) if candidates else None
    return {"authority": "NONE", "source": "offline snapshot" if db else "roadmap only",
            "observed_busy": busy, "focus": focus, "rows": result}


def inspect(cards, lock, path):
    path = path.resolve(strict=True)
    require(path.is_file(), "snapshot must be a regular, closed SQLite backup")
    for suffix in ("-wal", "-journal", "-shm"):
        require(not Path(str(path)+suffix).exists(), "use a standalone SQLite backup without sidecars")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro&immutable=1", uri=True, timeout=1)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("PRAGMA trusted_schema=OFF")
        require(db.execute("PRAGMA quick_check").fetchone()[0] == "ok", "snapshot integrity")
        expected = {"scheduled_tasks", "managed_projects", "eqd_requirements", "verification_receipts",
                    "eqd_reviews", "workforce_assignments", "workforce_evaluations"}
        present = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        require(expected <= present, "incompatible HORUS database")
        return report(cards, lock, db)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    commands = ap.add_subparsers(dest="cmd", required=True)
    commands.add_parser("check", help="Validate the roadmap and DNA policy lock")
    commands.add_parser("list", help="Show the planned sequence only")
    b = commands.add_parser("brief", help="Print one proposed handoff in JSON")
    b.add_argument("story")
    n = commands.add_parser("next", help="Find a review focus, never dispatch")
    n.add_argument("--snapshot", type=Path, help="Trusted offline SQLite backup, never a running database")
    n.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    cards, lock = load()
    if args.cmd == "check":
        print(f"PASS {len(cards)} cards, {len(set(c['sprint'] for c in cards.values()))} sprints, "
              "acyclic dependencies and pinned DNA policy. Product checks NOT_RUN.")
    elif args.cmd == "list":
        for k, c in cards.items():
            print(f"{k}  S{c['sprint']}  {c['priority']}  {c['title']}  [{c['repo']}]")
    elif args.cmd == "brief":
        require(args.story in cards, "unknown story")
        print(json.dumps(brief(cards[args.story]), ensure_ascii=False, indent=2))
    else:
        r = inspect(cards, lock, args.snapshot) if args.snapshot else report(cards, lock)
        if args.json:
            print(json.dumps(r, indent=2))
        else:
            print(r["source"] + " | planning only | no execution authority")
            if not args.snapshot:
                print("No live progress inferred. Reconcile TASKS.md and active assignments first.")
            if r["observed_busy"]:
                print("Existing writer observed. Check ownership and lease before any work.")
            if r["focus"]:
                key = r["focus"]
                print(r["rows"][key]["signal"], key, cards[key]["title"])
                print(cards[key]["entry"])
            else:
                print("No new focus. Inspect holds, existing work and recorded evidence.")
            for key, row in r["rows"].items():
                deps = ",".join(row["missing"])
                print(key, row["signal"], "needs "+deps if deps else "")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, OSError, RecursionError) as exc:
        sys.exit("BLOCKED " + str(exc))
