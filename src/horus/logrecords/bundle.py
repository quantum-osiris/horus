# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Run the whole reconstruction over a set of logs and write files another person can check.

The same inputs and notes give byte-identical files: nothing here reads the clock, the network or a
model unless a hook is passed. Every stage is listed with what it did; a stage that did not run says so.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

from horus.engine.bridge_receipts import jcs_dumps
from horus.logrecords import intent, parse, reconcile, refine, schema, source
from horus.proposals.intake import Intake, build_intake

VERSION = "horus.logrecords.bundle.v1"
STAGES = ("INGEST", "NORMALIZE", "RECONSTRUCT_FORWARD", "RECONSTRUCT_BACKWARD", "RECONCILE", "DEDUCE_INTENT", "PREPROCESS_PROMPT",
          "RESOLVE_REQUEST", "ANALYZE_RESPONSE", "POSTPROCESS_PROMPT", "RECOVER_CAPABILITIES", "PROPOSE_ADVANCEMENT", "VERIFY", "RETAIN")


# A heading or prompt sign with nothing after it. Any other line without an owner is a parser fault.
_BARE_MARKER = re.compile(r"\s*(?:#{1,4} *\w[\w ]{0,30}:?|[❯>])\s*$")


class NotesError(ValueError):
    """The analyst notes do not match these files."""


def _sha(value: Any) -> str:
    return hashlib.sha256(jcs_dumps(value)).hexdigest()


def _for(notes: dict[str, Any], src: source.Source) -> dict[str, Any]:
    return (notes.get("documents") or {}).get(src.doc_id) or {}


def coverage(src: source.Source, turns: list[parse.Turn]) -> dict[str, Any]:
    """Account for every line of the file. `unaccounted` must be zero."""
    if src.status != "PARSED":
        return {"doc_id": src.doc_id, "status": src.status, "lines": 0, "unaccounted": 0}
    owner: list[str | None] = [None] * len(src.lines)
    copied = 0
    for t in turns:
        if t.fmt == "jsonl":
            owner[t.start - 1] = t.role
            continue
        for i in range(t.start - 1, t.end):
            owner[i] = t.role
        copied += (t.end - t.start + 1) if t.copy_of else 0
    roles = Counter(o for o in owner if o)
    empty = sum(1 for o, line in zip(owner, src.lines) if o is None and (not line.strip() or turns and turns[0].fmt == "jsonl"))
    markers = sum(1 for o, line in zip(owner, src.lines) if o is None and _BARE_MARKER.match(line) and not (turns and turns[0].fmt == "jsonl"))
    return {
        "doc_id": src.doc_id, "status": src.status, "lines": len(src.lines), "by_role": dict(sorted(roles.items())),
        "blank_or_not_a_message": empty, "prompt_marker_without_text": markers,
        "unaccounted": len(src.lines) - sum(roles.values()) - empty - markers,
        "lines_in_pasted_copies": copied, "lines_seen_earlier_in_file": parse.repeated_lines(src.lines),
        "missing_from_file": {"places": len(src.gaps), "lines_known": sum(g["lines_missing"] or 0 for g in src.gaps),
                              "places_of_unknown_size": sum(g["lines_missing"] is None for g in src.gaps),
                              "by_kind": dict(sorted(Counter(g["kind"] for g in src.gaps).items()))},
        "decode_errors": src.decode_errors,
    }


def analyze(files: list[source.Source], notes: dict[str, Any] | None = None, *,
            improve: Callable[[dict[str, Any], list[str]], dict[str, Any]] | None = None) -> dict[str, Any]:
    """`notes` holds what a person read: breaks, intents, capabilities. See docs/logrecords.md for its shape."""
    notes = notes or {}
    known = {s.doc_id for s in files}
    if stray := set(notes.get("documents") or {}) - known:
        raise NotesError(f"notes name documents that were not given: {sorted(stray)}")
    first: dict[str, str] = {}
    unique: list[source.Source] = []
    for s in files:
        if s.sha256 in first:
            s.duplicate_of = first[s.sha256]
        else:
            first[s.sha256] = s.name
            unique.append(s)
    per_doc = {s.doc_id: parse.split_turns(s, _for(notes, s).get("breaks")) for s in unique}
    turns = [t for s in unique for t in per_doc[s.doc_id]]
    parse.mark_copies(turns)
    records = intent.records(turns)

    by_line = {(r["doc_id"], r["lines"][0]): r for r in records}
    for s in unique:
        for row in _for(notes, s).get("intents") or []:
            rec = by_line.get((s.doc_id, int(row["line"])))
            if rec is None:
                raise NotesError(f"no prompt starts at line {row['line']} of {s.name}")
            rec["inferred"].append({"label": "INFERRED", "by": "analyst", **{k: v for k, v in row.items() if k not in ("line", "objective_type")}})
            rec["objective_type"] = row.get("objective_type", rec["objective_type"])
    reconcile.backward(records)
    reconcile.reconcile(records)
    refined = [refine.refine(r, improve) for r in records if r["objective_type"] not in ("control", "continue", "approve", "material")]
    capabilities = [{**c, "problems": reconcile.check_capability(c)} for c in notes.get("capabilities") or []]
    advancements = notes.get("advancements") or []
    bad = {r["record_id"]: e for r in records if (e := schema.errors(r))}
    covers = [coverage(s, per_doc[s.doc_id]) for s in unique]

    answered = Counter(r["response"]["status"] for r in records)
    did: dict[str, tuple[str, str, Any]] = {
        "INGEST": ("EXECUTED", f"{len(files)} files, {len(unique)} different", [s.describe() for s in files]),
        "NORMALIZE": ("EXECUTED", f"{len(turns)} turns", [(t.turn_id, t.role, t.start, t.end, t.sha256) for t in turns]),
        "RECONSTRUCT_FORWARD": ("EXECUTED", f"{len(records)} different prompts", [r["forward"] for r in records]),
        "RECONSTRUCT_BACKWARD": ("EXECUTED", "last prompt to first", [r["backward"] for r in records]),
        "RECONCILE": ("EXECUTED", "outcomes stay NOT_VERIFIED_FROM_LOG", [r["reconciled"] for r in records]),
        "DEDUCE_INTENT": ("EXECUTED", f"{sum(any(i['by'] == 'analyst' for i in r['inferred']) for r in records)} written by a reader, the rest by rule",
                          [r["inferred"] for r in records]),
        "PREPROCESS_PROMPT": ("EXECUTED", "statements, references, unknowns", [r["explicit"] for r in records]),
        "RESOLVE_REQUEST": ("NOT_RUN", "historical requests are not carried out again", None),
        "ANALYZE_RESPONSE": ("EXECUTED", ", ".join(f"{k} {v}" for k, v in sorted(answered.items())), [r["response"] for r in records]),
        "POSTPROCESS_PROMPT": ("EXECUTED", f"{len(refined)} prompts, {refine.MAX_ROUNDS} rounds at most, by {'model' if improve else 'rule'}", refined),
        "RECOVER_CAPABILITIES": ("EXECUTED" if capabilities else "NOT_RUN", f"{len(capabilities)} entries from notes", capabilities),
        "PROPOSE_ADVANCEMENT": ("EXECUTED" if advancements else "NOT_RUN", f"{len(advancements)} entries from notes", advancements),
        "VERIFY": ("EXECUTED", f"{len(records) - len(bad)} of {len(records)} records match the schema; {sum(c['unaccounted'] for c in covers)} lines unaccounted for",
                   {"schema_errors": bad, "coverage": covers}),
        "RETAIN": ("NOT_RUN", "waits for the operator; nothing is written to HORUS memory or proposals", None),
    }
    chain, previous = [], "0" * 64
    for name in STAGES:
        status, detail, output = did[name]
        row = {"stage": name, "status": status, "detail": detail, "output_sha256": _sha(output), "previous": previous}
        previous = _sha(row)
        chain.append({**row, "sha256": previous})
    findings = Counter((s.name, f["kind"], f["class"], f["assessment"]) for s in unique for f in s.findings)
    return {
        "version": VERSION,
        "sources": [s.describe() for s in files], "coverage": covers, "stages": chain,
        "sensitive": [{"name": n, "kind": k, "class": c, "assessment": a, "count": v} for (n, k, c, a), v in sorted(findings.items())],
        "sensitive_lines": [{"doc_id": s.doc_id, "kind": f["kind"], "line": f["line"], "assessment": f["assessment"]}
                            for s in unique for f in s.findings if f["class"] == "secret"],
        "gaps": [{"doc_id": s.doc_id, **g} for s in unique for g in s.gaps if g["kind"] != "collapsed_output"],
        "records": records, "refinements": refined, "timeline": reconcile.timeline(records),
        "contradictions": reconcile.contradictions(records) + (notes.get("contradictions") or []),
        "capabilities": capabilities, "advancements": advancements,
        "embedded_instructions": intent.embedded_instructions(turns), "schema_errors": bad,
        "objective_types": dict(sorted(Counter(r["objective_type"] for r in records).items())),
    }


def _json(value: Any) -> bytes:
    return (json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


def _rows(rows: list[Any]) -> bytes:
    return "".join(json.dumps(r, sort_keys=True, ensure_ascii=False) + "\n" for r in rows).encode()


def render(b: dict[str, Any]) -> str:
    """A short readable index of the bundle; the JSON files hold the detail."""
    names = {s["doc_id"]: s["name"] for s in b["sources"]}
    out = ["# Saved-log analysis", "", "Outcomes below are what the logs report. Nothing here was verified outside them.", "", "## Files", "",
           "| File | Status | Lines | Different prompts | Lines in pasted copies | Lines missing from the file |", "|---|---|---|---|---|---|"]
    count = Counter(r["doc_id"] for r in b["records"])
    cov = {c["doc_id"]: c for c in b["coverage"]}
    for s in b["sources"]:
        c = cov.get(s["doc_id"], {})
        if s["duplicate_of"]:
            out.append(f"| {s['name']} | same bytes as {s['duplicate_of']} | {s['lines']:,} | counted once | | |")
        else:
            miss = c.get("missing_from_file", {})
            out.append(f"| {s['name']} | {s['status']} | {s['lines']:,} | {count[s['doc_id']]} | {c.get('lines_in_pasted_copies', 0):,} | {miss.get('lines_known', 0):,} |")
    out += ["", "## Stages", "", "| Stage | Status | Detail |", "|---|---|---|", *(f"| {s['stage']} | {s['status']} | {s['detail']} |" for s in b["stages"])]
    out += ["", "## Prompts in order", "", "| Record | Where | Type | Intent (inferred) | By | Reply |", "|---|---|---|---|---|---|"]
    for r in b["records"]:
        what = " ".join(r["inferred"][-1]["intent"].split()).replace("|", "\\|")[:260]
        out.append(f"| {r['record_id']} | {names[r['doc_id']]}:{r['lines'][0]} | {r['objective_type']} | {what} | {r['inferred'][-1]['by']} | {r['response']['status']} |")
    out += ["", "## Contradictions and changes", ""]
    out += [f"- {x['id']} {x['kind']}: {x['detail']} ({', '.join((s.get('record_id') or s['file']) + ' line ' + str(s['line']) for s in x['sides'])})" for x in b["contradictions"]] or ["- none found by rule"]
    out += ["", "## Capabilities", ""]
    out += [f"- {c['name']}: {c['class']}{' (REJECTED: ' + '; '.join(c['problems']) + ')' if c['problems'] else ''}" for c in b["capabilities"]] or ["- NOT_RUN: no notes were given"]
    return "\n".join(out) + "\n"


def write(b: dict[str, Any], out_dir: str | Path) -> dict[str, Any]:
    """Write into a new or empty folder; an existing result is never overwritten."""
    root = Path(out_dir)
    if root.exists() and any(root.iterdir()):
        raise FileExistsError(f"{root} is not empty")
    root.mkdir(parents=True, exist_ok=True)
    big = ("records", "refinements")
    files = {
        "report.md": render(b).encode(), "records.jsonl": _rows(b["records"]), "refinements.jsonl": _rows(b["refinements"]),
        "analysis.json": _json({k: v for k, v in b.items() if k not in big}),
        "intent-record.schema.json": _json(schema.record_schema()),
    }
    for name, data in files.items():
        (root / name).write_bytes(data)
    manifest = {"version": VERSION, "sources": b["sources"], "last_stage_sha256": b["stages"][-1]["sha256"],
                "files": {n: hashlib.sha256(d).hexdigest() for n, d in sorted(files.items())}}
    (root / "manifest.json").write_bytes(_json(manifest))
    return manifest


def verify(out_dir: str | Path) -> list[str]:
    """Recompute digests, the stage chain and the schema for a written bundle."""
    root = Path(out_dir)
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        problems = [f"{n}: changed or missing" for n, d in manifest["files"].items()
                    if not (root / n).is_file() or hashlib.sha256((root / n).read_bytes()).hexdigest() != d]
        if problems:
            return problems
        analysis = json.loads((root / "analysis.json").read_text(encoding="utf-8"))
        previous = "0" * 64
        for row in analysis["stages"]:
            body = {k: v for k, v in row.items() if k != "sha256"}
            if body["previous"] != previous or _sha(body) != row["sha256"]:
                problems.append(f"stage chain breaks at {row['stage']}")
                break
            previous = row["sha256"]
        if [r["stage"] for r in analysis["stages"]] != list(STAGES):
            problems.append("stages are missing or out of order")
        if manifest["last_stage_sha256"] != previous:
            problems.append("manifest names another stage chain")
        for n, line in enumerate((root / "records.jsonl").read_text(encoding="utf-8").splitlines(), 1):
            problems += [f"records.jsonl:{n} {e}" for e in schema.errors(json.loads(line))]
        problems += [f"{c['doc_id']}: {c['unaccounted']} lines unaccounted for" for c in analysis["coverage"] if c["unaccounted"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [f"unreadable bundle: {type(exc).__name__}: {exc}"]
    return problems


def to_intake(refined: dict[str, Any]) -> Intake:
    """Hand one refined prompt to the existing proposal planner as pasted evidence, so nothing in it can steer or authorize."""
    return build_intake("", refined["variants"]["verification"], provenance=f"logrecords {refined['record_id']}")
