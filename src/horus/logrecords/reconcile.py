# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Backward pass and registers: read the records from the end, then compare with what the forward pass saw.

`later` is evidence that a subject came up again. It never upgrades a report into a verified result.
"""

from __future__ import annotations

from typing import Any

CAPABILITY_CLASSES = ("PRESERVED", "IMPLEMENTED", "REPORTED", "VERIFIED", "PARTIALLY_IMPLEMENTED",
                      "FRAGMENTED", "SUPERSEDED", "LOST", "PROPOSED", "UNKNOWN")
# These say something about the world outside the log, so they need a check made outside the log.
_NEEDS_CHECK = ("PRESERVED", "IMPLEMENTED", "VERIFIED", "LOST")


def backward(records: list[dict[str, Any]]) -> None:
    """Walk from the last prompt to the first and note, on each, what later prompts reveal about it."""
    seen: dict[tuple[str, str], list[str]] = {}
    corrected: dict[str, str] = {}
    repeated: dict[str, list[str]] = {}
    for rec in reversed(records):
        rid = rec["record_id"]
        same: list[str] = []
        for kind in ("pull_request", "doi", "path"):
            for ref in rec["explicit"]["references"].get(kind, []):
                same += seen.get((kind, ref), [])
        rec["backward"] = {
            "corrected_by": corrected.get(rid),
            "sent_again_as": sorted(repeated.get(rid, [])),
            "same_subject_later": sorted(set(same)),
            "last_in_its_log": rec["doc_id"] not in {d for d, _ in seen if d.startswith("D-")},
        }
        seen[(rec["doc_id"], "")] = [rid]
        for kind in ("pull_request", "doi", "path"):
            for ref in rec["explicit"]["references"].get(kind, []):
                seen.setdefault((kind, ref), []).append(rid)
        if target := rec["forward"]["corrects"]:
            corrected[target] = rid
        if target := rec["forward"]["repeats"]:
            repeated.setdefault(target, []).append(rid)


def reconcile(records: list[dict[str, Any]]) -> None:
    """Pass C: state the difference between what was known at the time and what is known at the end."""
    for rec in records:
        back, reply = rec["backward"], rec["response"]
        notes = []
        if back["corrected_by"]:
            notes.append({"code": "CORRECTED_LATER", "by": back["corrected_by"]})
        if back["sent_again_as"]:
            notes.append({"code": "SENT_AGAIN", "by": back["sent_again_as"][0]})
        if reply["status"] in ("NO_REPLY_IN_LOG", "BROKEN_OFF"):
            notes.append({"code": "NOT_ANSWERED_HERE", "by": None})
        if any(r["kind"] in ("completion", "merged", "published") for r in reply["reports"]):
            notes.append({"code": "OUTCOME_ONLY_REPORTED", "by": None})
        if back["last_in_its_log"]:
            notes.append({"code": "LOG_ENDS_HERE", "by": None})
        rec["reconciled"] = {"outcome": "NOT_VERIFIED_FROM_LOG", "notes": notes}


def contradictions(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(kind: str, detail: str, a: tuple[str, int], b: tuple[str, int] | None = None) -> None:
        sides = [{"record_id": r, "line": n} for r, n in (a, b) if r] if b else [{"record_id": a[0], "line": a[1]}]
        out.append({"id": f"X-{len(out) + 1:03d}", "kind": kind, "detail": detail, "sides": sides, "resolution": "UNRESOLVED"})

    standing: dict[tuple[str, str], tuple[str, str, int]] = {}
    for rec in records:
        rid, doc, start = rec["record_id"], rec["doc_id"], rec["lines"][0]
        here: dict[str, dict[str, int]] = {}
        for ev in rec["explicit"]["authority"]:
            if ev["mode"] != "COMMAND_TEXT":
                here.setdefault(ev["effect"], {}).setdefault(ev["mode"], ev["line"])
        # A pasted page about permissions is reference text, not the operator changing their mind.
        for effect, modes in here.items() if rec["objective_type"] != "material" else ():
            gives = modes.get("ALLOW") or modes.get("ASKED")
            if gives and "FORBID" in modes:
                add("AUTHORITY_CONFLICT_IN_PROMPT", f"the same prompt both asks for and forbids {effect}; the operator has to say which holds",
                    (rid, gives), (rid, modes["FORBID"]))
            mode = next(m for m in ("FORBID", "CONDITIONAL", "ALLOW", "ASKED") if m in modes)
            old = standing.get((doc, effect))
            if old and {old[0], mode} == {"FORBID", "ALLOW"}:
                add("AUTHORITY_CHANGED", f"{effect}: {old[0]} earlier, {mode} later; the later one governs only its own request",
                    (old[1], old[2]), (rid, modes[mode]))
            standing[(doc, effect)] = (mode, rid, modes[mode])
        if rec["forward"]["repeats"] and rec["objective_type"] not in ("approve", "material"):
            first = next(r for r in records if r["record_id"] == rec["forward"]["repeats"])
            add("DIRECTIVE_SENT_AGAIN", "the same text was submitted again", (first["record_id"], first["lines"][0]), (rid, start))
        kinds = {r["kind"]: r["line"] for r in rec["response"]["reports"]}
        if "zero_tests" in kinds and "completion" in kinds:
            add("COMPLETION_WITH_ZERO_TESTS", "completion is claimed in a reply that also shows no test ran",
                (rid, kinds["completion"]), (rid, kinds["zero_tests"]))
        if rec["forward"]["corrects"]:
            prior = next(r for r in records if r["record_id"] == rec["forward"]["corrects"])
            done = next((r for r in prior["response"]["reports"] if r["kind"] == "completion"), None)
            if done:
                add("COMPLETION_THEN_CORRECTION", "a reply claimed completion and the next prompt disputes it",
                    (prior["record_id"], done["line"]), (rid, start))
    return out


def check_capability(cap: dict[str, Any]) -> list[str]:
    """A capability cannot be called implemented, verified or lost on the word of a log."""
    problems = []
    status = cap.get("class")
    if status not in CAPABILITY_CLASSES:
        problems.append(f"unknown class {status!r}")
    if not cap.get("evidence"):
        problems.append("no evidence lines")
    checks = [c for c in cap.get("checks") or [] if c.get("how") and c.get("result")]
    if status in _NEEDS_CHECK and not checks:
        problems.append(f"{status} needs a check made outside the log; use REPORTED or UNKNOWN")
    return problems


def timeline(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order of appearance. A log line number is an order, not a date."""
    return [{"record_id": r["record_id"], "doc_id": r["doc_id"], "line": r["lines"][0], "objective_type": r["objective_type"],
             "inferred_intent": r["inferred"][-1]["intent"], "reply": r["response"]["status"],
             "reported": sorted(r["response"]["report_counts"])} for r in records]
