# SPDX-License-Identifier: Apache-2.0
"""Stage A loading: strict TOML parsing with standard-library ``tomllib`` only.

No external dependency is required or permitted for parsing. Errors are
actionable: they name the file, line and column.
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from horus.configuration.schema import ConfigError, ConfigSyntaxError


def load_toml_file(path: str | Path) -> dict[str, Any]:
    """Parse a TOML profile from disk. Raises :class:`ConfigSyntaxError` on malformed input."""
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as exc:
        raise ConfigError(f"cannot read configuration file {p}: {exc}") from exc
    return parse_toml_bytes(data, source=str(p))


def parse_toml_bytes(data: bytes, source: str = "<bytes>") -> dict[str, Any]:
    try:
        raw = tomllib.loads(data.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ConfigSyntaxError(f"{source}: profile must be UTF-8: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        # Python 3.12 already includes the line/column in the exception text.
        raise ConfigSyntaxError(f"{source}: malformed TOML: {exc}") from exc
    except (RecursionError, ValueError, OverflowError) as exc:
        # CPython can raise these directly for deep arrays or oversized numbers.
        raise ConfigSyntaxError(f"{source}: TOML nesting or numeric limit exceeded") from exc
    if not isinstance(raw, dict):
        raise ConfigSyntaxError(f"{source}: profile root must be a TOML table")
    return raw
