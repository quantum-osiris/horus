# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Full-Screen Engineering Command Center (`horus --dashboard`).

Uses synchronized alternate-screen updates (`?1049h` + `?2026h..l`) across six integrated views:
`Console (Chat) | Missions | System | Workforce | Research | Evidence`
switchable via F2..F5, F7..F8, or `/settings tab=<Name>`.
F3 (System) and F4 (Workforce) are preserved; F6 is exclusively reserved for context-specific,
single-use proposal approval and never ambiguously switches tabs.
"""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from horus.tui.components.cards import render_tool_card
from horus.tui.rendering.ansi import clip_to_width, wrap_to_width
from horus.tui.rendering.theme import RenderProfile
from horus.tui.runtime import HorusRuntimeController
from horus.tui.views.inline import render_status_line, run_interactive_session

DASHBOARD_VIEWS: tuple[tuple[str, str], ...] = (
    ("F2", "Console"),
    ("F3", "System"),
    ("F4", "Workforce"),
    ("F5", "Evidence"),
    ("F7", "Missions"),
    ("F8", "Research"),
)


def _fmt_metric(value: float | None, unit: str = "", *, precision: int | None = None) -> str:
    """Format numeric telemetry preserving numeric zero (`0` / `0.0`) vs missing (`Unknown`)."""
    if value is None or isinstance(value, bool):
        return "Unknown"
    if precision is not None:
        txt = f"{float(value):.{precision}f}"
    else:
        txt = str(value)
    return f"{txt} {unit}".strip() if unit else txt


def _armed_proposal_banner(controller: HorusRuntimeController, cols: int) -> str | None:
    try:
        ch = controller.proposals.gate.current
    except Exception:  # noqa: BLE001
        ch = None
    if ch is None:
        return None
    return clip_to_width(
        f"[PROPOSAL ARMED · F6 Approve-Once] id={ch.pid} rev={ch.revision} digest={ch.digest[:12]} (single-use; replay refused)",
        cols,
    )


def render_dashboard_frame(controller: HorusRuntimeController, profile: RenderProfile) -> str:
    """Render deterministic full-screen frame directly from authoritative `HorusRuntimeController` state."""
    cols = profile.columns
    rows = profile.rows
    st = controller.state
    rule = ("─" if profile.unicode_ok else "-") * cols

    active_view = "Console" if st.active_tab in ("Console", "Chat") else st.active_tab
    tab_bar_parts: list[str] = []
    for fkey, tname in DASHBOARD_VIEWS:
        shown_name = "Chat" if tname == "Console" and cols < 96 else tname
        is_cur = tname == active_view
        label = f"[{fkey}:{shown_name}]" if is_cur else f" {fkey}:{shown_name} "
        tab_bar_parts.append(
            profile.style("gold_accent", label) if is_cur else profile.style("fg_muted", label)
        )
    header_1 = clip_to_width(
        f"◈ HORUS SOVEREIGN ENGINEERING RUNTIME · Powered by dna::}}{{::lang · Agile Defense Systems LLC · CAGE 9HUP5 · {Path(st.repo_path).name}:{st.repo_branch}",
        cols,
    )
    header_2 = clip_to_width(" ".join(tab_bar_parts), cols)

    proposal_line = _armed_proposal_banner(controller, cols)
    reserved_rows = 8 if proposal_line else 7
    body_budget = max(5, rows - reserved_rows)
    body_lines: list[str] = []

    if active_view == "Workforce":
        snap = controller.workforce_snapshot()
        env = snap.get("ollama_envelope") or {}
        svc_ids = " · ".join(str(s.get("id") or "") for s in (snap.get("services") or []))
        body_lines.append(
            profile.style(
                "slate_blue",
                clip_to_width(
                    f"AUTONOMOUS WORKFORCE & THOTH ROLES (Ollama: parallel={env.get('num_parallel', 1)} resident={env.get('max_loaded_models', 1)} kv={env.get('kv_cache_type', 'q8_0')} cap={env.get('wsl_memory_ceiling_gib', 10)}GiB)",
                    cols,
                ),
            )
        )
        if svc_ids:
            body_lines.append(clip_to_width(f" ENGINEERING WORKFORCE SERVICES: {svc_ids}", cols))
        for member in snap.get("persistent_roster") or []:
            mark = "*" if member["engine_id"] == controller.engine_id else " "
            role_lbl = f"{member['name']} ({member['qualified_role']})"
            qual_lbl = (
                member["qualification_status"]
                if member["total_competencies"] == 0
                else f"{member['qualification_status']} {member['qualified_competencies']}/{member['total_competencies']}"
            )
            body_lines.append(
                clip_to_width(
                    f" {mark} {role_lbl:<32} status={member['availability_status']:<12} thoth={qual_lbl:<18} missions={member['missions_verified']}/{member['missions_participated']}",
                    cols,
                )
            )
        if st.team_plan:
            body_lines.append(profile.style("slate_blue", f"ACTIVE TEAM DAG ({str(st.team_plan.get('plan_digest') or '')[:10]})"))
            for p_item in st.team_plan.get("parts") or []:
                pid = str(p_item.get("id") or "")
                live_p = st.team_parts.get(pid) or p_item
                deps = ",".join(live_p.get("after") or []) or "-"
                files = ",".join(live_p.get("files") or [])
                checks = ",".join(live_p.get("checks") or [])
                st_lbl = str(live_p.get("status") or "PLANNED")
                wall = f"{live_p['wall_s']}s" if live_p.get("wall_s") is not None else "-"
                body_lines.append(
                    clip_to_width(
                        f"  [{st_lbl:<10}] {pid} engine={live_p.get('engine')}:{live_p.get('model','-')} deps=[{deps}] files={files} checks={checks} {wall}",
                        cols,
                    )
                )
            if st.team_review:
                body_lines.append(
                    clip_to_width(
                        f"  [REVIEW:{str(st.team_review.get('verdict') or '-').upper()}] {st.team_review.get('reviewer')} · {st.team_review.get('summary') or ''}",
                        cols,
                    )
                )
        persisted_missions = snap.get("team_missions") or []
        if persisted_missions:
            body_lines.append(profile.style("slate_blue", f"PERSISTED TEAM MISSION HISTORY ({len(persisted_missions)})"))
            for tm in persisted_missions[:4]:
                body_lines.append(
                    clip_to_width(
                        f"  ● {tm['task_id']} · {tm['outcome']} · receipt={tm.get('acceptance_receipt_id') or tm.get('verification_receipt_id') or 'none'} · {tm['objective'][:48]}",
                        cols,
                    )
                )
    elif active_view == "System":
        ns = controller.nodes_snapshot()
        hw = (ns.get("node_beta") or {}).get("hardware") or {}
        gpus = hw.get("gpus") or []
        if gpus:
            g0 = gpus[0]
            gpu_str = f"{g0.get('name') or 'GPU'} ({_fmt_metric(g0.get('vram_used_mib'))} / {_fmt_metric(g0.get('vram_total_mib'), 'MiB')})"
        else:
            gpu_str = "CPU / Integrated (Unknown GPU VRAM)"
        ram_avail = hw.get("ram_available_mib")
        ram_total = hw.get("ram_total_mib")
        ram_str = f"{_fmt_metric(ram_avail)} / {_fmt_metric(ram_total, 'MiB')} available"
        tel_models = controller.inspect_models_telemetry()
        active_m = next((m for m in tel_models.get("models", []) if m.get("active")), None)
        res_state = (
            ("RESIDENT" if active_m["resident"] else "cold")
            if (active_m and active_m.get("residency_known", True))
            else "Unknown"
        )
        model_vram = _fmt_metric(active_m.get("vram_mib") if active_m else None, "MiB", precision=1)
        live_tok_s = st.telemetry.get("gen_tok_s")
        if live_tok_s is None and active_m is not None:
            live_tok_s = active_m.get("gen_tok_s")
        tok_s_str = _fmt_metric(live_tok_s, "tok/s", precision=1)
        ctx_used = controller.context_tokens()
        body_lines.extend(
            [
                profile.style("slate_blue", "DUAL-SUBSTRATE & LIVE INFERENCE TELEMETRY"),
                clip_to_width(f"  Active Substrate : {st.substrate} (route={ns['route_target']})", cols),
                clip_to_width(f"  Active Model     : {controller.model} (residency={res_state}, model_vram={model_vram})", cols),
                clip_to_width(f"  Throughput       : {tok_s_str} | Context: ~{ctx_used}/{controller.num_ctx} tokens", cols),
                clip_to_width(f"  GPU / Accelerator: {gpu_str}", cols),
                clip_to_width(f"  System RAM       : {ram_str}", cols),
                clip_to_width(f"  OS Sandbox       : {ns['node_beta']['os_sandbox']}", cols),
                clip_to_width(f"  Node Alpha       : {ns['node_alpha']['status']} | Ollama reachable={tel_models.get('ollama_reachable')}", cols),
            ]
        )
    elif active_view == "Missions":
        snap = controller.workforce_snapshot()
        db_tasks = [
            dict(r)
            for r in controller.conn.execute(
                "SELECT task_id, title, status, priority, updated_at FROM scheduled_tasks ORDER BY updated_at DESC LIMIT 8"
            ).fetchall()
        ]
        body_lines.append(profile.style("slate_blue", "ENGINEERING MISSIONS & DISPATCH QUEUE"))
        for t in list(st.tasks)[-6:]:
            body_lines.append(
                clip_to_width(
                    f"  ● {t.get('task_id')} [{t.get('status')}] state={t.get('procedure_state', '-')} · {str(t.get('objective') or '')[:56]}",
                    cols,
                )
            )
        for tm in (snap.get("team_missions") or [])[:6]:
            body_lines.append(
                clip_to_width(
                    f"  ◆ TEAM {tm['task_id']} [{tm['outcome']}] files={len(tm['changed_files'])} wall={tm['wall_s']}s · {tm['objective'][:48]}",
                    cols,
                )
            )
        for dt in db_tasks:
            body_lines.append(
                clip_to_width(
                    f"  ○ {dt['task_id']} [{dt['status']}] prio={dt['priority']} · {str(dt['title'] or '')[:54]}",
                    cols,
                )
            )
        if len(body_lines) == 1:
            body_lines.append(profile.style("fg_muted", "  No recorded missions yet — dispatch with `/work [--team] <objective>`."))
    elif active_view == "Research":
        from horus.workbench_api import list_research_experiments

        res_data = list_research_experiments()
        tc = res_data.get("toolchain") or {}
        exps = res_data.get("experiments") or []
        body_lines.append(profile.style("slate_blue", "SCIENTIFIC RESEARCH & dna::}{::lang CLASSICAL SIMULATION"))
        body_lines.append(
            clip_to_width(
                f"  Toolchain : dna::}}{{::lang available={tc.get('available')} ver={tc.get('dnalang_version') or '-'} rev={tc.get('dnalang_revision') or '-'}",
                cols,
            )
        )
        body_lines.append(
            clip_to_width(
                f"  Circuits  : {', '.join((res_data.get('examples') or [])[:8]) or 'none discovered'}",
                cols,
            )
        )
        if not exps:
            body_lines.append(profile.style("fg_muted", "  No local simulation manifests yet — run `/circuit` or `/simulate`."))
        for ex in exps[:6]:
            body_lines.append(
                clip_to_width(
                    f"  ● {ex.get('experiment_id', '-')} · circuit={ex.get('circuit_name', '-')} · status={ex.get('status', '-')} · tier=CLASSICAL_SIMULATION",
                    cols,
                )
            )
    elif active_view == "Evidence":
        body_lines.append(profile.style("slate_blue", "INDEPENDENT VERIFICATION RECEIPTS & GOVERNANCE"))
        if not st.evidence_receipts:
            db_rcpts = controller.conn.execute(
                "SELECT receipt_id, task_id, outcome_class, passed_tests, collected_tests, created_at FROM verification_receipts ORDER BY created_at DESC LIMIT 6"
            ).fetchall()
            if not db_rcpts:
                body_lines.append(profile.style("fg_muted", "  No verification receipts yet — run `/verify` or `/work`."))
            for r in db_rcpts:
                body_lines.append(
                    clip_to_width(
                        f"  ● {r['receipt_id']} · outcome={r['outcome_class']} ({r['passed_tests']}/{r['collected_tests']}) · task={r['task_id']} · {str(r['created_at'])[:19]}",
                        cols,
                    )
                )
        for rc in st.evidence_receipts[-6:]:
            body_lines.append(
                clip_to_width(
                    f"  ● {rc['receipt_id']} · verdict={rc['qca_verdict']} · task={rc.get('task_id') or 'manual'} · {rc['timestamp'][:19]}",
                    cols,
                )
            )
        for wo in st.work_orders[-3:]:
            body_lines.append(
                profile.style("state_amber", clip_to_width(f"  WorkOrder {wo.get('work_order_id')}: {wo.get('summary')}", cols))
            )
    else:
        # Console / Chat view: recent conversation + live streaming + recent tool cards
        for item in list(st.scrollback)[-60:]:
            role = str(item.get("role") or "info").upper()
            prefix = "" if role == "HORUS" else f"[{role}] "
            for idx_w, wln in enumerate(wrap_to_width(str(item.get("text") or ""), max(20, cols - len(prefix)))):
                body_lines.append((prefix if idx_w == 0 else " " * len(prefix)) + wln)
        if st.streaming_buffer:
            for wln in wrap_to_width("[HORUS…] " + st.streaming_buffer, cols):
                body_lines.append(profile.style("fg_high", wln))
        for card in st.tool_cards[-4:]:
            body_lines.extend(render_tool_card(card, profile).splitlines())
        if st.team_plan and st.team_parts:
            summary_bits = [f"{pid}:{info.get('engine')}={info.get('status')}" for pid, info in st.team_parts.items()]
            rev_bit = f" | review={st.team_review.get('verdict')}" if st.team_review else ""
            body_lines.append(profile.style("slate_blue", clip_to_width(f"  [TEAM] {', '.join(summary_bits)}{rev_bit}", cols)))
            for info in st.team_parts.values():
                if info.get("diff_preview"):
                    for dln in str(info["diff_preview"]).splitlines()[:3]:
                        body_lines.append(profile.style("fg_muted", clip_to_width(f"    {dln}", cols)))
                    break
        if not body_lines:
            body_lines.append(
                profile.style("fg_muted", "  Describe your engineering objective, `@file` reference, `/command`, or `!shell`.")
            )

    st.scroll_offset = min(st.scroll_offset, max(0, len(body_lines) - body_budget))
    last = len(body_lines) - st.scroll_offset
    visible_body = body_lines[max(0, last - body_budget) : last]
    while len(visible_body) < body_budget:
        visible_body.append("")

    footer_1 = render_status_line(controller, profile)
    f6_hint = " · F6 Approve Proposal" if proposal_line else ""
    footer_2 = profile.style(
        "fg_muted",
        clip_to_width(
            f"@ files · / commands · ! shell · Ctrl+P Palette · Ctrl+O Details · F2-F5/F7-F8 Views{f6_hint}",
            cols,
        ),
    )

    frame_lines = [
        profile.style("gold_accent", header_1),
        header_2,
        *([profile.style("state_amber", proposal_line)] if proposal_line else []),
        profile.style("fg_muted", rule),
        *visible_body,
        profile.style("fg_muted", rule),
        footer_1,
        footer_2,
    ]
    return "\n".join(frame_lines)


def run_dashboard_console(
    controller: HorusRuntimeController,
    *,
    force_plain: bool = False,
    scripted_inputs: Sequence[str] | None = None,
    output_fn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Launch full-screen HORUS engineering command center (`horus --dashboard`)."""
    controller.mode = "dashboard"
    controller.state.mode = "dashboard"

    def _paint(ctrl: HorusRuntimeController, prof: RenderProfile) -> None:
        frame = render_dashboard_frame(ctrl, prof)
        if output_fn is not None:
            output_fn(frame)
        elif prof.is_tty:
            sys.stdout.write(f"\x1b[?2026h\x1b[H\x1b[2J{frame}\r\n\x1b[?2026l")
            sys.stdout.flush()
        else:
            print(frame, flush=True)

    return run_interactive_session(
        controller,
        mode="dashboard",
        force_plain=force_plain,
        scripted_inputs=scripted_inputs,
        output_fn=output_fn,
        frame_hook=_paint,
    )
