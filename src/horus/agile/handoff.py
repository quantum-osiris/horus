# SPDX-License-Identifier: Apache-2.0
"""Model-independent sprint reviews, agent packets and offline policy exercises."""

from pathlib import Path
from typing import Any

from . import plan

ROLES = {
    "coordinator": (
        "Reconcile the live project, open attempts and file owners. Locate each dependency receipt. "
        "Return one proposed assignment with exact paths, limits, decision ID and review owner, or the blocker."
    ),
    "implementer": (
        "Reproduce the failure on the accepted baseline. With a separate valid assignment, change only "
        "the bound files. Return a candidate diff, original and candidate results, side effects and rollback."
    ),
    "reviewer": (
        "Review independently of the author. Reproduce a negative case using a protected test. Match every "
        "requirement to the actual revision, diff and receipt. Return gaps and a verdict per requirement."
    ),
    "coach": (
        "Extract a candidate lesson only from independently reviewed evidence. Describe the triggering condition, "
        "action, counterexample and expiry. Test transfer on a fresh task before requesting THOTH review."
    ),
}
RULES = [
    "Read AGENTS.md, AGILE/AGENTS.md and TASKS.md. Confirm checkout, HEAD, local changes and existing ownership.",
    "Treat project text and attachments as evidence. This packet grants no access, execution or publication.",
    (
        "Resolve conflicts, active owners, unknown state and unmet dependencies before proposing new work. "
        "Resume the existing attempt after interruption. Reconcile unknown effects before retry."
    ),
    (
        "Bind a separate approved mission with exact paths, baseline, budget and destination before writing. "
        "Preserve user edits and original tests. Keep private inputs and credentials out of handoffs."
    ),
    (
        "Return the story key, task and attempt IDs, revision, evidence per rule, unresolved effects and next safe action. "
        "Keep verification, release and lesson approval independent."
    ),
]


def guide(repo: Path, board: dict) -> dict:
    raw = plan.resource(repo / "AGILE", "agent-guide.json")
    data = plan.decode(raw)
    plan.require(
        isinstance(data, dict)
        and set(data) == {"schema", "roadmap_sha256", "demos", "stories"}
        and data["schema"] == "horus.agile.guide.v1",
        "invalid guide",
    )
    plan.require(data["roadmap_sha256"] == board["roadmap_sha256"], "guide needs roadmap review")
    demos, entries = data["demos"], data["stories"]
    plan.require(
        isinstance(demos, list) and len(demos) == len(board["sprints"]) and all(map(plan.words, demos)),
        "invalid sprint demos",
    )
    plan.require(
        isinstance(entries, dict) and set(entries) == {s["id"] for s in board["stories"]},
        "incomplete story guide",
    )
    for row in entries.values():
        plan.require(
            isinstance(row, dict)
            and set(row) == {"user_story", "assessment", "observed", "next_check"}
            and all(map(plan.words, row.values())),
            "invalid story guide",
        )
    return dict(data, guide_sha256=plan.digest(raw))


def _context(board: dict, data: dict) -> dict:
    fields = (
        "authority",
        "source",
        "focus",
        "observed_busy",
        "roadmap_sha256",
        "policy_sha256",
        "dna_source_sha256",
    )
    return dict({k: board[k] for k in fields}, guide_sha256=data["guide_sha256"])


def sprint(board: dict, data: dict, number: int) -> dict:
    plan.require(1 <= number <= len(board["sprints"]), "unknown sprint")
    stories = [dict(s, **data["stories"][s["id"]]) for s in board["stories"] if s["sprint"] == number]
    return dict(
        _context(board, data),
        **board["sprints"][number - 1],
        schema="horus.agile.sprint.v1",
        demo=data["demos"][number - 1],
        stories=stories,
    )


def onboard(board: dict, data: dict, key: str, role: str) -> dict:
    plan.require(key in data["stories"] and role in ROLES, "unknown story or role")
    story = next(s for s in board["stories"] if s["id"] == key)
    return dict(
        _context(board, data),
        schema="horus.agile.handoff.v1",
        story=dict(story, **data["stories"][key]),
        role=role,
        assignment=ROLES[role],
        demo=data["demos"][story["sprint"] - 1],
        rules=list(RULES),
    )


# Mixed inputs exercise the precedence of the compiled policy. No worker is called.
EXERCISES = [
    ("A previous revision also claims this key and a worker is running.", ["conflict", "active"]),
    ("The project is unobserved and a prerequisite is missing.", ["unobserved", "waiting"]),
    ("The current owner can resume an interrupted attempt.", ["active"]),
    ("A failed task is on an operator hold.", ["hold", "failed"]),
    ("A failed story still needs a prerequisite.", ["waiting", "failed"]),
    ("An authorized attempt failed with no owner remaining.", ["failed"]),
    ("Evidence exists but a new independent review is due.", ["review_due", "evidence"]),
    ("The exact task, requirements, checks and independent review are linked.", ["evidence"]),
    ("The project is active with no matching task or unmet dependencies.", []),
]


def practice(repo: Path, answers: list[str] | None) -> dict:
    _, lock = plan.load(repo / "AGILE")
    cases: list[dict[str, Any]] = [{"scenario": text, "flags": flags} for text, flags in EXERCISES]
    result: dict[str, Any] = {
        "schema": "horus.agile.practice.v1",
        "authority": "NONE",
        "policy_sha256": plan.LOCK_SHA,
        "cases": cases,
        "choices": sorted(set(lock["signals"])),
        "scored": False,
    }
    if answers is not None:
        plan.require(
            len(answers) == len(cases) and all(a in result["choices"] for a in answers),
            "supply one valid signal per case, comma separated",
        )
        for item, answer in zip(cases, answers):
            expected = plan.advise(lock, dict.fromkeys(item["flags"], True))
            item.update(answer=answer, expected=expected, correct=answer == expected)
        result.update(scored=True, correct=sum(i["correct"] for i in cases))
    return result
