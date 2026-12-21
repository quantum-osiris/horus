#!/usr/bin/env python3
"""Read-only WSL/Linux check for the HORUS planning incident of 2026-12-20.

Run with python3 -I -B. No HORUS imports, inference, shell execution, data upload,
repository scan, writes or repairs. Output is a JSON summary, never raw journal
lines, command contents, file contents or session credentials. A result is an
observation, not a grant to revert any file. Uses the Python standard library and
local Git. A zero exit means the check ran, not that the checkout is healthy.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

INCIDENT = "2f4af2527100412af6cdab8ea47254c3530b058c"
PUBLISHED = "da7f126470f92144294efa43e0e003adb8d30cee"
AUTH = "auth_5c671db4832a"
INIT = "src/horus/research/__init__.py"
TEST = "tests/test_research_functionality.py"
BENCH = "src/horus/benchmarks/competitive.py"
STUB = "f140706857fd2c794479577d6d48491e660dca99ec81a2a0c752aecb2d2775c8"
REFERENCE_INIT = "7c2b206b24cb4ec909e242b7a106059b7be1883247d4b409081d7b171c349387"
# SHA-256 of selected published sources used for the offline reproductions.
SOURCES = {
    "tui/intent.py": "b3c94d4893b0b9a463bce120f44ad77dd097f9d4fb6cc9aa1cd56bbe35a41070",
    "tui/runtime.py": "a75f4e0e8921b25f3045cdb38276db8e0c8623424cd2259c3e55e8ea7dfa8aeb",
    "tui/input/composer.py": "c2d75a349693bc8a339b526e13093f611f90d96e99abd4834644214bb398347d",
    "tui/views/inline.py": "27d6a82238a6f89f046834887cfecc35e25d31585603dfcfeecbd5f5cfa5fe0a",
    "tui/commands/registry.py": "0af569b8da6ca615670c31e2b3c0b59ff47095e83a1ea9c24fa72dce383afe80",
    "tui/state/store.py": "b68074598e6826bdfb33f2e8423550502b600d474d517fdf88ce1e5ec1a3bb29",
    "engine/loop.py": "217466bf0488e9118ea838c65010af98366d3d9d5057c8c2c47ba303f8270682",
    "engine/tools.py": "bfd4e12d8a23b5a1b7dcdee1d56ac833ac524b1c64e12a8e66b514ea4b5b4662",
    "engine/edits.py": "3ca2582b4704794d777154b1619527878a115124bd97847b84f7d520d6cdfafb",
    "engine/repomap.py": "8d201a76035774a2137dcbd2c4d6739ce8a483b03efba87224cc6dec46de5635",
    "assimilated/vibe_checkpoints.py": "6edeb967a24a31f901ef07b8116864a98d7f0b7eab795747208e927c9f02cb0e",
    "quality/originals.py": "6f0732d52403cc6a730059b6ca1f2b34f340dfb02f7404c4f80316ef6091dee8",
    "benchmarks/competitive.py": "2aa9e20c6121be3e7e398f15bbef8f7c69da0b017ae40293cce66653eb21c787",
}
MIB = 1 << 20
OBJECT_ID = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
REQUEST = re.compile(r"req_[0-9a-f]{12,64}")


def git(root, *args):
    env = dict(PATH="/usr/bin:/bin", HOME=str(Path.home()), LC_ALL="C",
               GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_ALLOW_PROTOCOL="", GIT_NO_REPLACE_OBJECTS="1")
    result = subprocess.run(
        ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false",
         "-c", "gc.auto=0", "-C", str(root), *args], env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=5, check=False)
    return result.stdout.rstrip(b"\n") if result.returncode == 0 else None


def identity(root):
    rev = (git(root, "rev-parse", "--verify", "HEAD^{commit}") or b"").decode("ascii")
    if not OBJECT_ID.fullmatch(rev):
        raise ValueError("Cannot read local HEAD")
    ref = git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    return {"commit": rev, "branch": ref.decode("utf-8","replace") if ref else None}


def blobs(root, rev=None):
    args = ["ls-tree", "-z", rev] if rev else ["ls-files", "-z", "--stage"]
    raw = git(root, *args, "--", INIT, TEST, BENCH)
    if raw is None:
        return None
    out = {}
    for item in raw.split(b"\0"):
        if not item:
            continue
        info, name = item.split(b"\t", 1)
        mode, second, third = info.decode("ascii").split()
        name = name.decode("ascii")
        if not mode.startswith("100") or (not rev and third != "0") or name in out:
            out[name] = "conflict_or_nonregular"
        else:
            out[name] = third if rev else second
    return out


def regular(path):
    # Never open a device, pipe or symlink as incident data.
    if path.is_symlink() or any(p.is_symlink() for p in path.parents):
        raise ValueError("symlink")
    if not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("not regular")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise ValueError("not regular")
    return os.fdopen(fd, "rb")


def inspect(path, algo, content=True):
    try:
        with regular(path) as fh:
            a = os.fstat(fh.fileno())
            if not content or a.st_size > MIB:
                return {"bytes": a.st_size, "state": "metadata_only"}
            raw = fh.read(MIB + 1)
            b = path.lstat()
            if a.st_size != len(raw) or (a.st_dev, a.st_ino, a.st_mtime_ns, a.st_size) != (
                    b.st_dev, b.st_ino, b.st_mtime_ns, b.st_size):
                return {"state": "changed_while_reading"}
        blob = b"blob " + str(len(raw)).encode() + b"\0" + raw
        return {"bytes": len(raw), "state": "regular", "sha256": hashlib.sha256(raw).hexdigest(),
                "blob": hashlib.new(algo, blob).hexdigest()}
    except FileNotFoundError:
        return {"state": "absent"}
    except (OSError, ValueError):
        return {"state": "skipped_unsafe_or_unreadable"}


def journals(home, selected, coverage):
    if selected:
        return [selected.expanduser().absolute()]
    base = home / "tui_sessions"
    items = []
    if base.is_symlink() or any(p.is_symlink() for p in base.parents):
        coverage["directory_unavailable"] = True
        return []
    try:
        with os.scandir(base) as it:
            for i, ent in enumerate(it):
                if i >= 8192:
                    coverage["directory_limited"] = True
                    break
                if ent.name.endswith(".protocol.jsonl") and ent.is_file(follow_symlinks=False):
                    items.append((ent.stat(follow_symlinks=False).st_mtime_ns, Path(ent.path)))
    except OSError:
        coverage["directory_unavailable"] = True
    coverage["candidates_seen"] = len(items)
    if len(items) > 128:
        coverage["file_count_limited"] = True
    return [p for _,p in sorted(items, reverse=True)[:128]]


def scan(home, auth, selected):
    coverage = {"files_read": 0, "bytes_read": 0, "skipped_records": 0, "skipped_files": 0}
    matches = []
    cap = 64 * MIB
    for path in journals(home, selected, coverage):
        if coverage["bytes_read"] >= cap or len(matches) >= 8:
            coverage["limited"] = True
            break
        rows, prefix, pending = [], "", set()
        active = False
        bound_request = None
        try:
            with regular(path) as fh:
                fst = os.fstat(fh.fileno())
                remain = min(cap - coverage["bytes_read"], fst.st_size)
                if remain < fst.st_size:
                    coverage["limited"] = True
                coverage["files_read"] += 1
                dropping = False
                while remain:
                    line = fh.readline(min(256*1024, remain))
                    if not line:
                        coverage["changed_during_read"] = True
                        break
                    remain -= len(line)
                    coverage["bytes_read"] += len(line)
                    if dropping or (not line.endswith(b"\n") and (remain or len(line) >= 256*1024)):
                        if not dropping:
                            coverage["skipped_records"] += 1
                        dropping = not line.endswith(b"\n")
                        continue
                    try:
                        ev = json.loads(line)
                    except (ValueError, RecursionError, UnicodeError):
                        coverage["skipped_records"] += 1
                        continue
                    if not isinstance(ev,dict) or not isinstance(ev.get("payload"),dict):
                        coverage["skipped_records"] += 1
                        continue
                    p = ev["payload"]
                    event = ev.get("event_type")
                    seq = ev.get("seq") if type(ev.get("seq")) is int else None
                    aid = ev.get("authorization_id") or p.get("authorization_id")
                    row = {"seq":seq}
                    if aid == auth and event == "auth.requested":
                        raw = p.get("requested_action")
                        prefix = raw[1:].strip()[:64] if isinstance(raw,str) and raw.startswith("!") else ""
                        row.update(event=event, shell=bool(prefix))
                        active = True
                    elif aid == auth and event == "auth.decided":
                        decision = p.get("decision")
                        row.update(event=event, decision=decision if decision in
                                   ("approve_once", "approve_scoped", "deny") else "other")
                        active = True
                    elif event == "message.submitted":
                        text = str(p.get("text","")).split()
                        if p.get("kind") != "chat" or text not in (["/approve",auth],["/approve",auth,"once"],["/approve",auth,"scoped"]):
                            active = False
                            bound_request = None
                            continue
                        row.update(event="approval_text_submitted_as_chat")
                        req = str(ev.get("correlation_id",""))
                        bound_request = req if REQUEST.fullmatch(req) else None
                        if bound_request:
                            rec = home / "request_originals" / (req + ".json")
                            row.update(request_id=req, original_record=inspect(rec, "sha1", False))
                        active = True
                    elif event in ("tool.executing","tool.completed") and p.get("tool_name")=="governed_shell":
                        call_id = str(p.get("call_id") or "")
                        if event == "tool.executing" and active and prefix and p.get("target")==prefix and call_id:
                            pending.add(call_id)
                            row.update(event="shell_started_matching_target_prefix")
                        elif event=="tool.completed" and call_id in pending:
                            pending.discard(call_id)
                            rc = re.match(r"rc=(-?\d{1,8})\b",str(p.get("summary","")))
                            row.update(event="matching_shell_call_finished", rc=int(rc[1]) if rc else None)
                        else:
                            continue
                    elif active and event=="tool.completed" and p.get("tool_name") in ("write_file","apply_edit","run_command"):
                        summary = str(p.get("summary",""))
                        name = p["tool_name"]
                        row.update(event="nearby_"+name, tool_ok=p.get("ok") if type(p.get("ok")) is bool else None)
                        if name=="run_command":
                            rc = re.match(r"exit=(-?\d{1,8})\b",summary)
                            row.update(rc=int(rc[1]) if rc else None)
                        else:
                            row["path"] = next((f for f in (INIT,TEST,BENCH) if f in summary),"other_or_omitted")
                    elif bound_request and event=="task.updated" and p.get("request_id")==bound_request:
                        row.update(event="chat_finished", no_answer=p.get("outcome")=="NO_ANSWER")
                        bound_request, active = None, False
                    else:
                        continue
                    rows.append(row)
                    if len(rows)>=64:
                        coverage["event_count_limited"] = True
                        break
                now = os.fstat(fh.fileno())
                if (fst.st_mtime_ns,fst.st_size) != (now.st_mtime_ns,now.st_size):
                    coverage["changed_during_read"] = True
        except (OSError,ValueError):
            coverage["skipped_files"] += 1
        if rows:
            matches.append({"journal":path.name if re.fullmatch(r"hsess_[0-9a-f]+\.protocol\.jsonl",path.name) else "selected_or_custom", "events":rows})
    return {"coverage":coverage, "matches":matches,
            "note":"Only the decision and exact chat text identify the approval. Nearby tools show sequence. Shell pairing uses target prefix and call ID. Missing evidence is inconclusive."}


def check(root, home, auth, journal):
    root = root.expanduser().resolve(strict=True)
    if root in (Path.home().resolve(),Path(root.anchor)) or git(root,"rev-parse","--show-toplevel")!=os.fsencode(root):
        raise ValueError("Expected a dedicated Git project root")
    before = identity(root)
    algo = "sha1" if len(before["commit"]) == 40 else "sha256"
    trees = {"HEAD":blobs(root,before["commit"]), "index":blobs(root), "incident_commit":blobs(root,INCIDENT)}
    report = {"git":before, "incident_commit":INCIDENT, "observed_files":{}, "attention":[]}
    for rel in (INIT,TEST,BENCH):
        obs = inspect(root/rel,algo)
        for label,mapping in trees.items():
            oid = mapping.get(rel,"absent") if mapping is not None else "unavailable"
            obs[label] = oid
            if "blob" in obs and OBJECT_ID.fullmatch(oid):
                obs["matches_"+label] = obs["blob"] == oid
        report["observed_files"][rel]=obs
        if rel==INIT:
            obs["matches_published_init"] = obs.get("sha256")==REFERENCE_INIT
            if obs.get("bytes")==0:
                report["attention"].append("Research initializer is empty. Preserve it and verify the pre-turn original before recovery.")
        if rel==TEST and obs.get("sha256")==STUB:
            report["attention"].append("Test matches the 491-byte placeholder from the transcript. Verify origin before quarantining it.")
    report["archive_at_requested_location"] = inspect(root.parent/"osiris-research-archive.zip",algo,False)
    different = []
    for name,digest in SOURCES.items():
        if inspect(root/"src/horus"/name,algo).get("sha256") != digest:
            different.append(name)
    report["source_comparison"] = {"reference":PUBLISHED,"checked":len(SOURCES),"different_or_unavailable":different}
    report["protocol"] = scan(home,auth,journal)
    after = identity(root)
    if before!=after or trees["index"]!=blobs(root):
        report["attention"].append("Branch, HEAD or selected index entries changed during inspection. Recheck after coordination.")
    if any(inspect(root/rel,algo).get("sha256")!=obs.get("sha256") for rel,obs in report["observed_files"].items()):
        report["attention"].append("An observed path changed during inspection. Recheck before recovery.")
    report["scope"] = "Read only. Point-in-time observations, no rollback or approval. ZIP metadata does not prove an archive was created by this action."
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path,default=Path.home()/"src/quantum-osiris/horus")
    parser.add_argument("--home",type=Path,default=Path(os.environ.get("HORUS_HOME") or "~/.horus"))
    parser.add_argument("--journal",type=Path,help="Inspect this protocol JSONL only")
    parser.add_argument("--auth",default=AUTH)
    args=parser.parse_args()
    if not re.fullmatch(r"auth_[A-Za-z0-9_-]{1,64}",args.auth):
        parser.error("invalid approval ID")
    try:
        print(json.dumps(check(args.repo,args.home.expanduser().absolute(),args.auth,args.journal),indent=2))
    except (ValueError,OSError,subprocess.SubprocessError,RuntimeError) as exc:
        print("Inspection incomplete. Check the WSL project path, Git availability and read access. "+type(exc).__name__,file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    sys.exit(main())
