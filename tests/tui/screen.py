# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Runs the real `horus` in a pseudo-terminal and models what ends up on the screen."""

from __future__ import annotations

import codecs
import fcntl
import json
import os
import pty
import re
import select
import signal
import struct
import subprocess
import sys
import termios
import threading
import time
import unicodedata
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

SRC = Path(__file__).resolve().parents[2] / "src"
WIDE_TAIL = "\0"  # second cell of a wide character


class Screen:
    """The part of a VT100 that HORUS uses."""

    def __init__(self, cols: int, rows: int) -> None:
        self.cols, self.rows = cols, rows
        self.x = self.y = 0
        self.grid = [[""] * cols for _ in range(rows)]
        self.history: list[str] = []
        self._wrap = False
        self._rest = ""

    def _line_feed(self) -> None:
        if self.y == self.rows - 1:
            self.history.append(self._row(self.grid.pop(0)))
            self.grid.append([""] * self.cols)
        else:
            self.y += 1

    @staticmethod
    def _row(cells: list[str]) -> str:
        return "".join("" if c == WIDE_TAIL else c or " " for c in cells).rstrip()

    def text(self) -> str:
        return "\n".join(self._row(r) for r in self.grid).rstrip()

    def everything(self) -> str:
        return "\n".join([*self.history, self.text()])

    def line(self) -> str:
        return self._row(self.grid[self.y])

    def _csi(self, args: str, final: str) -> None:
        nums = [int(v or 0) for v in args.split(";")]
        n = max(1, nums[0])
        if final == "A":
            self.y = max(0, self.y - n)
        elif final == "B":
            self.y = min(self.rows - 1, self.y + n)
        elif final == "C":
            self.x = min(self.cols - 1, self.x + n)
        elif final == "D":
            self.x = max(0, self.x - n)
        elif final == "H":
            self.y, self.x = 0, 0
        elif final == "K" and nums[0] == 2:
            self.grid[self.y] = [""] * self.cols
        elif final == "J" and nums[0] == 2:
            self.grid = [[""] * self.cols for _ in range(self.rows)]
        elif final == "J":
            self.grid[self.y][self.x :] = [""] * (self.cols - self.x)
            for row in range(self.y + 1, self.rows):
                self.grid[row] = [""] * self.cols
        elif final != "m":
            raise AssertionError(f"the screen model does not know CSI {args}{final}")

    def feed(self, text: str) -> None:
        text, self._rest = self._rest + text, ""
        i = 0
        while i < len(text):
            ch = text[i]
            if ch == "\x1b":
                m = re.compile(r"\x1b\[([<>?]?)([0-9;]*)([@-~])").match(text, i)
                if m is None:
                    self._rest = text[i:]
                    return
                if not m.group(1):
                    self._csi(m.group(2), m.group(3))
                    self._wrap = False
                i = m.end()
                continue
            i += 1
            if ch == "\r":
                self.x, self._wrap = 0, False
            elif ch == "\n":
                self._line_feed()
                self._wrap = False
            elif ch >= " ":
                self._put(ch)

    def _put(self, ch: str) -> None:
        if unicodedata.combining(ch) or ch in "‍️":
            self.grid[self.y][max(0, self.x - 1)] += ch
            return
        width = 2 if unicodedata.east_asian_width(ch) in "WF" else 1
        if self._wrap or self.x + width > self.cols:
            self.x = 0
            self._line_feed()
        self.grid[self.y][self.x] = ch
        if width == 2:
            self.grid[self.y][self.x + 1] = WIDE_TAIL
        self.x += width
        self._wrap = self.x >= self.cols
        self.x = min(self.x, self.cols - 1)

    def resize(self, cols: int) -> None:
        """Fold rows that no longer fit, as terminals do."""
        rows: list[list[str]] = []
        for n, row in enumerate(self.grid):
            used = len(row)
            while used and not row[used - 1]:
                used -= 1
            used = max(used, self.x + 1 if n == self.y else 1)
            if n == self.y:
                cursor = (len(rows) + self.x // cols, self.x % cols)
            rows += [(row[k : k + cols] + [""] * cols)[:cols] for k in range(0, used, cols)]
        while len(rows) > self.rows and not any(rows[-1]) and len(rows) - 1 > cursor[0]:
            rows.pop()
        extra = max(0, len(rows) - self.rows)
        self.history += [self._row(r) for r in rows[:extra]]
        self.grid = rows[extra:] + [[""] * cols for _ in range(self.rows - len(rows))]
        self.cols, self.y, self.x = cols, cursor[0] - extra, cursor[1]


class FullScreen(Screen):
    """An xterm as the workspace uses it: absolute positions on the alternate buffer, nothing scrolled away."""

    _SEQUENCE = re.compile(r"\x1b(?:\[([<>=?]?)([0-9;:]*)[ -/]*([@-~])|\][^\x07\x1b]*(?:\x07|\x1b\\)|P[^\x1b]*\x1b\\|[ -/]*[0-~])")

    def __init__(self, cols: int, rows: int) -> None:
        super().__init__(cols, rows)
        self.alternate = False
        self.modes: set[str] = set()
        self.colours: set[str] = set()  # SGR parameters that choose a colour

    def feed(self, text: str) -> None:
        text, self._rest = self._rest + text, ""
        i = 0
        while i < len(text):
            if text[i] == "\x1b":
                m = self._SEQUENCE.match(text, i)
                if m is None or text[i : i + 2] in ("\x1b[", "\x1b]", "\x1bP") and m.group(0) == text[i : i + 2]:
                    self._rest = text[i:]
                    return
                self._sequence(m.group(1), m.group(2) or "", m.group(3) or "")
                i = m.end()
                continue
            super().feed(text[i])
            i += 1

    def _sequence(self, private: str, args: str, final: str) -> None:
        if private == "?" and final in "hl":
            for mode in args.split(";"):
                (self.modes.add if final == "h" else self.modes.discard)(mode)
            if "1049" in args.split(";"):
                self.alternate = final == "h"
                self.grid = [[""] * self.cols for _ in range(self.rows)]
        elif private or not final:
            return
        elif final in "Hf":
            row, _, col = args.partition(";")
            self.y, self.x = min(self.rows, int(row or 1)) - 1, min(self.cols, int(col or 1)) - 1
            self._wrap = False
        elif final == "m":
            self.colours |= {a for a in re.findall(r"(?:^|;)([34]8;[25](?:;\d+)+|[349]\d|10\d)(?=;|$)", args) if a not in ("39", "49")}
        elif final in "ABCDJK":
            self._csi(args, final)

    def resize(self, cols: int, rows: int | None = None) -> None:
        """The program draws everything again."""
        self.cols, self.rows = cols, rows or self.rows
        self.grid = [[""] * self.cols for _ in range(self.rows)]
        self.x = self.y = 0


class Console:
    """One running `horus` with a keyboard and a screen: the inline console, or with `full` what a terminal gets by default."""

    def __init__(self, repo: Path | None, home: Path, *args: str, ollama: str = "http://127.0.0.1:9", cols: int = 70, rows: int = 24,
                 full: bool = False, extra_env: dict[str, str] | None = None) -> None:
        self.screen: Screen = (FullScreen if full else Screen)(cols, rows)
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.fd, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "HORUS_HOME": str(home / "horus"),
            "PYTHONPATH": str(SRC),
            "TERM": "xterm-256color",
            "LANG": "C.UTF-8",
            "HORUS_OLLAMA_HOST": ollama,
            **(extra_env or {}),
        }
        self.proc = subprocess.Popen(
            [sys.executable, "-m", "horus", *(["--repo", str(repo)] if repo else []), "--no-os-sandbox", *([] if full else ["--inline"]), *args],
            stdin=slave, stdout=slave, stderr=slave, env=env, start_new_session=True,
            preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),  # so that Ctrl+C reaches it
        )  # fmt: skip
        os.close(slave)

    def __enter__(self) -> Console:
        return self

    def __exit__(self, *_exc: Any) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)
        os.close(self.fd)

    def read(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while (left := end - time.monotonic()) > 0:
            if select.select([self.fd], [], [], min(left, 0.05))[0]:
                try:
                    data = os.read(self.fd, 65536)
                except OSError:
                    return
                self.screen.feed(self._decoder.decode(data))

    def wait(self, what: Any, seconds: float = 20.0) -> None:
        """Until the text is on the screen or in the scrollback, or the function says yes."""
        found = what if callable(what) else lambda: what in self.screen.everything()
        end = time.monotonic() + seconds
        while not found():
            assert time.monotonic() < end, f"never saw {what!r} in:\n{self.screen.everything()}"
            self.read(0.1)

    def keys(self, data: str | bytes) -> None:
        os.write(self.fd, data.encode() if isinstance(data, str) else data)

    def type(self, data: str | bytes, line: str) -> None:
        """Press keys, then wait until the cursor's row shows `line`."""
        self.keys(data)
        self.wait(lambda: self.screen.line() == line)

    def resize(self, cols: int, rows: int | None = None) -> None:
        if isinstance(self.screen, FullScreen):
            self.screen.resize(cols, rows)
        else:
            self.screen.resize(cols)
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("HHHH", self.screen.rows, cols, 0, 0))
        os.killpg(self.proc.pid, signal.SIGWINCH)


class FakeOllama(ThreadingHTTPServer):
    """Answers each chat with the next reply: pieces of text, numbers of seconds to wait, tool calls, or a status."""

    daemon_threads = True

    def __init__(self, *replies: Any) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.tags = ["alpha:1", "beta:1"]
        if replies:  # scripted chat also needs the console default installed
            self.tags.extend(["agy-bonsai-2-27b:4k", "qwen25c-7b-16k:latest"])
        self.replies = list(replies)
        self.chats: list[dict[str, Any]] = []
        self.url = f"http://127.0.0.1:{self.server_port}"
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _Handler(BaseHTTPRequestHandler):
    server: FakeOllama

    def log_message(self, *_args: Any) -> None:
        pass

    def _json(self, status: int, body: Any) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:  # noqa: N802
        # Installed models and GPU residents are different inventories.
        names = [] if self.path == "/api/ps" else self.server.tags
        self._json(200, {"version": "0", "models": [{"name": n, "model": n, "digest": "a" * 64} for n in names]})

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path != "/api/chat":
            return self._json(200, {"models": []})
        if body.get("messages") == []:
            return self._json(200, {"model": body.get("model", "m"), "message": {"role": "assistant", "content": ""}, "done": True})
        self.server.chats.append(body)
        reply = self.server.replies.pop(0) if self.server.replies else ["ok"]
        if isinstance(reply, int):
            return self._json(reply, {"error": "scripted failure"})
        if body.get("stream") is False:  # like Ollama: one aggregated message
            text, calls = "", []
            for part in reply:
                if isinstance(part, (int, float)):
                    time.sleep(part)
                elif isinstance(part, str):
                    text += part
                else:
                    calls.append({"function": part})
            msg = {"role": "assistant", "content": text, **({"tool_calls": calls} if calls else {})}
            return self._json(200, {"model": "m", "message": msg, "done": True, "prompt_eval_count": 5, "eval_count": 2})
        self.send_response(200)
        self.end_headers()
        try:
            for part in reply:
                if isinstance(part, (int, float)):
                    time.sleep(part)
                    continue
                message = {"role": "assistant", "content": part} if isinstance(part, str) else {"role": "assistant", "content": "", **(
                    part if "thinking" in part else {"tool_calls": [{"function": part}]})}  # fmt: skip
                self._line({"message": message, "done": False})
            self._line({"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 5, "eval_count": 2})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _line(self, obj: Any) -> None:
        self.wfile.write(json.dumps({"model": "m", **obj}).encode() + b"\n")
        self.wfile.flush()
