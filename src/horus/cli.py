# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Top-level `horus` CLI and modular subparser registration hook."""

from __future__ import annotations

import argparse
import importlib
import json
import platform
import sqlite3
import shutil
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Sequence

from horus import __version__
from horus.config import (
    DEFAULT_SERVE_HOST,
    DEFAULT_SERVE_PORT,
    default_db_path,
    ensure_horus_home,
    get_horus_home,
)
from horus.db import connect, init_db
from horus.inference.base import InferenceRequest, ProviderUnavailableError
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.litert import LiteRTLMProvider
from horus.inference.ollama import OllamaInferenceProvider
from horus.inference.router import InferenceRouter
from horus.server import run_server

SubparserBuilder = Callable[[Any], None]

_SUBPARSER_BUILDERS: dict[str, SubparserBuilder] = {}

_OPTIONAL_CLI_MODULES: tuple[str, ...] = (
    "horus.agile.cli",
    "horus.android",
    "horus.capture",
    "horus.devlog",
    "horus.logrecords.cli",
    "horus.research.backends",
    "horus.research.oq_lab",
    "horus.link.cli",
    "horus.thoth.cli",
    "horus.workforce.cli",
    "horus.memory.cli",
    "horus.datasets.cli",
    "horus.flight.cli",
    "horus.demo.cli",
    "horus.engine.cli",
    "horus.self_state.cli",
    "horus.github_ops.cli",
    "horus.resources.cli",
    "horus.gaps.cli",
    "horus.projects.cli",
    "horus.quality.cli",
    "horus.browser.cli",
    "horus.desktop.cli",
    "horus.benchmarks.cli",
    "horus.engines.cli",
    "horus.missions.cli",
    "horus.job.cli",
    "horus.configuration.cli",
    "horus.service",
    "horus.worker.cli",
)


# Optional subsystems skipped on this run because a third-party package they import is not
# installed (module name -> missing package). Their commands are left out; nothing they guard runs.
_UNAVAILABLE_SUBSYSTEMS: dict[str, str] = {}


def register_subparser(name: str, builder: SubparserBuilder) -> None:
    """Register an optional subsystem CLI subparser builder."""
    _SUBPARSER_BUILDERS[name] = builder


def _missing_third_party(exc: ImportError) -> str | None:
    """Top-level name of the non-HORUS package an import failed on, or None for HORUS's own code."""
    top = (exc.name or "").split(".", 1)[0]
    if not top or top == "horus":
        return None
    return top


def _unavailable_note() -> str:
    """One line naming the commands left out and the package each one needs."""
    if not _UNAVAILABLE_SUBSYSTEMS:
        return ""
    parts = [f"{mod.removeprefix('horus.')} (needs {pkg})" for mod, pkg in sorted(_UNAVAILABLE_SUBSYSTEMS.items())]
    hint = ""
    if any(pkg in ("cryptography", "rfc8785") for pkg in _UNAVAILABLE_SUBSYSTEMS.values()):
        hint = " Install the mission extra (pip install 'horus[mission]'; on Termux, pkg install python-cryptography)."
    return "Not available because an optional package is missing: " + ", ".join(parts) + "." + hint


def _load_optional_subsystems(
    subparsers: argparse._SubParsersAction[argparse.ArgumentParser],
) -> None:
    _UNAVAILABLE_SUBSYSTEMS.clear()
    for mod_name in _OPTIONAL_CLI_MODULES:
        try:
            mod = importlib.import_module(mod_name)
        except ImportError as exc:
            # Gracefully skip unbuilt optional milestones (M3-M5), but re-raise internal errors.
            missing = exc.name or ""
            pkg_prefix = mod_name.rsplit(".", 1)[0]
            if isinstance(exc, ModuleNotFoundError) and missing in (mod_name, pkg_prefix):
                continue
            # A subsystem whose third-party dependency is not installed (e.g. `cryptography` on a
            # plain Termux install) must not take the whole CLI down. Its commands are left out, so
            # nothing it would sign or verify can run: it fails closed. HORUS's own import errors
            # still raise.
            third_party = _missing_third_party(exc)
            if third_party is not None:
                _UNAVAILABLE_SUBSYSTEMS[mod_name] = third_party
                continue
            raise
        register_fn = getattr(mod, "register_cli", None) or getattr(mod, "register_subparsers", None)
        if callable(register_fn):
            register_fn(subparsers)

    for builder in _SUBPARSER_BUILDERS.values():
        builder(subparsers)


def _cmd_init(args: argparse.Namespace) -> int:
    home = ensure_horus_home()
    db_path = init_db(args.db)
    payload = {
        "status": "initialized",
        "horus_home": str(home),
        "db_path": str(db_path),
    }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"Initialized HORUS_HOME at {home}")
        print(f"Database ready at {db_path}")
    return 0


def _check_fts5() -> bool:
    conn = sqlite3.connect(":memory:")
    try:
        row = conn.execute("SELECT sqlite_compileoption_used('ENABLE_FTS5')").fetchone()
        return bool(row and row[0] == 1)
    finally:
        conn.close()


def _cmd_doctor(args: argparse.Namespace) -> int:
    horus_home = get_horus_home()
    db_target = Path(args.db).expanduser().resolve() if args.db else default_db_path()
    db_exists = db_target.is_file()
    table_count = 0
    wal_mode = "unknown"
    invalid_credentials_count = 0
    if db_exists:
        conn = connect(db_target)
        try:
            table_count = conn.execute(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table'"
            ).fetchone()[0]
            wal_row = conn.execute("PRAGMA journal_mode;").fetchone()
            wal_mode = str(wal_row[0]) if wal_row else "unknown"
            try:
                from horus.thoth.audit import audit_and_remediate_credentials

                invalid_credentials_count = int(
                    audit_and_remediate_credentials(conn, apply=False)["invalid_count"]
                )
            except (ModuleNotFoundError, sqlite3.OperationalError):
                invalid_credentials_count = 0
        finally:
            conn.close()

    ollama = OllamaInferenceProvider(allow_gpu_contend=args.allow_gpu_contend, timeout_s=1.5)
    litert = LiteRTLMProvider()
    fixture = FixtureInferenceProvider()
    from horus.sandbox_os import probe_bwrap_sandbox

    report: dict[str, Any] = {
        "horus_version": __version__,
        "python_version": platform.python_version(),
        "platform": platform.platform(),
        "machine": platform.machine(),
        "sqlite_version": sqlite3.sqlite_version,
        "fts5_enabled": _check_fts5(),
        "horus_home": str(horus_home),
        "horus_home_exists": horus_home.exists(),
        "db_path": str(db_target),
        "db_exists": db_exists,
        "db_table_count": table_count,
        "db_journal_mode": wal_mode,
        "invalid_credentials_count": invalid_credentials_count,
        "os_sandbox": probe_bwrap_sandbox(),
        "providers": {
            "ollama": asdict(ollama.health()),
            "litert_lm": asdict(litert.health()),
            "fixture": asdict(fixture.health()),
        },
    }

    if args.json:
        print(json.dumps(report, indent=2, sort_keys=True))
    else:
        print(f"HORUS v{report['horus_version']} (Python {report['python_version']}, {report['machine']})")
        print(f"SQLite {report['sqlite_version']} | FTS5={report['fts5_enabled']} | WAL={wal_mode}")
        print(f"HORUS_HOME={horus_home} | DB={db_target} (exists={db_exists}, tables={table_count})")
        for name, pdata in report["providers"].items():
            print(
                f"Provider [{name}]: available={pdata['available']} "
                f"capability_class={pdata['capability_class']} reason={pdata['reason']}"
            )
    return 0


def _cmd_infer(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        router = InferenceRouter(conn, allow_gpu_contend=args.allow_gpu_contend)
        req = InferenceRequest(
            prompt=args.prompt,
            model=args.model,
            system_prompt=args.system,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
        )
        try:
            resp = router.infer(req, provider=args.provider, with_memory=args.with_memory)
        except (ProviderUnavailableError, ValueError) as exc:
            if args.json:
                print(json.dumps({"error": str(exc), "capability_class": "unverified"}, indent=2))
            else:
                print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = {
            "receipt_id": resp.receipt_id,
            "provider": resp.provider,
            "model": resp.model,
            "capability_class": resp.capability_class,
            "is_fixture": resp.is_fixture,
            "latency_ms": resp.latency_ms,
            "text": resp.text,
            "metadata": resp.metadata,
        }
        if args.json:
            print(json.dumps(payload, indent=2, sort_keys=True))
        else:
            print(resp.text)
            print(
                f"\n[receipt={resp.receipt_id} provider={resp.provider} "
                f"model={resp.model} capability_class={resp.capability_class} "
                f"is_fixture={resp.is_fixture} latency_ms={resp.latency_ms}]"
            )
        return 0
    finally:
        conn.close()


def _start_local_ollama(settings: Any, host: str | None, provider: str | None, *, wait_s: float = 20.0) -> None:
    """Start `ollama serve` when the loopback Ollama address isn't answering (setting models.start_ollama)."""
    if (provider or "ollama") not in ("ollama", "auto") or not settings.get("models.start_ollama"):
        return
    from horus.inference.ollama_autostart import ensure_local_ollama

    result = ensure_local_ollama(host or settings.get("models.ollama_url"), wait_s=wait_s)
    if result.message:
        print(result.message, file=sys.stderr, flush=True)


def _cmd_serve(args: argparse.Namespace) -> int:
    from horus.configuration.settings import load_settings

    settings = load_settings()
    for problem in settings.problems:
        print(f"settings: {problem}", file=sys.stderr)
    # Requests arrive later, so don't hold the service back: start Ollama and only catch an early exit.
    _start_local_ollama(settings, None, "ollama", wait_s=0)
    try:
        run_server(
            host=args.host,
            port=args.port,
            db_path=args.db,
            allow_gpu_contend=args.allow_gpu_contend,
            repos=args.repo,
        )
    except (PermissionError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


def _cmd_physics_verify(args: argparse.Namespace) -> int:
    from horus.assimilated.physics_bounds import (
        check_chsh,
        check_not_refuted_constant,
        verify_wen_plaquette_code,
    )

    wen = verify_wen_plaquette_code(check_distance=not getattr(args, "fast", False))
    chsh = asdict(check_chsh(2.0 * (2.0 ** 0.5)))
    refuted_guard = asdict(check_not_refuted_constant(51.843, label="theta_lock"))
    ok = bool(
        wen.get("all_pairs_commute")
        and wen.get("logical_representatives_valid")
        and wen.get("stabilizer_rank") == 14
        and chsh.get("verdict") == "CONSISTENT"
        and refuted_guard.get("verdict") == "RULED_OUT"
    )
    payload = {
        "ok": ok,
        "capability_class": "deterministic_verification",
        "execution_mode": "CLASSICAL_SIMULATION",
        "wen_plaquette": wen,
        "tsirelson_bound_check": chsh,
        "refuted_constant_guard": refuted_guard,
    }
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(
            f"HORUS Physics Verification ({payload['execution_mode']}): ok={ok} "
            f"[[{wen['n_data_qubits']},{wen['n_logical_qubits_k']},{wen['distance']}]]"
        )
    return 0 if ok else 1


def _cmd_tui(args: argparse.Namespace) -> int:
    from horus.inference import terminal
    from horus.tui import launch_horus_tui

    mode: str | None = getattr(args, "mode", None)
    if getattr(args, "dashboard", False):
        mode = "dashboard"
    elif getattr(args, "compact", False):
        mode = "compact"
    elif getattr(args, "inline", False):
        mode = "inline"

    from horus.configuration.settings import load_settings

    repo = getattr(args, "repo", ".")
    settings = load_settings(repo)
    for problem in settings.problems:
        print(f"settings: {problem}", file=sys.stderr)
    engine_id, model = _console_worker(getattr(args, "engine", None), getattr(args, "model", None), settings)
    try:
        policy = _console_policy(getattr(args, "policy", None), team=bool(getattr(args, "team", False)), settings=settings)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    generation = _generation_settings(settings)
    host = getattr(args, "host", None) or settings.get("models.ollama_url")
    provider = getattr(args, "provider", None) or "ollama"
    if terminal.enabled():
        if any(getattr(args, flag, None) for flag in ("model", "provider", "host", "engine", "policy", "team")):
            print("The Quantum Agent Lab terminal uses a fixed OSIRIS CPU model and text-only chat.", file=sys.stderr)
            return 2
        provider, model, engine_id, policy, host = "qal", terminal.MODEL, "native_horus", "single", None
        generation.update(num_ctx=4096, num_predict=512, temperature=0.1)
        mode = mode or "workspace"
    else:
        _start_local_ollama(settings, getattr(args, "host", None), provider)
    session_id = getattr(args, "session", None)
    resume = bool(getattr(args, "resume", False)) or (
        session_id is None and bool(settings.get("general.resume_last_session"))
    )
    launch_horus_tui(
        mode=mode,
        repo=repo,
        model=model,
        provider=provider,
        engine_id=engine_id,
        policy=policy,
        db_path=getattr(args, "db", None),
        session_id=session_id,
        resume_last=resume,
        host=host,
        use_os_sandbox=not bool(getattr(args, "no_os_sandbox", False)),
        **generation,
    )
    return 0


def _generation_settings(settings: Any) -> dict[str, Any]:
    """Model call settings for the runtime controller (0 context = the model's own profile)."""
    return {
        "temperature": settings.get("models.temperature"),
        "num_ctx": settings.get("models.context_tokens") or None,
        "num_predict": settings.get("models.max_output_tokens"),
        "task_timeout_s": settings.get("engineering.task_timeout_s"),
        "tool_details": settings.get("appearance.tool_details"),
    }


def _cmd_headless_run(args: argparse.Namespace) -> int:
    from horus.tui.intent import console_intent
    from horus.tui.runtime import HorusRuntimeController
    from horus.tui.views.headless import run_headless_json

    objective = getattr(args, "task", None) or getattr(args, "objective", None) or ""
    if objective == "-":
        if getattr(args, "request_id", None) and hasattr(sys.stdin, "reconfigure"):
            sys.stdin.reconfigure(newline="")  # preserve the exact bytes bound by service intake
        objective = sys.stdin.read()
    request_id = getattr(args, "request_id", None)
    accept_with = list(getattr(args, "accept_with", None) or [])
    if accept_with:
        from horus.quality.acceptance import OperatorAcceptanceTests

        if not getattr(args, "procedure", False):
            print("ERROR: --accept-with needs --procedure", file=sys.stderr)
            return 2
        try:
            OperatorAcceptanceTests.read(accept_with, getattr(args, "repo", "."))
        except (OSError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
    from horus.configuration.settings import load_settings

    settings = load_settings(getattr(args, "repo", "."))
    engine_id, model = _console_worker(getattr(args, "engine", None), getattr(args, "model", None), settings)
    try:
        policy = _console_policy(getattr(args, "policy", None), team=bool(getattr(args, "team", False)), settings=settings)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if getattr(args, "procedure", False) or getattr(args, "resumes", None) or not console_intent(objective):
        _start_local_ollama(settings, getattr(args, "host", None), getattr(args, "provider", "ollama"))
    gen = _generation_settings(settings)
    gen.pop("tool_details")
    ctrl = HorusRuntimeController(
        repo=getattr(args, "repo", "."),
        model=model,
        provider=getattr(args, "provider", "ollama"),
        engine_id=engine_id,
        policy=policy,
        explicit_engine=getattr(args, "engine", None) is not None,
        explicit_policy=(getattr(args, "policy", None) is not None or bool(getattr(args, "team", False))),
        mode="headless",
        db_path=getattr(args, "db", None),
        session_id=getattr(args, "session", None),
        host=getattr(args, "host", None) or settings.get("models.ollama_url"),
        use_os_sandbox=not bool(getattr(args, "no_os_sandbox", False)),
        **{k: v for k, v in gen.items() if v is not None},
    )
    accept = bool(getattr(args, "accept_current_files", False))
    import signal
    import threading

    def _stop(_sig: int, _frame: Any) -> None:  # `kill` or a service stop: same as Ctrl-C, so it is recorded
        raise KeyboardInterrupt

    on_main = threading.current_thread() is threading.main_thread()
    previous_term = signal.signal(signal.SIGTERM, _stop) if on_main else None
    try:
        if getattr(args, "json", False):
            return run_headless_json(
                ctrl,
                objective,
                procedure_mode=bool(getattr(args, "procedure", False)),
                acceptance_tests=accept_with,
                request_id=request_id,
                resumes=getattr(args, "resumes", None),
                accept_current_files=accept,
            )
        if getattr(args, "procedure", False):
            res = ctrl.dispatch_procedure_work(
                objective, acceptance_tests=accept_with, request_id=request_id, resumes=getattr(args, "resumes", None),
                accept_current_files=accept,
            )
            print(json.dumps(res, indent=2, sort_keys=True))
            return 0 if res.get("outcome") == "VERIFIED_SUCCESS" else 1
        if objective.strip().startswith("/"):
            # Text mode must honour `/command` exactly like `--json` and the console do; otherwise
            # recovery commands such as `/checkpoint` are unreachable behind the guard they clear.
            from horus.tui.commands.registry import execute_slash_command
            from horus.tui.rendering.theme import detect_render_profile

            cres = execute_slash_command(
                objective.strip(), ctrl, detect_render_profile(force_plain=True), transport_provenance="typed"
            )
            print(cres.text)
            return 0 if cres.ok else 1
        res = ctrl.run_conversational_objective(
            objective, request_id=request_id, resumes=getattr(args, "resumes", None), accept_current_files=accept
        )
        if res.get("ok"):
            print(res.get("content", ""))
            return 0
        print(f"ERROR: {res.get('error', 'execution failed')}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        ctrl.interrupted(request_id)
        print("Cancelled.", file=sys.stderr)
        return 130
    finally:
        ctrl.close()
        if on_main:
            signal.signal(signal.SIGTERM, previous_term)


def _add_tui_launch_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--mode", default=None, choices=("workspace", "inline", "compact", "dashboard"),
                   help="Console to open (default: the full-screen workspace on a terminal 65 columns or wider, Termux included; inline when narrower and in a pipe)")
    p.add_argument("--dashboard", action="store_true", help="Launch full-screen engineering command center")
    p.add_argument("--compact", action="store_true", help="Launch compact mobile/Termux console (>=40 cols)")
    p.add_argument("--inline", action="store_true", help="Launch inline scrollback-preserving console")
    p.add_argument("--repo", default=".", help="Target repository workspace (default: .)")
    p.add_argument("--model", default=None, help="Local inference model tag")
    p.add_argument("--provider", default=None, choices=("ollama", "litert", "auto"), help="Local inference provider")
    p.add_argument("--engine", default=None, help="Engine for engineering tasks (default: native_horus; upstream adapters stay fail-closed when unavailable)")
    p.add_argument("--policy", default=None, choices=("single", "heterogeneous", "team"), help="Execution policy (single, heterogeneous, team)")
    p.add_argument("--team", action="store_true", help="Alias for --policy team")
    p.add_argument("--db", default=None, help="Path to HORUS SQLite database")
    p.add_argument("--session", default=None, help="Explicit TUI session ID to open or resume")
    p.add_argument("--resume", action="store_true", help="Resume latest engineering session for repository")
    p.add_argument("--host", default=None, help="Loopback Ollama URL override")
    p.add_argument("--no-os-sandbox", action="store_true", help="Disable bwrap sandbox in restricted test environments")


def build_parser() -> argparse.ArgumentParser:
    """Construct the root `horus` argument parser with core and optional subparsers."""
    parser = argparse.ArgumentParser(
        prog="horus",
        description=(
            "HORUS — Sovereign Interactive Engineering Runtime, THOTH computational education, "
            "workforce lifecycle, and institutional memory."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", required=True)

    from horus.gateway import register as register_gateway
    register_gateway(subparsers)

    p_tui = subparsers.add_parser("tui", help="Launch HORUS S10 interactive terminal engineering console")
    _add_tui_launch_flags(p_tui)
    p_tui.set_defaults(func=_cmd_tui)

    p_run = subparsers.add_parser("run", help="Headless structured execution (`horus run --json --task ...`)")
    p_run.add_argument("objective", nargs="?", default="", help="Engineering objective or `/command`")
    p_run.add_argument("--task", "--prompt", dest="task", default=None, help="Explicit engineering objective, or - to read it from standard input")
    p_run.add_argument("--json", action="store_true", help="Stream structured `horus.protocol.v1` JSONL events")
    p_run.add_argument("--procedure", action="store_true", help="Run full S10 EQD+PQE+QCA procedure engine")
    p_run.add_argument(
        "--accept-with",
        action="append",
        default=[],
        metavar="TEST_FILE",
        help="Your own pytest file, kept outside the repo and hidden from the model. With --procedure, "
        "only these tests can make the outcome VERIFIED_SUCCESS (repeatable)",
    )
    p_run.add_argument("--repo", default=".", help="Target repository workspace")
    p_run.add_argument("--model", default=None, help="Local inference model tag (default: setting models.default)")
    p_run.add_argument("--provider", default="ollama", choices=("ollama", "litert", "auto"))
    p_run.add_argument("--engine", default=None, help="Qualified engineering execution engine (default: setting engineering.engine)")
    p_run.add_argument("--policy", default=None, choices=("single", "heterogeneous", "team"), help="Execution policy (single, heterogeneous, team)")
    p_run.add_argument("--team", action="store_true", help="Alias for --policy team")
    p_run.add_argument("--db", default=None, help="Path to HORUS SQLite database")
    p_run.add_argument("--session", default=None, help="Explicit session ID")
    p_run.add_argument("--request-id", default=None, help="Your own ID for this request, recorded in the session journal")
    p_run.add_argument("--host", default=None, help="Loopback Ollama URL override")
    p_run.add_argument("--no-os-sandbox", action="store_true")
    p_run.add_argument(
        "--accept-current-files",
        action="store_true",
        help="Take the files as they are now as the session baseline before running (continue after an interruption)",
    )
    p_run.add_argument(
        "--resumes",
        default=None,
        metavar="REQUEST_ID",
        help="The interrupted request this one continues; the result is judged against the files as they were when it started",
    )
    p_run.set_defaults(func=_cmd_headless_run)

    p_init = subparsers.add_parser("init", help="Initialize HORUS_HOME and SQLite database")
    p_init.add_argument("--db", default=None, help="Path to SQLite database (default: $HORUS_HOME/horus.db)")
    p_init.add_argument("--json", action="store_true", help="Emit JSON output")
    p_init.set_defaults(func=_cmd_init)

    p_doc = subparsers.add_parser("doctor", help="Inspect runtime, SQLite FTS5, and providers")
    p_doc.add_argument("--db", default=None, help="Path to SQLite database")
    p_doc.add_argument("--allow-gpu-contend", action="store_true", default=None, help="Check Ollama allowing GPU contention")
    p_doc.add_argument("--json", action="store_true", help="Emit JSON diagnostic report")
    p_doc.set_defaults(func=_cmd_doctor)

    p_infer = subparsers.add_parser("infer", help="Run inference through unified provider router")
    p_infer.add_argument(
        "--provider",
        choices=("auto", "ollama", "litert", "fixture"),
        default="auto",
        help="Inference provider (auto never falls back to fixture)",
    )
    p_infer.add_argument("--model", default=None, help="Target model identifier")
    p_infer.add_argument("--system", default=None, help="Optional system prompt")
    p_infer.add_argument("--prompt", required=True, help="Prompt text")
    p_infer.add_argument("--allow-gpu-contend", action="store_true", default=None, help="Allow contending with active Ollama VRAM model")
    p_infer.add_argument("--with-memory", action="store_true", help="Inject pre-work institutional memory")
    p_infer.add_argument("--temperature", type=float, default=0.0, help="Sampling temperature")
    p_infer.add_argument("--max-tokens", type=int, default=512, help="Maximum generated tokens")
    p_infer.add_argument("--db", default=None, help="Path to SQLite database")
    p_infer.add_argument("--json", action="store_true", help="Emit JSON output")
    p_infer.set_defaults(func=_cmd_infer)

    p_serve = subparsers.add_parser("serve", help="Start loopback-only HORUS HTTP API server")
    p_serve.add_argument("--host", default=DEFAULT_SERVE_HOST, help="Loopback bind host (default: 127.0.0.1)")
    p_serve.add_argument("--port", type=int, default=DEFAULT_SERVE_PORT, help="Bind port (default: 8775)")
    p_serve.add_argument("--db", default=None, help="Path to SQLite database")
    p_serve.add_argument(
        "--repo",
        action="append",
        default=[],
        help="Let clients that hold HORUS_HOME/serve.token run engineering sessions in this repository (repeatable)",
    )
    p_serve.add_argument("--allow-gpu-contend", action="store_true", default=None, help="Allow Ollama GPU contention")
    p_serve.set_defaults(func=_cmd_serve)

    p_phys = subparsers.add_parser("physics", help="Classical GF(2) QEC & CODATA physical bound verification")
    phys_sub = p_phys.add_subparsers(dest="physics_cmd", required=True)
    p_phys_v = phys_sub.add_parser("verify", help="Verify [[16,2,4]] Wen-plaquette code and CODATA bounds")
    p_phys_v.add_argument("--fast", action="store_true", help="Skip distance-4 exhaustive weight<=3 scan")
    p_phys_v.add_argument("--json", action="store_true", help="Emit JSON report")
    p_phys_v.set_defaults(func=_cmd_physics_verify)

    _load_optional_subsystems(subparsers)
    note = _unavailable_note()
    if note:
        parser.epilog = note
    return parser


_TUI_ROOT_FLAGS: frozenset[str] = frozenset(
    {
        "--mode",
        "--dashboard",
        "--compact",
        "--inline",
        "--repo",
        "--model",
        "--provider",
        "--engine",
        "--policy",
        "--team",
        "--db",
        "--session",
        "--resume",
        "--host",
        "--no-os-sandbox",
    }
)


def _console_worker(engine: str | None, model: str | None, settings: Any = None) -> tuple[str, str]:
    """Pick the console's task engine and model where the operator named none.

    Named on the command line > settings (`engineering.engine`, `models.default`) > built-in default.

    Default is the native HORUS engine: it is the only candidate whose session, model,
    tool, editing, test and recovery paths are complete in-repo (offline-capable, bwrap
    confined) and that verified work end-to-end in the S9/S10 harnesses. External engines
    (opencode, aider, pi, vibe, codex, antigravity) remain selectable via --engine but stay
    fail-closed when their binary/model is unavailable, and none has out-scored native on
    the unchanged held-out suites (docs/S9_ENGINEERING_REPORT.md; S10 gate NOT_QUALIFIED).
    """
    if settings is None:
        from horus.configuration.settings import load_settings

        settings = load_settings()
    if engine is None:
        engine = str(settings.get("engineering.engine"))
    if model:
        return engine, model
    if engine == "opencode" and settings.is_default("models.default"):
        return engine, "qwen3-8b-16k:latest"  # the measured OpenCode tool-calling model
    return engine, str(settings.get("models.default"))


def _console_policy(policy: str | None = None, *, team: bool = False, settings: Any = None) -> str:
    """Resolve active execution policy: `--team` / `--policy` > `engineering.policy` setting."""
    if team:
        if policy is not None and policy != "team":
            raise ValueError(f"--team cannot be combined with --policy {policy}")
        return "team"
    if policy is not None:
        clean = str(policy).strip().lower()
        if clean not in {"single", "heterogeneous", "team"}:
            raise ValueError(f"Unknown policy {policy!r}; expected one of single, heterogeneous, team")
        return clean
    if settings is None:
        from horus.configuration.settings import load_settings

        settings = load_settings()
    return str(settings.get("engineering.policy"))


def _console_defaults() -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="horus")
    _add_tui_launch_flags(parser)
    args = parser.parse_args([])
    from horus.configuration.settings import load_settings

    default_repo = load_settings().get("general.default_repo")
    if default_repo and Path(default_repo).is_dir() and not _inside_git_repo(Path.cwd()):
        args.repo = default_repo
    return args


def _inside_git_repo(path: Path) -> bool:
    return any((p / ".git").exists() for p in (path.resolve(), *path.resolve().parents))


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint (`horus`, `horus --dashboard`, `horus --compact`, subcommands, or bare `horus repl`)."""
    import sys

    raw_argv = list(argv) if argv is not None else list(sys.argv[1:])
    if raw_argv and (raw_argv[0].split("=", 1)[0] in _TUI_ROOT_FLAGS or (raw_argv[0] == "tui" and "--help" not in raw_argv and "-h" not in raw_argv)):
        tui_argv = raw_argv[1:] if raw_argv[0] == "tui" else raw_argv
        fast_p = argparse.ArgumentParser(prog="horus")
        _add_tui_launch_flags(fast_p)
        fast_args = fast_p.parse_args(tui_argv)
        return _cmd_tui(fast_args)
    if not raw_argv and sys.stdin.isatty() and sys.stdout.isatty():
        return _cmd_tui(_console_defaults())  # bare `horus` opens the console
    parser = build_parser()
    try:
        args = parser.parse_args(raw_argv)
    except SystemExit as exc:
        if exc.code not in (0, None) and _UNAVAILABLE_SUBSYSTEMS:
            print(_unavailable_note(), file=sys.stderr)
        raise
    func = getattr(args, "func", None)
    if not callable(func):
        parser.print_help()
        return 1
    return int(func(args))
