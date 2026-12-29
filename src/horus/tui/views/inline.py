# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Interactive PTY/TTY loop & Inline Conversational Mode (`horus`).

Preserves native terminal scrollback, supports raw-mode multiline composer + PTY/scripted input,
SIGWINCH width-aware resize handling (ignoring pure height-only keyboard toggles on Termux),
progressive-disclosure tool cards, `@` file & `/` slash completion, and governed `!` shell execution.
"""

from __future__ import annotations

import contextlib
import os
import select
import shutil
import signal
import sys
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.devlog import review_submission
from horus.protocol.events import ProtocolEvent
from horus.tui.commands.registry import execute_slash_command, palette_text
from horus.tui.components.approval import render_approval_dialog
from horus.tui.components.cards import render_tool_card
from horus.tui.input.completion import complete_at_cursor
from horus.tui.input.composer import (
    REVIEW_HINT,
    ComposerEvent,
    ComposerState,
    TerminalInput,
    control_input_refusal,
    parse_input_chunk,
    parse_next_event,
)
from horus.tui.rendering.ansi import TerminalStateGuard, sanitize_terminal_output
from horus.tui.rendering.callout import render_callout
from horus.tui.rendering.chrome import (
    ContextUsage,
    context_warning,
    render_key_hints,
    render_notice,
    render_status_bar,
    render_turn_note,
)
from horus.tui.rendering.prompt import LiveActivity, PromptPainter
from horus.tui.rendering.stream import StreamFormatter
from horus.tui.rendering.theme import RenderProfile, detect_render_profile, render_startup_banner
from horus.tui.runtime import PROJECT_REQUIRED, HorusRuntimeController

try:
    import termios
    import tty
except ImportError:  # pragma: no cover
    termios = None  # type: ignore[assignment]
    tty = None  # type: ignore[assignment]


def _paste_hash_file() -> Any:
    from horus.config import get_horus_home

    d = get_horus_home() / "proposals"
    d.mkdir(parents=True, exist_ok=True)
    return d / "paste-hashes"


def _remember_paste(text: str) -> None:
    """Remember that this submission held pasted text, so recalling it after a restart keeps it inert."""
    import hashlib

    try:
        with open(_paste_hash_file(), "a", encoding="utf-8") as fh:
            fh.write(hashlib.sha256(text.strip().encode()).hexdigest() + "\n")
    except OSError:
        pass


def _restore_paste_provenance(composer: ComposerState) -> None:
    import hashlib

    try:
        known = set(_paste_hash_file().read_text(encoding="utf-8").split())
    except OSError:
        return
    for h in composer.history:
        if hashlib.sha256(h.strip().encode()).hexdigest() in known:
            composer.history_pastes[h] = (h,)


def render_status_line(controller: HorusRuntimeController, profile: RenderProfile) -> str:
    """The bar above the prompt: repo, model, engine, context in use and acceptance state.

    The context figure is the runtime's estimate of what the next message sends, against the
    window this session runs with; segments give way by importance as the terminal narrows.
    """
    st = controller.state
    badge = profile.state_badge(st.acceptance_state.value)
    if controller.chat_only and st.acceptance_state.value in {"BLOCKED", "PROPOSED"}:
        badge = profile.style("slate_blue", "CHAT · no project")
    pol_tag = f"/{st.policy}" if st.policy != "single" else ""
    running_part = next(
        (f" [{pid}:{info.get('engine')}]" for pid, info in st.team_parts.items() if info.get("status") == "RUNNING"),
        "",
    )
    return render_status_bar(
        profile,
        repo_name=Path(st.repo_path).name,
        branch=st.repo_branch,
        model=st.model,
        engine=f"{st.engine_id}{pol_tag}{running_part}",
        usage=ContextUsage(controller.context_tokens(), controller.num_ctx, estimated=True),
        badge=badge,
        procedure=st.procedure_state,
    )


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
        elif ev.event_type == "task.updated" and (ev.task_id or p.get("task_id")):
            add(f"[task {p.get('task_id')}] {p.get('status')}", "fg_muted")
        elif ev.event_type == "execution.cancelled":
            add("[other device] cancelled the work", "state_amber")
        elif ev.event_type == "error.structured":
            add(f"[{p.get('code')}] {p.get('message', '')}", "state_red")
    return "\n".join(lines)


def render_session_recap(controller: HorusRuntimeController, profile: RenderProfile, *, items: int = 6) -> str:
    """The end of a resumed session's conversation, so the operator sees where it stopped."""
    recent = [i for i in controller.state.scrollback if i.get("role") in ("operator", "assistant", "error")][-items:]
    if not recent:
        return ""
    lines = [render_notice(profile, f"Session {controller.state.session_id} resumed · last {len(recent)} messages")]
    for item in recent:
        text = str(item.get("text") or "").strip()
        if len(text) > 600:
            text = text[:600] + " …"
        if item["role"] == "operator":
            text = profile.style("gold_accent", "> " + text)
        elif item["role"] == "error":
            text = profile.style("state_red", text)
        lines.append(text)
    if controller.state.reconcile_required and not controller.chat_only:
        lines.append(
            render_notice(profile, "Files changed since this session stopped. Run `/checkpoint` to accept them as they are.", kind="warn")
        )
    return "\n".join(lines)


def _read_interactive_events(
    composer: ComposerState,
    *,
    prompt_str: str,
    emit_fn: Callable[[str], None],
    use_raw_tty: bool,
    normal_mode: list[Any] | None = None,
    news_fn: Callable[[], str] = lambda: "",
    keys: TerminalInput | None = None,
    resized: Callable[[], bool] = lambda: False,
    hint_fn: Callable[[int], str] | None = None,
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

    keys = keys or TerminalInput()
    fd = sys.stdin.fileno()
    after_attrs = normal_attrs = normal_mode or termios.tcgetattr(fd)
    painter = PromptPainter(prompt_str, hint_fn=hint_fn)

    def paint(above: str = "") -> None:
        painter.paint(composer.buffer, composer.row, composer.col, above=above)

    try:
        tty.setraw(fd, when=termios.TCSADRAIN)
        keys_attrs = termios.tcgetattr(fd)
        keys_attrs[1] = normal_attrs[1]  # raw input, normal output
        while True:
            event, keys.unread = parse_next_event(composer, keys.unread)
            if event is not None:
                if event.kind == "submit":
                    # What is typed while the job runs shows up in the next prompt, not inside its output.
                    after_attrs = [*normal_attrs[:3], normal_attrs[3] & ~termios.ECHO, *normal_attrs[4:]]
                    lines = event.display.split("\n")
                    painter.paint(lines, len(lines) - 1, len(lines[-1]))
                else:
                    paint()
                    after_attrs = keys_attrs
                painter.leave()
                return [event]
            paint()
            while not select.select([fd], [], [], 0.25)[0]:
                if keys.waiting and not composer.in_bracketed_paste:
                    keys.give_up()
                news = news_fn()
                if news or resized():
                    paint(news)
            raw_bytes = os.read(fd, 4096)
            if not raw_bytes:
                painter.leave()
                return [ComposerEvent(kind="eof")]
            keys.unread = keys.feed(raw_bytes)
    finally:
        with contextlib.suppress(OSError):
            termios.tcsetattr(fd, termios.TCSADRAIN, after_attrs)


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
    composer.history = controller.prompt_history()
    _restore_paste_provenance(composer)
    keys = TerminalInput()
    prev_dims = [profile.columns, profile.rows]
    window_changed = False

    def _on_sigwinch(_signum: int, _frame: Any) -> None:
        nonlocal profile, window_changed
        sz = shutil.get_terminal_size(fallback=(prev_dims[0], prev_dims[1]))
        new_cols = max(40, sz.columns)
        new_rows = max(12, sz.lines)
        width_changed = new_cols != prev_dims[0]
        prev_dims[0], prev_dims[1] = new_cols, new_rows
        profile = detect_render_profile(force_plain=force_plain, columns=new_cols, rows=new_rows)
        # Inherited from `pi` tui-main-screen.ts: skip full inline redraw on Termux soft-keyboard height-only toggle!
        # Only note it here: drawing inside a signal handler can land in the middle of other output.
        window_changed = window_changed or width_changed or mode == "dashboard"

    def _redraw_if_resized() -> bool:
        nonlocal window_changed
        changed, window_changed = window_changed, False
        if changed and frame_hook is not None:
            frame_hook(controller, profile)
        return changed

    old_winch = None
    if hasattr(signal, "SIGWINCH") and scripted_inputs is None:
        try:
            old_winch = signal.signal(signal.SIGWINCH, _on_sigwinch)
        except ValueError:
            old_winch = None

    use_alt = (mode == "dashboard") and profile.is_tty and scripted_inputs is None
    full_screen = use_alt and output_fn is None

    def say(text: str) -> None:
        """Show text. The dashboard repaints the whole screen, so there it must go into the frame."""
        if full_screen and frame_hook is not None:
            controller.state.append_scrollback("horus", text)
            controller.state.active_tab = "Console"
            controller.state.scroll_offset = 0
            frame_hook(controller, profile)
        else:
            emit(text)

    live: LiveActivity | None = None
    live_output = profile.is_tty and output_fn is None and frame_hook is None

    def working(label: str) -> LiveActivity:
        nonlocal live
        live = LiveActivity(profile, label, enabled=live_output)
        return live

    def _on_event(ev: ProtocolEvent) -> None:
        if ev.event_type in ("team.planned", "team.part.updated", "team.review.completed"):
            if frame_hook is not None:
                frame_hook(controller, profile)
            return
        if ev.event_type != "tool.completed" or live is None:
            return
        if frame_hook is not None:
            frame_hook(controller, profile)
        elif live_output and controller.state.tool_cards:
            live.block(render_tool_card(controller.state.tool_cards[-1], profile))

    controller.listener = _on_event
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
                        context_window=controller.num_ctx,
                        policy=controller.policy,
                        session_id=controller.state.session_id,
                    )
                )
                if controller.provider == "qal":
                    from horus.inference import terminal
                    emit(render_callout("info", terminal.NOTICE, profile))
                elif controller.chat_only:
                    emit(render_callout("info", f"Text chat: no project tools or @files. {PROJECT_REQUIRED}", profile))
                recap = render_session_recap(controller, profile)
                if recap:
                    emit(recap)
                try:
                    open_prop = controller.proposals.active
                except Exception:  # noqa: BLE001 - a damaged proposal store must not stop the console
                    open_prop = None
                if open_prop:
                    emit(profile.style("slate_blue", "[Open proposal restored from the last session]"))
                    emit(controller.proposals.summary(open_prop))
                    controller.present_proposal(open_prop)
                if scripted_inputs is None and output_fn is None:
                    from horus.link import devices

                    if devices():  # a paired phone can join whenever HORUS is open
                        note = controller.start_link()
                        emit(render_notice(profile, note or "Phone link on · /pair off stops it"))

            script_iter = iter(scripted_inputs) if scripted_inputs is not None else None
            turns_executed = 0
            context_warned = False  # said once per climb above the high-water mark

            while True:
                live = None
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
                                usage = ContextUsage(controller.context_tokens(), controller.num_ctx)
                                warning = context_warning(usage)
                                if warning and not context_warned:
                                    emit(render_notice(profile, warning, kind="warn"))
                                context_warned = warning is not None
                                emit(render_status_line(controller, profile))
                            evs = _read_interactive_events(
                                composer,
                                prompt_str=prompt_s,
                                emit_fn=emit,
                                use_raw_tty=use_raw,
                                normal_mode=tguard.normal_mode,
                                keys=keys,
                                resized=_redraw_if_resized,
                                news_fn=lambda: render_remote_activity(controller, profile) if frame_hook is None else "",
                                hint_fn=(lambda cols: render_key_hints(profile, cols)) if frame_hook is None else None,
                            )
                        except EOFError:
                            break

                    should_quit = False
                    for ev in evs:
                        if ev.kind == "eof":
                            should_quit = True
                            break
                        if ev.kind == "interrupt":
                            # Nothing is running while HORUS reads keys, so there is only text to drop.
                            composer.clear()
                            say(render_notice(profile, "Interrupted · input cleared · /exit or Ctrl+D leaves HORUS", kind="warn"))
                            continue
                        if ev.kind == "scroll":
                            if frame_hook is not None:
                                step = max(1, profile.rows // 2)
                                offset = controller.state.scroll_offset + (step if ev.text == "up" else -step)
                                controller.state.scroll_offset = max(0, offset)
                                frame_hook(controller, profile)
                            continue
                        if ev.kind == "palette":
                            say(palette_text(ev.text, controller, profile))
                            continue
                        if ev.kind == "toggle_details":
                            controller.state.details_expanded = not controller.state.details_expanded
                            for c in controller.state.tool_cards:
                                c.expanded = controller.state.details_expanded
                            say(
                                render_notice(
                                    profile,
                                    f"Execution details {'EXPANDED' if controller.state.details_expanded else 'COLLAPSED'}",
                                )
                            )
                            if controller.state.tool_cards and not full_screen:
                                emit(render_tool_card(controller.state.tool_cards[-1], profile))
                            continue
                        if ev.kind == "reverse_search":
                            recent = list(reversed(composer.history[-8:]))
                            say("Recent history:\n" + ("\n".join(f"  {i+1}. {h}" for i, h in enumerate(recent)) if recent else "  (empty)"))
                            continue
                        if ev.kind == "hotkey_panel":
                            tab_map = {
                                "Workspace": "Console",
                                "Inference": "System",
                                "Workforce": "Workforce",
                                "Evidence": "Evidence",
                            }
                            controller.state.active_tab = tab_map.get(ev.panel, "Console")
                            controller.state.scroll_offset = 0
                            if not full_screen:
                                emit(render_notice(profile, f"Switched panel -> {controller.state.active_tab}"))
                            if frame_hook is not None:
                                frame_hook(controller, profile)
                            continue
                        if ev.kind == "complete":
                            token, cands = complete_at_cursor(composer, controller)
                            if cands:
                                shared = cands[0] + " " if len(cands) == 1 else os.path.commonprefix(cands)
                                if len(cands) == 1 or (len(shared) > len(token) and shared.startswith(token)):
                                    composer.replace_before_cursor(len(token), shared)
                            say(profile.style("slate_blue", "Completions: " + (", ".join(cands) if cands else "(no matches)")))
                            continue
                        if ev.kind == "approve_once":
                            res = controller.approve_proposal_gesture(ev.text)
                            if res.get("ok"):
                                done = [r for r in res["results"] if r["status"] == "executed"]
                                handed = [r for r in res["results"] if r["status"] == "handed_off"]
                                say(profile.style("state_green", f"[Approved once · rev {res['grant']['revision']} · digest "
                                                  f"{res['grant']['digest'][:16]} · executed {len(done)} · handed to their own gate "
                                                  f"{len(handed)} · receipt {res['receipt_sha256'][:16]}]"))
                                for r in done:
                                    say(f"  executed: {r.get('path', '')}")
                            else:
                                say(profile.style("state_amber", f"[Not approved: {res.get('reason')}. Nothing was executed.]"))
                            continue
                        if ev.kind == "review":
                            say(render_notice(profile, REVIEW_HINT, kind="warn"))
                            say(sanitize_terminal_output(ev.text, allow_sgr=False, redact=True))
                            # Already buffered Enter repeats cannot confirm what we just displayed.
                            keys.unread = keys.unread.lstrip("\r\n")
                            continue
                        if ev.kind != "submit":
                            continue

                        text = ev.text.strip()
                        if not text:
                            continue
                        turns_executed += 1

                        review = review_submission(text, ev.pasted, proposal_allowed=ev.mode == "prompt")
                        if review:
                            say(review)
                            continue

                        # Security invariant: pasted content is NEVER auto-executed as `/command` or `!shell`!
                        if ev.mode == "slash" and ev.transport_provenance in ("typed", "mixed", "reviewed_paste"):
                            with working(f"{text.split()[0]} is running"):
                                cmd_res = execute_slash_command(
                                    text,
                                    controller,
                                    profile,
                                    transport_provenance=ev.transport_provenance,
                                )
                            if cmd_res.data.get("appearance_changed"):  # a new theme applies at once
                                profile = detect_render_profile(force_plain=force_plain, columns=profile.columns, rows=profile.rows)
                            if cmd_res.text:
                                failed = not cmd_res.ok and not cmd_res.data.get("requires_authorization")
                                say(profile.style("state_red", cmd_res.text) if failed else cmd_res.text)
                            if cmd_res.data.get("switched_session"):
                                composer.history = controller.prompt_history()
                                _restore_paste_provenance(composer)
                                recap = render_session_recap(controller, profile)
                                if recap and not full_screen:
                                    emit(recap)
                            if frame_hook is not None and not cmd_res.should_exit:
                                frame_hook(controller, profile)
                            if cmd_res.should_exit:
                                should_quit = True
                                break
                            continue

                        if ev.mode == "shell" and ev.transport_provenance in ("typed", "reviewed_paste"):
                            with working("Command is running"):
                                sh_res = controller.execute_governed_shell(text[1:])
                            if sh_res.get("requires_authorization"):
                                say(render_approval_dialog(sh_res["authorization_request"], profile))
                            else:
                                if controller.state.tool_cards and not (full_screen or live_output):
                                    emit(render_tool_card(controller.state.tool_cards[-1], profile))
                                if sh_res.get("output"):
                                    say(str(sh_res["output"]))
                            if frame_hook is not None:
                                frame_hook(controller, profile)
                            continue

                        refusal = control_input_refusal(text, ev.mode, ev.transport_provenance)
                        if refusal:
                            say(render_notice(profile, refusal, kind="error"))
                            if frame_hook is not None:
                                frame_hook(controller, profile)
                            continue

                        if ev.pasted:
                            _remember_paste(text)
                        route = controller.proposal_route(text, ev.pasted, ev.transport_provenance)
                        if route:

                            def _progress(msg: str) -> None:
                                if live is not None and live_output:
                                    live.block(profile.style("fg_muted", f"  · {msg}"))
                                elif frame_hook is None:
                                    emit(profile.style("fg_muted", f"  · {msg}"))

                            try:
                                with working(f"{controller.model} is planning"):
                                    pres = controller.run_proposal(route, text, ev.pasted, on_progress=_progress)
                            except KeyboardInterrupt:
                                controller.proposals.cancel.set()
                                pres = {"ok": False, "error": "Cancelled. Finished regions are kept; send the same paste again to resume."}
                            except Exception as exc:  # noqa: BLE001 - planning trouble must never end the console
                                pres = {"ok": False, "error": f"planning failed ({type(exc).__name__}: {str(exc)[:160]}). "
                                        "Finished regions are kept; send the same paste again to resume."}
                            if not pres.get("ok"):
                                say(profile.style("state_amber", f"[Proposal not produced: {pres.get('error')}]"))
                                continue
                            prop = pres["proposal"]
                            say(controller.proposals.summary(prop))
                            if pres.get("previous_digest"):
                                say(profile.style("slate_blue", f"[Revised: digest {pres['previous_digest'][:16]} → {prop['digest'][:16]}]"))
                            controller.present_proposal(prop)
                            if frame_hook is not None:
                                frame_hook(controller, profile)
                            continue

                        # Conversational engineering objective
                        streamed = False
                        last_frame = time.monotonic()
                        code_colour = StreamFormatter(profile)  # colours fenced code; text is unchanged

                        def _stream_out(delta: str) -> None:
                            nonlocal streamed, last_frame
                            streamed = True
                            if frame_hook is None:
                                activity.stream(code_colour.feed(delta))
                            elif time.monotonic() - last_frame >= 0.08:
                                last_frame = time.monotonic()
                                frame_hook(controller, profile)

                        controller.state.scroll_offset = 0
                        cards_before = len(controller.state.tool_cards)
                        turn_started = time.monotonic()
                        with working(f"{controller.model} is working") as activity:
                            try:
                                turn_res = controller.run_conversational_objective(
                                    text,
                                    on_delta=_stream_out if (profile.is_tty and output_fn is None) else None,
                                )
                            finally:
                                if frame_hook is None:
                                    activity.stream(code_colour.flush())
                        turn_elapsed = time.monotonic() - turn_started
                        if frame_hook is not None:
                            frame_hook(controller, profile)
                            continue
                        if turn_res.get("content") and not streamed:
                            emit(str(turn_res["content"]))
                        if not live_output:
                            for nc in controller.state.tool_cards[cards_before:]:
                                emit(render_tool_card(nc, profile))
                        if not turn_res.get("ok"):
                            emit(render_notice(profile, f"[{turn_res.get('code', 'ERROR')}] {turn_res.get('error', '')}", kind="error"))
                            continue
                        if controller.chat_only:  # nothing here can be a proposal: there is no project
                            continue
                        if turn_res.get("read_only"):
                            continue
                        edits = int((turn_res.get("stats") or {}).get("edits_applied") or 0)
                        if edits:
                            emit(render_notice(profile, f"{edits} edit(s) applied · `/diff` shows them · `/undo` takes them back"))
                        emit(
                            render_turn_note(
                                profile, acceptance=controller.state.acceptance_state.value, elapsed_s=turn_elapsed
                            )
                        )

                    if should_quit:
                        break
                except KeyboardInterrupt:
                    ack_ms = controller.cancel_active()
                    composer.clear()
                    say(render_notice(profile, f"Interrupted active operation in {ack_ms}ms", kind="warn"))
    finally:
        controller.listener = None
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
