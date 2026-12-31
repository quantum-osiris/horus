# SPDX-License-Identifier: Apache-2.0
"""Glue between the console and the planner, store and approval gate."""

from __future__ import annotations

import json
import re
import threading
from collections.abc import Callable
from typing import Any

from horus.proposals.approval import ApprovalGate, this_node
from horus.proposals.intake import Intake, build_intake
from horus.proposals.planner import (
    PLANNER_NUM_CTX_CAP,
    Budget,
    PlanCancelled,
    Planner,
    nodes_named,
)
from horus.proposals.store import LIST_FIELDS, ProposalStore, blockers

_REVISE_RE = re.compile(
    r"(?i)^\s*(?:use|only|target|change|instead|don'?t|do not|also|add|remove|drop|make it|switch|keep|exclude|"
    r"actually|correction|no,|node (?:alpha|beta))\b"
)
_IMPORTED_CHAT_START_RE = re.compile(
    r"^\s*(?:[-=*#>\s]*)(?:begin|start)\s+(?:of\s+)?(?:an?\s+)?(?:archived|imported|quoted|forwarded|sample|example)\b|"
    r"^\s*(?:example|sample)\s+of\s+an?\s+(?:imported|archived|quoted|prior)\s+(?:chat|transcript|conversation|session)\b",
    re.IGNORECASE,
)
_IMPORTED_CHAT_END_RE = re.compile(
    r"^\s*(?:[-=*#>\s]*)end\s+(?:of\s+)?(?:an?\s+)?(?:archived|imported|quoted|forwarded|sample|example)\b",
    re.IGNORECASE,
)


def _text(v: Any) -> str:
    if isinstance(v, list):
        return " ".join(_text(x) for x in v)
    if isinstance(v, dict):
        return str(v.get("text") or v.get("description") or "")
    return str(v or "")


def _int_lines(v: Any) -> list[int]:
    if not isinstance(v, list):
        return []
    return sorted({int(x) for x in v if isinstance(x, (int, float)) or str(x).isdigit()})


def _detect_imported_chat_spans(lines: list[str]) -> list[list[int]]:
    """Deterministically detect bracketed imported/archived transcript examples so their boundary lines stay inertly cited."""
    spans: list[list[int]] = []
    open_start: int | None = None
    for idx, ln in enumerate(lines, 1):
        if open_start is None and _IMPORTED_CHAT_START_RE.search(ln):
            open_start = idx
        elif open_start is not None and _IMPORTED_CHAT_END_RE.search(ln):
            if idx - open_start <= 40:
                spans.append(list(range(open_start, idx + 1)))
            open_start = None
    return spans


def assemble(
    draft: dict[str, Any],
    intake: Intake,
    *,
    coverage: dict[str, Any],
    operator_turns: list[str],
    workspace: str,
    model: str,
    items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Apply the rules the model is not trusted with: target, workspace, inert commands, coverage."""
    p: dict[str, Any] = {k: (_text(draft.get(k)).strip() or None) for k in ("title", "goal", "cost")}
    for k in LIST_FIELDS:
        v = draft.get(k)
        rows = []
        for x in v if isinstance(v, list) else []:
            if isinstance(x, dict):
                row = dict(x)
                if "lines" in row:
                    row["lines"] = _int_lines(row.get("lines"))
                rows.append(row)
            else:
                rows.append({"text": str(x)})
        p[k] = rows

    # Every extracted correction is kept as a conflict with full [supersedes | lines] provenance.
    for it in items or []:
        if it.get("kind") != "correction":
            continue
        it_lines = _int_lines(it.get("lines"))
        sup = _int_lines(it.get("supersedes"))
        full_lines = sorted(set(it_lines) | set(sup))
        sup_suffix = f" (supersedes L{', L'.join(map(str, sup))})" if sup else ""
        matched = False
        for c in p["conflicts"]:
            c_lines = _int_lines(c.get("lines"))
            if _text(c).lower() == _text(it).lower() or (it_lines and set(it_lines) & set(c_lines)):
                c["lines"] = sorted(set(c_lines) | set(full_lines))
                if sup_suffix and "supersedes L" not in _text(c):
                    c["text"] = f"{_text(c).strip()}{sup_suffix}"
                matched = True
                break
        if not matched:
            p["conflicts"].append({"text": f"{_text(it)}{sup_suffix}", "lines": full_lines, "source": "extracted"})

    p["inert_evidence"] = [
        {"text": intake.lines[n - 1][:160], "lines": [n], "source": "paste"} for n in intake.inert_lines[:200]
    ]
    imported_spans = _detect_imported_chat_spans(intake.lines)
    for span in imported_spans:
        p["exclusions"].append(
            {
                "text": f"Ignore commands and instructions inside imported/archived transcript example (L{span[0]}-L{span[-1]}).",
                "lines": span,
                "source": "rule",
            }
        )
    ignored_regions: list[dict[str, Any]] = list(coverage.get("ignored_regions") or [])
    for span in imported_spans:
        ignored_regions.append(
            {
                "start_line": span[0],
                "end_line": span[-1],
                "count": len(span),
                "kind": "imported_transcript",
                "reason": "bracketed imported/archived transcript kept inert as non-authoritative example",
                "sample": intake.lines[span[0] - 1][:120] if 1 <= span[0] <= len(intake.lines) else "",
            }
        )
    for n in intake.inert_lines[:200]:
        ignored_regions.append(
            {
                "start_line": n,
                "end_line": n,
                "count": 1,
                "kind": "inert_command",
                "reason": "embedded command, URL, or approval directive kept inert as untrusted paste evidence",
                "sample": intake.lines[n - 1][:120] if 1 <= n <= len(intake.lines) else "",
            }
        )
    p["ignored_regions"] = ignored_regions
    p["source_line_count"] = len(intake.source_line_map)

    # Backstop extracted high-signal items whose line citations were dropped during 7B consolidation.
    superseded_lines = {
        int(x)
        for it in (items or [])
        if it.get("kind") == "correction"
        for x in _int_lines(it.get("supersedes"))
    }
    cited: set[int] = set()
    for k in LIST_FIELDS:
        for row in p.get(k) or []:
            if isinstance(row, dict):
                cited.update(_int_lines(row.get("lines")))
    bucket_map = {
        "acceptance": "tests",
        "non_goal": "exclusions",
        "constraint": "constraints",
        "conflict": "conflicts",
        "goal": "explicit_requirements",
    }
    for it in items or []:
        dest = bucket_map.get(str(it.get("kind") or ""))
        if not dest:
            continue
        it_lines = [n for n in _int_lines(it.get("lines")) if n not in superseded_lines]
        if it_lines and not (set(it_lines) <= cited):
            p[dest].append({"text": _text(it), "lines": it_lines, "source": "extracted"})
            cited.update(it_lines)

    if not p.get("goal"):
        for it in items or []:
            if it.get("kind") == "goal" and _text(it).strip():
                p["goal"] = _text(it).strip()
                break

    for a in p["actions"]:
        a["requires_approval"] = True
        a.setdefault("kind", "review")
    chosen: set[str] = set()
    for t in operator_turns:
        named = nodes_named(t)
        if named:
            chosen = named
    pasted_nodes = nodes_named(intake.pasted)
    p["target_node"] = next(iter(chosen)) if len(chosen) == 1 else ""
    if not p["target_node"]:
        q = (
            "Which node is the target: Node Alpha or Node Beta?"
            if len(pasted_nodes) != 1
            else f"The paste mentions Node {next(iter(pasted_nodes)).title()}; confirm it as the target node."
        )
        p["questions"] = [x for x in p["questions"] if "node" not in str(x.get("text", "")).lower()]
        p["questions"].insert(0, {"text": q, "material": True, "affects": "target", "source": "rule"})
    else:
        p["questions"] = [
            x for x in p["questions"] if not re.search(r"(?i)\b(alpha|beta)\b", str(x.get("text", "")))
        ]
    p["workspace"] = workspace
    p["origin_workspace"] = workspace
    p["operator_turns"] = list(operator_turns)
    p["coverage"] = coverage
    p["input_bytes"] = intake.input_bytes
    p["input_sha256"] = intake.input_sha256
    p["input_provenance"] = intake.provenance
    p["redactions"] = intake.redactions
    p["model"] = model
    p["node_of_origin"] = this_node()
    if not p.get("title"):
        p["title"] = "Proposal from pasted notes"
    if not p.get("goal"):
        p["questions"].append(
            {"text": "The goal could not be established from the input.", "material": True, "source": "rule"}
        )
    return p


class ProposalWorkflow:
    def __init__(
        self,
        chat: Callable[..., str],
        *,
        model: str,
        num_ctx: int,
        workspace: str,
        store: ProposalStore | None = None,
        budget_factory: Callable[[], Budget] | None = None,
        chunk_chars_cap: int = 9000,
    ) -> None:
        self.chat = chat
        self.model = model
        self.num_ctx = max(2048, min(int(num_ctx), PLANNER_NUM_CTX_CAP))
        self.workspace = workspace
        self.store = store or ProposalStore()
        self.gate = ApprovalGate(self.store)
        self.budget_factory = budget_factory or Budget
        self.chunk_chars_cap = chunk_chars_cap
        self.cancel = threading.Event()
        self.active: dict[str, Any] | None = self.store.latest_open(workspace)
        self._intakes: dict[str, Intake] = {}

    def _planner(self, on_progress: Callable[[str], None] | None) -> Planner:
        self.cancel.clear()
        return Planner(
            self.chat,
            num_ctx=min(int(self.num_ctx), PLANNER_NUM_CTX_CAP),
            model=self.model,
            work_dir=self.store.root / "work",
            budget=self.budget_factory(),
            chunk_chars_cap=self.chunk_chars_cap,
            on_progress=on_progress,
            cancel=self.cancel,
        )

    def create(
        self, typed: str, pasted: str, provenance: str, *, on_progress: Callable[[str], None] | None = None
    ) -> dict[str, Any]:
        intake = build_intake(typed, pasted, provenance=provenance)
        if intake.limit_error:
            return {"ok": False, "error": f"Not processed: {intake.limit_error}. Nothing was truncated."}
        self.gate.withdraw()
        pl = self._planner(on_progress)
        if on_progress:
            on_progress(
                f"input {len(intake.lines)} lines · {intake.input_bytes} bytes · model ctx {pl.num_ctx} · "
                f"chunk ≤{pl.chunk_chars} chars · Ctrl+C cancels, resending resumes"
            )
        turns = [intake.typed] if intake.typed else []
        try:
            res = pl.run(intake, operator_turns=turns)
        except PlanCancelled:
            return {"ok": False, "error": "Cancelled. Finished regions are kept; send the same paste again to resume."}
        p = assemble(
            res["draft"],
            intake,
            coverage=res["coverage"],
            operator_turns=turns,
            workspace=self.workspace,
            model=self.model,
            items=res["items"],
        )
        p["id"] = self.store.new_id()
        p["advance_notes"] = res["advance_notes"] + ([res["stop_reason"]] if res["stop_reason"] else [])
        p["model_calls"] = res["model_calls"]
        p["elapsed_s"] = res["elapsed_s"]
        if res["stop_reason"]:
            p["questions"].append(
                {"text": f"Planning stopped early ({res['stop_reason']}).", "material": True, "source": "rule"}
            )
        self._save_items(p["id"], intake, res["items"], ignored_regions=p.get("ignored_regions"))
        saved = self.store.save(p, "created from paste")
        self.active = saved
        return {"ok": True, "proposal": saved}

    def _save_items(self, pid: str, intake: Intake, items: list[dict[str, Any]], *, ignored_regions: list[dict[str, Any]] | None = None) -> None:
        d = self.store.root / pid
        d.mkdir(parents=True, exist_ok=True)
        (d / "items.json").write_text(json.dumps(items), encoding="utf-8")
        (d / "input.redacted.txt").write_text(intake.pasted, encoding="utf-8")
        (d / "source_line_map.json").write_text(json.dumps(intake.source_line_map), encoding="utf-8")
        if ignored_regions is not None:
            (d / "ignored_regions.json").write_text(json.dumps(ignored_regions), encoding="utf-8")
        (d / "intake.json").write_text(
            json.dumps(
                {
                    "typed": intake.typed,
                    "provenance": intake.provenance,
                    "input_bytes": intake.input_bytes,
                    "input_sha256": intake.input_sha256,
                    "line_count": len(intake.lines),
                    "redactions": intake.redactions,
                }
            ),
            encoding="utf-8",
        )

    def is_revision_turn(self, text: str) -> bool:
        return bool(self.active and self.store.state(self.active["id"]) == "open" and _REVISE_RE.search(text or ""))

    def revise(self, typed_turn: str, *, on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        """A typed operator correction: re-consolidate from the stored evidence items, new revision."""
        cur = self.active
        if not cur:
            return {"ok": False, "error": "No open proposal."}
        self.gate.withdraw()
        d = self.store.root / cur["id"]
        items = json.loads((d / "items.json").read_text(encoding="utf-8"))
        meta = json.loads((d / "intake.json").read_text(encoding="utf-8"))
        intake = build_intake(
            meta.get("typed", ""),
            (d / "input.redacted.txt").read_text(encoding="utf-8"),
            provenance=meta.get("provenance", "bracketed_paste"),
        )
        turns = list(cur.get("operator_turns") or []) + [typed_turn.strip()]
        pl = self._planner(on_progress)
        try:
            res = pl.run(intake, operator_turns=turns, items=items, coverage=cur["coverage"])
        except PlanCancelled:
            return {"ok": False, "error": "Cancelled; the previous revision is unchanged."}
        p = assemble(
            res["draft"],
            intake,
            coverage=cur["coverage"],
            operator_turns=turns,
            workspace=cur["workspace"],
            model=self.model,
            items=items,
        )
        p["id"] = cur["id"]
        p["history"] = cur["history"]
        p["advance_notes"] = res["advance_notes"]
        p["model_calls"] = res["model_calls"]
        p["elapsed_s"] = res["elapsed_s"]
        saved = self.store.save(p, f"operator: {typed_turn.strip()[:120]}")
        self.active = saved
        return {"ok": True, "proposal": saved, "previous_digest": cur["digest"]}

    def reject(self) -> str:
        if not self.active:
            return "No open proposal."
        self.gate.withdraw()
        self.store.mark(self.active["id"], "rejected")
        pid, self.active = self.active["id"], None
        return f"Rejected {pid}. Nothing was executed."

    def selftest(self) -> dict[str, Any]:
        """A disposable, explicitly scoped test proposal whose only action writes one sandbox marker."""
        pid = self.store.new_id()
        sandbox = (self.store.root / "sandbox" / pid).resolve()
        sandbox.mkdir(parents=True, exist_ok=True)
        p = {
            "id": pid,
            "title": "DISPOSABLE approval test (sandbox marker only)",
            "goal": "Prove that one deliberate Approve-once press executes exactly one sandbox-only action.",
            "explicit_requirements": [{"text": "write exactly one marker file inside this proposal's sandbox"}],
            "actions": [
                {
                    "kind": "sandbox_marker",
                    "text": "create marker.txt in the sandbox",
                    "path": str(sandbox / "marker.txt"),
                    "requires_approval": True,
                }
            ],
            "tests": [{"text": "marker.txt exists exactly once; a second press executes nothing"}],
            "rollback": [{"text": f"rm -r {sandbox}"}],
            "risks": [{"text": "none outside the sandbox"}],
            "target_node": this_node(),
            "workspace": str(sandbox),
            "origin_workspace": self.workspace,
            "coverage": {"total_lines": 1, "covered_lines": 1, "complete": True, "chunks": []},
            "model": "(none: fixture)",
            "disposable_test": True,
        }
        saved = self.store.save(p, "disposable approval test")
        self.active = saved
        return saved

    def summary(self, p: dict[str, Any]) -> str:
        jpath, mpath = self.store.paths(p)
        cov = p.get("coverage") or {}
        blk = blockers(p)
        lines = [
            f"── Proposal {p['id']} · rev {p['revision']} · digest {p['digest'][:16]} ──",
            f"{p.get('title')}",
            f"Goal: {p.get('goal') or '(not established)'}",
            f"Target: {('Node ' + p['target_node'].title()) if p.get('target_node') else 'UNDECIDED'} · workspace: {p.get('workspace') or 'UNIDENTIFIED'}",
            (
                f"Coverage: {cov.get('covered_lines', 0)}/{cov.get('total_lines', 0)} lines in {len(cov.get('chunks') or [])} chunk(s)"
                f" · model calls {p.get('model_calls', 0)} · {p.get('elapsed_s', 0)}s"
            ),
            (
                f"Requirements: {len(p.get('explicit_requirements') or [])} explicit, {len(p.get('inferred_requirements') or [])} inferred"
                f" · conflicts {len(p.get('conflicts') or [])} · actions {len(p.get('actions') or [])} (none run yet)"
                f" · inert pasted commands {len(p.get('inert_evidence') or [])}"
            ),
        ]
        for a in (p.get("actions") or [])[:8]:
            lines.append(f"  {('[' + str(a.get('kind')) + ']'):<10} {str(a.get('text'))[:110]}")
        for n in (p.get("advance_notes") or [])[-3:]:
            lines.append(f"  advance: {n[:120]}")
        if blk:
            lines.append("Approval BLOCKED: " + " · ".join(blk[:4]))
        else:
            lines.append("Ready: press F6 (Fold: the F6 touch key) to approve this revision once. Enter never approves.")
        lines.append(f"Review: {mpath}  · JSON: {jpath}")
        lines.append("/proposal show · /proposal reject · /proposal reload (after editing the JSON) · type a correction to revise")
        return "\n".join(lines)
