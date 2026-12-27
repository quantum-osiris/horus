# SPDX-License-Identifier: Apache-2.0
"""Build the HORUS Android app on the phone using the repository's Termux installer."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys


_INSTALLER = "https://raw.githubusercontent.com/quantum-osiris/horus/main/android/build-horus-termux.sh"


def _update(_args: argparse.Namespace) -> int:
    if not os.environ.get("PREFIX") or not shutil.which("termux-open"):
        print("Run 'horus android update' in Termux on your Android phone.", file=sys.stderr)
        return 2

    # A wheel has no repository checkout. Always use the same installer as a fresh
    # Termux install, without trusting a script in the caller's working directory.
    try:
        download = subprocess.run(
            ["curl", "--disable", "--proto", "=https", "-fsS", "--max-time", "60", _INSTALLER],
            stdout=subprocess.PIPE,
        )
        if download.returncode:
            return download.returncode
        script = download.stdout
        if not script.startswith(b"#!/data/data/com.termux/files/usr/bin/bash\n") or b"\0" in script:
            print("Unexpected HORUS installer response. Update stopped.", file=sys.stderr)
            return 1
        # The app's joint updater must target this CLI's Python, including a virtual environment.
        return subprocess.run(
            ["bash", "-c", script, "build-horus-termux.sh"],
            env={**os.environ, "HORUS_ANDROID_PYTHON": sys.executable},
        ).returncode
    except OSError as exc:
        print(f"Could not run the Termux updater. {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    android = subparsers.add_parser("android", help="Manage the HORUS Android app from Termux")
    actions = android.add_subparsers(dest="android_command", required=True)
    summary = "Fetch the latest main, build the debug APK and open Android's installer in Termux."
    update = actions.add_parser("update", help=summary, description=summary)
    update.set_defaults(func=_update)
