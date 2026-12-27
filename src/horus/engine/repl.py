# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Native interactive terminal REPL for Project HORUS (Step 4)."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.assimilated.vibe_checkpoints import FileStateError, VibeWorkspaceCheckpointer
from horus.workspace_scan import ScanError
from horus.config import get_horus_home
from horus.engine.loop import _compact_messages, run_loop
from horus.engine.ollama_chat import OllamaChat, OllamaChatError
from horus.engine.session import Session
from horus.engine.structured_tools import recover_incomplete_transactions, register_structured_tools
from horus.engine.tools import ToolError_, Toolbox
from horus.quality.test_engineer import register_test_engineering_tools
from horus.security import SafePathError, SafePathGuard

_AT_FILE_RE = re.compile(r"(?<!\w)@([A-Za-z0-9_./\\-]+)")

SLASH_COMMANDS: tuple[tuple[str, str], ...] = (
    ("/help", "Show available interactive slash commands"),
    ("/model [name]", "Show or switch active local Ollama model"),
    ("/models", "List available local Ollama models"),
    ("/diff", "Show git working-tree status and diff"),
    ("/test [target]", "Run pytest inside bounded OS sandbox"),
    ("/status", "Show repo, model, session, tokens, and sandbox status"),
    ("/checkpoint [note]", "Capture recoverable working-tree checkpoint"),
    ("/undo", "Restore working tree to latest captured checkpoint"),
    ("/compact", "Compact older turn outputs in current session"),
    ("/session", "Show active JSONL session path and event count"),
    ("/tools", "List active engine and platform tools"),
    ("/clear", "Start a new persistent session file"),
    ("/exit", "Exit HORUS interactive session"),
)


def _expand_file_references(text: str, repo: Path) -> tuple[str, list[str]]:
    """Resolve `@path` references safely inside `repo`, blocking secret paths."""
    from horus.configuration.enforcement import read_gate

    guard = SafePathGuard(repo)
    withheld = read_gate(repo)
    attached: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for match in _AT_FILE_RE.finditer(text):
        raw_rel = match.group(1)
        if raw_rel in seen:
            continue
        seen.add(raw_rel)
        try:
            resolved = guard.resolve_safe(raw_rel, allow_nonexistent=False)
        except SafePathError as exc:
            warnings.append(f"[blocked reference @{raw_rel}: {exc}]")
            continue
        except OSError as exc:
            # Strict resolve raises FileNotFoundError for a missing path (an OSError, not
            # SafePathError); warn like the is_file() check below instead of crashing.
            if isinstance(exc, FileNotFoundError):
                warnings.append(f"[missing file @{raw_rel}]")
            else:
                warnings.append(f"[blocked reference @{raw_rel}: {exc}]")
            continue
        if not resolved.is_file():
            warnings.append(f"[missing file @{raw_rel}]")
            continue
        refusal = withheld(raw_rel)
        if refusal:
            warnings.append(f"[blocked reference @{raw_rel}: {refusal}]")
            continue
        rel_disp = resolved.relative_to(repo.resolve()).as_posix()
        try:
            content = resolved.read_text(encoding="utf-8", errors="replace")[:8000]
        except OSError as exc:
            if isinstance(exc, FileNotFoundError):
                warnings.append(f"[missing file @{raw_rel}]")
            else:
                warnings.append(f"[blocked reference @{raw_rel}: {exc}]")
            continue
        attached.append(f"## Referenced file: {rel_disp}\n```\n{content}\n```")

    expanded = text
    if warnings:
        expanded += "\n\n" + "\n".join(warnings)
    if attached:
        expanded += "\n\n# Attached Files\n" + "\n".join(attached)
    return expanded, sorted(seen)


def _resolve_session_path(explicit: str | Path | None, *, continue_last: bool = False) -> Path:
    if explicit:
        return Path(explicit).expanduser().resolve()
    sess_dir = (get_horus_home() / "sessions").resolve()
    sess_dir.mkdir(parents=True, exist_ok=True)
    if continue_last:
        existing = sorted(sess_dir.glob("repl_*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
        if existing:
            return existing[0]
    return sess_dir / f"repl_{uuid.uuid4().hex[:12]}.jsonl"


def run_interactive_repl(
    *,
    repo: str | Path = ".",
    model: str = "qwen3-8b-16k:latest",
    session_path: str | Path | None = None,
    continue_last: bool = False,
    host: str | None = None,
    max_turns: int = 20,
    num_ctx: int = 16384,
    temperature: float = 0.1,
    num_predict: int = 4096,
    think: bool = False,
    allow_new_tests: bool = True,
    use_os_sandbox: bool = True,
    tool_registrars: Sequence[Callable[[Toolbox], None]] | None = None,
    client: OllamaChat | None = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    input_lines: Sequence[str] | None = None,
    input_fn: Callable[[str], str] | None = None,
    output_fn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run HORUS interactive terminal REPL supporting slash commands, streaming, checkpoints, and sessions."""
    ws = Path(repo).expanduser().resolve()
    try:
        recover_incomplete_transactions(ws)
    except OSError:
        pass
    emit = output_fn or (lambda s: print(s, flush=True))
    sess_file = _resolve_session_path(session_path, continue_last=continue_last)
    session = Session(sess_file, task="interactive-repl", model=model)
    eff_client = client or OllamaChat(base_url=host, guard_dispatch=True)
    cur_model = model
    ckpt_mgr = VibeWorkspaceCheckpointer(ws)
    totals = {"turns": 0, "prompt_tokens": 0, "completion_tokens": 0, "edits_applied": 0}

    probe_box = Toolbox(ws, protect_tests=True, allow_new_tests=allow_new_tests, use_os_sandbox=use_os_sandbox)
    register_structured_tools(probe_box)
    register_test_engineering_tools(probe_box)
    for reg in tool_registrars or ():
        reg(probe_box)

    is_tty = input_lines is None and input_fn is None and sys.stdin.isatty() and sys.stdout.isatty()
    if is_tty:
        try:
            import readline

            cmd_words = [c.split()[0] for c, _ in SLASH_COMMANDS]
            readline.set_completer(
                lambda text, state: ([w for w in cmd_words if w.startswith(text)][state]
                                     if state < len([w for w in cmd_words if w.startswith(text)]) else None)
            )
            readline.parse_and_bind("tab: complete")
        except Exception:
            pass

    emit(f"HORUS Interactive Engineering Shell | repo={ws} | model={cur_model} | session={sess_file}")
    emit("Type a natural-language objective (supports @file refs) or /help for commands.")

    line_iter = iter(input_lines) if input_lines is not None else None
    commands_run = 0

    while True:
        try:
            if line_iter is not None:
                try:
                    raw = next(line_iter)
                except StopIteration:
                    break
            elif input_fn is not None:
                raw = input_fn("horus> ")
            else:
                raw = input("horus> ")
        except (EOFError, KeyboardInterrupt):
            emit("\nSession saved.")
            break

        line = raw.strip()
        if not line:
            continue
        commands_run += 1

        if line.startswith("/"):
            parts = line.split(None, 1)
            cmd = parts[0].lower()
            arg = parts[1].strip() if len(parts) > 1 else ""

            if cmd in ("/exit", "/quit"):
                emit("Exiting HORUS REPL.")
                break
            if cmd == "/help":
                for sc, desc in SLASH_COMMANDS:
                    emit(f"  {sc:<20} {desc}")
                continue
            if cmd == "/model":
                if arg:
                    cur_model = arg
                    emit(f"Active model switched to {cur_model}")
                else:
                    emit(f"Active model: {cur_model}")
                continue
            if cmd == "/models":
                try:
                    models = eff_client.list_models()
                    emit("Available Ollama models:\n" + "\n".join(f"  - {m}" for m in models))
                except OllamaChatError as exc:
                    emit(f"Model query failed: {exc}")
                continue
            if cmd == "/diff":
                try:
                    emit(probe_box.dispatch("diff_baseline", {}))
                except ToolError_ as exc:
                    emit(f"[diff error: {exc}]")
                continue
            if cmd == "/test":
                target = arg or "tests"
                try:
                    emit(probe_box.dispatch("inspect_test_failures", {"target": target}))
                except ToolError_ as exc:
                    emit(f"[test error: {exc}]")
                continue
            if cmd == "/status":
                emit(
                    json.dumps(
                        {
                            "repo": str(ws),
                            "model": cur_model,
                            "session": str(sess_file),
                            "checkpoints": ckpt_mgr.count,
                            **totals,
                        },
                        indent=2,
                        sort_keys=True,
                    )
                )
                continue
            if cmd == "/checkpoint":
                try:
                    ck = ckpt_mgr.save_checkpoint(arg or f"manual-{ckpt_mgr.count + 1}")
                    emit(f"Checkpoint #{ckpt_mgr.count} saved ({ck['tracked_files']} tracked paths via vibe checkpointer).")
                except (FileStateError, ScanError, OSError) as exc:
                    emit(f"[checkpoint refused: {exc}]")
                continue
            if cmd == "/undo":
                if ckpt_mgr.count == 0:
                    emit("No checkpoints recorded in this session.")
                    continue
                res_undo = ckpt_mgr.undo_last()
                emit(f"Restored checkpoint ({res_undo['label']}): {len(res_undo['restored'])} path(s) synced.")
                continue
            if cmd == "/session":
                events = sum(1 for _ in sess_file.open(encoding="utf-8")) if sess_file.is_file() else 0
                emit(f"Session file: {sess_file} ({events} events)")
                continue
            if cmd == "/tools":
                names = sorted(s["function"]["name"] for s in probe_box.schemas())
                emit("Enabled tools: " + ", ".join(names))
                continue
            if cmd == "/compact":
                live_msgs = session.messages()
                before_chars = sum(len(str(m.get("content") or "")) for m in live_msgs)
                compacted = _compact_messages(live_msgs, max_chars=16000)
                after_chars = sum(len(str(m.get("content") or "")) for m in live_msgs)
                emit(
                    f"Compacted session messages: {compacted} operation(s) "
                    f"({before_chars} -> {after_chars} chars, {len(live_msgs)} messages)."
                )
                continue
            if cmd == "/clear":
                sess_file = _resolve_session_path(None, continue_last=False)
                session = Session(sess_file, task="interactive-repl", model=cur_model)
                emit(f"Started clean session: {sess_file}")
                continue
            emit(f"Unknown command: {cmd}. Try /help")
            continue

        # Ordinary prompt: auto-capture reversible checkpoint unless read-only `?`, expand @files, stream output
        is_ro = line.lstrip().startswith("?")
        if not is_ro:
            try:
                ckpt_mgr.save_checkpoint(f"pre-turn-{commands_run}")
            except (FileStateError, ScanError, OSError) as exc:
                emit(f"[checkpoint refused: {exc}. Prefix read-only queries with `?`.]")
                continue
        prompt_text = line.lstrip().removeprefix("?").lstrip() if is_ro else line
        expanded_obj, _ = _expand_file_references(prompt_text, ws)

        streamed_any = False

        def _on_token(tok: str) -> None:
            nonlocal streamed_any
            streamed_any = True
            sys.stdout.write(tok)
            sys.stdout.flush()

        def _on_event(ev: dict[str, Any]) -> None:
            if ev.get("event") == "tool_result":
                mark = "OK" if ev.get("ok") else "ERR"
                emit(f"\n[{mark} {ev.get('name')} (turn {ev.get('turn')})] {str(ev.get('summary') or '')[:140]}")

        try:
            msgs, stats = run_loop(
                repo=ws,
                objective=expanded_obj,
                model=cur_model,
                client=eff_client,
                session=session,
                max_turns=max_turns,
                num_ctx=num_ctx,
                temperature=temperature,
                num_predict=num_predict,
                think=think,
                protect_tests=True,
                allow_new_tests=allow_new_tests,
                use_os_sandbox=use_os_sandbox,
                read_only=is_ro,
                append_user_turn=True,
                tool_registrars=list(tool_registrars) if tool_registrars else None,
                chat_fn=chat_fn,
                on_token=_on_token if is_tty else None,
                on_event=_on_event,
            )
            totals["turns"] += stats.turns
            totals["prompt_tokens"] += stats.prompt_tokens
            totals["completion_tokens"] += stats.completion_tokens
            totals["edits_applied"] += stats.edits_applied
            final_text = str((msgs[-1].get("content") if msgs else "") or "").strip()
            if streamed_any:
                sys.stdout.write("\n")
                sys.stdout.flush()
            elif final_text:
                emit(final_text)
            emit(
                f"[done: status={stats.failure_class}, turns={stats.turns}, edits={stats.edits_applied}, "
                f"sandbox={stats.sandbox_mode}, wall={stats.wall_s}s]"
            )
        except KeyboardInterrupt:
            emit("\n[interrupted; run /undo to revert uncommitted changes if needed]")
        except Exception as exc:
            emit(f"[error: {exc}]")

    return {
        "repo": str(ws),
        "model": cur_model,
        "session": str(sess_file),
        "commands_run": commands_run,
        "checkpoints": ckpt_mgr.count,
        **totals,
    }
