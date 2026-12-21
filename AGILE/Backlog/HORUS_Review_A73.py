"""Local review of the 2026-12-20 HORUS handoff. Python 3.10+, Git, WSL.
No application imports, patches applied, network calls or changes to either checkout.
A zero exit only confirms the listed mechanical checks. Review the diffs and actual
test cases before any integration. Report JUnit runs separately, never as a sum.
"""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import xml.etree.ElementTree as ET

HOME = Path.home()
EVIDENCE = HOME / ".horus/evidence/horus-model-hotfix-20261220.7LdQZ3"
ACTIVE = HOME / "src/quantum-osiris/horus"
REVIEW = Path("/tmp/horus-model-hotfix.bEGRF2/worktree")
PATCH = "horus-reliability-a73-stacked.patch"
DIGEST = "9f50f240a9f2954e1ef10cd7fc094498764f58cebebc257d26c3abf53b372b50"
BASE = "a73ae9b15b461373ca11967c7b9327ae1126e821"

def require(ok, reason):
    if not ok:
        raise ValueError(reason)

def sha(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024*1024), b""):
            h.update(block)
    return h.hexdigest()

def git(root, *args, stdin=b""):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    cmd = ["git", "--no-pager", "--no-optional-locks", "-c", "core.fsmonitor=false",
           "-c", "core.untrackedCache=false", "-c", "core.hooksPath=/dev/null",
           "-C", str(root), *args]
    p = subprocess.run(cmd, input=stdin, capture_output=True, env=env, timeout=90)
    if p.returncode:
        raise ValueError(f"{root} git {' '.join(args)} failed: {p.stderr.decode(errors='replace')[:500]!r}")
    return p.stdout

def check_manifest(folder):
    inventory = folder / "SHA256SUMS"
    require(inventory.is_file() and not inventory.is_symlink(), "Missing regular SHA256SUMS")
    entries = {}
    for line in inventory.read_text(encoding="utf8").splitlines():
        if not line.strip():
            continue
        m = re.fullmatch(r"([A-Fa-f0-9]{64}) [ *](.+)", line)
        require(m, "Expected standard sha256sum format, review manifest manually")
        path = folder / m[2]
        require(path.is_relative_to(folder) and '..' not in path.parts and path.resolve()==path,
                f"Path outside the evidence directory or symlink: {str(path)!r}")
        require(path not in entries and path.is_file(), f"Missing or duplicate: {path.name!r}")
        require(sha(path)==m[1].lower(), f"Digest mismatch: {path.name!r}")
        entries[path] = m[1].lower()
    require(len(entries)==48, f"Expected 48 distinct manifest entries, found {len(entries)}")
    require(entries.get(folder/PATCH)==DIGEST, "Expected pinned patch in SHA256SUMS")
    require(folder/"verification-status.md" in entries, "Handover absent from SHA256SUMS")
    print("Manifest matches 48 local files. Only the patch digest has an external reference.")
    return entries

def junit(entries):
    count=0
    for f in sorted(entries):
        if f.suffix.lower() != ".xml":
            continue
        if f.stat().st_size > 64*1024*1024:
            print(f"Manual XML review required for {f.name!r} (over 64 MiB)")
            continue
        root=ET.parse(f).getroot()
        tag=lambda node: node.tag.rsplit('}',1)[-1]
        if tag(root) not in ("testsuite", "testsuites"):
            continue
        count+=1
        cases=[c for c in root.iter() if tag(c)=="testcase"]
        bad=sum(any(tag(x) in ("failure","error") for x in c) for c in cases)
        skips=[c for c in cases if any(tag(x)=="skipped" for x in c)]
        suites=[e for e in root.iter() if tag(e)=="testsuite" and
                not any(tag(x)=="testsuite" for x in e)]
        totals={k:sum(int(e.get(k,0)) for e in suites) for k in ("tests","skipped","failures","errors")}
        print(f"JUnit {str(f.relative_to(f.parent.parent))!r}: {len(cases)} cases, {len(skips)} skipped, "
              f"{bad} with failure/error. Leaf suite counters {totals}")
        if len(cases)>=1000:
            for c in skips[:30]:
                print("   skip",repr((c.get("classname"),c.get("name"))))
    if not count:
        print("No manifest-listed JUnit XML found. Review the final report locally.")
    print("Inspect reports separately. Expected failures before the repair and reruns may overlap.")
    print("Reported final count = 1,032 passed + 28 passed subtests + 12 skipped = 1,072.")
    print("Match the desktop reruns to the original skipped IDs, final source and environment.")

def scan():
    root=EVIDENCE.resolve(strict=True)
    patch=(root/PATCH)
    require(patch.is_file() and not patch.is_symlink(), "Missing regular patch file")
    raw=patch.read_bytes()
    require(hashlib.sha256(raw).hexdigest()==DIGEST, "Patch differs from handoff digest")
    print("Patch SHA-256 matches",DIGEST)
    entries=check_manifest(root)
    junit(entries)
    for tree in [ACTIVE,REVIEW]:
        top=Path(os.fsdecode(git(tree,"rev-parse","--show-toplevel").rstrip(b"\n")))
        require(top.resolve()==tree.resolve(),f"Unexpected Git root for {tree}")
        rev=git(tree,"rev-parse","HEAD").strip().decode()
        print(tree,rev)
        require(rev==BASE,"HEAD differs from the reported base. Reconcile first.")
    require(ACTIVE.resolve()!=REVIEW.resolve(),"Review and active paths point to the same checkout")
    require(not re.search(rb"^(rename|copy) (from|to) ",raw,re.M),
            "Rename or copy requires a manual two-path review")
    stats=git(ACTIVE,"apply","--numstat","-z","-",stdin=raw).split(b"\0")
    paths=[x.split(b"\t",2)[2] for x in stats if x]
    require(len(paths)==len(set(paths))==30, f"Expected 30 unique touched files, got {len(set(paths))}")
    print("Patch paths")
    for p in paths:
        print(" ",repr(os.fsdecode(p)))
    dirty=git(ACTIVE,"status","--porcelain=v1","--no-renames","-z",
              "--untracked-files=all","--ignore-submodules=none").split(b"\0")
    changed={row[3:] for row in dirty if row}
    overlap=changed.intersection(paths)
    print(f"Active status paths including individual untracked files: {len(changed)}. "
          f"Patch overlaps: {len(overlap)}")
    require(not overlap, f"Overlapping active paths: {sorted(overlap)!r}")
    git(ACTIVE,"apply","--check","-",stdin=raw)
    git(REVIEW,"apply","--reverse","--check","-",stdin=raw)
    print("Active forward check and detached reverse check passed. These are applicability checks only.")
    print("Read the manually rebased TASKS.md and the handover:",root/"verification-status.md")
    print("Operator review remains open. No changes made.")

if __name__=="__main__":
    try:
        scan()
    except (OSError,ValueError,ET.ParseError,subprocess.TimeoutExpired,IndexError) as exc:
        print("REVIEW INCOMPLETE:",exc,file=sys.stderr)
        sys.exit(1)
