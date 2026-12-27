"""Coding-agent dispatch for the HORUS :8790 worker.

Each task runs in its own git worktree (``~/.horus/worktrees/<task-id>`` on branch
``agent/<task-id>``), created from the repo's committed HEAD, so a dirty checkout is
never touched. After the agent exits the worker commits the result on the agent branch
(locally), runs one verification command, and writes an RFC 8785 JCS SHA-256 receipt.

Nothing is pushed, merged or deployed here. ``approve`` is the only path to the
remote: it pushes the agent branch and opens a pull request, nothing more.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sys
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from horus.configuration.enforcement import EffectRefused, governed_effect
from horus.worker import legacy
from horus.worker.legacy import jcs_canonical_bytes

AGENTS = ("claude", "vibe", "codex", "opencode", "ollama")
TASK_ID_RE = re.compile(r"^t-[0-9a-f]{12}$")
DEFAULT_TIMEOUT_S = 1800
VERIFY_TIMEOUT_S = 1200
MAX_PROMPT_BYTES = 32_768
DIFF_RETURN_LIMIT = 60_000
DEFAULT_OLLAMA_MODEL = "qwen2.5-coder:7b"


def horus_home() -> Path:
    return Path(os.environ.get("HORUS_HOME", Path.home() / ".horus"))


def workspace_root() -> Path:
    return Path(os.environ.get("HORUS_WORKSPACE_ROOT", Path.home() / "src" / "quantum-osiris")).resolve()


_OLLAMA_SNIPPET = (
    "import json,sys,urllib.request;"
    "r=urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:11434/api/generate',"
    "data=json.dumps({'model':sys.argv[1],'prompt':sys.argv[2],'stream':False}).encode(),"
    "headers={'Content-Type':'application/json'}),timeout=600);"
    "print(json.loads(r.read())['response'])"
)


def _engine_bin(name: str) -> Optional[str]:
    if name == "ollama":
        return sys.executable if legacy.probe_local_ollama(timeout=1.5).get("online") else None
    if name == "opencode":
        # The npm wrapper needs its postinstall step; the platform binary next to it does not.
        native = (Path.home() / ".local" / "share" / "horus-engines" / "opencode" / "node_modules"
                  / "opencode-linux-x64" / "bin" / "opencode")
        if native.exists():
            return str(native)
    found = shutil.which(name)
    if found:
        return found
    cand = Path.home() / ".local" / "share" / "horus-engines" / name / "node_modules" / ".bin" / name
    return str(cand) if cand.exists() else None


def agent_available(name: str) -> bool:
    exe = _engine_bin(name)
    if not exe:
        return False
    if name == "opencode":
        # The npm wrapper prints an error when its postinstall step never ran.
        try:
            out = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=10)
        except Exception:
            return False
        return out.returncode == 0
    return True


def agent_inventory() -> Dict[str, bool]:
    return {name: agent_available(name) for name in AGENTS}


def agent_argv(agent: str, prompt: str, model: Optional[str] = None) -> List[str]:
    exe = _engine_bin(agent)
    if not exe:
        raise DispatchError(f"AGENT_UNAVAILABLE:{agent}")
    if agent == "claude":
        return [exe, "-p", prompt, "--permission-mode", "acceptEdits"]
    if agent == "vibe":
        return [exe, "--prompt", prompt, "--approval-policy", "accept-edits", "--trust"]
    if agent == "codex":
        return [exe, "exec", "--sandbox", "workspace-write", prompt]
    if agent == "opencode":
        return [exe, "run", prompt]
    if agent == "ollama":
        # The `ollama` on PATH may be a read-only wrapper; talk to the local API instead.
        return [sys.executable, "-c", _OLLAMA_SNIPPET, model or legacy.select_default_worker_model(), prompt]
    raise DispatchError(f"UNKNOWN_AGENT:{agent}")


class DispatchError(Exception):
    pass


def refuse_if_governed() -> None:
    """These agents are other programs with their own tools: HORUS cannot hold them to a profile or a mission.

    The engine adapters (``horus.engines.base``) refuse external engines for the same reason.
    """
    from horus.configuration.enforcement import active_restrictions
    from horus.missions.enforcement import mission_binding

    if any(mission_binding()):
        raise DispatchError("GOVERNED: a mission is bound, and an external coding agent would not run under it")
    if active_restrictions().active:
        raise DispatchError(
            "GOVERNED: a restrictions profile is on, and an external coding agent would not follow it "
            "(`horus config reset security.restrictions_profile` turns the profile off)")


def _git(repo: Path, *args: str, check: bool = True, timeout: int = 120) -> subprocess.CompletedProcess:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=timeout)
    if check and proc.returncode != 0:
        raise DispatchError(f"git {args[0]} failed: {proc.stderr.strip()[:300]}")
    return proc


def resolve_repo(repo: str) -> Path:
    """A repo path or name under the workspace root; refuses anything outside it."""
    root = workspace_root()
    raw = Path(repo).expanduser()
    path = (raw if raw.is_absolute() else root / raw).resolve()
    if path != root and root not in path.parents:
        raise DispatchError("REPO_OUTSIDE_WORKSPACE")
    top = _git(path, "rev-parse", "--show-toplevel", check=False)
    if top.returncode != 0:
        raise DispatchError("NOT_A_GIT_REPO")
    return Path(top.stdout.strip())


def pick_verify(worktree: Path, changed: List[str]) -> Optional[List[str]]:
    """One verification command chosen from what changed; None when nothing applies."""
    if any(f.endswith(".py") for f in changed) and (worktree / "tests").is_dir():
        return [sys.executable, "-m", "pytest", "-q", "-x"]
    if any(f.endswith((".ts", ".tsx")) for f in changed) and (worktree / "tsconfig.json").exists():
        return ["npx", "--no-install", "tsc", "--noEmit", "-p", "."]
    if any(f.endswith((".kt", ".kts")) for f in changed):
        for gdir in (worktree / "android", worktree):
            if (gdir / "gradlew").exists():
                return [str(gdir / "gradlew"), "-p", str(gdir), "testDebugUnitTest", "--offline", "-q"]
    return None


def receipt_sha256(body: Dict[str, Any]) -> str:
    return hashlib.sha256(jcs_canonical_bytes(body)).hexdigest()


@dataclass
class Task:
    task_id: str
    agent: str
    repo: str
    prompt_sha256: str
    source: str
    state: str = "queued"  # queued|running|done|failed|approved|discarded
    created_ms: int = field(default_factory=lambda: int(time.time() * 1000))
    worktree: str = ""
    branch: str = ""
    base_sha: str = ""
    receipt: Optional[Dict[str, Any]] = None
    receipt_jcs_sha256: Optional[str] = None
    error: Optional[str] = None
    pr_url: Optional[str] = None

    def public(self) -> Dict[str, Any]:
        return {k: v for k, v in self.__dict__.items()}


Runner = Callable[[List[str], Path, int], subprocess.CompletedProcess]


def _default_runner(argv: List[str], cwd: Path, timeout: int) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env.pop("HORUS_WORKER_TOKEN", None)
    return subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                          stdin=subprocess.DEVNULL, env=env)


class Dispatcher:
    def __init__(self, home: Optional[Path] = None, runner: Optional[Runner] = None,
                 signer: Optional[Callable[[Dict[str, Any]], str]] = None) -> None:
        self.home = home or horus_home()
        self.runner = runner or _default_runner
        self.signer = signer
        self.lock = threading.Lock()
        self.tasks: Dict[str, Task] = {}
        self._load()

    # ---- persistence -------------------------------------------------------------
    @property
    def tasks_dir(self) -> Path:
        return self.home / "agent-tasks"

    @property
    def worktrees_dir(self) -> Path:
        return self.home / "worktrees"

    def _load(self) -> None:
        if not self.tasks_dir.is_dir():
            return
        for f in self.tasks_dir.glob("t-*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                t = Task(**data)
                if t.state in ("queued", "running"):
                    t.state, t.error = "failed", "WORKER_RESTARTED"
                self.tasks[t.task_id] = t
            except Exception:
                continue

    def _save(self, t: Task) -> None:
        self.tasks_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.tasks_dir / f"{t.task_id}.json.tmp"
        tmp.write_text(json.dumps(t.public(), indent=2), encoding="utf-8")
        os.replace(tmp, self.tasks_dir / f"{t.task_id}.json")

    # ---- API ---------------------------------------------------------------------
    def submit(self, agent: str, repo: str, prompt: str, *, model: Optional[str] = None,
               source: str = "phone", timeout_s: int = DEFAULT_TIMEOUT_S, wait: bool = False) -> Task:
        agent = agent.strip().lower()
        if agent not in AGENTS:
            raise DispatchError(f"UNKNOWN_AGENT:{agent}")
        if not prompt.strip():
            raise DispatchError("EMPTY_PROMPT")
        if len(prompt.encode("utf-8")) > MAX_PROMPT_BYTES:
            raise DispatchError("PROMPT_TOO_LARGE")
        if not legacy.rfc8785_available():  # every task ends in a receipt; refuse before any work
            raise DispatchError("RFC8785_UNAVAILABLE")
        refuse_if_governed()
        repo_path = resolve_repo(repo)
        argv = agent_argv(agent, prompt, model)  # fails early when the agent is missing
        task_id = f"t-{uuid.uuid4().hex[:12]}"
        t = Task(task_id=task_id, agent=agent, repo=str(repo_path),
                 prompt_sha256=hashlib.sha256(prompt.encode("utf-8")).hexdigest(), source=source)
        with self.lock:
            self.tasks[task_id] = t
            self._save(t)
        th = threading.Thread(target=self._run, args=(t, repo_path, argv, prompt, timeout_s), daemon=True)
        th.start()
        if wait:
            th.join()
        return t

    def get(self, task_id: str) -> Task:
        if not TASK_ID_RE.match(task_id) or task_id not in self.tasks:
            raise DispatchError("TASK_NOT_FOUND")
        return self.tasks[task_id]

    def list(self) -> List[Dict[str, Any]]:
        rows = sorted(self.tasks.values(), key=lambda t: t.created_ms, reverse=True)
        return [{"task_id": t.task_id, "agent": t.agent, "repo": Path(t.repo).name, "state": t.state,
                 "receipt_jcs_sha256": t.receipt_jcs_sha256, "error": t.error} for t in rows[:50]]

    def diff(self, task_id: str) -> str:
        t = self.get(task_id)
        if not t.worktree or not Path(t.worktree).is_dir():
            return ""
        out = _git(Path(t.worktree), "diff", f"{t.base_sha}..HEAD", check=False).stdout
        return out[:DIFF_RETURN_LIMIT]

    def approve(self, task_id: str, *, open_pr: bool = True) -> Task:
        """Explicit operator approval: push the agent branch and open a PR. Never merges or deploys."""
        t = self.get(task_id)
        if t.state != "done":
            raise DispatchError(f"NOT_APPROVABLE:{t.state}")
        if not t.receipt or not t.receipt.get("changed_files"):
            raise DispatchError("NOTHING_TO_PUSH")
        wt = Path(t.worktree)
        detail = {"branch": t.branch, "head": t.receipt.get("head_sha"), "remote": "origin"}
        push = ["git", "push", "-u", "origin", t.branch]
        try:
            with governed_effect("push", detail, tool="bash", command=" ".join(push)):
                _git(wt, *push[1:], timeout=300)
            if open_pr and shutil.which("gh"):
                with governed_effect("pr_open", detail, tool="bash", command="gh pr create"):
                    self._open_pr(t, wt)
        except EffectRefused as exc:
            raise DispatchError(f"GOVERNED: {exc}") from exc
        t.state = "approved"
        self._save(t)
        return t

    def _open_pr(self, t: Task, wt: Path) -> None:
        body = (f"Agent task `{t.task_id}` ({t.agent}) from HORUS :8790.\n\n"
                f"Receipt JCS SHA-256: `{t.receipt_jcs_sha256}`\n"
                f"Verification exit code: {t.receipt.get('verify', {}).get('exit_code')}\n")
        pr = subprocess.run(["gh", "pr", "create", "--head", t.branch, "--title",
                             f"agent/{t.task_id}: {t.agent} task", "--body", body],
                            cwd=str(wt), capture_output=True, text=True, timeout=120)
        if pr.returncode == 0:
            t.pr_url = pr.stdout.strip().splitlines()[-1] if pr.stdout.strip() else None

    def discard(self, task_id: str) -> Task:
        t = self.get(task_id)
        if t.state in ("queued", "running"):
            raise DispatchError("TASK_RUNNING")
        if t.worktree and Path(t.worktree).exists():
            _git(Path(t.repo), "worktree", "remove", "--force", t.worktree, check=False)
        if t.branch and t.state != "approved":
            _git(Path(t.repo), "branch", "-D", t.branch, check=False)
        t.state = "discarded"
        self._save(t)
        return t

    # ---- execution ---------------------------------------------------------------
    def _run(self, t: Task, repo: Path, argv: List[str], prompt: str, timeout_s: int) -> None:
        started = int(time.time() * 1000)
        try:
            refuse_if_governed()  # a profile may have been turned on since the task was queued
            t.state = "running"
            t.base_sha = _git(repo, "rev-parse", "HEAD").stdout.strip()
            t.branch = f"agent/{t.task_id}"
            wt = self.worktrees_dir / t.task_id
            self.worktrees_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            _git(repo, "worktree", "add", "-b", t.branch, str(wt), t.base_sha)
            t.worktree = str(wt)
            self._save(t)

            try:
                proc = self.runner(argv, wt, timeout_s)
                agent_exit, agent_out = proc.returncode, (proc.stdout or "") + (proc.stderr or "")
            except subprocess.TimeoutExpired:
                agent_exit, agent_out = 124, "agent timed out"

            _git(wt, "add", "-A")
            changed = [l for l in _git(wt, "diff", "--cached", "--name-only").stdout.splitlines() if l]
            diffstat = _git(wt, "diff", "--cached", "--shortstat").stdout.strip()
            diff_text = _git(wt, "diff", "--cached").stdout
            if changed:
                _git(wt, "-c", "user.name=HORUS agent", "-c", "user.email=horus-agent@localhost",
                     "commit", "-q", "--no-verify", "-m", f"agent/{t.task_id}: {t.agent} task")
            head_sha = _git(wt, "rev-parse", "HEAD").stdout.strip()

            verify_cmd = pick_verify(wt, changed) if changed else None
            verify: Dict[str, Any] = {"cmd": None, "exit_code": None}
            if verify_cmd:
                try:
                    vp = self.runner(verify_cmd, wt, VERIFY_TIMEOUT_S)
                    verify = {"cmd": " ".join(Path(verify_cmd[0]).name if i == 0 else a for i, a in enumerate(verify_cmd)),
                              "exit_code": vp.returncode,
                              "tail": ((vp.stdout or "") + (vp.stderr or ""))[-1500:]}
                except subprocess.TimeoutExpired:
                    verify = {"cmd": " ".join(verify_cmd), "exit_code": 124, "tail": "verification timed out"}

            body = {
                "schema": "horus.agent-receipt.v1",
                "task_id": t.task_id,
                "agent": t.agent,
                "repo": repo.name,
                "branch": t.branch,
                "base_sha": t.base_sha,
                "head_sha": head_sha,
                "prompt_sha256": t.prompt_sha256,
                "agent_exit_code": agent_exit,
                "agent_output_sha256": hashlib.sha256(agent_out.encode("utf-8")).hexdigest(),
                "changed_files": changed,
                "diffstat": diffstat,
                "diff_sha256": hashlib.sha256(diff_text.encode("utf-8")).hexdigest(),
                "verify": {"cmd": verify["cmd"], "exit_code": verify["exit_code"]},
                "pushed": False,
                "started_ms": started,
                "finished_ms": int(time.time() * 1000),
            }
            t.receipt_jcs_sha256 = receipt_sha256(body)
            t.receipt = dict(body)
            t.receipt["agent_output_tail"] = agent_out[-2000:]
            t.receipt["verify_tail"] = verify.get("tail")
            if self.signer:
                t.receipt["worker_signature_ed25519_b64"] = self.signer(body)
            t.state = "done" if agent_exit == 0 else "failed"
            if agent_exit != 0:
                t.error = f"AGENT_EXIT_{agent_exit}"
        except Exception as exc:  # noqa: BLE001 - recorded on the task
            t.state, t.error = "failed", str(exc)[:300]
        finally:
            with self.lock:
                self._save(t)


def receipt_text(t: Task) -> str:
    """Short plain-text receipt for the keyboard."""
    if not t.receipt:
        return f"{t.task_id} [{t.state}] {t.agent} on {Path(t.repo).name}" + (f" error={t.error}" if t.error else "")
    r = t.receipt
    files = r.get("changed_files") or []
    v = r.get("verify") or {}
    lines = [
        f"{t.task_id} [{t.state}] {t.agent} on {r.get('repo')} ({r.get('branch')})",
        f"agent exit {r.get('agent_exit_code')} | {r.get('diffstat') or 'no changes'}",
        f"files: {', '.join(files[:8])}{' …' if len(files) > 8 else ''}" if files else "files: none",
        f"verify: {v.get('cmd') or 'none'} -> {v.get('exit_code')}",
        f"receipt sha256 {t.receipt_jcs_sha256}",
        "Not pushed. Send /approve " + t.task_id + " to push the branch and open a PR." if files and t.state == "done" else "",
    ]
    return "\n".join(l for l in lines if l)
