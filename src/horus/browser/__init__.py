# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real local CDP browser control & policy confinement (S3.1)."""

from horus.browser.cdp import discover_runnable_browser
from horus.browser.service import (
    BrowserPolicy,
    BrowserPolicyError,
    BrowserRuntimeError,
    BrowserSession,
    detect_prompt_injection_signals,
    register_browser_tools,
)

__all__ = [
    "BrowserPolicy",
    "BrowserPolicyError",
    "BrowserRuntimeError",
    "BrowserSession",
    "detect_prompt_injection_signals",
    "discover_runnable_browser",
    "register_browser_tools",
]
