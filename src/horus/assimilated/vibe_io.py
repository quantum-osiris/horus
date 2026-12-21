# Copyright 2025-2026 Mistral AI
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Safe encoding-preserving file I/O, streaming bounded reads, and fsync atomic writes.

Directly adapted from ``mistralai/mistral-vibe`` ``v3.2.3`` (commit
``35af0100f57d``, ``Apache-2.0``), ``vibe/utils/io.py``.
Modifications for HORUS:
- Replaced async ``anyio`` wrappers with synchronous stdlib paths so
  ``horus`` keeps a zero-dependency Python >=3.12 stdlib core.
- Made ``charset_normalizer`` optional.
- Added ``atomic_replace_bytes`` helper and ``.horus-<hex>.tmp`` short
  temp-file naming (avoiding 255-byte ``NAME_MAX`` ``ENAMETOOLONG``).
"""

from __future__ import annotations

from collections.abc import Iterator
import contextlib
import locale
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
from typing import NamedTuple

_GROUP_OTHER = 0o077
_PRIVATE_DIRECTORY_MODE = 0o700

ATOMIC_WRITE_TEMP = re.compile(r"\.horus-[0-9a-f]{16}\.tmp")


def ensure_private_dir(directory: Path) -> None:
    """Create ``directory`` owner-only (0o700) and strip group/other bits on POSIX."""
    directory.mkdir(mode=_PRIVATE_DIRECTORY_MODE, parents=True, exist_ok=True)
    if os.name == "nt":
        return
    mode = stat.S_IMODE(os.lstat(directory).st_mode)
    if mode & _GROUP_OTHER:
        os.chmod(directory, mode & ~_GROUP_OTHER)


class ReadSafeResult(NamedTuple):
    """Decoded text, encoding used, and detected line-ending style."""

    text: str
    encoding: str
    newline: str = os.linesep


class FileStat(NamedTuple):
    dev: int
    ino: int
    mode: int
    mtime_ns: int
    size: int


FileSignature = FileStat | None


class BoundedReadResult(NamedTuple):
    """A bounded slice of a file's lines plus truncation metadata."""

    lines: list[str]
    total_lines: int | None
    was_truncated: bool


def _detect_newline(text: str) -> str:
    crlf = text.count("\r\n")
    lf = text.count("\n") - crlf
    cr = text.count("\r") - crlf
    counts = {"\r\n": crlf, "\n": lf, "\r": cr}
    best = max(counts, key=lambda nl: counts[nl])
    return best if counts[best] > 0 else os.linesep


def _encodings_from_bom(raw: bytes) -> str | None:
    if raw.startswith(b"\xef\xbb\xbf"):
        return "utf-8-sig"
    if raw.startswith((b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff")):
        return "utf-32"
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return "utf-16"
    return None


def decode_bom_or_utf8(raw: bytes) -> str:
    """Decode UTF-8 text, accepting a UTF-8, UTF-16 or UTF-32 byte-order mark."""
    return raw.decode(_encodings_from_bom(raw) or "utf-8")


def _encoding_from_best_match(raw: bytes) -> str | None:
    try:
        from charset_normalizer import from_bytes  # type: ignore[import-not-found]
    except ImportError:
        return None
    if not (match := from_bytes(raw).best()):
        return None
    return match.encoding


def _get_candidate_encodings(
    raw: bytes, preferred_encoding: str | None = None
) -> Iterator[str]:
    seen: set[str] = set()

    def _emit(encoding: str | None) -> Iterator[str]:
        if encoding and (key := encoding.lower()) not in seen:
            seen.add(key)
            yield encoding

    yield from _emit(_encodings_from_bom(raw))
    yield from _emit("utf-8")
    yield from _emit(preferred_encoding)
    yield from _emit(locale.getpreferredencoding(False))
    yield from _emit(_encoding_from_best_match(raw))


def normalize_newlines(text: str) -> tuple[str, str]:
    """Return ``text`` with ``\\n`` newlines and the detected original style."""
    if "\r" not in text:
        newline = "\n" if "\n" in text else os.linesep
        return text, newline
    newline = _detect_newline(text)
    return text.replace("\r\n", "\n").replace("\r", "\n"), newline


def normalize_edit_strings(old: str, new: str) -> tuple[str, str]:
    """Return an edit's old and new text with ``\\n`` line endings."""
    old_ends_with_cr = old.endswith("\r")
    old = normalize_newlines(old)[0]
    if not old.endswith("\n"):
        new = new.removesuffix("\r")
    new = normalize_newlines(new)[0]
    if old_ends_with_cr and not new.endswith("\n"):
        new += "\n"
    return old, new


def _decode(
    raw: bytes, *, raise_on_error: bool, preferred: str | None
) -> tuple[str, str]:
    for encoding in _get_candidate_encodings(raw, preferred):
        try:
            return raw.decode(encoding), encoding
        except (LookupError, UnicodeDecodeError, ValueError):
            pass
    errors = "strict" if raise_on_error else "replace"
    return raw.decode("utf-8", errors=errors), "utf-8"


def decode_safe(raw: bytes, *, raise_on_error: bool = False) -> ReadSafeResult:
    """Decode raw bytes preserving BOM/charset metadata and normalizing newlines."""
    text, encoding = _decode(raw, raise_on_error=raise_on_error, preferred=None)
    text, newline = normalize_newlines(text)
    return ReadSafeResult(text, encoding, newline)


def _translate_newlines(text: str, newline: str) -> str:
    if newline in {"", "\n"}:
        return text
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    return normalized.replace("\n", newline)


def encode_safe(text: str, *, encoding: str = "utf-8", newline: str = "\n") -> bytes:
    """Translate ``\\n`` to ``newline`` and encode with ``encoding`` (UTF-8 fallback)."""
    body = _translate_newlines(text, newline)
    try:
        return body.encode(encoding)
    except (LookupError, UnicodeError):
        return body.encode("utf-8")


def file_signature(path: Path) -> FileSignature:
    """Return stat signature to detect external modifications or renames."""
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return FileStat(st.st_dev, st.st_ino, st.st_mode, st.st_mtime_ns, st.st_size)


def read_safe(path: Path, *, raise_on_error: bool = False) -> ReadSafeResult:
    """Read ``path`` and decode with :func:`decode_safe`."""
    return decode_safe(Path(path).read_bytes(), raise_on_error=raise_on_error)


def split_lines_verbatim(text: str) -> list[str]:
    """Split ``text`` on ``\\n`` only, keeping any ``\\r`` inside its line."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def read_lines_safe(
    path: Path,
    *,
    start_line: int = 1,
    limit: int = 400,
    max_bytes: int = 262_144,
    keep_carriage_returns: bool = False,
) -> BoundedReadResult:
    """Read up to ``limit`` lines from ``start_line`` (1-indexed) bounded by bytes."""
    raw_lines: list[bytes] = []
    bytes_read = 0
    line_number = 0
    was_truncated = True

    if max_bytes < 0:
        raise ValueError("max_bytes must be non-negative")
    with Path(path).open("rb") as f:
        while True:
            # readline(size) is essential: an unbounded call allocates the whole
            # logical line before the caller can enforce max_bytes.
            raw_line = f.readline(max_bytes + 1)
            if not raw_line:
                was_truncated = False
                break
            line_number += 1
            if line_number < start_line:
                # Discard a long skipped line in bounded chunks without counting
                # each chunk as another logical line.
                while raw_line and not raw_line.endswith(b"\n"):
                    raw_line = f.readline(max_bytes + 1)
                continue
            if len(raw_lines) >= limit:
                break
            if bytes_read + len(raw_line) > max_bytes:
                remaining = max_bytes - bytes_read
                if remaining > 0:
                    raw_lines.append(raw_line[:remaining])
                break
            raw_lines.append(raw_line)
            bytes_read += len(raw_line)

    total_lines = None if was_truncated else line_number
    raw = b"".join(raw_lines)
    if keep_carriage_returns:
        text, _encoding = _decode(raw, raise_on_error=False, preferred=None)
        lines = split_lines_verbatim(text)
    else:
        lines = decode_safe(raw).text.splitlines()
    return BoundedReadResult(lines, total_lines, was_truncated)


def _temp_path(path: Path) -> Path:
    # Short name: a 255-byte target name would overflow a name derived from it.
    return path.parent / f".horus-{secrets.token_hex(8)}.tmp"


def _discard(tmp: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        tmp.unlink()


def _write_temp(tmp: Path, data: bytes, *, mode: int | None = None) -> None:
    opener = None if mode is None else (lambda p, flags: os.open(p, flags, mode))
    try:
        with open(tmp, "xb", opener=opener) as handle:
            if mode is not None and hasattr(os, "fchmod"):
                os.fchmod(handle.fileno(), mode)
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        _discard(tmp)
        raise


def _commit_temp(tmp: Path, path: Path, *, mode: int | None = None) -> None:
    try:
        if mode is None:
            with contextlib.suppress(FileNotFoundError):
                shutil.copymode(path, tmp)
        os.replace(tmp, path)
    except BaseException:
        _discard(tmp)
        raise


def atomic_replace_bytes(path: Path, data: bytes, *, mode: int | None = None) -> None:
    """Atomically write binary ``data`` to ``path`` via exclusive temp + fsync + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = _temp_path(target)
    _write_temp(tmp, data, mode=mode)
    _commit_temp(tmp, target, mode=mode)


def atomic_replace(
    path: Path,
    content: str,
    *,
    encoding: str = "utf-8",
    newline: str | None = "\n",
    mode: int | None = None,
) -> None:
    """Atomically write ``content`` via exclusive temp + fsync + ``os.replace``."""
    effective_nl = os.linesep if newline is None else newline
    data = encode_safe(content, encoding=encoding, newline=effective_nl)
    atomic_replace_bytes(path, data, mode=mode)
