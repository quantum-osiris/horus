# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10-TUI input subsystem: multiline composer, paste containment, and `@`/`/`/`!`/`#` completion."""

from horus.tui.input.completion import (
    complete_at_reference,
    complete_slash_command,
    complete_task_reference,
    expand_safe_file_references,
)
from horus.tui.input.composer import ComposerEvent, ComposerState, parse_input_chunk

__all__ = [
    "ComposerEvent",
    "ComposerState",
    "complete_at_reference",
    "complete_slash_command",
    "complete_task_reference",
    "expand_safe_file_references",
    "parse_input_chunk",
]
