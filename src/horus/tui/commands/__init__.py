# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Complete S10-TUI command registry across Engineering, Intelligence, Governance, and Runtime."""

from horus.tui.commands.registry import COMMAND_SPECS, CommandResult, CommandSpec, execute_slash_command, list_command_names

__all__ = [
    "COMMAND_SPECS",
    "CommandResult",
    "CommandSpec",
    "execute_slash_command",
    "list_command_names",
]
