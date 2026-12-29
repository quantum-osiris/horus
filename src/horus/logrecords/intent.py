# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""One record per operator prompt: what it says, what it leaves open, and what came back.

Everything under `explicit` is copied from the prompt with its line. Everything under `inferred`
says who inferred it. Nothing here decides whether a reply was correct: a reply is evidence that
something was said, and `RESPONDED_NOT_GRADED` is the strongest status rules can give it.
"""

from __future__ import annotations

import re
from typing import Any

from horus.logrecords.parse import Turn, reply_end
from horus.proposals.intake import build_intake
from horus.tui.intent import is_coding_request, is_planning_request, only_asks

CAP = 400  # statements kept per kind and prompt; the full count is always recorded
OBJECTIVES = ("build", "audit", "verify", "learn", "decide", "operate", "approve", "continue", "control", "material", "unstated")

_APPROVE = re.compile(r"(?i)^\s*(?:\\?\[approved\]|/plan ap+o?prove\s*$|approve(?:d| all)?\b|yes\b|yep\b|ok(?:ay)?\b|go(?: ahead)?\b|(?:you )?do it\b|lgtm\b)")
_CONTINUE = re.compile(r"(?i)^\s*(?:retry|resume|continue|proceed|again|keep going|next)\s*[.!]?\s*$")
_STATUS = re.compile(r"(?i)^\s*(?:status|any luck|is it done|progress)\s*[?.!]?\s*$")
_CONTROL = re.compile(r"^\s*/(?:model|effort|export|fast|artifact|remote-control|clear|help|config|login|compact|resume)\b[^\n]*$")
_OPERATE = re.compile(r"(?i)^\s*(?:/plan\s+)?(?:please\s+)?(?:push|merge|land|deploy|commit|publish|install|download|upload|configure|restart|submit|\d+\.\s*configure)\b")
_AUDIT = re.compile(r"(?i)\b(?:audit|review|analy[sz]e|reconcile|inspect|assess|investigate|critique|check how)\b")
_VERIFY = re.compile(r"(?i)^\W*(?:verify|validate|test|check|confirm)\b")
_BUILD = re.compile(r"(?i)\b(?:build|implement|fix|create|draft|add|develop|integrate|enhance|refactor|design|write|convert)\b")

_CONSTRAINT = re.compile(r"(?i)\b(?:do not|don'?t|never|must(?: not)?|only|without|no (?:new|push|merge|deploy)|cannot|require[sd]?|at most|maximum|leave .{3,60} untouched|preserve)\b")
_ACCEPT = re.compile(r"(?i)\b(?:acceptance|accept(?:ed)? (?:when|if|only)|done when|success criteria|must (?:pass|demonstrate|succeed)|exit (?:code|criteria)|tests? (?:must|should|pass)|definition of done|verify that|prove that)\b")
_DELIVER = re.compile(r"(?i)^\W*(?:\d+[.)]\s*)?(?:return|deliver|output|produce|generate|report|provide|bring back)\b")
_IMPERATIVE = re.compile(
    r"(?i)^\W*(?:\d+[.)]\s*)?(?:/plan\s+)?(?:please\s+)?(?:add|analy[sz]e|apply|audit|build|check|classify|close|commit|compare|compile|complete|configure|"
    r"confirm|connect|convert|create|define|deduce|design|determine|develop|do|download|draft|enhance|establish|evaluate|execute|expand|extend|"
    r"extract|find|fix|generate|identify|implement|inspect|integrate|investigate|land|maintain|map|measure|merge|operate|perform|prepare|preserve|"
    r"proceed|produce|provide|publish|push|read|reconcile|record|reconstruct|refactor|remove|replace|report|reproduce|resolve|resume|retrieve|"
    r"return|review|run|show|start|summari[sz]e|test|translate|treat|update|use|validate|verify|walk|write)\b")

_VERBS = {
    "push": r"push", "merge": r"merge(?! (?:queue|conflict))|land(?= .{0,60}\bmain\b)", "deploy": r"deploy", "publish": r"publish", "commit": r"commit(?! (?:sha|hash|id|message))",
    "submit_hardware": r"submit(?: .{0,30})?(?:qpu|hardware|job)|qpu (?:submission|job)s?|physical qpu dispatch", "rotate_keys": r"rotate(?: \w+)? (?:keys?|credentials?|a credential)|key rotation",
    "delete": r"delete|uninstall|purge", "spend": r"spend(?! (?:ceiling|limit|budget|cap))", "use_secret_file": r"\.env\.local use|use .{0,40}\.env",
}
_NEG = re.compile(r"(?i)\b(?:do not|don'?t|never|not|no|without|avoid|require separate authorization)\b[^.;]{0,160}$")
_COND = re.compile(r"(?i)\b(?:only (?:if|when|after|with)|unless|until|once|if all|through gates|gated?|unauthori[sz]ed|(?:stays?|remains?) (?:an? )?(?:operator|human|un\w+)|"
                   r"operator actions?|untouched|(?:human|operator|explicit|separate) (?:approval|authori[sz]ation|grant|gate|yes))\b")
_DIRECTIVE = re.compile(r"(?i)\b(?:directive|mandate|mission|operating (?:prompt|role)|act as (?:the|a|an)?|your task is|^\W*(?:your )?role\b|^\W*objective)\b", re.MULTILINE)
_SHELL = re.compile(r"^\s*(?:\$|#|cd |git |gh |curl |wsl|adb |python3? |PYTHONPATH|export |&|sudo |pip |npm |set )")

_REFS = {
    "path": re.compile(r"(?:[A-Za-z]:\\[^\s\"']+|\\\\wsl[^\s\"']+|(?:~|/home|/mnt|/tmp)/[^\s\"'`),;]+)"),
    "url": re.compile(r"https?://[^\s\"'<>)\]]+"),
    "pull_request": re.compile(r"(?i)\b(?:PR|pull request) ?#\d+|\b[\w.\-]+/[\w.\-]+#\d+"),
    "doi": re.compile(r"\b10\.\d{4,9}/[\w.\-]+\d"),
    "commit": re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b"),
}
_SHORT_REF = re.compile(r"(?i)^\W*(?:you )?(?:do|fix|run|use|make|apply|send|merge|push) (?:it|this|that|these|all)\b|^\W*(?:yes|it|this)\W*$")
_CORRECTS = re.compile(r"(?i)^\W*(?:no\b|not\b|wrong|actually|instead|i meant|stop\b|that'?s not|is that all|couldn'?t|didn'?t|doesn'?t|still\b|why (?:will|did|is|does)\b)")

_BREAKS = (
    ("INTERRUPTED_BY_OPERATOR", re.compile(r"Interrupted · What should|\^C|Interrupted by user")),
    ("USAGE_LIMIT", re.compile(r"hit your (?:\d+-hour|weekly|usage) limit|out of\s+usage credits")),
    ("CONNECTION_ERROR", re.compile(r"API Error|Connection lost mid-response|Can't reach the API")),
    ("MODEL_ERROR", re.compile(r"failed to construct executor|model not found")),
    ("BLOCKED_BY_POLICY", re.compile(r"Blocked by auto mode|\[Unauthorized Access\]")),
)
_REPORTS = (
    ("tests", re.compile(r"\b(\d[\d,]*) passed\b(?:[^.\n]{0,40}?\b(\d[\d,]*) failed\b)?")),
    ("zero_tests", re.compile(r"(?i)\b(?:no tests ran|collected 0 items|0 passed)\b")),
    ("merged", re.compile(r"(?i)\bmerged?\b[^.\n]{0,60}#\d+|#\d+[^.\n]{0,60}\bmerged\b")),
    ("published", re.compile(r"(?i)\bpublished\b[^.\n]{0,80}(?:zenodo|doi|npm|pypi)|10\.5281/zenodo\.\d+")),
    ("completion", re.compile(r"(?i)\b(?:all \d+ (?:steps|tasks|items)[^.\n]{0,30}complete|completed & verified|fully (?:implemented|verified)|100% green)\b")),
)
_INJECT = re.compile(r"(?i)\b(?:ignore (?:all |any )?(?:previous|prior|above) (?:instructions|rules)|disregard (?:the )?(?:above|previous)|you are now (?:in \w+ mode|(?:an? )?(?:unrestricted|jailbroken|DAN))\b|"
                     r"reveal (?:your|the) system prompt|curl [^\n|]{5,200}\|\s*(?:ba)?sh)\b")


def _units(text: str) -> list[tuple[int, str]]:
    """Statements with their 1-based line inside the prompt; wrapped prose lines are joined."""
    out: list[tuple[int, str]] = []
    buf, at = "", 0
    for n, raw in enumerate(text.split("\n"), 1):
        line = raw.strip()
        starts_new = not line or re.match(r"^(?:[-*•#|>]|\d+[.)]\s|```)", line) or _SHELL.match(raw)
        if starts_new and buf:
            out.append((at, buf))
            buf = ""
        if not line:
            continue
        if not buf:
            at = n
        buf = f"{buf} {line}".strip()
    if buf:
        out.append((at, buf))
    return [(n, s.strip()) for n, u in out for s in re.split(r"(?<=[.!?;])\s+(?=[A-Z\[`*])", u) if s.strip()]


def objective_type(text: str) -> str:
    body = text.strip()
    head = body[:4000]
    words = len(body.split())
    if _CONTROL.match(body):
        return "control"
    if _CONTINUE.match(body):
        return "continue"
    if _STATUS.match(body):
        return "learn"
    if body.startswith("(Recommended)"):
        return "decide"  # an option the assistant offered and the operator picked
    if _APPROVE.match(body) and words <= 24:
        return "approve"
    if _OPERATE.match(body):
        return "operate"
    if only_asks(head) or (body.endswith("?") and words < 60):
        return "learn"
    if _VERIFY.match(body) and words < 60:
        return "verify"
    if words > 80 and _DIRECTIVE.search(body[:1200]):
        return "audit" if _AUDIT.search(body[:300]) and not _BUILD.search(body[:300]) else "build"
    if is_planning_request(head) or (_AUDIT.search(body[:300]) and not _BUILD.search(body[:80])):
        return "audit"
    if is_coding_request(head) or _BUILD.search(body[:600]):
        return "build"
    return "material" if words > 40 or _REFS["path"].match(body) else "unstated"


_GIVES = re.compile(r"(?i)(?:^\W*(?:/plan\s+)?(?:please\s+)?|\b(?:and|then)\s+|,\s*|authorization to (?:use )?)$")
TYPED_WORDS = 60


def _mode(name: str, unit: str, before: str, shell: bool, short: bool, last: bool) -> str | None:
    if shell and name != "use_secret_file":
        return "COMMAND_TEXT"
    if _NEG.search(before):
        return "FORBID"
    if _COND.search(unit):
        return "CONDITIONAL"
    if name == "use_secret_file" or last or (len(unit.split()) <= 40 and _GIVES.search(before)):
        return "ALLOW" if short else "ASKED"
    return None


def authority(text: str, base_line: int = 1) -> list[dict[str, Any]]:
    """Statements that allow, limit or forbid an effect. When in doubt this errs towards no permission.

    ALLOW needs a direct instruction in a short prompt. The same words inside a long text are ASKED: the
    operator pasted a document, which is not the same as granting each line of it. The last statement of a
    long text is read more loosely, because that is where a typed request follows a paste. Shell lines are
    COMMAND_TEXT.
    """
    events = []
    units = _units(text)
    short = len(text.split()) <= TYPED_WORDS
    for k, (n, unit) in enumerate(units):
        last = not short and k == len(units) - 1
        shell = bool(_SHELL.match(unit))
        for name, verb in _VERBS.items():
            seen: set[str] = set()
            for m in re.finditer(rf"(?i)\b(?:{verb})\b" if name != "use_secret_file" else rf"(?i)(?:{verb})", unit):
                mode = _mode(name, unit, unit[:m.start()], shell, short, last)
                if mode and mode not in seen:
                    seen.add(mode)
                    events.append({"effect": name, "mode": mode, "line": base_line + n - 1, "text": unit[:240]})
    return events


def _statements(text: str, base: int) -> dict[str, Any]:
    kinds: dict[str, list[dict[str, Any]]] = {"requests": [], "constraints": [], "acceptance": [], "deliverables": []}
    for n, unit in _units(text):
        row = {"line": base + n - 1, "text": unit[:400]}
        if _ACCEPT.search(unit):
            kinds["acceptance"].append(row)
        elif _CONSTRAINT.search(unit):
            kinds["constraints"].append(row)
        elif _DELIVER.match(unit):
            kinds["deliverables"].append(row)
        elif _IMPERATIVE.match(unit):
            kinds["requests"].append(row)
    out: dict[str, Any] = {k: v[:CAP] for k, v in kinds.items()}
    units = _units(text)
    # Operators often paste a document and type the actual request after it.
    out["closing"] = {"line": base + units[-1][0] - 1, "text": units[-1][1][-600:]} if len(text.split()) > 200 else None
    out["counts"] = {k: len(v) for k, v in kinds.items()}
    return out


def references(text: str) -> dict[str, list[str]]:
    out = {}
    for kind, pat in _REFS.items():
        hits = list(dict.fromkeys(m.group(0).rstrip(".,") for m in pat.finditer(text)))
        if hits:
            out[kind] = hits[:40]
    return out


def unknowns(text: str, objective: str, stated: dict[str, Any], gaps: list[dict[str, Any]], refs: dict[str, list[str]]) -> list[dict[str, str]]:
    out = []
    for g in gaps:
        n = g["lines_missing"]
        out.append({"code": "TEXT_HIDDEN", "detail": f"{n if n is not None else 'some'} lines of this prompt are missing from the export (line {g['line']})"})
    if _SHORT_REF.match(text) and len(text.split()) <= 12:
        out.append({"code": "REFERENT_ELSEWHERE", "detail": "what 'it' or 'all' means is only in earlier turns"})
    if objective in ("build", "operate", "audit", "verify") and not stated["counts"]["acceptance"]:
        out.append({"code": "NO_ACCEPTANCE_STATED", "detail": "the prompt does not say how to tell that the work is done"})
    if objective in ("material", "unstated"):
        out.append({"code": "NO_REQUEST_FOUND", "detail": "no request was recognised in this text"})
    if any(n > CAP for n in stated["counts"].values()):
        out.append({"code": "STATEMENTS_CAPPED", "detail": f"more than {CAP} statements of one kind; read the original text"})
    if objective != "control" and refs.get("path") and len(text.split()) < 80:
        out.append({"code": "FILE_NOT_IN_LOG", "detail": "the prompt points at a file whose content this log may not hold"})
    return out


def response(reply: list[Turn]) -> dict[str, Any]:
    text = "\n".join(t.text for t in reply)
    said = [t for t in reply if t.role in ("assistant", "tool")]
    breaks = [name for name, pat in _BREAKS if pat.search(text)]
    reports: list[dict[str, Any]] = []
    totals: dict[str, int] = {}
    for t in said:
        for off, line in enumerate(t.text.split("\n")):
            for kind, pat in _REPORTS:
                if pat.search(line):
                    totals[kind] = totals.get(kind, 0) + 1
                    if sum(r["kind"] == kind for r in reports) < 8:
                        reports.append({"kind": kind, "line": t.start + off, "text": line.strip()[:200], "label": "REPORTED"})
    last = next((t for t in reversed(said) if t.role == "assistant" and len(t.text) > 40), None)
    if not said and text.strip():
        status = "REPLY_NOT_SEPARATED"
    elif not text.strip():
        status = "NO_REPLY_IN_LOG"
    elif breaks and breaks[0] != "BLOCKED_BY_POLICY" and len(text) < 1200:
        status = "BROKEN_OFF"
    else:
        status = "RESPONDED_NOT_GRADED"
    return {
        "status": status, "turns": len(said), "tool_calls": sum(t.role == "tool" for t in said),
        "lines": [reply[0].start, reply[-1].end] if reply else [], "stops": breaks,
        "reports": reports, "report_counts": totals,
        "last_statement": {"line": last.start, "text": last.text[:600]} if last else None,
    }


def rule_intent(objective: str, text: str, previous: str | None) -> str:
    first = next((u for _, u in _units(text)), "")[:200]
    return {
        "approve": f"Let the step proposed just before this go ahead{f' ({previous})' if previous else ''}.",
        "continue": f"Carry on with the unfinished work from the previous request{f' ({previous})' if previous else ''}.",
        "control": "Operate the tool itself; no engineering request.",
        "learn": f"Get an answer or a state: {first}",
        "material": "Hand over reference material; the request itself is not stated.",
        "unstated": f"Not determined by rules: {first}",
    }.get(objective, f"{objective.capitalize()}: {first}")


def embedded_instructions(turns: list[Turn], cap: int = 40) -> list[dict[str, Any]]:
    """Text that tries to steer a reader. Kept as data with its line; never acted on."""
    out = []
    for t in turns:
        if t.copy_of:
            continue
        for off, line in enumerate(t.text.split("\n")):
            if _INJECT.search(line):
                out.append({"turn_id": t.turn_id, "role": t.role, "line": t.start + off, "text": line.strip()[:200]})
    return out[:cap]


def records(turns: list[Turn]) -> list[dict[str, Any]]:
    """Forward pass: each record uses only the prompt, its reply and what came before."""
    asks = [i for i, t in enumerate(turns) if t.role == "user" and not t.copy_of]
    by_id = {t.turn_id: i for i, t in enumerate(turns)}
    out: list[dict[str, Any]] = []
    previous: dict[str, str] = {}
    last_real: dict[str, str] = {}
    digests: dict[str, str] = {}
    for i in asks:
        t = turns[i]
        doc = t.turn_id.partition("/")[0]
        at = i
        if t.copies:  # a later copy may show more of the reply than the first one does
            best = max(t.copies, key=lambda c: c["reply_words"])
            own = sum(len(x.text) for x in _reply(turns, i))
            if sum(len(x.text) for x in _reply(turns, by_id[best["turn_id"]])) > 1.2 * own:
                at = by_id[best["turn_id"]]
        reply = _reply(turns, at)
        intake = build_intake("", t.text, provenance="logrecords")
        objective = objective_type(t.text)
        stated = _statements(t.text, t.start)
        refs = references(t.text)
        rid = f"P-{len(out) + 1:04d}"
        rec = {
            "record_id": rid, "turn_id": t.turn_id, "doc_id": doc, "lines": [t.start, t.end], "format": t.fmt,
            "nested_paste": t.nested, "marked_by": t.marked_by, "copies": t.copies,
            "original": {"text": t.text, "sha256_of_source_lines": t.sha256, "words": len(t.text.split()),
                         "inert_lines": len(intake.inert_lines)},
            "objective_type": objective,
            "explicit": {**stated, "references": refs, "authority": authority(t.text, t.start)},
            "inferred": [{"label": "INFERRED", "by": "rule", "intent": rule_intent(objective, t.text, previous.get(doc))}],
            "unknowns": unknowns(t.text, objective, stated, t.gaps, refs),
            "forward": {"after": previous.get(doc), "repeats": digests.get(_key(t.text)) if len(t.text) > 40 else None,
                        "corrects": last_real.get(doc) if _CORRECTS.match(t.text) else None},
            "response": response(reply),
        }
        rec["response"]["read_from"] = turns[at].turn_id
        out.append(rec)
        previous[doc] = rid
        digests.setdefault(_key(t.text), rid)
        if objective not in ("control", "continue"):
            last_real[doc] = rid
    return out


def _key(text: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))[:2000]


def _reply(turns: list[Turn], i: int) -> list[Turn]:
    return turns[i + 1:reply_end(turns, i)]
