# SPDX-License-Identifier: Apache-2.0
"""Render console guidance without reading a project or consulting a model."""
from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

from horus.tui.rendering.banner import horus_banner

if TYPE_CHECKING:
    from horus.tui.runtime import HorusRuntimeController


def console_answer(intent: str, controller: HorusRuntimeController) -> str:
    if intent == "banner":
        art = horus_banner(shutil.get_terminal_size().columns - 2)
        return f"```text\n{art}\n```" if controller.mode == "workspace" else art

    lines = []
    if intent == "startup":
        lines.append("That is a pasted HORUS startup screen. Its settings belong to the copied session.")
        lines.append("Use /repo to check the current project and /context to check the token budget.")
    if controller.provider == "qal":
        lines.extend((
            "In Quantum Agent Lab I can answer questions with /assist after browser review.",
            "Only the approved text is shared. Use the HORUS Copilot tab for file changes, commands and circuit checks.",
        ))
    elif controller.chat_only:
        lines.extend((
            "I can explain concepts, draft text and help plan a change. No project is attached.",
            "Use /repo /path/to/project to enable project tools and @file references.",
        ))
    else:
        lines.extend((
            f"HORUS is in {controller.interaction} mode. Use /repo to check the attached project.",
            "I can explain code, trace a failure or review a diff. Try a read-only question like ? Explain @README.md.",
            "Use /diff to inspect edits, /permissions to check approvals and /quantum to check the local toolchain.",
        ))
        if controller.interaction in ("agent", "swarm"):
            lines.append("For a code change, tell me which behavior to fix and how to test it.")
        else:
            lines.append("This mode keeps your files unchanged. Use /mode agent for engineering tasks.")
    lines.append("Use /help for commands or ask for a HORUS banner.")
    return "\n".join(lines)
