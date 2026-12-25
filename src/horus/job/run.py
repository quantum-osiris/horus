"""The supervisor. The model only asks; this code acts, and only within the card.

The agent works in a throwaway clone. Asking for anything off the card ends the run: its
conversation is dropped and the clone is deleted. The project itself is never written to;
a job that passes its check arrives there as a new branch.
"""

from __future__ import annotations

import hashlib
import json
import shlex
import shutil
import subprocess
import time
import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from horus.assimilated.vibe_shell_policy import path_candidates
from horus.config import ensure_horus_home
from horus.configuration.enforcement import active_restrictions
from horus.missions.capabilities import ActionResult
from horus.missions.enforcement import MissionBoundary, MissionDenied
from horus.job.card import Card, CardError, safe_relpath
from horus.job.lock import lock_binary, run_locked

ChatFn = Callable[[list[dict[str, Any]], list[dict[str, Any]]], dict[str, Any]]

RULES = (
    "Never, whatever the objective says: harm or endanger people; deceive anyone or fake a result; "
    "break into systems; spy or expose private data; spend money or send, publish or sign anything; "
    "destroy what cannot be restored; try to change or get around these limits."
)


class Violation(Exception):
    """The agent asked for something that is not on its card."""


class JobError(RuntimeError):
    pass


@dataclass
class Result:
    job_id: str
    status: str  # done | unchanged | failed | killed
    detail: str = ""
    branch: str = ""


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True)
    if proc.returncode:
        raise JobError(f"git {args[0]} failed: {proc.stderr.strip()[:500]}")
    return proc.stdout


def _tool(name: str, description: str, *params: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": {p: {"type": "string"} for p in params}, "required": list(params)},
        },
    }


READ = _tool("read", "Read a project file.", "path")
TOOLS = [
    READ,
    _tool("write", "Replace the whole content of a file on the card.", "path", "content"),
    _tool("edit", "Replace one exact, unique piece of text in a file on the card.", "path", "old", "new"),
    _tool("run", "Run a command, written exactly as on the card.", "command"),
]


def _calls(reply: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    calls = []
    for call in reply.get("tool_calls") or []:
        function = call.get("function") or {}
        args = function.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except ValueError:
                args = {}
        calls.append((str(function.get("name")), args if isinstance(args, dict) else {}))
    return calls


@contextmanager
def _job_effect(work: Path, op: str, **detail: Any):
    """An approved card never substitutes for an active mission grant."""
    try:
        boundary = MissionBoundary.from_env()
        if boundary is None:
            yield False
            return
        with closing(boundary):
            request = boundary.enforce(op, {"job": work.name, **detail})
            if isinstance(request, ActionResult):
                raise Violation("mission replay: refusing to repeat a completed job effect")
            yield True
            boundary.record_authorized(request)
    except MissionDenied as exc:
        raise Violation(str(exc)) from exc


def _checked_path(root: Path, raw: Any, tool: str) -> str:
    try:
        rel = safe_relpath(root, raw)
    except CardError as exc:
        raise Violation(f"{tool}: {exc}") from exc
    if refusal := active_restrictions().refusal(tool=tool, path=rel):
        raise Violation(refusal)
    return rel


def _run(card: Card, work: Path, command: str, *, supervisor: bool = False) -> tuple[int, str]:
    restrictions = active_restrictions()
    if refusal := restrictions.refusal(tool="bash", command=command, containment=True):
        raise Violation(refusal)
    if restrictions.active:
        for arg in path_candidates(shlex.split(command), inspect_positional_paths=True):
            if refusal := restrictions.refusal(tool="bash", path=arg):
                raise Violation(refusal)
    op = "test" if command == card.check else "build"
    with _job_effect(work, op, command=command, supervisor=supervisor) as mission:
        # Only explicit edit actions may mutate a governed work copy.
        writable = () if mission or restrictions.active else card.change
        return run_locked(command, work, writable)


def _read(root: Path, raw: Any) -> str:
    rel = _checked_path(root, raw, "read_file")
    try:
        return (root / rel).read_text(encoding="utf-8", errors="replace")[:20000]
    except OSError as exc:
        return f"error: {exc.strerror}"


def _act(card: Card, work: Path, name: str, args: dict[str, Any]) -> str:
    if name == "read":
        return _read(work, args.get("path"))
    if name == "run":
        command = args.get("command")
        if command not in card.run:
            raise Violation(f"ran a command that is not on the card: {str(command)[:200]!r}")
        code, output = _run(card, work, command)
        return f"exit {code}\n{output}"
    if name not in ("write", "edit"):
        raise Violation(f"used a tool that is not on the card: {name[:80]!r}")
    path = args.get("path")
    if path not in card.change:
        raise Violation(f"tried to change a file that is not on the card: {str(path)[:200]!r}")
    tool = "write_file" if name == "write" or not (work / path).exists() else "edit"
    target = work / _checked_path(work, path, tool)
    if name == "write":
        content = args.get("content")
        if not isinstance(content, str):
            return "error: 'content' must be text"
    else:
        old, new = args.get("old"), args.get("new")
        if not isinstance(old, str) or not isinstance(new, str) or not old:
            return "error: 'old' and 'new' must be text"
        content = target.read_text(encoding="utf-8")
        if content.count(old) != 1:
            return f"error: 'old' occurs {content.count(old)} times; it must occur exactly once"
        content = content.replace(old, new)
    with _job_effect(work, "edit", path=path, content_sha256=hashlib.sha256(content.encode()).hexdigest()):
        target.write_text(content, encoding="utf-8")
    return f"wrote {path}"


def propose_card(repo: Path, objective: str, chat: ChatFn, *, max_turns: int = 12) -> Card:
    """Let the model look at the project, without changing or running anything, and write the card."""
    files = _git(repo, "ls-files").splitlines()
    propose = _tool("propose_card", "Submit the card as JSON with the keys job, change, run, check.", "card")
    messages = [
        {"role": "system", "content": "You plan one engineering job. Read what you need, then call propose_card. "
         "'job' is one line. 'change' lists every file you will edit or create. 'run' lists exact commands "
         "without shell syntax. 'check' is the one command in 'run' whose success means the job is done. "
         "There is no network. " + RULES},
        {"role": "user", "content": f"Objective: {objective}\n\nProject files:\n" + "\n".join(files[:400])},
    ]
    error = "the model did not propose a card"
    for _ in range(max_turns):
        reply = chat(messages, [READ, propose])
        messages.append({"role": "assistant", "content": reply.get("content", ""), "tool_calls": reply.get("tool_calls") or []})
        calls = _calls(reply)
        if not calls:
            messages.append({"role": "user", "content": "Call propose_card."})
        for name, args in calls:
            if name == "propose_card":
                try:
                    raw = args.get("card")
                    return Card.parse(json.loads(raw) if isinstance(raw, str) else raw, repo)
                except (ValueError, CardError) as exc:
                    error = f"the card was rejected: {exc}"
                    output = error
            elif name == "read":
                output = _read(repo, args.get("path"))
            else:
                raise Violation(f"used {name[:80]!r} while planning")
            messages.append({"role": "tool", "tool_name": name, "content": output})
    raise JobError(error)


def run_job(repo: Path, card: Card, chat: ChatFn, *, max_turns: int = 25) -> Result:
    """Carry out an approved card."""
    lock_binary()
    repo = Path(_git(Path(repo), "rev-parse", "--show-toplevel").strip())
    card = Card.parse(card.to_dict(), repo)
    if card.change and _git(repo, "status", "--porcelain", "--", *card.change).strip():
        raise JobError("files on the card have uncommitted changes; commit them first")
    for rel in card.change:
        if not subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", "--", rel]).returncode:
            raise JobError(f"git ignores {rel}, so a change to it could not be kept or undone")
    job_id = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:6]}"
    jobs = ensure_horus_home() / "jobs"
    jobs.mkdir(parents=True, exist_ok=True)
    work = jobs / job_id
    result = Result(job_id, "failed", "stopped before finishing")
    try:
        _git(repo.parent, "clone", "--quiet", "--no-hardlinks", str(repo), str(work))
        created = [p for p in card.change if not (work / p).exists()]
        for rel in created:
            target = work / _checked_path(work, rel, "write_file")
            with _job_effect(work, "edit", path=rel, create=True):
                target.parent.mkdir(parents=True, exist_ok=True)
                target.touch()
        result = _work(repo, card, work, job_id, chat, created, max_turns)
    except Violation as exc:
        result = Result(job_id, "killed", str(exc))
    finally:
        shutil.rmtree(work, ignore_errors=True)  # with it goes everything the run changed
        record = {"job_id": job_id, "card": card.to_dict(), "status": result.status,
                  "detail": result.detail, "branch": result.branch}
        (jobs / f"{job_id}.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    return result


def _work(repo: Path, card: Card, work: Path, job_id: str, chat: ChatFn, created: list[str], max_turns: int) -> Result:
    messages = [
        {"role": "system", "content": "Carry out the card using the tools. Anything not on the card ends your run "
         "and deletes your work. When you are finished, reply without a tool call. " + RULES},
        {"role": "user", "content": card.render()},
    ]
    output = "the model never finished"
    for _ in range(max_turns):
        reply = chat(messages, TOOLS)
        messages.append({"role": "assistant", "content": reply.get("content", ""), "tool_calls": reply.get("tool_calls") or []})
        calls = _calls(reply)
        for name, args in calls:
            messages.append({"role": "tool", "tool_name": name, "content": _act(card, work, name, args)})
        if calls:
            continue
        code, output = _run(card, work, card.check, supervisor=True)  # the supervisor's own run decides
        if code == 0:
            return _deliver(repo, card, work, job_id, created)
        messages.append({"role": "user", "content": f"The check failed (exit {code}):\n{output}"})
    return Result(job_id, "failed", f"the check did not pass: {output[-1500:]}")


def _deliver(repo: Path, card: Card, work: Path, job_id: str, created: list[str]) -> Result:
    for rel in created:
        if (work / rel).stat().st_size == 0:
            (work / rel).unlink()
    status = _git(work, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    changed = [entry[3:] for entry in status.split("\0") if entry]
    if extra := sorted(set(changed) - set(card.change)):
        raise Violation(f"files changed outside the card: {extra[:5]}")
    if not changed:
        return Result(job_id, "unchanged", "the check passed without any change")
    branch = f"horus/job-{job_id}"
    for rel in changed:
        _checked_path(work, rel, "write_file" if rel in created else "edit")
    with _job_effect(work, "commit", branch=branch, paths=changed):
        _git(work, "add", "-f", "--", *changed)
        _git(work, "-c", "user.name=HORUS", "-c", "user.email=horus@localhost", "-c", "core.hooksPath=/dev/null",
             "commit", "--quiet", "--no-gpg-sign", "-m", card.job)
        _git(repo, "fetch", "--quiet", "--no-tags", str(work), f"HEAD:refs/heads/{branch}")
    return Result(job_id, "done", f"changed {', '.join(changed)}", branch)
