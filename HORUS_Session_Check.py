#!/usr/bin/env python3
"""Read two HORUS journals offline. Never runs HORUS, Git, a model, or a command.
Run on the node and OS account that hosted the session, e.g.
    python3 -IB HORUS_Session_Check.py
    python3 -IB HORUS_Session_Check.py --home ~/.horus --session hsess_2af2d9ca1df0
Only structured event metadata is reported. Model prose is never counted as evidence.
Exit 2 indicates missing, unsafe, changing, oversized or malformed inputs.
"""
import argparse
from collections import Counter, deque
import json
import os
from pathlib import Path
import re
import stat

TARGET = "AGILE/Backlog/Mistral Vibe v3.2.6 coding session.txt"
WRITES = ("apply_edit", "write_file", "replace_symbol", "insert_import", "add_symbol",
          "apply_multi_edit", "generate_regression_tests")
MAX_LINE, MAX_FILE = 4 * 1024**2, 256 * 1024**2


def obj(x):
    return x if isinstance(x, dict) else {}


def string(x):
    return x if isinstance(x, str) else ""


def hit(name):
    # Only exact repository-relative path components count.
    return any(p.strip().removeprefix("./") == TARGET
               for p in string(name).replace("\\", "/").split(", "))


def events(path, counts, sid, label):
    seen = set()
    if path.is_symlink() or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("unsafe file type")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    with os.fdopen(os.open(path, flags), "rb") as f:
        first = os.fstat(f.fileno())
        if not stat.S_ISREG(first.st_mode) or first.st_size > MAX_FILE:
            raise ValueError("unsafe type or size")
        while f.tell() < first.st_size:
            line = f.readline(min(MAX_LINE + 1, first.st_size - f.tell()))
            if not line:
                raise ValueError("file shortened")
            if len(line) > MAX_LINE:
                raise ValueError("oversized line")
            counts["lines"] += 1
            try:
                row = json.loads(line)
                if not isinstance(row, dict):
                    raise ValueError("non-object")
            except (ValueError, UnicodeError, RecursionError):
                counts["invalid"] += 1
                continue
            if label == "protocol":
                eid = string(row.get("event_id"))
                if (row.get("session_id") != sid or row.get("schema_version") != "horus.protocol.v1"
                        or not re.fullmatch("hev_[a-f0-9]{14}", eid) or eid in seen):
                    counts["invalid"] += 1
                    continue
                seen.add(eid)
            yield counts["lines"], row
        end = os.fstat(f.fileno())
        if (first.st_size, first.st_mtime_ns) != (end.st_size, end.st_mtime_ns):
            counts["changed_during_read"] += 1


def protocol(n, row, c, recent):
    kind, p = string(row.get("event_type")), obj(row.get("payload"))
    if not kind or not isinstance(row.get("payload"), dict):
        c["invalid"] += 1
        return
    if kind == "message.submitted":
        c["requests"] += 1
    if kind == "verification.completed":
        c["verification_events"] += 1
        if p.get("deterministic_receipt_id"):
            c["with_deterministic_receipt_id"] += 1
    if kind == "error.structured" and "GPU contention at /api/ps" in string(p.get("message")):
        c["residency_blocks"] += 1
        recent.append(f"  L{n}  /api/ps residency block")
    if kind not in ("tool.executing", "tool.completed"):
        return
    name = string(p.get("tool_name"))
    if name not in WRITES or not hit(p.get("target")):
        return
    if kind == "tool.executing":
        c["target_edit_starts"] += 1
        state = "started"
        if p.get("authorization_state") == "READ_ONLY_POLICY":
            state += " under read-only policy"
    else:
        c["target_edit_results"] += 1
        result = string(p.get("output")) or string(p.get("summary"))
        if p.get("denied") is True:
            state = "denial flag set"
        elif p.get("ok") is False:
            state = "failed"
        elif p.get("ok") is True and result.startswith("SKIPPED (already applied"):
            state = "skipped replay"
        elif p.get("ok") is True:
            state = "tool reported success"
        else:
            state = "unknown result"
        c[state] += 1
        if p.get("ok") is False and re.search(r"permission[ _]denied|errno 13\b", result, re.I):
            state += " (permission error text)"
        if any(s == f"--- a/{TARGET}" for s in string(p.get("diff")).splitlines()):
            c["target_diff_headers"] += 1
            state += " (diff header)"
    recent.append(f"  L{n}  {name}  {state}")


def engine(n, row, c, recent, pending):
    kind = string(row.get("event"))
    if not kind:
        c["invalid"] += 1
        return
    if kind == "llm_turn":
        for call in row["tool_calls"] if isinstance(row.get("tool_calls"), list) else []:
            fn = obj(obj(call).get("function"))
            if fn.get("name") not in WRITES:
                continue
            args = fn.get("arguments")
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (ValueError, RecursionError):
                    args = None
            if not isinstance(args, dict):
                c["unparsed_edit_proposals"] += 1
                continue
            edits = args.get("edits")
            if hit(args.get("path")) or (isinstance(edits, list) and any(hit(obj(x).get("path")) for x in edits)):
                token = string(call.get("id"))
                if 0 < len(token) < 100:
                    pending[(token, fn["name"])] = True
                c["target_edit_proposals"] += 1
                recent.append(f"  L{n}  target edit proposed")
    if kind == "tool_result" and row.get("name") in WRITES:
        pair = (string(row.get("call_id")), row["name"])
        if pending.pop(pair, False):
            status = "ok" if row.get("ok") is True else "failed" if row.get("ok") is False else "unknown"
            if string(row.get("content")).startswith("SKIPPED (already applied"):
                status = "skipped replay"
            if row.get("deduplicated") is True:
                status += " (result reused)"
            c["matched_target_results"] += 1
            recent.append(f"  L{n}  edit tool result {status}")
        else:
            c["other_or_unmatched_edit_results"] += 1
    if kind == "applied_action" and row.get("tool_name") in WRITES:
        c["all_applied_edit_records"] += 1
        if hit(row.get("summary")):
            c["target_applied_records"] += 1
            recent.append(f"  L{n}  target applied_action")
    if kind == "session_end":
        stats = obj(row.get("stats"))
        runs = stats.get("test_runs")
        c["run_summaries"] += 1
        if type(runs) is int and 0 <= runs <= 10**6:
            c["test_runs_reported"] += runs
            outcome = f"engine test_runs={runs}"
        else:
            c["unknown_test_counts"] += 1
            outcome = "engine test count unavailable"
        recent.append(f"  L{n}  {outcome}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=Path(os.getenv("HORUS_HOME", "").strip() or "~/.horus"))
    parser.add_argument("--session", default="hsess_2af2d9ca1df0")
    args = parser.parse_args()
    if not re.fullmatch("hsess_[a-f0-9]{12}", args.session):
        parser.error("expected hsess_ followed by 12 lowercase hex digits")
    folder = args.home.expanduser() / "tui_sessions"
    print(args.session, "\nTarget", TARGET)
    partial = False
    for label, handler, keys in (
        ("protocol", protocol, "requests target_edit_starts target_edit_results target_diff_headers residency_blocks"),
        ("engine", engine, "target_edit_proposals target_applied_records run_summaries"),
    ):
        counts = Counter(dict.fromkeys(keys.split(), 0))
        recent = deque(maxlen=24)
        pending = {}
        print("\n" + label + " journal")
        try:
            if folder.is_symlink():
                raise ValueError("unsafe folder")
            for n, row in events(folder / f"{args.session}.{label}.jsonl", counts, args.session, label):
                if label == "engine":
                    handler(n, row, counts, recent, pending)
                else:
                    handler(n, row, counts, recent)
        except (OSError, ValueError) as e:
            print("  incomplete or unreadable", type(e).__name__)
            partial = True
        if counts["invalid"] or counts["changed_during_read"] or not counts["lines"]:
            partial = True
        if recent:
            print("  Last 24 matching events at most, by journal line")
            print(*recent, sep="\n")
        if counts["lines"]:
            print("  " + json.dumps(dict(counts), sort_keys=True))
    print("\nCounts cover the session. The same action may appear in both journals.")
    print("Protocol IDs are checked. Engine linkage uses the filename only. No signature verification.")
    print("A proposal or start does not establish a write. An applied record describes a past action.")
    print("Zero matches cannot prove unchanged bytes. Worker logs, aliases and long targets may be missing.")
    print("Engine test counts do not establish pass/fail. No prompts, outputs or diff bodies are printed.")
    if partial:
        print("INCOMPLETE — check the local account, HORUS_HOME, session and journal availability.")
    return 2 if partial else 0


if __name__ == "__main__":
    raise SystemExit(main())
