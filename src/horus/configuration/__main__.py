# SPDX-License-Identifier: Apache-2.0
"""Read-only configuration validation CLI (deployment Phase 1).

Usage::

    python -m horus.configuration <profile.toml> [--json]

Phase 1 contract: parse the supplied profile, produce a normalized
configuration preview, report unsupported settings, and make **no runtime
changes** — no model activation, no TUI changes, no session writes, no
network access (Stage C inputs are always injected, never probed here).

Exit codes: 0 = valid, 1 = validation error, 2 = usage error.
"""

from __future__ import annotations

import argparse
import json
import sys

from horus.configuration.validator import preview


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m horus.configuration",
        description="Read-only Vibe-profile validation and normalized preview (Phase 1). "
        "Makes no runtime changes and never activates a configuration.",
    )
    parser.add_argument("profile", help="path to the Vibe-compatible TOML profile")
    parser.add_argument("--json", action="store_true", help="emit the preview as JSON")
    args = parser.parse_args(argv)

    result = preview(args.profile)

    if args.json:
        payload = {
            "valid": result.valid,
            "stage_a_error": result.stage_a_error,
            "stage_b_errors": result.stage_b_errors,
            "unsupported": result.unsupported,
            "normalized": result.normalized,
        }
        print(json.dumps(payload, indent=2))
        return 0 if result.valid else 1

    if not result.valid:
        print("PROFILE REJECTED")
        if result.stage_a_error:
            print(f"  Stage A (syntax): {result.stage_a_error}")
        for err in result.stage_b_errors:
            print(f"  Stage B (semantics): {err}")
        return 1

    assert result.normalized is not None
    print("PROFILE VALID (stages A+B; activation still requires Stage C and mission authorization)")
    print(f"  active_model: {result.normalized['active_model']}")
    print(f"  providers:    {[p['name'] for p in result.normalized['providers']]}")
    print(f"  models:      {len(result.normalized['models'])}")
    if result.unsupported:
        print("  unsupported settings (reported explicitly, not applied):")
        for key in result.unsupported:
            print(f"    - {key}")
    else:
        print("  unsupported settings: none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
