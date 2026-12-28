# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Typed Command Registry backed exclusively by real HORUS backend capabilities."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from horus.engines.registry import discover_all_engines
from horus.inference import terminal
from horus.memory.experience_ledger import retrieve_verified_experience
from horus.quality.procedures import (
    discover_dependencies,
    extract_requirement_checklist,
    index_repository,
    not_a_project,
)
from horus.security import is_forbidden_secret_name
from horus.thoth.competencies import HORUS_INTERNAL_DESIGNATIONS, inspect_pairing_qualifications
from horus.tui.components.approval import AuthorizationError, render_approval_dialog
from horus.tui.rendering.diff_view import render_diff_lines
from horus.tui.rendering.theme import RenderProfile, render_theme_preview
from horus.tui.runtime import INTERACTION_MODES, PROJECT_REQUIRED, HorusRuntimeController


@dataclass(frozen=True)
class CommandSpec:
    name: str
    group: str  # "Engineering" | "Intelligence" | "Governance" | "Runtime"
    arg_schema: str
    summary: str
    capability: str


@dataclass
class CommandResult:
    command: str
    ok: bool
    should_exit: bool = False
    code: str = "OK"  # "OK" | "UNAVAILABLE" | "DENIED" | "INVALID_ARGS" | "ERROR"
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


COMMAND_SPECS: tuple[CommandSpec, ...] = (
    # Engineering (10)
    CommandSpec("/plan", "Engineering", "<objective>", "Build deterministic S10 10-stage execution plan & checklist", "quality.procedures.plan"),
    CommandSpec("/work", "Engineering", "<objective>", "Execute procedure-directed PQE + QCA work in current workspace", "quality.orchestrator.work"),
    CommandSpec("/tasks", "Engineering", "[filter]", "Inspect active/scheduled engineering task queue & dependencies", "tui.runtime.tasks"),
    CommandSpec("/dispatch", "Engineering", "<objective>", "Delegate engineering task through Engineering Quality Dispatcher", "quality.orchestrator.dispatch"),
    CommandSpec("/diff", "Engineering", "[path]", "Inspect syntax-highlighted git source modifications", "git.working_tree_diff"),
    CommandSpec("/test", "Engineering", "[target]", "Execute pytest inside bounded bwrap OS sandbox", "sandbox.pytest"),
    CommandSpec("/execute", "Engineering", "<command>", "Run a shell command under the same policy as !command", "tui.runtime.execute_governed_shell"),
    CommandSpec("/verify", "Engineering", "", "Request independent QCA verification & tamper-evident receipt", "quality.qca.verify"),
    CommandSpec("/checkpoint", "Engineering", "[label]", "Create reversible Vibe workspace checkpoint & reconcile baseline", "assimilated.vibe_checkpoints.save"),
    CommandSpec("/undo", "Engineering", "", "Governed rollback to most recent workspace checkpoint", "assimilated.vibe_checkpoints.undo"),
    # Intelligence
    CommandSpec("/gateway", "Intelligence", "[models|status|free <message>]", "Neon development chat, one free prompt without history or tools", "inference.neon.chat"),
    CommandSpec("/model", "Intelligence", "[model_tag]", "Discover installed Ollama models or switch active model", "inference.ollama.models"),
    CommandSpec("/provider", "Intelligence", "[ollama|litert|auto]", "Inspect or switch local inference provider (zero-spend)", "inference.router.provider"),
    CommandSpec("/engine", "Intelligence", "[engine_id]", "Inspect or select qualified engineering execution engine", "engines.registry.select"),
    CommandSpec("/agents", "Intelligence", "", "Inspect HORUS engineering workforce operational state", "workforce.runtime_state"),
    CommandSpec("/workforce", "Intelligence", "", "Inspect multidisciplinary workforce & competency designations", "workforce.designations"),
    CommandSpec("/skills", "Intelligence", "[filter]", "Discover registered THOTH skills and engine tools", "thoth.skills_and_tools"),
    CommandSpec("/thoth", "Intelligence", "[subject_or_model]", "Inspect THOTH courses, exams, and 10-competency matrix", "thoth.competencies.inspect"),
    CommandSpec("/qualifications", "Intelligence", "", "Inspect HORUS internal designations (H-CAPM..H-IQA)", "thoth.designations.list"),
    CommandSpec("/quantum", "Intelligence", "[refresh]", "Show the DNA-Lang toolchain and local simulator HORUS uses (no hardware execution)", "research.toolchain.discover"),
    CommandSpec("/circuit", "Intelligence", "<circuit.dna | example>", "Compile a DNA-Lang circuit to OpenQASM 3", "research.commands.circuit"),
    CommandSpec("/simulate", "Intelligence", "<circuit> [shots] [seed] [question=…]", "Simulate a circuit locally and save it as an experiment", "research.experiments.simulate"),
    CommandSpec("/experiments", "Intelligence", "[id | rerun id | compare a b | export id]", "List, show, rerun, compare and export saved experiments", "research.experiments"),
    CommandSpec("/research", "Intelligence", "[verify]", "Run deterministic GF(2) Wen-plaquette & CODATA research verification", "assimilated.physics_bounds"),
    CommandSpec("/memory", "Intelligence", "[query]", "Search leak-free persistent engineering experience & memory", "memory.experience_ledger"),
    # Governance (5)
    CommandSpec("/permissions", "Governance", "", "Inspect active authorization policy, pending requests & scoped grants", "governance.authorization_broker"),
    CommandSpec("/approve", "Governance", "<auth_id> [once|scoped]", "Explicitly authorize a pending action by ID", "governance.approve"),
    CommandSpec("/deny", "Governance", "<auth_id>", "Explicitly reject a pending action by ID", "governance.deny"),
    CommandSpec("/proposal", "Governance", "[show | history | reject | reload | selftest]", "Review the open paste proposal (F6 approves the shown revision once)", "proposals.workflow"),
    CommandSpec("/audit", "Governance", "", "Inspect authorization audit trail & provenance triggers", "governance.audit_trail"),
    CommandSpec("/evidence", "Governance", "", "Inspect independent verification receipts in SQLite & session", "db.verification_receipts"),
    # Runtime (14)
    CommandSpec("/repo", "Runtime", "[path]", "Show the attached project, or attach another folder without leaving", "tui.runtime.attach_repo"),
    CommandSpec("/mode", "Runtime", "[chat|plan|agent|swarm]", "Choose how messages are treated: read-only, plan, automatic, or team", "tui.runtime.set_interaction"),
    CommandSpec("/clear", "Runtime", "", "Start an empty session here; the current one stays in /sessions", "tui.runtime.new_session"),
    CommandSpec("/mcp", "Runtime", "", "Say whether MCP servers are available to HORUS", "tui.commands.mcp"),
    CommandSpec("/status", "Runtime", "", "Inspect runtime, procedure state, acceptance state & budgets", "tui.runtime.status"),
    CommandSpec("/nodes", "Runtime", "", "Discover Node Beta (WSL2/GPU) & Node Alpha (Termux/ARM64) state", "resources.dual_substrate"),
    CommandSpec("/route", "Runtime", "[local|node_beta|node_alpha]", "Configure governed workload routing across substrates", "resources.workload_routing"),
    CommandSpec("/context", "Runtime", "[tokens]", "Workspace, services, tools, models, devices and context-window use", "tui.workspace_context.snapshot"),
    CommandSpec("/compact", "Runtime", "", "Compact intermediate session context preserving objective", "assimilated.vibe_compaction"),
    CommandSpec("/sessions", "Runtime", "", "Browse persisted durable engineering sessions", "db.tui_engineering_sessions"),
    CommandSpec("/resume", "Runtime", "<session_id>", "Switch to a persisted session with baseline check", "tui.runtime.resume"),
    CommandSpec("/settings", "Runtime", "[search | key [value|reset]]", "List, search and change your HORUS settings (saved to ~/.horus/config.toml)", "configuration.settings"),
    CommandSpec("/theme", "Runtime", "[name]", "Preview every theme in its own colours, then switch to one", "tui.rendering.theme.render_theme_preview"),
    CommandSpec("/help", "Runtime", "[group_or_cmd]", "List all registered HORUS commands and keyboard shortcuts", "tui.commands.help"),
    CommandSpec("/pair", "Runtime", "[list|remove <id>|off]", "Connect your phone to this console's sessions", "link.pair"),
    CommandSpec("/exit", "Runtime", "", "Save session state, restore terminal, and exit cleanly", "tui.runtime.exit"),
)

_QAL_FIXED = {"/provider", "/model", "/engine", "/mode"}
_QAL_DISABLED = {"/gateway", "/work", "/dispatch", "/plan"}
QAL_COMMAND_SPECS = (
    CommandSpec("/assist", "Intelligence", "<message>", "Ask OSIRIS through Quantum Agent Lab", "qal.chat"),
    *(s for s in COMMAND_SPECS if s.name not in _QAL_FIXED | _QAL_DISABLED),
)
_SPEC_BY_NAME: dict[str, CommandSpec] = {s.name: s for s in COMMAND_SPECS}


def list_command_names() -> list[str]:
    return [s.name for s in COMMAND_SPECS]


def command_arguments(command: str, controller: HorusRuntimeController) -> list[str]:
    """What can follow `command`, for Tab completion."""
    if getattr(controller, "provider", None) == "qal" and command in _QAL_FIXED | {"/models", "/thoth"}:
        return []
    if command in ("/model", "/models", "/thoth"):
        return sorted(controller.client.probe_tags_detailed()[0]) if controller.chat_fn is None else [controller.model]
    if command == "/engine":
        return [e["engine_id"] for e in discover_all_engines() if e.get("available")]
    if command == "/resume":
        rows = controller.conn.execute(
            "SELECT session_id FROM tui_engineering_sessions WHERE workspace_path = ? ORDER BY updated_at DESC LIMIT 50",
            (str(controller.repo),),
        )
        return [r["session_id"] for r in rows]
    if command in ("/approve", "/deny"):
        return [r.authorization_id for r in controller.auth_broker.pending_requests()]
    if command == "/help":
        return [s.name for s in COMMAND_SPECS]
    if command == "/repo":
        return known_projects(controller)
    if command == "/mode":
        return list(INTERACTION_MODES)
    if command in ("/circuit", "/simulate"):
        from horus.research.commands import circuit_choices

        return circuit_choices(controller.repo)
    if command == "/experiments":
        from horus.research.experiments import list_experiments

        return ["rerun", "compare", "export", *[str(r["experiment_id"]) for r in list_experiments()[:10]]]
    if command == "/quantum":
        return ["refresh"]
    if command == "/theme":
        from horus.configuration.settings import THEMES

        return list(THEMES)
    if command == "/settings":
        from horus.configuration.settings import REGISTRY

        return sorted(REGISTRY)
    return {
        "/provider": ["auto", "litert", "ollama"],
        "/route": ["local", "node_alpha", "node_beta"],
        "/settings": ["details=off", "details=on", "tab=Console", "tab=Evidence", "tab=System", "tab=Workforce", "temperature="],
    }.get(command, [])


def known_projects(controller: HorusRuntimeController, *, limit: int = 20) -> list[str]:
    """Folders that already have HORUS sessions and still exist, most recent first."""
    rows = controller.conn.execute(
        "SELECT workspace_path, MAX(updated_at) AS seen FROM tui_engineering_sessions "
        "GROUP BY workspace_path ORDER BY seen DESC LIMIT 60"
    )
    found = [str(r["workspace_path"]) for r in rows]
    return [p for p in found if Path(p).is_dir() and not not_a_project(Path(p))][:limit]


def _repo_command(arg: str, controller: HorusRuntimeController, provenance: str) -> CommandResult:
    cmd = "/repo"
    if not arg:
        here = "no project attached (text chat only)" if controller.chat_only else (
            f"{controller.repo} ({controller.state.repo_branch or 'no branch'})")
        others = [p for p in known_projects(controller) if p != str(controller.repo)]
        lines = [f"Project: {here}"]
        if others:
            lines += ["Recent projects:", *(f"  {p}" for p in others[:10])]
        lines.append("Attach another with /repo <path>.")
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"repo": str(controller.repo), "recent": others})
    if provenance != "typed":  # it changes which files later requests may edit
        return CommandResult(command=cmd, ok=False, code="DENIED", text="`/repo <path>` only works when typed, never from pasted text.")
    res = controller.attach_repo(arg.strip().strip("\"'"))
    if not res["ok"]:
        return CommandResult(command=cmd, ok=False, code=str(res["code"]), text=str(res["message"]))
    if not res["switched"]:
        return CommandResult(command=cmd, ok=True, text=f"Already in {res['repo']}.", data=res)
    text = f"Attached {res['repo']} (session {controller.state.session_id})."
    if res["chat_only"]:
        text += " This is not a project folder, so only text chat works here."
    elif controller.state.reconcile_required:
        text += " Its files could not be scanned completely; /status says why."
    return CommandResult(command=cmd, ok=True, text=text, data={**res, "switched_session": True})


def _mode_command(arg: str, controller: HorusRuntimeController) -> CommandResult:
    cmd = "/mode"
    if arg:
        res = controller.set_interaction(arg)
        if not res["ok"]:
            return CommandResult(command=cmd, ok=False, code=str(res["code"]), text=str(res["message"]))
    about = {
        "chat": "answers and reads files, never edits",
        "plan": "replies with a plan, never edits",
        "agent": "questions read; change requests edit, check and repair",
        "swarm": "like agent, with change requests split across a team",
    }
    now = controller.interaction
    lines = [f"Mode: {now} ({about[now]})"]
    if not arg:
        lines += [f"  {'*' if m == now else ' '} {m:<6} {about[m]}" for m in INTERACTION_MODES]
    return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"mode": now, "policy": controller.policy})


def _untracked_diff(repo: Path, only: str) -> str:
    """New files, which `git diff` leaves out. Nothing is added to the operator's index."""
    listed = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "--others", "--exclude-standard", "-z", "--", only or "."],
        capture_output=True, text=True, timeout=10, check=False,
    ).stdout  # fmt: skip
    parts = []
    for name in [n for n in listed.split("\0") if n and not is_forbidden_secret_name(n)][:50]:
        shown = subprocess.run(
            ["git", "-C", str(repo), "diff", "--no-index", "--", "/dev/null", name],
            capture_output=True, text=True, errors="replace", timeout=10, check=False,
        )  # fmt: skip
        parts.append(shown.stdout)
    return "".join(parts)


def _pair_command(arg: str, controller: HorusRuntimeController, provenance: str) -> CommandResult:
    from horus import link

    def done(text: str, ok: bool = True) -> CommandResult:
        return CommandResult(command="/pair", ok=ok, code="OK" if ok else "INVALID_ARGS", text=text)

    if provenance != "typed":
        return done("`/pair` only works when typed, never from pasted text.", ok=False)
    words = arg.split()
    if words == ["list"]:
        rows = [f"  {i}  {d['name']}  paired {d['paired_at']}" for i, d in link.devices().items()]
        return done("\n".join(rows) or "No paired devices.")
    if len(words) == 2 and words[0] == "remove":
        return done("Removed." if link.unpair(words[1]) else "No such device.")
    if words == ["off"]:
        controller.stop_link()
        return done("The phone link is off.")
    if words:
        return done("Use /pair, /pair list, /pair remove <id> or /pair off.", ok=False)
    note = controller.start_link()
    return done(link.pairing_text() + ("\n" + note if note else ""))



def _settings_command(arg: str, controller: HorusRuntimeController) -> CommandResult:
    """`/settings`: the same settings as `horus config`, read and changed from the console."""
    from horus.configuration.settings import (
        REGISTRY, SettingError, load_settings, parse_value, resolve_key, update_settings,
    )

    cmd = "/settings"
    words = arg.replace("=", " ", 1).split(None, 1) if arg else []
    try:
        setting = resolve_key(words[0]) if words else None
    except (SettingError, KeyError):
        setting = None
    if words and setting is not None and len(words) == 2:
        raw = words[1].strip()
        try:
            value = None if raw.lower() in ("reset", "default") else parse_value(setting, raw)
            path = update_settings({setting.key: value})
        except SettingError as exc:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text=str(exc))
        now = load_settings(controller.repo)
        if setting.key == "models.temperature":
            controller.temperature = float(now.get(setting.key))
        elif setting.key == "engineering.engine":
            controller.engine_id = str(now.get(setting.key))
            controller.state.engine_id = controller.engine_id
            controller._sync_session_row()
        elif setting.key == "engineering.policy":
            controller.switch_policy(str(now.get(setting.key)))
        shown = now.rows(search=setting.key)
        display = next((r["display"] for r in shown if r["key"] == setting.key), str(now.get(setting.key)))
        text = f"{setting.key} = {display}  (saved to {path}; applies: {setting.applies})"
        return CommandResult(command=cmd, ok=True, text=text, data={"key": setting.key, "value": now.get(setting.key),
                             "appearance_changed": setting.key.startswith("appearance.")})
    current = load_settings(controller.repo)
    if words and setting is not None:
        row = next(r for r in current.rows() if r["key"] == setting.key)
        lines = [f"{row['key']} = {row['display']}  ({row['source']})", f"  {row['description']}",
                 f"  default {row['default']!r}; applies: {row['applies']}"]
        if row["choices"]:
            lines.append(f"  choices: {', '.join(row['choices'])}")
        lines.append(f"  change: /settings {row['key']} <value>   ·   back to default: /settings {row['key']} reset")
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data=row)
    rows = current.rows(search=arg or None)
    if not rows:
        return CommandResult(command=cmd, ok=False, code="NOT_FOUND",
                             text=f"No setting matches {arg!r}. `/settings` lists all {len(REGISTRY)}.")
    lines, category = [], ""
    for r in rows:
        if r["category"] != category:
            category = r["category"]
            lines.append(category)
        mark = "" if r["source"] == "default" else f"  ({r['source']})"
        lines.append(f"  {r['key']} = {r['display']}{mark}")
    lines.append("/settings <key> shows details · /settings <key> <value> changes it · /theme previews themes")
    for problem in current.problems:
        lines.append(f"! {problem}")
    return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"rows": rows})


def _research_command(cmd: str, arg: str, controller: HorusRuntimeController) -> CommandResult:
    from horus.research import commands as rc

    try:
        if cmd == "/quantum":
            ok, code, text, data = rc.quantum(arg)
        elif cmd == "/circuit":
            ok, code, text, data = rc.circuit(arg, controller.repo)
        elif cmd == "/simulate":
            ok, code, text, data = rc.simulate(arg, controller.repo)
        else:
            ok, code, text, data = rc.experiments(arg)
    except (OSError, RuntimeError, ValueError) as exc:
        return CommandResult(command=cmd, ok=False, code="ERROR", text=f"{cmd} failed: {exc}")
    return CommandResult(command=cmd, ok=ok, code=code, text=text, data=data)


def _theme_command(arg: str, controller: HorusRuntimeController, profile: RenderProfile) -> CommandResult:
    from horus.configuration.settings import THEMES, load_settings

    current = load_settings(controller.repo)
    theme, accent = str(current.get("appearance.theme")), str(current.get("appearance.accent"))
    name = arg.strip().lower()
    if not name:
        text = render_theme_preview(profile, current=(theme, accent))
        return CommandResult(command="/theme", ok=True, text=f"{text}\n/theme <name> switches; your choice is saved.",
                             data={"themes": list(THEMES), "current": theme})
    res = _settings_command(f"appearance.theme {name}", controller)
    return CommandResult(command="/theme", ok=res.ok, code=res.code, text=res.text, data=res.data)

def palette_text(typed: str, controller: HorusRuntimeController | None, profile: RenderProfile) -> str:
    """Ctrl+P: the commands matching the `/command` being typed, and what happens to the line.

    The line stays in the input (Enter still runs it), so the whole registry would only bury it:
    with a command typed, list just the commands it could be. Otherwise list them all.
    """
    line = (typed or "").strip()
    word = line.split(None, 1)[0].lower() if line.startswith("/") else ""
    matches = [s for s in COMMAND_SPECS if len(word) > 1 and s.name.startswith(word)]
    if matches:
        text = "\n".join(f"  {f'{s.name} {s.arg_schema}'.strip():<28} {s.summary}" for s in matches)
    else:
        text = execute_slash_command("/help", controller, profile).text  # type: ignore[arg-type]
    if line:
        text += "\nYour line is still in the input: Enter runs it, Ctrl+U clears it."
    return text


def _parse_dispatch_flags(raw_arg: str) -> tuple[str, str | None, str | None]:
    """Parse leading `--team`, `--policy[=]<p>`, `--engine[=]<e>` flags before objective text."""
    text = (raw_arg or "").strip()
    if not text:
        return "", None, None
    engine_ov: str | None = None
    policy_ov: str | None = None
    tokens = text.split()
    idx = 0
    while idx < len(tokens):
        tok = tokens[idx]
        if tok == "--":
            idx += 1
            break
        if tok == "--team":
            if policy_ov is not None and policy_ov != "team":
                raise ValueError(f"--team cannot be combined with --policy={policy_ov}")
            policy_ov = "team"
            idx += 1
            continue
        if tok.startswith("--policy="):
            val = tok.split("=", 1)[1].strip().lower()
            if val not in {"single", "heterogeneous", "team"}:
                raise ValueError(f"Unknown policy {val!r}; expected single, heterogeneous, or team")
            policy_ov = val
            idx += 1
            continue
        if tok == "--policy":
            if idx + 1 >= len(tokens):
                raise ValueError("--policy requires a value (single, heterogeneous, or team)")
            val = tokens[idx + 1].strip().lower()
            if val not in {"single", "heterogeneous", "team"}:
                raise ValueError(f"Unknown policy {val!r}; expected single, heterogeneous, or team")
            policy_ov = val
            idx += 2
            continue
        if tok.startswith("--engine="):
            val = tok.split("=", 1)[1].strip()
            if not val:
                raise ValueError("--engine requires a non-empty engine_id")
            engine_ov = val
            idx += 1
            continue
        if tok == "--engine":
            if idx + 1 >= len(tokens):
                raise ValueError("--engine requires a value")
            val = tokens[idx + 1].strip()
            if not val:
                raise ValueError("--engine requires a non-empty value")
            engine_ov = val
            idx += 2
            continue
        break
    return " ".join(tokens[idx:]).strip(), engine_ov, policy_ov


def decide_authorization(
    controller: HorusRuntimeController, aid: str, decision: str, *, by_key: bool = False
) -> CommandResult:
    """Record the operator's answer to a pending request, and run what they approved.

    `by_key`: a single key answered a prompt on the screen. Such a key does not count in the first
    moment after the prompt appears, when it may have been meant for something else.
    """
    cmd = "/deny" if decision == "deny" else "/approve"
    try:
        req = controller.auth_broker.decide(
            aid, decision=decision, actor_source="operator_interactive" if by_key else "operator_command",
            enforce_grace_period=by_key,
        )
    except AuthorizationError as exc:
        if decision == "deny":
            return CommandResult(command=cmd, ok=False, code="ERROR", text=f"Deny failed: {exc}")
        return CommandResult(command=cmd, ok=False, code="DENIED", text=f"Authorization failed: {exc}")
    controller.journal.emit(
        "auth.decided",
        producer="horus.governance",
        authorization_id=aid,
        payload={"authorization_id": aid, "decision": decision, "status": req.status},
        execution_node=controller.node_id,
    )
    if decision == "deny":
        return CommandResult(command=cmd, ok=True, text=f"Denied authorization `{aid}`.", data=req.to_dict())
    # If the approved action was a `!shell` command, execute it immediately with revalidation!
    if req.requested_action.startswith("!"):
        sh_res = controller.execute_governed_shell(req.requested_action[1:], authorization_id=aid)
        return CommandResult(
            command=cmd,
            ok=bool(sh_res.get("ok")),
            text=f"Approved `{aid}` ({req.status}) & executed `{req.requested_action}`:\n{sh_res.get('output', '')}",
            data=sh_res,
        )
    return CommandResult(command=cmd, ok=True, text=f"Authorized `{aid}` ({req.status}).", data=req.to_dict())


def execute_slash_command(
    raw_line: str,
    controller: HorusRuntimeController,
    profile: RenderProfile,
    *,
    transport_provenance: str = "typed",
) -> CommandResult:
    """Resolve and execute a `/command` against authoritative HORUS backend services."""
    parts = (raw_line or "").strip().split(None, 1)
    if not parts:
        return CommandResult(command="", ok=False, code="INVALID_ARGS", text="Empty command.")
    cmd = parts[0].lower()
    arg = parts[1].strip() if len(parts) > 1 else ""

    if cmd == "/quit":
        cmd = "/exit"
    if cmd == "/models":
        cmd = "/model"
    if cmd == "/commands":  # search the registry: `/commands diff`
        cmd = "/help"

    hosted = getattr(controller, "provider", None) == "qal"
    commands = QAL_COMMAND_SPECS if hosted else COMMAND_SPECS
    if hosted:
        if cmd == "/assist":
            if not arg:
                return CommandResult(cmd, True, text=terminal.NOTICE)
            reply = controller.run_conversational_objective(arg, explicit_assist=True)
            # Textual already displays stream.completed and error.structured events.
            shown = controller.mode == "workspace" and reply.get("assignment_id")
            return CommandResult(cmd, reply["ok"], code=reply.get("code", "OK"),
                                 text="" if shown else reply.get("content") or reply.get("error", ""))
        if cmd in _QAL_FIXED | _QAL_DISABLED:
            inspect = not arg and cmd in _QAL_FIXED
            return CommandResult(cmd, inspect, code="OK" if inspect else "UNAVAILABLE",
                                 text=f"{terminal.MODEL} · {terminal.NOTICE}")
    if cmd not in _SPEC_BY_NAME:
        return CommandResult(
            command=cmd,
            ok=False,
            code="INVALID_ARGS",
            text=f"Unknown command `{cmd}`. Type `/help` to inspect all {len(commands)} registered commands.",
        )

    # Security gate: `/approve` MUST NEVER execute from a pasted block!
    if cmd in ("/approve", "/deny") and transport_provenance != "typed":
        return CommandResult(
            command=cmd,
            ok=False,
            code="DENIED",
            text=f"DENIED: `{cmd}` requires direct interactive operator typing and cannot be triggered from pasted content.",
        )

    if cmd == "/pair":
        return _pair_command(arg, controller, transport_provenance)

    if cmd == "/repo":
        return _repo_command(arg, controller, transport_provenance)

    if cmd == "/mode":
        return _mode_command(arg, controller)

    if cmd == "/clear":
        old = controller.state.session_id
        new = controller.new_session()
        return CommandResult(command=cmd, ok=True, text=f"New session {new}. The previous one is still there: /resume {old}",
                             data={"previous": old, "session_id": new, "switched_session": True})

    if cmd == "/mcp":
        return CommandResult(command=cmd, ok=False, code="UNAVAILABLE", text=(
            "HORUS has no MCP client yet, so no MCP servers are connected. "
            "/skills lists the tools the engine does have."))

    if cmd == "/exit":
        return CommandResult(command=cmd, ok=True, should_exit=True, text="Session persisted. Exiting HORUS console.")

    if cmd == "/help":
        flt = arg.lower()
        lines = ["HORUS S10 Command Registry (type `/command` or press Ctrl+P):"]
        for grp in ("Engineering", "Intelligence", "Governance", "Runtime"):
            g_specs = [
                s for s in commands
                if s.group == grp and (not flt or flt in s.name.lower() or flt in grp.lower() or flt in s.summary.lower())
            ]
            if not g_specs:
                continue
            lines.append(f"  [{grp}]")
            for sp in g_specs:
                usage = f"{sp.name} {sp.arg_schema}".strip()
                lines.append(f"    {usage:<28} {sp.summary}")
        lines.append("  [Keybindings] Ctrl+P Palette · Ctrl+O Details · Ctrl+R History · Ctrl+C Interrupt · Ctrl+D Leave · Tab Complete · Shift/Alt+Enter Newline · Ctrl+A/E/U/K/W Edit · F2..F5 Panels · PgUp/PgDn Scroll dashboard")
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"count": len(commands)})

    if cmd == "/plan":
        obj, eng_ov, pol_ov = _parse_dispatch_flags(arg)
        if pol_ov == "team" or (pol_ov is None and controller.policy == "team" and "--single" not in arg):
            from horus.quality.team_orchestrator import preview_team_plan

            plan_res = preview_team_plan(
                obj or "Inspect current repository requirements and verification obligations",
                workspace=controller.repo,
                model=controller.model,
                planner_engine=eng_ov or "pi",
                conn=controller.conn,
            )
            return CommandResult(command=cmd, ok=bool(plan_res.get("ok")), text=str(plan_res.get("summary") or ""), data=plan_res)
        obj = obj or "Inspect current repository requirements and verification obligations"
        reqs = extract_requirement_checklist(obj)
        workspace = Path(controller.repo).expanduser().resolve()
        too_broad = not_a_project(workspace)
        if too_broad:
            idx: dict[str, Any] = {"primary_language": "unknown", "file_count": 0, "truncated": False}
            deps: dict[str, Any] = {"local_modules": []}
        else:
            idx = index_repository(workspace)
            deps = discover_dependencies(workspace, idx=idx)
        plan = {
            "objective": obj,
            "lifecycle": [
                "INTAKE",
                "REQUIREMENTS",
                "REPOSITORY_DISCOVERY",
                "BASELINE_REPRODUCTION",
                "LOCALIZATION",
                "IMPLEMENTATION",
                "STATIC_ANALYSIS",
                "REGRESSION_TESTING",
                "INDEPENDENT_VERIFICATION",
                "ACCEPTANCE",
            ],
            "requirements": reqs,
            "primary_language": idx["primary_language"],
            "indexed_files": idx["file_count"],
            "local_modules": deps["local_modules"][:15],
            "selected_worker": f"{controller.engine_id}:{controller.model}",
            "index_truncated": bool(idx.get("truncated")),
            "not_indexed": bool(too_broad),
        }
        files_note = "files not indexed" if too_broad else f"{idx['file_count']} files"
        txt = (
            f"Deterministic S10 Plan ({files_note}, lang={idx['primary_language']}, worker={controller.engine_id}:{controller.model}):\n"
            + "\n".join(f"  {r['id']}: {r['text']}" for r in reqs)
            + "\n  Stages: INTAKE -> REQUIREMENTS -> REPOSITORY_DISCOVERY -> BASELINE_REPRODUCTION -> LOCALIZATION -> IMPLEMENTATION -> STATIC_ANALYSIS -> REGRESSION_TESTING -> INDEPENDENT_VERIFICATION -> ACCEPTANCE"
        )
        if too_broad:
            txt += f"\n  Files: not indexed, because {too_broad}"
        elif idx.get("truncated"):
            txt += (
                f"\n  Files: indexed only the first {idx['file_count']} files; this folder is larger than a project "
                "normally is. Run /plan from the project's own folder for a full index."
            )
        return CommandResult(command=cmd, ok=True, text=txt, data=plan)

    if cmd in ("/work", "/dispatch"):
        try:
            obj, eng_ov, pol_ov = _parse_dispatch_flags(arg)
        except ValueError as exc:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text=str(exc))
        if not obj:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text=f"Usage: `{cmd} [--team|--policy <p>|--engine <e>] <engineering objective>`")
        res = controller.dispatch_procedure_work(obj, engine=eng_ov, policy=pol_ov)
        ok = res.get("outcome") == "VERIFIED_SUCCESS"
        txt = (
            f"[{cmd[1:].upper()}] task={res.get('task_id')} outcome={res.get('outcome')} "
            f"policy={pol_ov or controller.policy} engine={eng_ov or controller.engine_id} "
            f"procedure_state={res.get('procedure_state')} transitions={res.get('procedure_transitions')} "
            f"receipt={res.get('acceptance_receipt_id') or 'none'} changed={res.get('changed_files')} wall={res.get('wall_s')}s"
        )
        if res.get("verification_note"):
            txt += f"\n  Verification: {res['verification_note']}"
        return CommandResult(command=cmd, ok=ok, code="OK" if ok else "ERROR", text=txt, data=res)

    if cmd == "/tasks":
        db_tasks = [
            dict(r)
            for r in controller.conn.execute(
                "SELECT task_id, title, status, priority, updated_at FROM scheduled_tasks ORDER BY priority DESC, updated_at DESC LIMIT 20"
            ).fetchall()
        ]
        all_tasks = [*controller.state.tasks, *db_tasks]
        if not all_tasks:
            return CommandResult(command=cmd, ok=True, text="No active or queued tasks in this session.", data={"tasks": []})
        lines = ["Engineering Tasks:"]
        for t in all_tasks:
            lines.append(
                f"  - {t.get('task_id')}: status={t.get('status')} state={t.get('procedure_state', '-')} "
                f"{str(t.get('objective') or t.get('title') or '')[:72]}"
            )
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"tasks": all_tasks})

    if cmd == "/diff":
        cmd_argv = ["git", "-C", str(controller.repo), "diff", "HEAD"]
        if arg:
            cmd_argv.extend(["--", arg])
        proc = subprocess.run(cmd_argv, capture_output=True, text=True, timeout=10, check=False)
        diff = (proc.stdout or "") + _untracked_diff(controller.repo, arg)
        rendered = render_diff_lines(diff, profile) if diff else []
        return CommandResult(command=cmd, ok=True, text="\n".join(rendered) or "No changes.",
                             data={"lines": len(rendered), "diff": diff})

    if cmd == "/execute":
        if transport_provenance not in ("typed", "reviewed_paste"):
            return CommandResult(command=cmd, ok=False, code="DENIED", text="Review the pasted command before executing it.")
        if not arg or not arg.isprintable() or len(raw_line.strip().splitlines()) != 1:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text="Usage: /execute <single-line shell command>")
        if controller.chat_only:
            return CommandResult(command=cmd, ok=False, code="PROJECT_REQUIRED", text=PROJECT_REQUIRED)
        result = controller.execute_governed_shell(arg)
        if result.get("requires_authorization"):
            prompt = render_approval_dialog(result["authorization_request"], profile)
            return CommandResult(command=cmd, ok=False, code="AUTHORIZATION_REQUIRED", text=prompt, data=result)
        return CommandResult(command=cmd, ok=bool(result.get("ok")), text=str(result.get("output") or ""), data=result)

    if cmd == "/test":
        target = arg or ("tests" if (controller.repo / "tests").exists() else ".")
        res_sh = controller.execute_governed_shell(f"pytest -p no:cacheprovider -q {target}")
        # Note: pytest is read-only under vibe_shell_policy OR if gated, execute directly via toolbox inspect_test_failures!
        if res_sh.get("requires_authorization"):
            # Cancel redundant shell auth request and run through sandboxed read-only test inspector
            req_obj = res_sh["authorization_request"]
            controller.auth_broker.decide(req_obj.authorization_id, decision="deny", actor_source="operator_command")
            out_t = controller.toolbox.dispatch("inspect_test_failures", {"target": target})
            return CommandResult(command=cmd, ok=("FAILED" not in out_t and "ERROR" not in out_t), text=out_t)
        return CommandResult(command=cmd, ok=bool(res_sh.get("ok")), text=str(res_sh.get("output") or ""), data=res_sh)

    if cmd == "/verify":
        vrep = controller.run_independent_verify()
        txt = (
            f"Independent Verification: verdict={vrep['verdict']} accepted={vrep['accepted']} "
            f"receipt={vrep['receipt_id']} tests={vrep['passed_tests']}/{vrep['collected_tests']} "
            f"sandbox={vrep['sandbox_mode']}"
        )
        return CommandResult(command=cmd, ok=bool(vrep["accepted"]), text=txt, data=vrep)

    if cmd == "/checkpoint":
        if controller.chat_only:
            return CommandResult(command=cmd, ok=False, code="PROJECT_REQUIRED", text=PROJECT_REQUIRED)
        import sqlite3
        from horus.assimilated.vibe_checkpoints import FileStateError
        from horus.workspace_scan import ScanError

        try:
            ck, sha = controller.save_workspace_checkpoint(arg or f"manual-{controller.checkpointer.count + 1}")
        except (FileStateError, ScanError, OSError, sqlite3.Error) as exc:
            return CommandResult(
                command=cmd,
                ok=False,
                code="ERROR",
                text=(
                    f"Checkpoint refused ({exc}). Move oversized archives (>16 MiB file or >64 MiB total, "
                    "e.g. .zip files) to ~/_osiris_attic/, or prefix read-only queries with `?`."
                ),
            )
        controller.journal.emit(
            "checkpoint.created",
            producer="horus.checkpoints",
            payload={"count": controller.checkpointer.count, "tracked_files": ck["tracked_files"], "tree_sha256": sha},
            execution_node=controller.node_id,
        )
        return CommandResult(
            command=cmd,
            ok=True,
            text=f"Checkpoint #{controller.checkpointer.count} saved ({ck['tracked_files']} tracked files, tree_sha256={sha[:12]}).",
            data={"checkpoint": ck, "tree_sha256": sha},
        )

    if cmd == "/undo":
        if controller.toolbox.governed:
            # A checkpoint restore may delete files. It has no per-file mission contract.
            return CommandResult(command=cmd, ok=False, code="DENIED", text=(
                "Checkpoint restore is unavailable under a mission or restrictions profile. "
                "Review /diff and use governed edits to restore individual files."
            ))
        if controller.checkpointer.count == 0:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text="No workspace checkpoints recorded in this session.")
        restored = controller.checkpointer.undo_last()
        sha = controller.reconcile_workspace_baseline()
        controller.journal.emit(
            "checkpoint.restored",
            producer="horus.checkpoints",
            payload={"label": restored["label"], "restored": restored["restored"], "tree_sha256": sha},
            execution_node=controller.node_id,
        )
        return CommandResult(
            command=cmd,
            ok=True,
            text=f"Rolled back to checkpoint `{restored['label']}` ({len(restored['restored'])} file(s) synced).",
            data=restored,
        )

    if cmd == "/gateway":
        from horus import gateway
        from horus.inference.neon import GatewayError

        if controller.mode == "headless" or terminal.enabled():
            return CommandResult(cmd, False, code="DENIED", text="Use the interactive local terminal for Neon.")
        try:
            return CommandResult(cmd, True, text=gateway.slash(arg))
        except GatewayError as exc:
            return CommandResult(cmd, False, code="UNAVAILABLE", text=str(exc))
        except (OSError, sqlite3.Error):
            return CommandResult(cmd, False, code="UNAVAILABLE", text=gateway.ERROR)

    if cmd == "/model":
        if arg:
            try:
                sw = controller.switch_model(arg)
                return CommandResult(
                    command=cmd,
                    ok=True,
                    text=f"Active model switched to `{sw['model']}` (num_ctx={sw['num_ctx']}). Session state preserved.",
                    data=sw,
                )
            except ValueError as exc:
                return CommandResult(command=cmd, ok=False, code="DENIED", text=str(exc))
        tel = controller.inspect_models_telemetry()
        lines = [f"Local Inference Models (ollama_reachable={tel['ollama_reachable']}):",
                 "Use /gateway models for opt-in Neon chat. Engineering stays local."]
        for m in tel["models"]:
            mark = "*" if m["active"] else " "
            res_tag = "RESIDENT" if m["resident"] else "cold"
            if not m.get("residency_known", True):
                res_tag = "Unknown"
            vram = "Unknown" if m["vram_mib"] is None else f"{m['vram_mib']:.1f}MiB"
            lines.append(
                f" {mark} {m['name']:<25} digest={m['digest']} ctx={m['context_used_tokens']}/{m['num_ctx']} "
                f"tok/s={m['gen_tok_s'] or '-'} vram={vram} [{res_tag}] tools={m['native_tools']} "
                f"THOTH={m['thoth_qualified_competencies']} ({m['limitations']})"
            )
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data=tel)

    if cmd == "/provider":
        if not arg:
            return CommandResult(
                command=cmd,
                ok=True,
                text=f"Active provider: `{controller.provider}` (supported local zero-spend providers: `ollama`, `litert`, `auto`).",
                data={"provider": controller.provider},
            )
        res_p = controller.switch_provider(arg)
        if not res_p.get("ok"):
            return CommandResult(command=cmd, ok=False, code=str(res_p.get("code") or "UNAVAILABLE"), text=str(res_p.get("message")))
        return CommandResult(command=cmd, ok=True, text=f"Inference provider switched to `{res_p['provider']}`.", data=res_p)

    if cmd == "/engine":
        if arg:
            res_e = controller.switch_engine(arg)
            if not res_e.get("ok"):
                return CommandResult(command=cmd, ok=False, code="UNAVAILABLE", text=str(res_e.get("message")))
            return CommandResult(command=cmd, ok=True, text=(
                f"Active engineering engine switched to `{controller.engine_id}` (policy={controller.policy}). "
                "Applies to `/work`, `/dispatch`, and coding tasks."
            ), data=res_e)
        engines = controller.workforce_snapshot()["engines"]
        lines = ["Engineering Execution Engines:"]
        for e in engines:
            mark = "*" if e["engine_id"] == controller.engine_id else " "
            lines.append(
                f" {mark} {e['engine_id']:<14} status={e['status']:<18} ver={str(e.get('version') or '-'):<22} "
                f"license={e['license_spdx']} bwrap={e['supports_bwrap_isolation']}"
            )
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"engines": engines})

    if cmd in ("/agents", "/workforce"):
        snap = controller.workforce_snapshot()
        lines = ["HORUS Engineering Workforce:"]
        for svc in snap["services"]:
            des = f" [{svc['designation']}]" if svc.get("designation") else ""
            lines.append(f"  - {svc['id']:<10} {svc['name']:<38} state={svc['state']}{des}")
        lines.append(f"  Active Worker Pairing: {controller.engine_id} + {controller.model}")
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data=snap)

    if cmd == "/skills":
        th_skills = [
            dict(r)
            for r in controller.conn.execute("SELECT slug, name, level FROM thoth_skills ORDER BY slug ASC LIMIT 25").fetchall()
        ]
        tool_names = sorted(s["function"]["name"] for s in controller.toolbox.schemas())
        lines = [
            f"Engine Tools ({len(tool_names)}): {', '.join(tool_names)}",
            f"THOTH Registered Skills ({len(th_skills)}): "
            + (", ".join(f"{s['slug']}({s['level']})" for s in th_skills) if th_skills else "none compiled yet"),
        ]
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"tools": tool_names, "thoth_skills": th_skills})

    if cmd == "/thoth":
        target_model = arg or controller.model
        qual = inspect_pairing_qualifications(controller.conn, engine_id=controller.engine_id, model=target_model)
        courses = [
            dict(r) for r in controller.conn.execute("SELECT slug, title FROM thoth_courses ORDER BY slug ASC").fetchall()
        ]
        lines = [f"THOTH Competency Matrix for `{controller.engine_id}` + `{target_model}` (courses={len(courses)}):"]
        for comp, info in qual["competencies"].items():
            lines.append(f"  - {comp:<28} status={info['status']:<24} score={info['score']:.2f} trials={info['trials']}")
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"qualifications": qual, "courses": courses})

    if cmd == "/qualifications":
        qual = inspect_pairing_qualifications(controller.conn, engine_id=controller.engine_id, model=controller.model)
        lines = [
            "HORUS Internal Agentic Competency Designations (not human PMP/CSEP/PE/MBA/PhD licenses):"
        ]
        for code, info in qual["internal_designations"].items():
            spec = HORUS_INTERNAL_DESIGNATIONS[code]
            lines.append(
                f"  - {code:<7} ({spec.agent_classification:<9}) {info['title']:<44} status={info['status']}"
            )
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data=qual["internal_designations"])

    if cmd == "/research":
        from horus.assimilated.physics_bounds import check_chsh, check_not_refuted_constant, verify_wen_plaquette_code

        wen = verify_wen_plaquette_code(check_distance=False)
        chsh = check_chsh(2.0 * (2.0 ** 0.5))
        refuted = check_not_refuted_constant(51.843, label="theta_lock")
        txt = (
            f"Scientific Research Verifier (CLASSICAL_SIMULATION): Wen [[{wen['n_data_qubits']},{wen['n_logical_qubits_k']},{wen['distance']}]] "
            f"commute={wen['all_pairs_commute']} rank={wen['stabilizer_rank']} | Tsirelson={chsh.verdict} | RefutedGuard={refuted.verdict}"
        )
        return CommandResult(command=cmd, ok=True, text=txt, data={"wen": wen, "chsh": chsh.__dict__, "refuted_guard": refuted.__dict__})

    if cmd == "/memory":
        hits = retrieve_verified_experience(controller.conn, arg or "engineering repair verification", limit=6)
        if not hits:
            return CommandResult(
                command=cmd,
                ok=True,
                text="Persistent Experience Store: 0 matching `professional_experience` records (fixtures & sealed benchmarks isolated).",
                data={"hits": []},
            )
        lines = [f"Persistent Engineering Experience ({len(hits)} verified non-fixture hits):"]
        for h in hits:
            lines.append(f"  - [{h.get('source')}] {h.get('title') or h.get('task_class')}: {str(h.get('content') or h.get('repair_strategy'))[:120]}")
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"hits": hits})

    if cmd == "/permissions":
        pending = controller.auth_broker.pending_requests()
        lines = [
            f"Governance Policy: ENFORCED | OS Sandbox: {controller.use_os_sandbox} | Pending Approvals: {len(pending)}"
        ]
        for req in pending:
            lines.append(render_approval_dialog(req, profile))
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"pending": [r.to_dict() for r in pending]})

    if cmd == "/approve":
        toks = arg.split()
        if not toks:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text="Usage: `/approve <authorization_id> [once|scoped]`")
        scoped = len(toks) > 1 and toks[1].lower() == "scoped"
        return decide_authorization(controller, toks[0], "approve_scoped" if scoped else "approve_once")

    if cmd == "/proposal":
        wf = controller.proposals
        sub = (arg.split() or ["show"])[0].lower()
        if sub == "approve":
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS",
                                 text="Approval is not a command. Open the review with /proposal and press F6 once.")
        if sub == "selftest":
            p = wf.selftest()
            controller.present_proposal(p)
            return CommandResult(command=cmd, ok=True, code="OK", text=wf.summary(p))
        if sub == "reject":
            return CommandResult(command=cmd, ok=True, code="OK", text=wf.reject())
        if wf.active is None:
            return CommandResult(command=cmd, ok=True, code="OK", text="No open proposal. Paste notes and press Enter to start one.")
        if sub == "reload":
            try:
                p = wf.store.reload_edited(wf.active["id"])
            except (OSError, ValueError) as exc:
                return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text=f"Not reloaded: {exc}")
            wf.active = p
        elif sub == "history":
            return CommandResult(command=cmd, ok=True, code="OK", text="\n".join(
                f"rev {h['revision']} · {h['digest'][:16]} · {h['note']}" for h in wf.active.get("history") or []))
        p = wf.active
        controller.present_proposal(p)
        return CommandResult(command=cmd, ok=True, code="OK", text=wf.summary(p))

    if cmd == "/deny":
        if not arg:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text="Usage: `/deny <authorization_id>`")
        return decide_authorization(controller, arg.split()[0], "deny")

    if cmd == "/audit":
        trail = controller.auth_broker.audit_trail
        q_count = controller.conn.execute("SELECT COUNT(*) FROM provenance_quarantine").fetchone()[0]
        txt = f"Governance Audit Trail ({len(trail)} auth events, {q_count} quarantined records):\n" + (
            "\n".join(f"  - {e['ts']} {e['event']} id={e['authorization_id']}" for e in trail[-12:])
            if trail
            else "  (no authorization requests issued in this session)"
        )
        return CommandResult(command=cmd, ok=True, text=txt, data={"audit_trail": trail, "quarantined_count": q_count})

    if cmd == "/evidence":
        rows = [
            dict(r)
            for r in controller.conn.execute(
                """
                SELECT receipt_id, task_id, outcome_class, passed_tests, collected_tests,
                       sandbox_mode, receipt_sha256, created_at
                FROM verification_receipts
                ORDER BY created_at DESC
                LIMIT 10
                """
            ).fetchall()
        ]
        if not rows and not controller.state.evidence_receipts:
            return CommandResult(command=cmd, ok=True, text="No independent verification receipts recorded yet. Run `/verify`.", data={"receipts": []})
        lines = ["Independent Verification Receipts:"]
        for r in rows:
            lines.append(
                f"  - {r['receipt_id']} task={r['task_id']} outcome={r['outcome_class']} "
                f"tests={r['passed_tests']}/{r['collected_tests']} sandbox={r['sandbox_mode']} sha256={str(r['receipt_sha256'])[:12]}"
            )
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"receipts": rows})

    if cmd == "/status":
        st = {
            "session_id": controller.state.session_id,
            "mode": controller.state.mode,
            "substrate": controller.state.substrate,
            "repo": controller.state.repo_path,
            "branch": controller.state.repo_branch,
            "reconcile_required": controller.state.reconcile_required,
            "provider": controller.provider,
            "model": controller.model,
            "engine": controller.engine_id,
            "policy": controller.policy,
            "procedure_state": controller.state.procedure_state,
            "acceptance_state": controller.state.acceptance_state.value,
            "prompt_tokens": controller.state.prompt_tokens_used,
            "completion_tokens": controller.state.completion_tokens_used,
            "checkpoints": controller.checkpointer.count,
        }
        return CommandResult(command=cmd, ok=True, text=json.dumps(st, indent=2, sort_keys=True), data=st)

    if cmd == "/nodes":
        ns = controller.nodes_snapshot()
        txt = (
            f"Dual-Substrate Topology (active={ns['active_node']}, route={ns['route_target']}):\n"
            f"  - Node Beta  : reachable={ns['node_beta']['reachable']} sandbox={ns['node_beta']['os_sandbox'].get('available')}\n"
            f"  - Node Alpha : status={ns['node_alpha']['status']} nexus_ime={ns['node_alpha']['nexus_ime_compatible']}"
        )
        return CommandResult(command=cmd, ok=True, text=txt, data=ns)

    if cmd == "/route":
        if not arg:
            return CommandResult(command=cmd, ok=True, text=f"Active workload route: `{controller.route_target}`.", data={"route": controller.route_target})
        target = arg.strip().lower()
        ns = controller.nodes_snapshot()
        if target == "node_alpha" and not ns["node_alpha"]["connected"]:
            return CommandResult(
                command=cmd,
                ok=False,
                code="UNAVAILABLE",
                text="UNAVAILABLE: Node Alpha (ARM64 Termux) is currently disconnected. Verify ADB/SSH loopback forward before routing to Node Alpha.",
            )
        if target not in {"local", "node_beta", "node_alpha"}:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text="Usage: `/route [local|node_beta|node_alpha]`")
        controller.route_target = target
        return CommandResult(command=cmd, ok=True, text=f"Governed workload routing set to `{target}`.", data={"route": target})

    if cmd == "/context":
        msgs = controller.loop_session.messages()
        est_tok = controller.context_tokens()
        pct = round(100.0 * est_tok / max(1, controller.num_ctx), 1)
        data = {
            "num_ctx": controller.num_ctx,
            "session_messages": len(msgs),
            "estimated_session_tokens": est_tok,
            "utilization_pct": pct,
            "cumulative_prompt_tokens": controller.state.prompt_tokens_used,
            "cumulative_completion_tokens": controller.state.completion_tokens_used,
        }
        txt = (
            f"Context Window: {est_tok} / {controller.num_ctx} tokens ({pct}%) across {len(msgs)} message(s) | "
            f"cumulative={controller.state.prompt_tokens_used}+{controller.state.completion_tokens_used}"
        )
        if arg.strip().lower() not in ("tokens", "window"):  # `/context tokens` keeps the short form
            from horus.tui.workspace_context import render, snapshot

            snap = snapshot(controller, full=True)
            data["workspace"] = snap
            txt = "\n".join([*render(snap), txt])
        return CommandResult(command=cmd, ok=True, text=txt, data=data)

    if cmd == "/compact":
        before = controller.context_tokens()
        controller.compact_max_chars = 12000
        after = controller.context_tokens()
        saved = f"Older tool output is now shortened: about {before} -> {after} tokens" if after < before else (
            f"Nothing to shorten yet (about {before} tokens)"
        )
        return CommandResult(
            command=cmd,
            ok=True,
            text=f"{saved}. This session keeps the tighter limit from now on.",
            data={"before_tokens": before, "after_tokens": after},
        )

    if cmd == "/sessions":
        rows = [
            dict(r)
            for r in controller.conn.execute(
                """
                SELECT session_id, workspace_path, model, engine_id, acceptance_state, updated_at
                FROM tui_engineering_sessions
                ORDER BY updated_at DESC
                LIMIT 12
                """
            ).fetchall()
        ]
        lines = [f"Persisted Engineering Sessions ({len(rows)}):"]
        for r in rows:
            mark = "*" if r["session_id"] == controller.state.session_id else " "
            lines.append(
                f" {mark} {r['session_id']} model={r['model']} engine={r['engine_id']} "
                f"state={r['acceptance_state']} updated={r['updated_at'][:19]}"
            )
        return CommandResult(command=cmd, ok=True, text="\n".join(lines), data={"sessions": rows})

    if cmd == "/resume":
        if not arg:
            # Bare `/resume`: carry on with this session's own last objective, exactly as recorded.
            # (Typing a vague "resume" as a new message would overwrite the objective with that text.)
            row = controller.conn.execute(
                "SELECT last_objective, acceptance_state FROM tui_engineering_sessions WHERE session_id = ?",
                (controller.state.session_id,),
            ).fetchone()
            last = str(row["last_objective"] or "").strip() if row is not None else ""
            if not last:
                return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text="This session has no recorded objective to resume. Usage: `/resume <session_id>` (see `/sessions`)")
            if str(row["acceptance_state"]) == "VERIFIED_SUCCESS":
                return CommandResult(command=cmd, ok=True, text=f"Nothing to resume: the last objective was already verified.\nObjective: {last}")
            from horus.sessions import last_request

            # Unfinished: say what its interrupted attempt already changed, instead of a blind rerun.
            open_req = last_request(controller.journal.load_durable_events())
            resumes = None
            if open_req and open_req["state"] in ("finished", "finished_unrecorded"):
                return CommandResult(command=cmd, ok=True, text="Nothing to resume: this request already finished.")
            if open_req:
                resumes = open_req["resumes"] or open_req["request_id"] or None
            if open_req and open_req["kind"] == "task":
                tests = open_req["acceptance_tests"]
                if not all(Path(t).is_absolute() and Path(t).is_file() for t in tests):
                    return CommandResult(command=cmd, ok=False, code="TESTS_MISSING",
                                         text="The original acceptance tests are unavailable.")
                res = controller.dispatch_procedure_work(last, acceptance_tests=tests, resumes=resumes)
                ok = res.get("outcome") == "VERIFIED_SUCCESS"
            else:
                res = controller.run_conversational_objective(last, resumes=resumes)
                ok = bool(res.get("ok"))
            body = str(res.get("content") or res.get("error") or res.get("outcome") or "")
            return CommandResult(
                command=cmd,
                ok=ok,
                code="OK" if ok else str(res.get("code") or "ERROR"),
                text=f"Resumed objective: {last}\n{body}",
                data={"objective": last, **{k: res[k] for k in ("mission_id", "assignment_id", "request_sha256") if k in res}},
            )
        row = controller.conn.execute(
            "SELECT * FROM tui_engineering_sessions WHERE session_id = ?",
            (arg.strip(),),
        ).fetchone()
        if row is None:
            return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text=f"Unknown session_id `{arg.strip()}`.")
        events = Path(str(row["journal_path"])).is_file()
        # Refuse a different workspace before inspecting it.  Besides avoiding
        # unnecessary I/O, this preserves the established --repo guidance even
        # when that path is missing or its coverage cannot be established.
        if str(row["workspace_path"]) != str(controller.repo):
            where = row["workspace_path"]
            return CommandResult(
                command=cmd,
                ok=False,
                code="INVALID_ARGS",
                text=f"That session belongs to {where}. Open it with: horus --repo {where} --session {row['session_id']}",
            )
        from horus.tui.runtime import _fast_workspace_fingerprint
        from horus.workspace_scan import INCOMPLETE_TREE

        cur_sha = _fast_workspace_fingerprint(Path(str(row["workspace_path"])))
        saved_sha = str(row["latest_tree_sha256"] or "")
        drift = cur_sha == INCOMPLETE_TREE or bool(saved_sha and saved_sha != cur_sha)
        switched = row["session_id"] != controller.state.session_id
        if switched:
            controller.switch_session(str(row["session_id"]))
        txt = (
            f"{'Now in session' if switched else 'Already in session'} `{row['session_id']}` (journal_present={events}, model={row['model']}, engine={row['engine_id']}, "
            f"state={row['acceptance_state']}, baseline_drift={drift})"
        )
        if drift:
            txt += " — workspace changed since session snapshot; run `/checkpoint` to reconcile before mutating source."
        return CommandResult(command=cmd, ok=True, text=txt, data={**dict(row), "baseline_drift": drift, "switched_session": switched})

    if cmd == "/theme":
        return _theme_command(arg, controller, profile)

    if cmd in ("/quantum", "/circuit", "/simulate", "/experiments"):
        return _research_command(cmd, arg, controller)

    # `details` and `tab` are view toggles for this console only; everything else is a saved setting.
    if cmd == "/settings" and not (arg and arg.split("=", 1)[0].strip() in ("details", "tab")):
        return _settings_command(arg, controller)

    if cmd == "/settings":
        if arg and "=" in arg:
            k, v = [x.strip() for x in arg.split("=", 1)]
            if k == "details":
                controller.state.details_expanded = v.lower() in ("1", "true", "on", "open")
                for c in controller.state.tool_cards:
                    c.expanded = controller.state.details_expanded
            elif k == "tab" and v.capitalize() in ("Console", "Workforce", "System", "Evidence"):
                controller.state.active_tab = v.capitalize()
            elif k == "temperature":
                controller.temperature = max(0.0, min(1.0, float(v)))
            else:
                return CommandResult(command=cmd, ok=False, code="INVALID_ARGS", text=f"Unknown setting `{k}` (supported: details, tab, temperature).")
        cfg = {
            "mode": controller.mode,
            "active_tab": controller.state.active_tab,
            "details_expanded": controller.state.details_expanded,
            "temperature": controller.temperature,
            "num_ctx": controller.num_ctx,
            "num_predict": controller.num_predict,
            "use_os_sandbox": controller.use_os_sandbox,
        }
        return CommandResult(command=cmd, ok=True, text=json.dumps(cfg, indent=2, sort_keys=True), data=cfg)

    return CommandResult(command=cmd, ok=False, code="UNAVAILABLE", text=f"Command `{cmd}` is UNAVAILABLE.")
