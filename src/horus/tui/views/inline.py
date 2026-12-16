# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Interactive PTY/TTY loop & Inline Conversational Mode (`horus`).

Preserves native terminal scrollback, supports raw-mode multiline composer + PTY/scripted input,
SIGWINCH width-aware resize handling (ignoring pure height-only keyboard toggles on Termux),
progressive-disclosure tool cards, `@` file & `/` slash completion, and governed `!` shell execution.
"""

from __future__ import annotations

import os
import select
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.tui.commands.registry import execute_slash_command, list_command_names
from horus.tui.components.approval import render_approval_dialog
from horus.tui.components.cards import render_tool_card
from horus.tui.input.completion import complete_at_reference, complete_slash_command, complete_task_reference
from horus.tui.input.composer import ComposerEvent, ComposerState, parse_input_chunk
from horus.tui.rendering.ansi import TerminalStateGuard, clip_to_width, sanitize_terminal_output
from horus.tui.rendering.theme import RenderProfile, detect_render_profile, render_startup_banner
from horus.tui.runtime import HorusRuntimeController

try:
    import termios
    import tty
except ImportError:  # pragma: no cover
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]


def render_status_line(controller: HorusRuntimeController, profile: RenderProfile) -> str:
    cols = profile.columns
    st = controller.state
    badge = profile.state_badge(st.acceptance_state.value)
    if cols <= 60 or st.mode == "compact":
        txt = f"[{Path(st.repo_path).name}:{st.repo_branch}] {st.model.split(':')[0]} · {st.procedure_state}"
        return f"{profile.style('fg_muted', clip_to_width(txt, max(20, cols - 18)))} {badge}"
    meta = (
        f"{Path(st.repo_path).name} ({st.repo_branch}) · {st.model} · {st.engine_id} · "
        f"proc:{st.procedure_state} · tok:{st.prompt_tokens_used + st.completion_tokens_used}/{controller.num_ctx}"
    )
    return f"{profile.style('fg_muted', clip_to_width(meta, max(28, cols - 22)))}  {badge}"


def render_remote_activity(controller: HorusRuntimeController, profile: RenderProfile) -> str:
    """What other devices did in this session since the last look, as text for the console."""
    lines: list[str] = []

    def add(text: Any, style: str | None = None) -> None:
        clean = sanitize_terminal_output(str(text or ""), allow_sgr=False, redact=True)
        if clean.strip():
            lines.append(profile.style(style, clean) if style else clean)

    for ev in controller.journal.poll():
        p = ev.payload
        if ev.event_type == "message.submitted":
            add(f"[other device] {p.get('text', '')}", "gold_accent")
        elif ev.event_type == "stream.completed":
            add(p.get("content"))
        elif ev.event_type == "task.updated":
            add(f"[task {p.get('task_id')}] {p.get('status')}", "fg_muted")
        elif ev.event_type == "execution.cancelled":
            add("[other device] cancelled the work", "state_amber")
        elif ev.event_type == "error.structured":
            add(f"[{p.get('code')}] {p.get('message', '')}", "state_red")
    return "\n".join(lines)


def _read_interactive_events(
    composer: ComposerState,
    *,
    prompt_str: str,
    emit_fn: Callable[[str], None],
    use_raw_tty: bool,
    normal_mode: list[Any] | None = None,
    news_fn: Callable[[], str] = lambda: "",
) -> list[ComposerEvent]:
    """Read keys until they produce an event.

    Ctrl+C is a signal only after a submit, so it can stop the work that follows. After any other
    event it stays a key: one pressed before the next read would otherwise be lost or end HORUS.
    """
    if not use_raw_tty or termios is None or tty is None or not sys.stdin.isatty():
        sys.stdout.write(prompt_str)
        sys.stdout.flush()
        line = sys.stdin.readline()
        if line == "":
            return [ComposerEvent(kind="eof")]
        return parse_input_chunk(composer, line)

    fd = sys.stdin.fileno()
    after_attrs = normal_attrs = normal_mode or termios.tcgetattr(fd)
    sys.stdout.write(prompt_str)
    sys.stdout.flush()
    try:
        tty.setraw(fd, when=termios.TCSADRAIN)
        keys_attrs = termios.tcgetattr(fd)
        keys_attrs[1] = normal_attrs[1]  # raw input, normal output
        while True:
            rlist, _, _ = select.select([fd], [], [], 0.25)
            if not rlist:
                news = news_fn()
                if news:
                    sys.stdout.write("\r\x1b[2K" + news.replace("\n", "\r\n") + "\r\n" + prompt_str)
                    sys.stdout.write(composer.buffer[composer.row])
                    sys.stdout.flush()
                continue
            raw_bytes = os.read(fd, 4096)
            if not raw_bytes:
                return [ComposerEvent(kind="eof")]
            chunk = raw_bytes.decode("utf-8", errors="replace")
            before_txt = composer.current_text()
            evs = parse_input_chunk(composer, chunk)
            after_txt = composer.current_text()
            if evs:
                if not any(ev.kind == "submit" for ev in evs):
                    after_attrs = keys_attrs
                sys.stdout.write("\r\n")
                sys.stdout.flush()
                return evs
            if after_txt != before_txt:
                tail_line = composer.buffer[composer.row]
                prefix = "... " if composer.row > 0 else prompt_str
                sys.stdout.write(f"\r\x1b[2K{prefix}{tail_line}")
                back = len(tail_line) - composer.col
                if back > 0:
                    sys.stdout.write(f"\x1b[{back}D")
                sys.stdout.flush()
    finally:
        try:
            termios.tcsetattr(fd, termios.TCSADRAIN, after_attrs)
        except OSError:
            pass


def run_interactive_session(
    controller: HorusRuntimeController,
    *,
    mode: str = "inline",
    force_plain: bool = False,
    scripted_inputs: Sequence[str] | None = None,
    output_fn: Callable[[str], None] | None = None,
    frame_hook: Callable[[HorusRuntimeController, RenderProfile], None] | None = None,
) -> dict[str, Any]:
    """Shared interactive driver for `inline`, `compact`, and `dashboard` modes."""
    emit = output_fn or (lambda s: print(s, flush=True))
    profile = detect_render_profile(force_plain=force_plain or (output_fn is not None and not sys.stdout.isatty()))
    composer = ComposerState()
    prev_dims = [profile.columns, profile.rows]

    def _on_sigwinch(_signum: int, _frame: Any) -> None:
        nonlocal profile
        sz = shutil.get_terminal_size(fallback=(prev_dims[0], prev_dims[1]))
        new_cols = max(40, sz.columns)
        new_rows = max(12, sz.lines)
        width_changed = new_cols != prev_dims[0]
        prev_dims[0], prev_dims[1] = new_cols, new_rows
        profile = detect_render_profile(force_plain=force_plain, columns=new_cols, rows=new_rows)
        # Inherited from `pi` tui-main-screen.ts: skip full inline redraw on Termux soft-keyboard height-only toggle!
        if mode == "dashboard" or (width_changed and frame_hook is not None):
            if frame_hook is not None:
                frame_hook(controller, profile)

    old_winch = None
    if hasattr(signal, "SIGWINCH") and scripted_inputs is None:
        try:
            old_winch = signal.signal(signal.SIGWINCH, _on_sigwinch)
        except ValueError:
            old_winch = None

    use_alt = (mode == "dashboard") and profile.is_tty and scripted_inputs is None
    use_raw = profile.is_tty and scripted_inputs is None and output_fn is None and os.environ.get("HORUS_LINE_INPUT") != "1"

    try:
        with TerminalStateGuard(use_alt_screen=use_alt, enable_bracketed_paste=profile.is_tty) as tguard:
            if not use_raw:
                tguard.set_cbreak_no_echoctl()
            if frame_hook is not None:
                frame_hook(controller, profile)
            else:
                emit(
                    render_startup_banner(
                        profile,
                        substrate_label=controller.state.substrate,
                        repo_name=controller.repo.name,
                        branch=controller.state.repo_branch,
                        model=controller.model,
                        engine_id=controller.engine_id,
                        mode=mode,
                    )
                )

            script_iter = iter(scripted_inputs) if scripted_inputs is not None else None
            turns_executed = 0

            while True:
                try:
                    if script_iter is not None:
                        try:
                            raw_chunk = next(script_iter)
                        except StopIteration:
                            break
                        if not raw_chunk.endswith(("\n", "\r")) and raw_chunk not in ("\x03", "\x04", "\t", "\x0f", "\x10", "\x12"):
                            raw_chunk += "\n"
                        evs = parse_input_chunk(composer, raw_chunk)
                    else:
                        glyph = "❯ " if profile.unicode_ok else "horus> "
                        prompt_s = profile.style("gold_accent", glyph)
                        try:
                            if frame_hook is None:
                                emit(render_status_line(controller, profile))
                            evs = _read_interactive_events(
                                composer,
                                prompt_str=prompt_s,
                                emit_fn=emit,
                                use_raw_tty=use_raw,
                                normal_mode=tguard.normal_mode,
                                news_fn=lambda: render_remote_activity(controller, profile) if frame_hook is None else "",
                            )
                        except EOFError:
                            break

                    should_quit = False
                    for ev in evs:
                        if ev.kind == "eof":
                            should_quit = True
                            break
                        if ev.kind == "interrupt":
                            ack_ms = controller.cancel_active()
                            composer.clear()
                            emit(profile.style("state_amber", f"[Interrupted active operation in {ack_ms}ms]"))
                            continue
                        if ev.kind == "palette":
                            res_p = execute_slash_command("/help", controller, profile)
                            emit(res_p.text)
                            continue
                        if ev.kind == "toggle_details":
                            controller.state.details_expanded = not controller.state.details_expanded
                            for c in controller.state.tool_cards:
                                c.expanded = controller.state.details_expanded
                            emit(
                                profile.style(
                                    "slate_blue",
                                    f"[Execution details {'EXPANDED' if controller.state.details_expanded else 'COLLAPSED'}]",
                                )
                            )
                            if controller.state.tool_cards:
                                emit(render_tool_card(controller.state.tool_cards[-1], profile))
                            continue
                        if ev.kind == "reverse_search":
                            recent = list(reversed(composer.history[-8:]))
                            emit("Recent history:\n" + ("\n".join(f"  {i+1}. {h}" for i, h in enumerate(recent)) if recent else "  (empty)"))
                            continue
                        if ev.kind == "hotkey_panel":
                            tab_map = {
                                "Workspace": "Console",
                                "Inference": "System",
                                "Workforce": "Workforce",
                                "Evidence": "Evidence",
                            }
                            controller.state.active_tab = tab_map.get(ev.panel, "Console")
                            emit(profile.style("slate_blue", f"[Switched panel -> {controller.state.active_tab}]"))
                            if frame_hook is not None:
                                frame_hook(controller, profile)
                            continue
                        if ev.kind == "complete":
                            txt_now = ev.text.strip()
                            last_tok = txt_now.split()[-1] if txt_now.split() else ""
                            if txt_now.startswith("/") and " " not in txt_now:
                                cands = complete_slash_command(txt_now, list_command_names())
                            elif last_tok.startswith("@"):
                                cands = complete_at_reference(last_tok, controller.repo)
                            elif last_tok.startswith("#"):
                                cands = complete_task_reference(last_tok, controller.state.tasks)
                            else:
                                cands = complete_slash_command("/", list_command_names(), limit=8)
                            if len(cands) == 1 and txt_now.startswith("/") and " " not in txt_now:
                                composer.clear()
                                composer.insert_text(cands[0] + " ")
                            emit(profile.style("slate_blue", "Completions: " + (", ".join(cands) if cands else "(no matches)")))
                            continue
                        if ev.kind != "submit":
                            continue

                        text = ev.text.strip()
                        if not text:
                            continue
                        turns_executed += 1

                        # Security invariant: pasted content is NEVER auto-executed as `/command` or `!shell`!
                        if ev.mode == "slash" and ev.transport_provenance == "typed":
                            cmd_res = execute_slash_command(
                                text,
                                controller,
                                profile,
                                transport_provenance=ev.transport_provenance,
                            )
                            if cmd_res.text:
                                tok = "state_red" if not cmd_res.ok else "fg_high"
                                emit(profile.style(tok, cmd_res.text) if not cmd_res.ok else cmd_res.text)
                            if frame_hook is not None and not cmd_res.should_exit:
                                frame_hook(controller, profile)
                            if cmd_res.should_exit:
                                should_quit = True
                                break
                            continue

                        if ev.mode == "shell" and ev.transport_provenance == "typed":
                            sh_res = controller.execute_governed_shell(text[1:])
                            if sh_res.get("requires_authorization"):
                                emit(render_approval_dialog(sh_res["authorization_request"], profile))
                            else:
                                if controller.state.tool_cards:
                                    emit(render_tool_card(controller.state.tool_cards[-1], profile))
                                if sh_res.get("output"):
                                    emit(str(sh_res["output"]))
                            if frame_hook is not None:
                                frame_hook(controller, profile)
                            continue

                        # Conversational engineering objective
                        streamed_chars = [0]
                        last_flush = [time.monotonic()]
                        pending_chunk: list[str] = []

                        def _stream_out(delta: str) -> None:
                            streamed_chars[0] += len(delta)
                            if frame_hook is not None:
                                now_t = time.monotonic()
                                if now_t - last_flush[0] >= 0.08:
                                    last_flush[0] = now_t
                                    frame_hook(controller, profile)
                                return
                            pending_chunk.append(delta)
                            now_t = time.monotonic()
                            if "\n" in delta or (now_t - last_flush[0]) >= 0.03:
                                sys.stdout.write("".join(pending_chunk))
                                sys.stdout.flush()
                                pending_chunk.clear()
                                last_flush[0] = now_t

                        cards_before = len(controller.state.tool_cards)
                        turn_res = controller.run_conversational_objective(
                            text,
                            on_delta=_stream_out if (profile.is_tty and output_fn is None) else None,
                        )
                        if pending_chunk and frame_hook is None:
                            sys.stdout.write("".join(pending_chunk))
                            pending_chunk.clear()
                        if streamed_chars[0] > 0 and frame_hook is None:
                            sys.stdout.write("\n")
                            sys.stdout.flush()
                        elif turn_res.get("content") and frame_hook is None:
                            emit(str(turn_res["content"]))
                        elif not turn_res.get("ok") and turn_res.get("error") and frame_hook is None:
                            emit(profile.style("state_red", f"[{turn_res.get('code', 'ERROR')}] {turn_res['error']}"))

                        new_cards = controller.state.tool_cards[cards_before:]
                        if frame_hook is None:
                            for nc in new_cards:
                                emit(render_tool_card(nc, profile))
                            emit(
                                profile.style(
                                    "fg_muted",
                                    f"[proposal recorded · acceptance={controller.state.acceptance_state.value} · run `/verify` for independent QCA acceptance]",
                                )
                            )
                        else:
                            frame_hook(controller, profile)

                    if should_quit:
                        break
                except KeyboardInterrupt:
                    ack_ms = controller.cancel_active()
                    composer.clear()
                    emit(profile.style("state_amber", f"[Interrupted active operation in {ack_ms}ms]"))
    finally:
        if old_winch is not None and hasattr(signal, "SIGWINCH"):
            try:
                signal.signal(signal.SIGWINCH, old_winch)
            except ValueError:
                pass

    return {
        "session_id": controller.state.session_id,
        "mode": mode,
        "repo": str(controller.repo),
        "model": controller.model,
        "engine_id": controller.engine_id,
        "acceptance_state": controller.state.acceptance_state.value,
        "turns_executed": turns_executed,
        "checkpoints": controller.checkpointer.count,
    }


def run_inline_console(
    controller: HorusRuntimeController,
    *,
    force_plain: bool = False,
    scripted_inputs: Sequence[str] | None = None,
    output_fn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Launch default inline conversational HORUS console preserving native terminal scrollback."""
    controller.mode = "inline"
    controller.state.mode = "inline"
    return run_interactive_session(
        controller,
        mode="inline",
        force_plain=force_plain,
        scripted_inputs=scripted_inputs,
        output_fn=output_fn,
    )
