# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Full-Screen Engineering Command Center (`horus --dashboard`).

Uses synchronized alternate-screen updates (`?1049h` + `?2026h..l`) across four operator tabs:
`Console | Workforce | System | Evidence` (switchable via F2..F5 or `/settings tab=<Name>`).
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.tui.components.cards import render_tool_card
from horus.tui.rendering.ansi import clip_to_width, wrap_to_width
from horus.tui.rendering.theme import RenderProfile
from horus.tui.runtime import HorusRuntimeController
from horus.tui.views.inline import render_status_line, run_interactive_session


def render_dashboard_frame(controller: HorusRuntimeController, profile: RenderProfile) -> str:
    """Render deterministic full-screen frame directly from authoritative `HorusRuntimeController` state."""
    cols = profile.columns
    rows = profile.rows
    st = controller.state
    rule = ("─" if profile.unicode_ok else "-") * cols

    tabs = ("Console", "System", "Workforce", "Evidence")
    tab_bar_parts: list[str] = []
    for idx, tname in enumerate(tabs, start=2):
        label = f"[F{idx}:{tname}]" if tname == st.active_tab else f" F{idx}:{tname} "
        tab_bar_parts.append(
            profile.style("gold_accent", label) if tname == st.active_tab else profile.style("fg_muted", label)
        )
    header_1 = clip_to_width(
        f"◈ HORUS SOVEREIGN ENGINEERING RUNTIME · {st.substrate} · {Path(st.repo_path).name}:{st.repo_branch}",
        cols,
    )
    header_2 = "  ".join(tab_bar_parts)

    body_budget = max(6, rows - 7)
    body_lines: list[str] = []

    if st.active_tab == "Workforce":
        snap = controller.workforce_snapshot()
        body_lines.append(profile.style("slate_blue", "ENGINEERING WORKFORCE & THOTH DESIGNATIONS"))
        for svc in snap["services"]:
            des = f" ({svc['designation']})" if svc.get("designation") else ""
            body_lines.append(
                f"  {svc['id']:<11} {clip_to_width(svc['name'] + des, max(20, cols - 34)):<36} {profile.state_badge(svc['state'])}"
            )
        body_lines.append(profile.style("slate_blue", "REGISTERED EXECUTION ENGINES"))
        for eng in snap["engines"][:6]:
            mark = "*" if eng["engine_id"] == controller.engine_id else " "
            body_lines.append(
                clip_to_width(f" {mark} {eng['engine_id']:<14} {eng['status']:<18} {eng.get('version') or '-'}", cols)
            )
        if st.team_plan:
            body_lines.append(profile.style("slate_blue", f"TEAM PLAN ({str(st.team_plan.get('plan_digest') or '')[:10]})"))
            for p_item in st.team_plan.get("parts") or []:
                pid = str(p_item.get("id") or "")
                live_p = st.team_parts.get(pid) or p_item
                deps = ",".join(live_p.get("after") or []) or "-"
                files = ",".join(live_p.get("files") or [])
                checks = ",".join(live_p.get("checks") or [])
                st_lbl = str(live_p.get("status") or "PLANNED")
                wall = f"{live_p['wall_s']}s" if live_p.get("wall_s") else "-"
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
    elif st.active_tab == "System":
        ns = controller.nodes_snapshot()
        hw = (ns.get("node_beta") or {}).get("hardware") or {}
        gpus = hw.get("gpus") or []
        gpu_str = (
            f"{gpus[0].get('name')} ({gpus[0].get('vram_used_mib')}/{gpus[0].get('vram_total_mib')} MiB)"
            if gpus
            else "CPU/Integrated"
        )
        body_lines.extend(
            [
                profile.style("slate_blue", "DUAL-SUBSTRATE & INFERENCE TELEMETRY"),
                clip_to_width(f"  Active Substrate : {st.substrate} (route={ns['route_target']})", cols),
                clip_to_width(f"  GPU / Accelerator: {gpu_str}", cols),
                clip_to_width(f"  System RAM       : {hw.get('ram_available_mib', '-')} / {hw.get('ram_total_mib', '-')} MiB avail", cols),
                clip_to_width(f"  OS Sandbox       : {ns['node_beta']['os_sandbox']}", cols),
                clip_to_width(f"  Node Alpha       : {ns['node_alpha']['status']} (NEXUS IME={ns['node_alpha']['nexus_ime_compatible']})", cols),
                clip_to_width(f"  Active Model     : {controller.model} (provider={controller.provider}, ctx={controller.num_ctx})", cols),
            ]
        )
    elif st.active_tab == "Evidence":
        body_lines.append(profile.style("slate_blue", "INDEPENDENT VERIFICATION RECEIPTS & GOVERNANCE"))
        if not st.evidence_receipts:
            body_lines.append(profile.style("fg_muted", "  No session verification receipts yet — run `/verify` or `/work`."))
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
        # Console tab: recent conversation + live streaming + recent tool cards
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
    footer_2 = profile.style(
        "fg_muted",
        clip_to_width("@ files · / commands · ! shell · Ctrl+P Palette · Ctrl+O Details · Ctrl+C Interrupt · F2-F5 Tabs", cols),
    )

    frame_lines = [
        profile.style("gold_accent", header_1),
        header_2,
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
