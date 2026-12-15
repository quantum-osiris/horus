# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Authenticated, scoped WSL2 <-> Windows native UIA computer-use bridge (S3.2)."""

from horus.desktop.bridge import (
    DesktopBridgeError,
    DesktopPolicy,
    DesktopPolicyError,
    WindowsDesktopBridge,
    register_desktop_tools,
)

__all__ = [
    "DesktopBridgeError",
    "DesktopPolicy",
    "DesktopPolicyError",
    "WindowsDesktopBridge",
    "register_desktop_tools",
]
