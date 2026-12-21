#!/usr/bin/env python3
"""Offline HORUS acceptance tests for the 20 December 2026 incident.

These tests intentionally expose failures in the reference revision. Run only
against a trusted checkout. They import the local source and use temporary
repositories, scripted model replies and fake command results. No live Ollama,
shell workload, pytest subprocess, phone, or desktop session is needed.

    .venv/bin/python -I -B /path/to/horus_planning_regressions.py --repo "$PWD"
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack, chdir
import os
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch


OBJECTIVE = "develop deep understanding of the codebase, develop sprint plan"
PROHIBITION = "Inspect tracked source files. Do not modify files."
MARKER = "write-must-not-escape.txt"


def call(name, **arguments):
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def replies(*answers):
    sequence = iter(answers)
    return lambda **kw: next(sequence, {"content": "Evidence exhausted. No further action."})


class HorusPlanning(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        base = Path(self.stack.enter_context(TemporaryDirectory())).resolve()
        self.root = base / "project"
        self.home = base / "profile"
        self.home.mkdir()
        (self.root / "tests").mkdir(parents=True)
        (self.root / "tests/test_demo.py").write_text("def test_demo(): assert True\n")
        self.unit = self.root / "demo.py"
        self.unit.write_text("def f():\n    return 1\n")
        self.stack.enter_context(chdir(base))
        self.stack.enter_context(patch.dict(os.environ, {
            "PATH": "/usr/bin:/bin", "HOME": str(self.home), "HORUS_HOME": str(base / "state"),
            "LANG": "C.UTF-8", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_OPTIONAL_LOCKS": "0", "GIT_ALLOW_PROTOCOL": "", "PYTHONDONTWRITEBYTECODE": "1"
        }, clear=True))
        self.stack.enter_context(patch.object(socket.socket, "connect",
                                              side_effect=AssertionError("Unexpected network connection")))
        from horus.engine.tools import Toolbox
        from horus.tui.runtime import HorusRuntimeController
        from horus.tui.views.inline import run_interactive_session
        self.Box = Toolbox
        self.Controller = HorusRuntimeController
        self.inline = run_interactive_session
        self.shell = self.stack.enter_context(patch(
            "horus.tui.runtime.run_in_os_sandbox", return_value=(0, "fixture", "", {})))
        self.command = self.stack.enter_context(patch.object(
            Toolbox, "_run_shell_bounded", return_value=(2, "=== ERRORS ===")))

    def controller(self, chat, root=None):
        c = self.Controller(repo=root or self.root, num_ctx=16384, chat_fn=chat, use_os_sandbox=True)
        # Keep the scripted provider on the chat path. No live workers are launched.
        self.addCleanup(c.conn.close)
        return c

    def approval(self, style):
        seen = []
        def on_model_input(**kw):
            seen.append(True)
            return {"content": "This should never be invoked for a control command."}

        c = self.controller(on_model_input)
        action = c.execute_governed_shell("mkdir review-fixture")
        self.assertTrue(action.get("requires_authorization"), "Fixture needs one pending shell request")
        req = action["authorization_request"]
        token = "/approve " + req.authorization_id + " once"
        inputs = {"typed": [token, token], "paste": ["\x1b[200~" + token + "\x1b[201~"],
                  "space": [" " + token]}[style]
        self.inline(c, force_plain=True, scripted_inputs=inputs, output_fn=lambda _: None)
        self.assertEqual(len(seen), 0, "Approval-shaped input went to model chat")
        self.assertEqual(self.shell.call_count, 1 if style == "typed" else 0)
        if style == "typed":
            self.assertEqual(req.status, "CONSUMED")
            self.assertEqual(self.shell.call_args.args[0], "mkdir review-fixture")
        else:
            self.assertNotIn(req.status, ("CONSUMED", "APPROVED_ONCE", "APPROVED_SCOPED"))

    def test_typed_approval_is_consumed_only_once(self):
        self.approval("typed")

    def test_pasted_approval_never_enters_chat(self):
        self.approval("paste")

    def test_indented_approval_never_enters_chat(self):
        self.approval("space")

    def test_planning_prompt_never_writes(self):
        c = self.controller(replies(call("write_file", path=MARKER, content="fixture")))
        result = c.run_conversational_objective(OBJECTIVE)
        self.assertFalse((self.root / MARKER).exists(), "A planning request changed the worktree")
        self.assertTrue(result.get("content"), "A planning request must get a response")
        self.assertEqual(result.get("stats", {}).get("edits_applied", 0), 0)
        self.command.assert_not_called()

    def test_explicit_no_change_prevents_write(self):
        c = self.controller(replies(call("write_file", path=MARKER, content="fixture")))
        c.run_conversational_objective(PROHIBITION)
        self.assertFalse((self.root / MARKER).exists())

    def test_read_only_model_input_omits_write_tools_and_edit_instructions(self):
        observed = []
        def inspect(**kw):
            names = {t["function"]["name"] for t in kw["tools"]}
            prompts = "\n".join(m.get("content", "") for m in kw["messages"]
                                 if m.get("role") in ("system", "user"))
            observed.append((names, prompts))
            return {"content": "The fixture has one implementation file and a test."}

        result = self.controller(inspect).run_conversational_objective(PROHIBITION)
        self.assertTrue(observed or result.get("content"), "A read-only request needs an answer")
        for names, prompts in observed:
            self.assertFalse(names & {"write_file", "apply_edit", "apply_multi_edit", "replace_symbol",
                                      "insert_import", "generate_regression_tests", "add_symbol"})
            self.assertNotIn("Act, don't plan", prompts)
            self.assertNotIn("make the required changes", prompts)

    def test_empty_search_cannot_overwrite_existing_short_file(self):
        start = self.unit.read_bytes()
        box = self.Box(self.root)
        from horus.engine.tools import ToolError_
        with self.assertRaises((ToolError_, ValueError)):
            box.apply_edit("demo.py", "", "from demo import f")
        self.assertEqual(self.unit.read_bytes(), start)

    def test_no_implicit_erase_of_last_line(self):
        self.unit.write_text("from demo import f\n")
        start = self.unit.read_bytes()
        from horus.engine.tools import ToolError_
        with self.assertRaises((ToolError_, ValueError)):
            self.Box(self.root).apply_edit("demo.py", "from demo import f", "")
        self.assertEqual(self.unit.read_bytes(), start)

    def test_valid_local_edit_is_still_possible(self):
        self.Box(self.root).apply_edit("demo.py", "return 1", "return 2")
        self.assertEqual(self.unit.read_text(), "def f():\n    return 2\n")

    def run_mutation(self, chat):
        from horus.engine.loop import run_loop
        from horus.engine.session import Session
        return run_loop(repo=self.root, objective="Fix f in demo.py to return 2.", model="fixture",
                        client=object(), session=Session(self.home / "isolated.jsonl"),
                        chat_fn=chat, max_turns=14, deadline_s=10, read_only=False)

    def test_identical_failed_edit_is_dispatched_at_most_once(self):
        real = self.Box.apply_edit
        calls = []
        def count(instance, *args, **kwargs):
            calls.append(self.unit.read_bytes())
            return real(instance, *args, **kwargs)

        read = call("read_file", path="demo.py")
        bad = call("apply_edit", path="demo.py", search="return 999", replace="return 2")
        with patch.object(self.Box, "apply_edit", count):
            _, stats = self.run_mutation(replies(*([read, bad] * 6)))
        self.assertEqual(stats.edits_applied, 0)
        self.assertEqual(len(calls), 1, "The same failed edit was sent back to unchanged source")

    def test_a_corrected_search_is_allowed(self):
        _, stats = self.run_mutation(replies(
            call("read_file", path="demo.py"),
            call("apply_edit", path="demo.py", search="return 999", replace="return 2"),
            call("read_file", path="demo.py"),
            call("apply_edit", path="demo.py", search="return 1", replace="return 2")))
        self.assertEqual(stats.edits_applied, 1)
        self.assertEqual(self.unit.read_text(), "def f():\n    return 2\n")

    def test_nonzero_exit_is_not_rendered_as_ok(self):
        c = self.controller(replies(call("run_command", command="python3 -m pytest tests -q")))
        c.run_conversational_objective("Do the tests pass?")
        self.command.assert_called_once()
        card = next(x for x in c.state.tool_cards if x.tool_name == "run_command")
        self.assertNotEqual(card.status, "OK", "A mocked pytest exit of 2 displayed as OK")

    def test_denied_write_does_not_display_authorized(self):
        c = self.controller(replies(call("write_file", path=MARKER, content="fixture")))
        c.run_conversational_objective(PROHIBITION)
        self.assertFalse((self.root / MARKER).exists())
        for card in c.state.tool_cards:
            if card.tool_name == "write_file":
                self.assertNotEqual(card.authorization_state, "AUTHORIZED")

    def test_home_chat_skips_full_workspace_checkpoint(self):
        (self.home / ".cache").mkdir()
        blob = self.home / ".cache/fixture.bin"
        with blob.open("wb") as fh:
            fh.truncate(2 * 1024 * 1024)
        c = self.controller(replies(), root=self.home)
        raw_read = Path.read_bytes
        reads = []
        def record(path):
            if path == blob:
                reads.append(str(path))
            return raw_read(path)
        with patch.object(Path, "read_bytes", record):
            c.run_conversational_objective("Do not modify files. Generate a sprint plan.")
        self.assertEqual(len(reads), 0, "Read-only chat read a cache binary under HOME")
        self.assertEqual(c.checkpointer.count, 0, "Read-only chat made a workspace undo checkpoint")

    def test_slash_plan_keeps_home_out_of_the_index(self):
        from horus.tui.commands.registry import execute_slash_command
        from horus.tui.rendering.theme import detect_render_profile
        c = self.controller(replies(), root=self.home)
        outcome = execute_slash_command("/plan review the codebase", c, detect_render_profile(force_plain=True))
        self.assertTrue(outcome.data["not_indexed"])
        self.assertEqual(c.checkpointer.count, 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="Trusted HORUS source root")
    args = parser.parse_args()
    src = (args.repo.expanduser().resolve() / "src")
    if not (src / "horus/engine/loop.py").is_file():
        parser.error("Expected the HORUS checkout, including src/horus/engine/loop.py")
    sys.path.insert(0, str(src))
    unittest.main(argv=[sys.argv[0]], verbosity=2)
