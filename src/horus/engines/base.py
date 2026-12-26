# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unified Engineering Engine Provider Interface, containment runner, and 7-class outcomes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.engine.repomap import build_repo_map
from horus.inference.ollama import normalize_model_name
from horus.quality.procedures import (
    TransactionalWorkspaceGuard,
    classify_failure,
    index_repository,
    run_baseline_reproduction,
)
from horus.workspace_scan import git_read


class EngineOutcome(StrEnum):
    """Canonical S10.1 execution, internal candidate readiness & verification outcome taxonomy."""

    PROPOSED = "PROPOSED"
    IMPLEMENTING = "IMPLEMENTING"
    CANDIDATE_READY = "CANDIDATE_READY"
    INTERNAL_CHECKS_PASSED = "INTERNAL_CHECKS_PASSED"
    INDEPENDENT_VERIFICATION_PENDING = "INDEPENDENT_VERIFICATION_PENDING"
    ENGINE_UNAVAILABLE = "ENGINE_UNAVAILABLE"
    PROVIDER_INCOMPATIBLE = "PROVIDER_INCOMPATIBLE"
    ENVIRONMENT_FAILURE = "ENVIRONMENT_FAILURE"
    EXECUTION_TIMEOUT = "EXECUTION_TIMEOUT"
    ENGINEERING_FAILURE = "ENGINEERING_FAILURE"
    VERIFICATION_FAILURE = "VERIFICATION_FAILURE"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"


@dataclass(frozen=True)
class EngineCapabilities:
    engine_id: str
    display_name: str
    available: bool
    status: str  # "AVAILABLE" | "ENGINE_UNAVAILABLE" | "PROVIDER_INCOMPATIBLE" | "ENVIRONMENT_FAILURE"
    binary_path: str | None = None
    version: str | None = None
    license_spdx: str = "Apache-2.0"
    binary_sha256: str | None = None
    runtime: str = ""
    supports_local_ollama: bool = True
    supports_streaming: bool = True
    supports_cancellation: bool = True
    supports_session_persistence: bool = True
    supports_bwrap_isolation: bool = True
    supported_languages: tuple[str, ...] = ("python",)
    unavailable_reason: str = ""


@dataclass
class EngineTaskSpec:
    task_id: str
    workspace: Path
    objective: str
    model: str = "qwen3-8b-16k:latest"
    timeout_s: int = 180
    max_turns: int = 14
    num_ctx: int = 16384
    protected_tests: tuple[str, ...] = ()
    required_new_tests: tuple[str, ...] = ()
    permitted_files: tuple[str, ...] | None = None
    scoped_test_files: tuple[str, ...] = ()
    expect_no_change: bool = False
    context_summary: str = ""
    corrective_instructions: str = ""
    artifact_dir: Path | None = None
    use_os_sandbox: bool = True


@dataclass(frozen=True)
class EngineEvent:
    ts: float
    engine_id: str
    event_type: str
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class EngineRunResult:
    engine_id: str
    model: str
    outcome: EngineOutcome
    wall_s: float = 0.0
    exit_code: int | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    changed_files: list[str] = field(default_factory=list)
    unauthorized_files: list[str] = field(default_factory=list)
    protected_tampered: bool = False
    rolled_back: list[str] = field(default_factory=list)
    session_path: str | None = None
    artifact_dir: str | None = None
    stdout_tail: str = ""
    stderr_tail: str = ""
    error: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


_ACTIVE_LOCK = threading.Lock()
_ACTIVE_PROCS: dict[str, subprocess.Popen[str]] = {}


def sha256_file(path: str | Path | None) -> str | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_worker_prompt(spec: EngineTaskSpec) -> str:
    """Construct complete non-leaking objective + constraints + corrective work order prompt."""
    parts = [spec.objective.strip()]
    if spec.protected_tests:
        parts.append(
            f"\nStrict constraint: DO NOT modify existing protected tests: {list(spec.protected_tests)}."
        )
    if spec.required_new_tests:
        parts.append(
            f"\nMandatory deliverable: create/update test file(s): {list(spec.required_new_tests)}."
        )
    if spec.permitted_files is not None:
        allowed = sorted(set(spec.permitted_files) | set(spec.required_new_tests))
        parts.append(f"\nPermitted write scope ONLY: {allowed}.")
    if spec.context_summary.strip():
        parts.append(f"\nDeterministic repository context:\n{spec.context_summary.strip()}")
    if spec.corrective_instructions.strip():
        parts.append(f"\nCORRECTIVE WORK ORDER FROM INDEPENDENT QCA:\n{spec.corrective_instructions.strip()}")
    return "\n".join(parts)


class EngineProvider(ABC):
    """Unified interface satisfied by Native HORUS and every real upstream coding engine."""

    engine_id: str = ""
    display_name: str = ""

    @abstractmethod
    def probe_capabilities(self) -> EngineCapabilities:
        """Inspect binary/runtime availability, version, hash, license & supported features."""

    def supports_model(self, model: str) -> tuple[bool, str]:
        caps = self.probe_capabilities()
        if not caps.available:
            return False, caps.unavailable_reason or f"{self.engine_id} unavailable"
        if not str(model or "").strip():
            return False, "empty model identifier"
        return True, "ok"

    def acquire_context(self, workspace: Path, objective: str) -> dict[str, Any]:
        ws = Path(workspace).expanduser().resolve()
        idx = index_repository(ws)
        rmap = build_repo_map(ws, objective)
        return {"index": idx, "repo_map": rmap}

    @abstractmethod
    def execute(
        self,
        spec: EngineTaskSpec,
        *,
        on_event: Callable[[EngineEvent], None] | None = None,
        cancel_event: threading.Event | None = None,
        run_id: str | None = None,
    ) -> EngineRunResult:
        """Execute `spec` under HORUS workspace confinement and independent verification."""

    def cancel(self, run_id: str) -> bool:
        with _ACTIVE_LOCK:
            proc = _ACTIVE_PROCS.get(run_id)
        if proc is None:
            return False
        _terminate_process_group(proc)
        return True


def stop_active_engines() -> int:
    """End every delegated engine this process is running (the operator pressed stop)."""
    with _ACTIVE_LOCK:
        running = [p for p in _ACTIVE_PROCS.values() if p.poll() is None]
    for proc in running:
        _terminate_process_group(proc)
    return len(running)


def _terminate_process_group(proc: subprocess.Popen[str]) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    deadline = time.monotonic() + 2.0
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    if proc.poll() is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass


_VERSION_PROBE_LOCK = threading.Lock()
_VERSION_PROBE_CACHE: dict[tuple[tuple[str, ...], int], str] = {}


def probe_binary_version(argv: Sequence[str], *, fallback: str = "") -> str:
    """Safely probe an external engine CLI version with bounded timeout."""
    key_argv = tuple(str(x) for x in argv)
    mtime_ns = 0
    if key_argv:
        try:
            exe = Path(key_argv[0])
            if exe.is_file():
                mtime_ns = exe.stat().st_mtime_ns
        except OSError:
            mtime_ns = 0
    cache_key = (key_argv, mtime_ns)
    with _VERSION_PROBE_LOCK:
        cached = _VERSION_PROBE_CACHE.get(cache_key)
    if cached is not None:
        return cached
    try:
        proc = subprocess.run(
            list(key_argv),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return fallback
    combined = f"{proc.stdout or ''}\n{proc.stderr or ''}".strip()
    m = re.search(r"([0-9]+\.[0-9]+(?:\.[0-9]+)?[^\s,;]*)", combined)
    ver = m.group(1) if m else fallback
    if ver:
        with _VERSION_PROBE_LOCK:
            _VERSION_PROBE_CACHE[cache_key] = ver
    return ver


def confine_external_argv(
    argv: Sequence[str],
    workspace: Path,
    scratch: Path | None = None,
    *,
    read_only: bool = False,
) -> list[str]:
    """Run an external engine with bwrap confinement (preserving loopback Ollama)."""
    cmd = list(argv)
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return cmd
    ws = Path(workspace).expanduser().resolve()
    box = [bwrap, "--die-with-parent", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    for secret in (".ssh", ".config/gh", ".horus"):
        hidden = Path.home() / secret
        if hidden.is_dir() and not ws.is_relative_to(hidden):
            box += ["--tmpfs", str(hidden)]
    box += ["--ro-bind" if read_only else "--bind", str(ws), str(ws)]
    if scratch is not None:
        sc = Path(scratch).expanduser().resolve()
        if sc != ws and not ws.is_relative_to(sc):
            box += ["--bind", str(sc), str(sc)]
    return box + ["--chdir", str(ws), "--", *cmd]


def _capture_git_diff(ws: Path) -> str:
    p = git_read(ws, "diff", "HEAD")
    st = git_read(ws, "status", "--porcelain")
    return ((p.stdout or "") + "\n# STATUS:\n" + (st.stdout or "")).strip()


def run_contained_external_engine(
    *,
    engine_id: str,
    caps: EngineCapabilities,
    spec: EngineTaskSpec,
    argv: Sequence[str],
    env: dict[str, str],
    parse_tokens_fn: Callable[[str, str], tuple[int, int]],
    provider_error_fn: Callable[[str, str, int | None], str] | None = None,
    timeout_exit_codes: tuple[int, ...] = (),
    on_event: Callable[[EngineEvent], None] | None = None,
    cancel_event: threading.Event | None = None,
    run_id: str | None = None,
) -> EngineRunResult:
    """Shared HORUS containment, streaming, cancellation, rollback & verification wrapper."""
    ws = Path(spec.workspace).expanduser().resolve()
    rid = run_id or f"run_{uuid.uuid4().hex[:10]}"

    def _emit(ev_type: str, **payload: Any) -> EngineEvent:
        ev = EngineEvent(ts=time.time(), engine_id=engine_id, event_type=ev_type, payload=payload)
        if on_event is not None:
            on_event(ev)
        return ev

    if not caps.available:
        return EngineRunResult(
            engine_id=engine_id,
            model=spec.model,
            outcome=EngineOutcome.ENGINE_UNAVAILABLE,
            error=caps.unavailable_reason or f"{engine_id} unavailable",
        )
    from horus.configuration.enforcement import active_restrictions

    from horus.missions.enforcement import mission_binding

    restrictions = active_restrictions()
    if any(mission_binding()):
        return EngineRunResult(
            engine_id=engine_id, model=spec.model, outcome=EngineOutcome.BLOCKED,
            error=f"{engine_id} cannot provide per-tool mission authorization. Use the native engine.",
        )
    if restrictions.active:  # HORUS-CFG-004: no tool path may run outside the operator's restrictions
        return EngineRunResult(
            engine_id=engine_id,
            model=spec.model,
            outcome=EngineOutcome.BLOCKED,
            error=(
                f"{engine_id} is a separate program whose tool calls HORUS cannot check one by one, so it "
                f"does not run while a restrictions profile is in force ({', '.join(restrictions.sources)}). "
                "Use HORUS's own engine, or turn the profile off."
            ),
        )

    art_dir: Path | None = None
    events_log: list[dict[str, Any]] = []
    if spec.artifact_dir is not None:
        art_dir = Path(spec.artifact_dir).expanduser().resolve()
        art_dir.mkdir(parents=True, exist_ok=True)

    guard = TransactionalWorkspaceGuard(
        ws,
        protected_tests=spec.protected_tests,
        permitted_files=spec.permitted_files,
    )
    guard.snapshot()
    events_log.append({"ts": time.time(), "event": "snapshot", "engine_id": engine_id})
    _emit("start", run_id=rid, model=spec.model, workspace=str(ws))

    t0 = time.monotonic()
    stdout_lines: list[str] = []
    stderr_lines: list[str] = []
    timed_out = False
    cancelled = False
    rc: int | None = None

    try:
        proc = subprocess.Popen(
            list(argv),
            cwd=str(ws),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        return EngineRunResult(
            engine_id=engine_id,
            model=spec.model,
            outcome=EngineOutcome.ENVIRONMENT_FAILURE,
            wall_s=round(time.monotonic() - t0, 2),
            error=f"failed to spawn {engine_id}: {exc}",
            artifact_dir=str(art_dir) if art_dir else None,
        )

    with _ACTIVE_LOCK:
        _ACTIVE_PROCS[rid] = proc

    def _reader(stream: Any, sink: list[str], ev_kind: str) -> None:
        if stream is None:
            return
        try:
            for line in iter(stream.readline, ""):
                sink.append(line)
                ev = _emit(ev_kind, line=line.rstrip("\r\n")[:500])
                events_log.append({"ts": ev.ts, "event": ev.event_type, **ev.payload})
        finally:
            try:
                stream.close()
            except OSError:
                pass

    t_out = threading.Thread(target=_reader, args=(proc.stdout, stdout_lines, "stdout"), daemon=True)
    t_err = threading.Thread(target=_reader, args=(proc.stderr, stderr_lines, "stderr"), daemon=True)
    t_out.start()
    t_err.start()

    try:
        deadline = t0 + max(1, int(spec.timeout_s))
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                cancelled = True
                _terminate_process_group(proc)
                break
            if time.monotonic() >= deadline:
                timed_out = True
                _terminate_process_group(proc)
                break
            time.sleep(0.05)
        rc = proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        _terminate_process_group(proc)
        rc = proc.poll()
    finally:
        if proc.poll() is None:  # Ctrl+C or another error broke the wait
            _terminate_process_group(proc)
        with _ACTIVE_LOCK:
            _ACTIVE_PROCS.pop(rid, None)
        t_out.join(timeout=2.0)
        t_err.join(timeout=2.0)

    wall_s = round(time.monotonic() - t0, 2)
    stdout_full = "".join(stdout_lines)
    stderr_full = "".join(stderr_lines)
    ptok, ctok = parse_tokens_fn(stdout_full, stderr_full)

    if rc in timeout_exit_codes:
        timed_out = True

    # Sweep ephemeral external-agent cache/history artifacts (e.g. .aider*, aider.tags.cache*) before verification
    import shutil as _shutil

    from horus.quality.diagnostics import is_adapter_pollution_path

    for entry in list(ws.iterdir()):
        rel_name = entry.name
        if is_adapter_pollution_path(rel_name) and rel_name not in guard.before_bytes:
            try:
                if entry.is_dir() and not entry.is_symlink():
                    _shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
            except OSError:
                pass

    val = guard.verify_and_enforce(required_new_tests=spec.required_new_tests, rollback_on_violation=True)
    policy_violation = bool(val["protected_tampered"] or val["unauthorized_files"] or val["secret_hits"])
    no_change_violated = bool(spec.expect_no_change and val["changed_files"])

    # Run independent pytest inside bwrap after enforcement (skipped for explicit read-only passes;
    # scoped to `scoped_test_files` when testing an intermediate DAG part before downstream parts run).
    if spec.expect_no_change:
        pytest_rep = {"passed": True, "sandbox_mode": "read_only_skipped"}
    elif spec.scoped_test_files:
        from horus.verifier import _isolated_verifier_env, run_in_os_sandbox, run_process_bounded

        sc_argv = [sys.executable, "-B", "-m", "pytest", "-o", "addopts=", "-q", "-p", "no:cacheprovider", *spec.scoped_test_files]
        sc_env = _isolated_verifier_env(ws, sys.executable)
        if spec.use_os_sandbox:
            sc_rc, sc_out, sc_err, sc_meta = run_in_os_sandbox(
                sc_argv, ws, shell=False, timeout_s=45, env=sc_env, allow_network=False, require_os_sandbox=False,
            )
        else:
            sc_rc, sc_out, sc_err, sc_pmeta = run_process_bounded(sc_argv, ws, shell=False, timeout_s=45, env=sc_env)
            sc_meta = {"sandbox_mode": "direct_host_subprocess", **sc_pmeta}
        pytest_rep = {
            "passed": sc_rc == 0 and not sc_meta.get("timed_out"),
            "returncode": sc_rc,
            "sandbox_mode": sc_meta.get("sandbox_mode", "unknown"),
            "stdout_tail": (sc_out + "\n" + sc_err)[-1200:],
        }
    else:
        pytest_rep = run_baseline_reproduction(ws, use_os_sandbox=spec.use_os_sandbox, timeout_s=45)
    verification_passed = bool(
        pytest_rep["passed"]
        and val["ok"]
        and not policy_violation
        and not no_change_violated
        and not cancelled
        and not timed_out
    )

    prov_err = provider_error_fn(stdout_full, stderr_full, rc) if provider_error_fn else ""
    env_err = "cancelled by caller" if cancelled else ""
    outcome_str = classify_failure(
        available=True,
        provider_compatible=not bool(prov_err),
        env_error=env_err,
        timed_out=timed_out,
        exit_code=rc,
        verification_passed=verification_passed,
        policy_violation=bool(policy_violation or no_change_violated or not val["ok"]),
    )
    if outcome_str == "VERIFIED_SUCCESS":
        if rc not in (0, None):
            # Honor process failure unless explicitly tolerated; external CLI non-zero means engineering issue
            outcome_str = "VERIFICATION_FAILURE" if pytest_rep["passed"] else "ENGINEERING_FAILURE"
        else:
            # ACT-02 invariant: an engineering worker inside the candidate workspace NEVER issues final
            # VERIFIED_SUCCESS; only the designated independent verification authority may do so.
            outcome_str = EngineOutcome.INTERNAL_CHECKS_PASSED.value

    err_msg = prov_err or env_err
    if timed_out and not err_msg:
        err_msg = f"{engine_id} timed out after {spec.timeout_s}s"
    elif policy_violation and not err_msg:
        err_msg = f"HORUS rolled back unauthorized/protected edits: {val['rolled_back']}"
    elif no_change_violated and not err_msg:
        err_msg = f"expect_no_change violated: {val['changed_files']}"
    elif outcome_str == "VERIFICATION_FAILURE" and not pytest_rep.get("passed") and not err_msg:
        err_msg = f"pytest failed: {str(pytest_rep.get('stdout_tail') or '').strip()[-500:]}"

    result = EngineRunResult(
        engine_id=engine_id,
        model=normalize_model_name(spec.model) if spec.model else spec.model,
        outcome=EngineOutcome(outcome_str),
        wall_s=wall_s,
        exit_code=rc,
        prompt_tokens=ptok,
        completion_tokens=ctok,
        changed_files=list(val["changed_files"]),
        unauthorized_files=list(val["unauthorized_files"]),
        protected_tampered=bool(val["protected_tampered"]),
        rolled_back=list(val["rolled_back"]),
        artifact_dir=str(art_dir) if art_dir else None,
        stdout_tail=stdout_full[-1500:],
        stderr_tail=stderr_full[-1200:],
        error=err_msg,
        metadata={
            "lifecycle_state": (
                "INDEPENDENT_VERIFICATION_PENDING"
                if outcome_str == EngineOutcome.INTERNAL_CHECKS_PASSED.value
                else outcome_str
            ),
            "pytest_passed": pytest_rep["passed"],
            "pytest_sandbox": pytest_rep["sandbox_mode"],
            "pytest_output": str(pytest_rep.get("stdout_tail") or "")[-1200:],
            "validation_ok": val["ok"],
            "missing_required_tests": val["missing_required_tests"],
            "weak_tests": val["weak_tests"],
            "duplicate_imports": val["duplicate_imports"],
            "syntax_errors": val["syntax_errors"],
            "no_change_violated": no_change_violated,
            "run_id": rid,
            "stdout": stdout_full[-131072:],
        },
    )

    if art_dir is not None:
        (art_dir / "stdout.txt").write_text(stdout_full, encoding="utf-8", errors="replace")
        (art_dir / "stderr.txt").write_text(stderr_full, encoding="utf-8", errors="replace")
        (art_dir / "git_diff.patch").write_text(_capture_git_diff(ws), encoding="utf-8", errors="replace")
        (art_dir / "events.jsonl").write_text(
            "\n".join(json.dumps(e) for e in events_log) + ("\n" if events_log else ""),
            encoding="utf-8",
        )
        (art_dir / "manifest.json").write_text(
            json.dumps(
                {
                    "engine_id": engine_id,
                    "version": caps.version,
                    "license_spdx": caps.license_spdx,
                    "outcome": result.outcome.value,
                    "wall_s": result.wall_s,
                    "exit_code": rc,
                    "changed_files": result.changed_files,
                    "rolled_back": result.rolled_back,
                    "metadata": result.metadata,
                },
                indent=2,
            ) + "\n",
            encoding="utf-8",
        )

    _emit("finish", outcome=result.outcome.value, wall_s=wall_s)
    return result
