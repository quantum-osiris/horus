# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Four interchangeable operating views for HORUS S10-TUI (`inline`, `dashboard`, `compact`, `headless`)."""

from horus.tui.views.compact import run_compact_console
from horus.tui.views.dashboard import render_dashboard_frame, run_dashboard_console
from horus.tui.views.headless import run_headless_json
from horus.tui.views.inline import run_inline_console

__all__ = [
    "render_dashboard_frame",
    "run_compact_console",
    "run_dashboard_console",
    "run_headless_json",
    "run_inline_console",
]
