"""The card: what a job will change and run. It is the whole permission."""

from __future__ import annotations

import shlex
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from horus.security import is_forbidden_secret_name


class CardError(ValueError):
    pass


def safe_relpath(root: Path, raw: Any) -> str:
    """`raw` as a path inside `root` that is no secret, no `.git` and reached through no symlink."""
    if not isinstance(raw, str) or not raw.strip() or "\0" in raw:
        raise CardError(f"not a file path: {raw!r}")
    path = PurePosixPath(raw.strip())
    if path.is_absolute() or ".." in path.parts or not path.parts:
        raise CardError(f"path must stay inside the project: {raw!r}")
    if any(part == ".git" or is_forbidden_secret_name(part) for part in path.parts):
        raise CardError(f"secret or version-control path: {raw!r}")
    full = root.resolve() / path
    if full.resolve() != full or full.is_dir():
        raise CardError(f"path is a directory or goes through a symlink: {raw!r}")
    return str(path)


@dataclass(frozen=True)
class Card:
    job: str
    change: tuple[str, ...]
    run: tuple[str, ...]
    check: str

    @classmethod
    def parse(cls, data: Any, root: Path) -> "Card":
        if not isinstance(data, dict):
            raise CardError("the card must be a JSON object")
        unknown = set(data) - {"job", "change", "run", "check", "network"}
        if unknown:
            raise CardError(f"unknown card fields: {sorted(unknown)}")
        if data.get("network", "none") != "none":
            raise CardError("jobs have no network access")
        job, change, run, check = (data.get(k) for k in ("job", "change", "run", "check"))
        if not isinstance(job, str) or not job.strip():
            raise CardError("'job' must say what will be done")
        if not isinstance(change, list) or not isinstance(run, list):
            raise CardError("'change' and 'run' must be lists")
        for command in run:
            try:
                ok = isinstance(command, str) and command.isprintable() and shlex.split(command)
            except ValueError:
                ok = False
            if not ok:
                raise CardError(f"not a command: {command!r}")
        if check not in run:
            raise CardError("'check' must be one of the 'run' commands")
        if not job.isprintable():
            raise CardError("'job' must be one line of plain text")
        files = tuple(dict.fromkeys(safe_relpath(root, p) for p in change))
        if not all(p.isprintable() for p in files):
            raise CardError("file names must be plain text")
        return cls(job.strip(), files, tuple(run), check)

    def to_dict(self) -> dict[str, Any]:
        return {"job": self.job, "change": list(self.change), "run": list(self.run), "check": self.check}

    def render(self) -> str:
        return "\n".join(
            [
                f"Job:         {self.job}",
                f"Will change: {', '.join(self.change) or 'nothing'}",
                "Will run:    " + ("\n             ".join(self.run)),
                f"Done when:   `{self.check}` passes",
                "Also:        reads project files (not secrets). No network. Nothing else.",
            ]
        )
