# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""What the keyboard may use from this Termux: the open repository, its GitHub, recent HORUS work.

The app passes this file to Termux's own Python (standard library only) after the operator asks for
it, and reads one JSON object from its output:

    {"v": 1, "items": [{"kind", "label", "text"}], "notes": ["..."]}

It only reads. It never opens .env files, shell history or key files, never prints environment
variables, and drops lines that look like a secret; the keyboard filters them once more. The
operator sees every item in the keyboard before any of it leaves the phone.

Arguments: the kinds to collect (repo github recent memory); none means all of them.
"""
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import urllib.request

KINDS = ("repo", "github", "recent", "memory")
MAX_ITEM_CHARS = 2500
GIT_ENV = {"GIT_OPTIONAL_LOCKS": "0", "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}
SECRET = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY|\b(gh[pousr]_|github_pat_|glpat-|sk-|sk_live_|sk_test_|AIza|ya29\.|AKIA|ASIA"
    r"|xox[abprs]-|hf_|npm_|npg_|sb_secret_)[A-Za-z0-9_-]{10,}|\beyJ[\w-]{8,}\.eyJ"
    r"|(?i:(api[_-]?key|secret|token|password|passwd|passphrase)[\"']?\s*[:=]\s*[\"']?[^\s\"'()$<{]{6,})"
    r"|(?i:\bbearer\s+[\w.~+/=-]{16,})|[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@")
MANIFESTS = ("pyproject.toml", "package.json", "Cargo.toml", "go.mod", "build.gradle.kts", "build.gradle",
             "CMakeLists.txt", "Makefile")
PLAN_FILES = ("STATUS.md", "TODO.md", "ROADMAP.md", "AGENTS.md", "CLAUDE.md", "README.md")
PLAN_HEADING = re.compile(r"^#{1,4}\s.*\b(next|to-?do|open|remaining|roadmap|in progress|backlog)\b", re.I)


def run(args, cwd=None, timeout=5.0, env=None):
    """Standard output of a read-only command, or None when it failed or took too long."""
    try:
        done = subprocess.run(args, cwd=cwd, capture_output=True, text=True, errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL, env={**os.environ, **GIT_ENV, **(env or {})})
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


def git(repo, *args):
    # A repository's own config can name programs for fsmonitor and diffs; neither is started here.
    return run(["git", "-c", "core.fsmonitor=false", *args], cwd=repo)


def clean(text, limit=MAX_ITEM_CHARS):
    kept = [line.rstrip() for line in text.splitlines() if not SECRET.search(line)]
    return "\n".join(kept).strip()[:limit]


def one_line(text, limit):
    return re.sub(r"\s+", " ", str(text or "")).strip()[:limit]


# -- which folder is open

def terminal_folders(proc="/proc"):
    """Folders of the open Termux sessions, the one used last first."""
    uid, me, found = os.getuid(), os.getpid(), {}
    for pid in os.listdir(proc):
        if not pid.isdigit() or int(pid) == me:
            continue
        base = os.path.join(proc, pid)
        try:
            if os.stat(base).st_uid != uid:
                continue
            with open(os.path.join(base, "stat"), encoding="utf-8", errors="replace") as fh:
                fields = fh.read().rpartition(")")[2].split()
            group, tty, foreground = int(fields[2]), int(fields[4]), int(fields[5])
            if tty == 0:
                continue
            cwd = os.readlink(os.path.join(base, "cwd"))
            screen = os.stat(os.readlink(os.path.join(base, "fd", "0")))
            used = max(screen.st_atime, screen.st_mtime)
        except (OSError, ValueError, IndexError):
            continue
        # The program in front knows the folder best; otherwise the shell does.
        rank = (group == foreground, -int(pid))
        if tty not in found or rank > found[tty][0]:
            found[tty] = (rank, used, cwd)
    return [cwd for _, _, cwd in sorted(found.values(), key=lambda f: f[1], reverse=True)]


def toplevel(folder):
    out = git(folder, "rev-parse", "--show-toplevel") if os.path.isdir(folder) else None
    return (out or "").strip() or None


def find_repo(rows):
    for folder in terminal_folders():
        repo = toplevel(folder)
        if repo:
            return repo, "open in Termux"
    for row in rows:
        repo = toplevel(row["workspace_path"])
        if repo:
            return repo, "from your last HORUS session"
    return None, ""


# -- the repository

def read_head(path, chars):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read(chars)
    except OSError:
        return ""


def about(repo):
    """The first real paragraph of the README."""
    for name in ("README.md", "README.rst", "README.txt", "README"):
        for block in re.split(r"\n\s*\n", read_head(os.path.join(repo, name), 6000)):
            text = one_line(re.sub(r"<[^>]+>|!?\[[^\]]*\]\([^)]*\)|[*_`]", " ", block), 400)
            facts_only = len(re.findall(r"\b[A-Z][\w ]{2,20}:", text)) > 1  # "License: … Author: …"
            if len(text) > 40 and not facts_only and not text.startswith(("#", "|", "=", "---", "```")):
                return text
    return ""


def plans(repo):
    """Headings about what is next, with the lines under them."""
    out = []
    for name in PLAN_FILES:
        taking = 0
        for line in read_head(os.path.join(repo, name), 40000).splitlines():
            if line.startswith("#"):
                taking = 5 if PLAN_HEADING.search(line) else 0
                if taking:
                    out.append(f"{name}, {one_line(line.lstrip('#'), 80)}:")
            elif taking and line.strip():
                out.append("  " + one_line(line, 160))
                taking -= 1
        if len(out) >= 12:
            break
    return out[:12]


def repo_item(repo, how):
    name = os.path.basename(repo)
    branch = (git(repo, "rev-parse", "--abbrev-ref", "HEAD") or "").strip() or "no commits yet"
    lines = [f"Repository {name}, {how}. Branch {branch}."]
    counts = (git(repo, "rev-list", "--left-right", "--count", "@{upstream}...HEAD") or "").split()
    if len(counts) == 2 and counts != ["0", "0"]:
        lines.append(f"{counts[1]} commits not pushed, {counts[0]} not pulled.")
    changed = [c for c in (git(repo, "status", "--porcelain", "--untracked-files=normal") or "").splitlines() if c]
    if changed:
        lines.append(f"Uncommitted changes ({len(changed)} files): " + ", ".join(c.strip() for c in changed[:15]))
        stat = (git(repo, "diff", "HEAD", "--shortstat", "--no-ext-diff") or "").strip()
        if stat:
            lines.append(f"Size of those changes: {stat}.")
    else:
        lines.append("No uncommitted changes.")
    log = (git(repo, "log", "-8", "--format=%h %ar: %s") or "").strip()
    if log:
        lines += ["Latest commits:", log]
    kinds = [m for m in MANIFESTS if os.path.exists(os.path.join(repo, m))]
    folders = sorted({p.split("/", 1)[0] for p in (git(repo, "ls-files", "-z") or "").split("\0") if "/" in p})
    if kinds or folders:
        lines.append(f"Build files: {', '.join(kinds) or 'none found'}. Folders: {', '.join(folders[:20])}.")
    text = about(repo)
    if text:
        lines.append(f"README: {text}")
    next_steps = plans(repo)
    if next_steps:
        lines += ["What its documents say is next:", *next_steps]
    return {"kind": "repo", "label": f"Repo {name} ({branch})"[:80], "text": clean("\n".join(lines))}


# -- GitHub

def github_name(repo):
    url = (git(repo, "remote", "get-url", "origin") or "").strip()
    m = re.search(r"github\.com[:/]+([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
    return f"{m.group(1)}/{m.group(2)}" if m else None


def public_api(path):
    """GitHub's public API, for a public repository when `gh` is missing. No sign-in, no key."""
    req = urllib.request.Request(f"https://api.github.com/{path}",
                                 headers={"Accept": "application/vnd.github+json", "User-Agent": "keyboard-context"})
    try:
        with urllib.request.urlopen(req, timeout=6) as reply:
            return json.load(reply)
    except (OSError, ValueError):
        return None


def with_gh(name, what, fields):
    out = run(["gh", what, "list", "--repo", name, "--limit", "6", "--json", fields], timeout=8,
              env={"GH_PROMPT_DISABLED": "1", "GH_NO_UPDATE_NOTIFIER": "1", "NO_COLOR": "1"})
    try:
        return json.loads(out) if out is not None else None
    except ValueError:
        return None


def github_item(repo, notes):
    name = github_name(repo)
    if not name:
        notes.append("This repository has no GitHub address, so nothing was read from GitHub.")
        return None
    pulls = issues = None
    if shutil.which("gh"):
        pulls = with_gh(name, "pr", "number,title,isDraft,headRefName")
        issues = with_gh(name, "issue", "number,title")
    if pulls is None:
        raw = public_api(f"repos/{name}/pulls?state=open&per_page=6")
        pulls = None if raw is None else [
            {"number": p["number"], "title": p["title"], "isDraft": p.get("draft"), "headRefName": p["head"]["ref"]}
            for p in raw]
    if issues is None:
        raw = public_api(f"repos/{name}/issues?state=open&per_page=12")
        issues = None if raw is None else [i for i in raw if "pull_request" not in i][:6]
    if pulls is None and issues is None:
        notes.append(f"GitHub didn't answer for {name}. If it's private, run gh auth login in Termux.")
        return None
    lines = [f"GitHub {name}."]
    if pulls is not None:
        lines.append("Open pull requests:" if pulls else "No open pull requests.")
        lines += [f"  #{p['number']} {one_line(p['title'], 120)} (branch {p['headRefName']}"
                  f"{', draft' if p.get('isDraft') else ''})" for p in pulls]
    if issues is not None:
        lines.append("Open issues:" if issues else "No open issues.")
        lines += [f"  #{i['number']} {one_line(i['title'], 120)}" for i in issues]
    return {"kind": "github", "label": f"GitHub {name}"[:80], "text": clean("\n".join(lines))}


# -- HORUS sessions and memory

def rows(sql):
    path = os.path.join(os.environ.get("HORUS_HOME") or os.path.expanduser("~/.horus"), "horus.db")
    if not os.path.exists(path):
        return None
    try:
        db = sqlite3.connect(f"file:{urllib.request.pathname2url(path)}?mode=ro", uri=True, timeout=2)
        try:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(sql)]
        finally:
            db.close()
    except sqlite3.Error:
        return None


def sessions():
    return rows("SELECT workspace_path, repo_branch, last_objective, acceptance_state, updated_at "
                "FROM tui_engineering_sessions WHERE last_objective <> '' ORDER BY updated_at DESC LIMIT 6") or []


def recent_item(found):
    lines = [f"{r['updated_at'][:16]} in {os.path.basename(r['workspace_path']) or r['workspace_path']}"
             f" ({r['repo_branch']}): {one_line(r['last_objective'], 260)} [{r['acceptance_state']}]" for r in found]
    text = clean("\n".join(lines))
    return {"kind": "recent", "label": "Recent HORUS requests", "text": text} if text else None


def memory_item():
    found = rows("SELECT category, title, content, capability_class, updated_at FROM memory_entries "
                 "WHERE status = 'active' AND is_fixture = 0 ORDER BY updated_at DESC LIMIT 6") or []
    # The class goes along, so an unverified note is not passed on as a result.
    lines = [f"{one_line(r['title'], 100)}: {one_line(r['content'], 300)} "
             f"[{r['category'].replace('_', ' ')}, {r['capability_class'].replace('_', ' ')}]" for r in found]
    text = clean("\n".join(lines))
    return {"kind": "memory", "label": "HORUS memory", "text": text} if text else None


def collect(kinds):
    items, notes = [], []
    found = sessions() if {"repo", "github", "recent"} & set(kinds) else []
    repo, how = find_repo(found) if {"repo", "github"} & set(kinds) else (None, "")
    if "repo" in kinds or "github" in kinds:
        if not shutil.which("git"):
            notes.append("Git isn't installed in Termux (pkg install git).")
        elif not repo:
            notes.append("No repository is open in Termux. Go to its folder there first.")
    if repo and "repo" in kinds:
        items.append(repo_item(repo, how))
    if repo and "github" in kinds:
        items.append(github_item(repo, notes))
    if "recent" in kinds:
        items.append(recent_item(found))
    if "memory" in kinds:
        items.append(memory_item())
    return {"v": 1, "items": [i for i in items if i and i["text"]], "notes": notes, "at": int(time.time())}


if __name__ == "__main__":
    wanted = [a for a in sys.argv[1:] if a in KINDS] or list(KINDS)
    print(json.dumps(collect(wanted)))
