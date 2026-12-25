# SPDX-License-Identifier: Apache-2.0
"""Durable, versioned proposals outside any target repository (HORUS_HOME/proposals/<id>/rev-N.{json,md})."""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path
from typing import Any

from horus.config import get_horus_home
from horus.db import utc_now_iso
from horus.quality.acceptance import jcs_sha256

LIST_FIELDS = (
    "explicit_requirements", "inferred_requirements", "exclusions", "assumptions", "constraints",
    "conflicts", "questions", "actions", "files", "permissions", "risks", "tests", "rollback",
    "dependencies", "inert_evidence",
)
KNOWN_NODES = {"alpha": "Node Alpha", "beta": "Node Beta"}


def _digest_view(p: dict[str, Any]) -> dict[str, Any]:
    """The part of a proposal an approval binds to: everything but bookkeeping."""
    skip = {"digest", "created_at", "revision_note", "status", "progress", "model_calls", "elapsed_s"}
    return {k: v for k, v in p.items() if k not in skip}


def proposal_digest(p: dict[str, Any]) -> str:
    return jcs_sha256(_digest_view(p))


def blockers(p: dict[str, Any]) -> list[str]:
    """Reasons approval is not possible for this revision. An empty list means it can be reviewed for approval."""
    out: list[str] = []
    cov = p.get("coverage") or {}
    if not cov.get("complete"):
        out.append(f"input coverage incomplete ({cov.get('covered_lines', 0)}/{cov.get('total_lines', 0)} lines)")
    node = str(p.get("target_node") or "").strip().lower()
    if node not in KNOWN_NODES:
        out.append("target node is not decided (Node Alpha or Node Beta)")
    if not str(p.get("workspace") or "").strip():
        out.append("target workspace is not identified")
    for q in p.get("questions") or []:
        if isinstance(q, dict) and q.get("material") and not q.get("resolved"):
            out.append(f"open question: {q.get('text', '')}")
    if not p.get("actions"):
        out.append("no ordered actions")
    if not p.get("rollback"):
        out.append("no rollback")
    if not p.get("tests"):
        out.append("no tests")
    return out


def render_markdown(p: dict[str, Any]) -> str:
    def items(key: str) -> list[str]:
        rows = []
        for it in p.get(key) or []:
            if isinstance(it, dict):
                lines = it.get("lines") or []
                ref = f" (L{', L'.join(str(x) for x in lines[:6])})" if lines else ""
                src = f" [{it['source']}]" if it.get("source") else ""
                rows.append(f"- {it.get('text') or it.get('description') or json.dumps(it, sort_keys=True)}{ref}{src}")
            else:
                rows.append(f"- {it}")
        return rows or ["- (none)"]

    blk = blockers(p)
    cov = p.get("coverage") or {}
    md = [
        f"# {p.get('title') or 'Untitled proposal'}",
        "",
        f"Proposal `{p['id']}` · revision {p['revision']} · digest `{p.get('digest', '')[:16]}`",
        (
            f"Status: {p.get('status', 'draft')} · target: {KNOWN_NODES.get(str(p.get('target_node')).lower(), 'UNDECIDED')}"
            f" · workspace: `{p.get('workspace') or 'UNIDENTIFIED'}` · model: `{p.get('model', '')}`"
        ),
        (
            f"Input: {cov.get('total_lines', 0)} lines, {p.get('input_bytes', 0)} bytes, sha256 `{str(p.get('input_sha256', ''))[:16]}`;"
            f" covered {cov.get('covered_lines', 0)}/{cov.get('total_lines', 0)} in {len(cov.get('chunks') or [])} chunk(s)"
        ),
        "",
        "## Goal",
        str(p.get("goal") or "(not established)"),
    ]
    for title, key in (
        ("Explicit requirements", "explicit_requirements"), ("Inferred requirements", "inferred_requirements"),
        ("Exclusions", "exclusions"), ("Constraints", "constraints"), ("Assumptions", "assumptions"),
        ("Conflicts and corrections", "conflicts"), ("Open questions", "questions"), ("Dependencies", "dependencies"),
        ("Ordered actions (not executed before approval)", "actions"), ("Files", "files"),
        ("Permissions", "permissions"), ("Risks", "risks"), ("Tests", "tests"), ("Rollback", "rollback"),
        ("Pasted commands kept inert", "inert_evidence"),
    ):
        md += ["", f"## {title}", *items(key)]
    md += ["", "## Cost", str(p.get("cost") or "local inference only; no paid or remote calls"), "", "## Approval"]
    md += [f"- BLOCKED: {b}" for b in blk] if blk else ["- Ready for one-time approval of exactly this revision (dedicated key F6)."]
    hist = p.get("history") or []
    if hist:
        md += ["", "## Revision history", *[f"- rev {h['revision']}: {h['note']} (`{h['digest'][:12]}`)" for h in hist]]
    return "\n".join(md) + "\n"


class ProposalStore:
    def __init__(self, root: Path | None = None) -> None:
        self.root = Path(root) if root else get_horus_home() / "proposals"
        self.root.mkdir(parents=True, exist_ok=True)
        os.chmod(self.root, 0o700)

    def _dir(self, pid: str) -> Path:
        if not pid.startswith("prop_") or "/" in pid or ".." in pid:
            raise ValueError(f"bad proposal id {pid!r}")
        return self.root / pid

    def new_id(self) -> str:
        return f"prop_{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}_{secrets.token_hex(3)}"

    def save(self, p: dict[str, Any], note: str) -> dict[str, Any]:
        """Write a new immutable revision; returns the stored proposal (with digest and history)."""
        d = self._dir(p["id"])
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        prev = self.load(p["id"]) if (d / "current").exists() else None
        p = dict(p)
        for k in LIST_FIELDS:
            p.setdefault(k, [])
        p["revision"] = (prev["revision"] + 1) if prev else 1
        hist = list((prev or {}).get("history") or [])
        p["created_at"] = utc_now_iso()
        p["revision_note"] = note
        p["status"] = "ready_for_review" if not blockers(p) else "needs_input"
        p["history"] = hist  # earlier revisions only; this one's digest excludes itself
        p["digest"] = proposal_digest(p)
        p["history"] = hist + [{"revision": p["revision"], "note": note, "digest": p["digest"], "at": p["created_at"]}]
        base = d / f"rev-{p['revision']}"
        for suffix, body in ((".json", json.dumps(p, indent=2, sort_keys=True)), (".md", render_markdown(p))):
            tmp = base.with_suffix(suffix + ".tmp")
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(body)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, base.with_suffix(suffix))
        tmp = d / "current.tmp"
        tmp.write_text(str(p["revision"]), encoding="utf-8")
        os.replace(tmp, d / "current")
        return p

    def load(self, pid: str, revision: int | None = None) -> dict[str, Any]:
        d = self._dir(pid)
        rev = revision or int((d / "current").read_text(encoding="utf-8").strip())
        return json.loads((d / f"rev-{rev}.json").read_text(encoding="utf-8"))

    def paths(self, p: dict[str, Any]) -> tuple[Path, Path]:
        base = self._dir(p["id"]) / f"rev-{p['revision']}"
        return base.with_suffix(".json"), base.with_suffix(".md")

    def mark(self, pid: str, status: str) -> None:
        (self._dir(pid) / "state").write_text(status, encoding="utf-8")

    def state(self, pid: str) -> str:
        f = self._dir(pid) / "state"
        return f.read_text(encoding="utf-8").strip() if f.exists() else "open"

    def latest_open(self, workspace: str) -> dict[str, Any] | None:
        """The newest proposal for this workspace that was neither rejected nor executed (restored after restart)."""
        cands = sorted((x for x in self.root.glob("prop_*") if (x / "current").exists()), reverse=True)
        for d in cands:
            if self.state(d.name) != "open":
                continue
            try:
                p = self.load(d.name)
            except (OSError, ValueError):
                continue
            if p.get("origin_workspace") == workspace:
                return p
        return None

    def reload_edited(self, pid: str) -> dict[str, Any]:
        """Operator edited the current rev JSON by hand: validate and save it as a new revision."""
        cur = self.load(pid)
        jpath, _ = self.paths(cur)
        edited = json.loads(jpath.read_text(encoding="utf-8"))
        if edited.get("id") != pid:
            raise ValueError("edited proposal id does not match")
        # The file on disk may have been edited in place; compare against the recorded digest.
        if proposal_digest({**edited, "history": cur["history"][:-1]}) == cur["digest"]:
            raise ValueError("no change in the edited file")
        edited["history"] = cur["history"]
        return self.save(edited, "operator edited the proposal file")
