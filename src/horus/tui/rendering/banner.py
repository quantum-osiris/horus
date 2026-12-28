# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Plain, printable Eye of Horus and wordmark shared by both consoles."""

_EYE = (
    "    ______________",
    " .-'   ___    _.-'",
    "<.____( @ )_.'",
    r"     \ `---' / .-.",
    r"      \ |  | (._)",
    r"       \|   `--'",
)
_LETTERS = (
    " _   _    ___    ____   _   _   ____",
    r"| | | |  / _ \  |  _ \ | | | | / ___|",
    "| |_| | | | | | | |_) || | | | \\___ \\",
    r"|  _  | | |_| | |  _ < | |_| |  ___) |",
    r"|_| |_|  \___/  |_| \_\ \___/  |____/",
)
_EYE_COLUMNS = max(map(len, _EYE)) + 3
_LETTER_COLUMNS = max(map(len, _LETTERS))


def horus_banner(width: int = 72) -> str:
    """Drop the eye, then the large lettering, before splitting any lines."""
    if width >= _EYE_COLUMNS + _LETTER_COLUMNS:
        return "\n".join(f"{eye:<{_EYE_COLUMNS}}{letter}" for eye, letter in zip(_EYE, _LETTERS)) + "\n" + _EYE[-1]
    if width >= _LETTER_COLUMNS:
        return "\n".join(_LETTERS)
    return "<( @ )>  HORUS" if width >= 14 else "HORUS"[:max(0, width)]
