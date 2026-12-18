# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2025 opencode (MIT; some matching cases, see below)
"""Edits change the block they name, or nothing.

The fixture is the shape of the recorded Antigravity S10.1 failure: asked to fix `res_unk`, the model
edited the near-identical `res_dup` block beside it and left `},,` behind. Every route that writes
model output to disk is driven with the same near-misses.

The matching cases for typographic quotes, trailing whitespace, CRLF and mixed line endings follow
opencode's packages/core/test/tool-edit.test.ts (MIT, commit 99632c6fec34).
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any, Callable

import pytest

import horus.engine.transaction as transaction
from horus.engine.edits import AmbiguousEditError, apply_edit_to_content, build_edit_miss_hint
from horus.engine.loop import run_loop
from horus.engine.s9_native import _apply_candidate_response
from horus.engine.session import Session
from horus.engine.structured_tools import recover_incomplete_transactions, register_structured_tools
from horus.engine.tools import ToolError_, Toolbox
from horus.engine.transaction import EditTransaction, TransactionError
from horus.quality.pqe import apply_pqe_mutations

ROW = '            {"id": "%s", "met": True, "evidence": "%s"},\n'
DUP = (
    "    res_dup = audit(\n        [\n"
    + ROW % ("R1", "src.py:1") + ROW % ("R1", "src.py:1") + ROW % ("R2", "src.py:2")
    + '        ],\n        reqs,\n    )\n    assert not res_dup["valid"]\n'
)
UNK_ROWS = ROW % ("R1", "src.py:1") + ROW % ("R2", "src.py:2") + ROW % ("R99", "hallucinated")
UNK = "    res_unk = audit(\n        [\n" + UNK_ROWS + '        ],\n        reqs,\n    )\n    assert not res_unk["valid"]\n'
SOURCE = "def check(audit, reqs):\n" + DUP + "\n" + UNK
NEW_ROWS = "".join('            {"requirement_id": "%s", "met": True},\n' % r for r in ("R1", "R2", "R99"))
FIXED = SOURCE.replace(UNK, UNK.replace(UNK_ROWS, NEW_ROWS))

# What a model sends when it remembers the block almost right. Each is closer to `res_dup`
# than to `res_unk` by edit distance, which is how the wrong block used to be picked.
NEAR_MISSES = {
    "evidence misremembered": UNK_ROWS.replace("hallucinated", "src.py:99"),
    "R99 read as R9": UNK_ROWS.replace('"R99"', '"R9"').replace("hallucinated", "src.py:2"),
}
AMBIGUOUS = {
    "shared rows": ROW % ("R1", "src.py:1") + ROW % ("R2", "src.py:2"),
    "shared row without its indent": (ROW % ("R2", "src.py:2")).strip(),
}


def _block(path: str, search: str, replace: str) -> str:
    return f"File: {path}\n<<<<<<< SEARCH\n{search.rstrip(chr(10))}\n=======\n{replace.rstrip(chr(10))}\n>>>>>>> REPLACE\n"


def _via_tool(repo: Path, search: str, replace: str) -> bool:
    try:
        Toolbox(repo, use_os_sandbox=False).apply_edit("mod.py", search, replace)
    except ToolError_:
        return False
    return True


def _via_multi_edit(repo: Path, search: str, replace: str) -> bool:
    box = Toolbox(repo, use_os_sandbox=False)
    register_structured_tools(box)
    try:
        box.dispatch("apply_multi_edit", {"edits": [{"path": "mod.py", "search": search, "replace": replace}]})
    except ToolError_:
        return False
    return True


def _via_pqe(repo: Path, search: str, replace: str) -> bool:
    applied, errors = apply_pqe_mutations(
        repo, _block("mod.py", search, replace), protected_tests=(), allowed_write_paths=None
    )
    assert bool(applied) != bool(errors)
    return bool(applied)


def _via_native(repo: Path, search: str, replace: str) -> bool:
    applied, errors = _apply_candidate_response(
        repo, _block("mod.py", search, replace), protected_tests=(), allow_new_tests=False, permitted_files=None
    )
    assert bool(applied) != bool(errors)
    return bool(applied)


def _run(repo: Path, *replies: str) -> tuple[list[dict[str, Any]], Any]:
    turns = iter(replies)
    return run_loop(
        repo=repo, objective="Fix res_unk in mod.py.", model="fixture", use_os_sandbox=False,
        session=Session(repo.parent / "session.jsonl", task="t", model="fixture"),
        chat_fn=lambda **_: {"content": next(turns, "Done."), "tool_calls": []}, max_turns=len(replies) + 1,
    )


def _via_reply(repo: Path, search: str, replace: str) -> bool:
    _, stats = _run(repo, _block("mod.py", search, replace))
    return stats.edits_applied == 1


ROUTES: dict[str, Callable[[Path, str, str], bool]] = {
    "apply_edit tool": _via_tool,
    "apply_multi_edit tool": _via_multi_edit,
    "horus run --procedure": _via_pqe,
    "native candidate": _via_native,
    "edit written in a reply": _via_reply,
}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "mod.py").write_text(SOURCE, encoding="utf-8")
    return ws


@pytest.mark.parametrize("route", ROUTES.values(), ids=ROUTES)
@pytest.mark.parametrize("search", [*NEAR_MISSES.values(), *AMBIGUOUS.values()], ids=[*NEAR_MISSES, *AMBIGUOUS])
def test_uncertain_target_changes_nothing(repo: Path, route: Callable[..., bool], search: str) -> None:
    assert route(repo, search, NEW_ROWS) is False
    assert (repo / "mod.py").read_text(encoding="utf-8") == SOURCE


@pytest.mark.parametrize("route", ROUTES.values(), ids=ROUTES)
def test_exact_target_changes_only_the_intended_block(repo: Path, route: Callable[..., bool]) -> None:
    assert route(repo, UNK_ROWS, NEW_ROWS) is True
    after = (repo / "mod.py").read_text(encoding="utf-8")
    assert after == FIXED
    assert DUP in after and NEW_ROWS in after
    ast.parse(after)


def test_recorded_double_comma_is_refused(repo: Path) -> None:
    row = (ROW % ("R99", "hallucinated")).rstrip("\n")
    with pytest.raises(ToolError_, match="SyntaxError"):
        Toolbox(repo, use_os_sandbox=False).apply_edit("mod.py", row, '            {"requirement_id": "R99"},,')
    assert (repo / "mod.py").read_text(encoding="utf-8") == SOURCE


def test_errors_name_every_candidate() -> None:
    with pytest.raises(AmbiguousEditError) as exc:
        apply_edit_to_content(SOURCE, AMBIGUOUS["shared rows"], NEW_ROWS)
    assert "res_dup = audit(" in str(exc.value) and "res_unk = audit(" in str(exc.value)
    hint = build_edit_miss_hint(SOURCE, NEAR_MISSES["evidence misremembered"])
    assert "res_dup = audit(" in hint and "res_unk = audit(" in hint


@pytest.mark.parametrize(
    ("content", "search", "replace", "expected"),
    [
        ("def f():\n    return 1\n", "return 1", "x = 1\nreturn x", "def f():\n    x = 1\n    return x\n"),
        ("a = 1\nb = 2\n", "a = 1", "", "b = 2\n"),
        ("if x:\n    a()\n    b()\n", "a()", "", "if x:\n    b()\n"),
        ("a = 1\nb = 2", "b = 2", "b = 3", "a = 1\nb = 3"),
        ("x = 10\nx = 1\n", "x = 1", "x = 2", "x = 10\nx = 2\n"),
        ("s = “hi”\nt = 1\n", 's = "hi"', 's = "yo"', 's = "yo"\nt = 1\n'),
        ("a = 1   \nb = 2\nc = 3  \n", "a = 1\nb = 2", "a = 9\nb = 2", "a = 9\nb = 2\nc = 3  \n"),
        ("a\x0cb = 1\nc = 2\n", "c = 2", "c = 3", "a\x0cb = 1\nc = 3\n"),
        ("def f():\n    a\n    b\n    c\n", "def f():\n...\n    c", "def f():\n...\n    d", "def f():\n    a\n    b\n    d\n"),
    ],
    ids=["indent", "delete line", "delete indented", "no final newline", "not inside 10", "quotes", "trailing space",
         "form feed", "elision"],
)
def test_tolerant_matching_stays_precise(content: str, search: str, replace: str, expected: str) -> None:
    assert apply_edit_to_content(content, search, replace) == expected


def test_indent_tolerant_match_must_be_unique() -> None:
    twice = "def f():\n    go()\n    stop()\n\ndef g():\n        go()\n        stop()\n"
    with pytest.raises(AmbiguousEditError):
        apply_edit_to_content(twice, "  go()\n  stop()", "  go()\n  wait()")


def test_untouched_bytes_survive_crlf_mixed_endings_and_bom(tmp_path: Path) -> None:
    before = b"\xef\xbb\xbfa = 1\r\nb = 2\nc = 3\r\nd = 4"
    (tmp_path / "m.py").write_bytes(before)
    Toolbox(tmp_path, use_os_sandbox=False).apply_edit("m.py", "c = 3", "c = 30\nc2 = 31")
    assert (tmp_path / "m.py").read_bytes() == before.replace(b"c = 3\r\n", b"c = 30\r\nc2 = 31\r\n")


def test_undecodable_file_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("horus.assimilated.vibe_io._get_candidate_encodings", lambda raw, preferred=None: iter(["utf-8"]))
    (tmp_path / "m.txt").write_bytes(b"name = \xff\xfe\nb = 2\n")
    with pytest.raises(ToolError_, match="not valid text"):
        Toolbox(tmp_path, use_os_sandbox=False).apply_edit("m.txt", "b = 2", "b = 3")
    assert (tmp_path / "m.txt").read_bytes() == b"name = \xff\xfe\nb = 2\n"


def _break_writes(monkeypatch: pytest.MonkeyPatch, fails: Callable[[Path, bytes], bool]) -> None:
    real = transaction._put_bytes

    def put(path: Path, data: bytes | None) -> None:
        if fails(path, data or b""):
            raise OSError("disk full")
        real(path, data)

    monkeypatch.setattr(transaction, "_put_bytes", put)


TWO_EDITS = _block("a.py", "y = 2", "y = 20") + _block("b.py", "z = 1", "z = 2")


@pytest.fixture
def pair(tmp_path: Path) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.py").write_bytes(b"x = 1\r\ny = 2\r\n")
    (ws / "b.py").write_text("z = 1\n", encoding="utf-8")
    Toolbox(ws, use_os_sandbox=False).apply_edit("a.py", "x = 1", "x = 10")  # earlier work to keep
    return ws


def _pair_multi_edit(ws: Path) -> str:
    box = Toolbox(ws, use_os_sandbox=False)
    register_structured_tools(box)
    edits = [{"path": "a.py", "search": "y = 2", "replace": "y = 20"}, {"path": "b.py", "search": "z = 1", "replace": "z = 2"}]
    with pytest.raises(ToolError_) as exc:
        box.dispatch("apply_multi_edit", {"edits": edits})
    return str(exc.value)


def _pair_pqe(ws: Path) -> str:
    applied, errors = apply_pqe_mutations(ws, TWO_EDITS, protected_tests=(), allowed_write_paths=None)
    assert applied == []
    return "\n".join(errors)


def _pair_native(ws: Path) -> str:
    applied, errors = _apply_candidate_response(
        ws, TWO_EDITS, protected_tests=(), allow_new_tests=False, permitted_files=None
    )
    assert applied == []
    return "\n".join(errors)


def _pair_reply(ws: Path) -> str:
    messages, stats = _run(ws, TWO_EDITS)
    assert stats.edits_applied == 0 and stats.edits_failed == 2
    return "\n".join(m["content"] for m in messages if m["role"] == "tool")


PAIR_ROUTES = {"multi_edit": _pair_multi_edit, "procedure": _pair_pqe, "native": _pair_native, "reply": _pair_reply}


@pytest.mark.parametrize("route", PAIR_ROUTES.values(), ids=PAIR_ROUTES)
def test_failed_second_file_restores_the_first(pair: Path, monkeypatch: pytest.MonkeyPatch, route: Callable[[Path], str]) -> None:
    _break_writes(monkeypatch, lambda path, _: path.name == "b.py")
    assert "every file was restored" in route(pair)
    assert (pair / "a.py").read_bytes() == b"x = 10\r\ny = 2\r\n"
    assert (pair / "b.py").read_text(encoding="utf-8") == "z = 1\n"
    assert not list(pair.glob(".horus_tx_*"))


def test_failed_restore_is_reported_and_recoverable(pair: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _break_writes(monkeypatch, lambda path, data: path.name == "b.py" or data == b"x = 10\r\ny = 2\r\n")
    message = _pair_multi_edit(pair)
    assert "could NOT be restored: a.py" in message
    manifest, = pair.glob(".horus_tx_*.json")
    assert manifest.name in message

    stuck = recover_incomplete_transactions(pair)
    assert stuck[0]["status"] == "partially_restored" and manifest.exists()
    monkeypatch.undo()
    assert recover_incomplete_transactions(pair)[0]["status"] == "rolled_back"
    assert (pair / "a.py").read_bytes() == b"x = 10\r\ny = 2\r\n"
    assert not manifest.exists()


@pytest.mark.parametrize("route", PAIR_ROUTES.values(), ids=PAIR_ROUTES)
def test_one_bad_edit_stops_the_whole_group(pair: Path, route: Callable[[Path], str]) -> None:
    (pair / "b.py").write_text("other = 1\n", encoding="utf-8")
    assert "SEARCH text not found" in route(pair)
    assert (pair / "a.py").read_bytes() == b"x = 10\r\ny = 2\r\n"


def test_file_changed_since_it_was_read_is_not_overwritten(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    tx = EditTransaction(tmp_path)
    tx.write(tmp_path / "a.py", (tx.read(tmp_path / "a.py") or "") + "y = 2\n")
    (tmp_path / "a.py").write_text("x = 'edited by someone else'\n", encoding="utf-8")
    with pytest.raises(TransactionError, match="changed on disk"):
        tx.commit()
    assert (tmp_path / "a.py").read_text(encoding="utf-8") == "x = 'edited by someone else'\n"


ROW_PATCH = ' {0}-{1}+            {{"requirement_id": "R2", "met": True}},\n'.format(
    ROW % ("R1", "src.py:1"), ROW % ("R2", "src.py:2")
)
DIFF = "```diff\n--- a/mod.py\n+++ b/mod.py\n@@ @@\n<CONTEXT>" + ROW_PATCH + "```\n"
PATCH = "*** Begin Patch\n*** Update File: mod.py\n@@<CONTEXT>\n" + ROW_PATCH + "*** End Patch\n"
ONE_ROW_FIXED = SOURCE.replace(UNK, UNK.replace(ROW % ("R2", "src.py:2"), '            {"requirement_id": "R2", "met": True},\n'))


@pytest.mark.parametrize("reply", [DIFF.replace("<CONTEXT>", ""), PATCH.replace("<CONTEXT>", "")], ids=["diff", "patch"])
def test_ambiguous_diff_or_patch_in_a_reply_changes_nothing(repo: Path, reply: str) -> None:
    messages, stats = _run(repo, reply)
    assert (repo / "mod.py").read_text(encoding="utf-8") == SOURCE
    assert stats.edits_applied == 0 and stats.edits_failed == 1
    assert any(m["role"] == "tool" and "ambiguous" in m["content"] for m in messages)


@pytest.mark.parametrize(
    "reply", [DIFF.replace("<CONTEXT>", "     res_unk = audit(\n         [\n"), PATCH.replace("<CONTEXT>", " res_unk = audit(")], ids=["diff", "patch"]
)
def test_diff_or_patch_in_a_reply_is_applied(repo: Path, reply: str) -> None:
    """The S11 merge left the loop ignoring both formats; the reply counted as a final answer."""
    _, stats = _run(repo, reply)
    assert (repo / "mod.py").read_text(encoding="utf-8") == ONE_ROW_FIXED
    assert stats.edits_applied == 1


def test_edit_in_a_reply_needs_verification_again(repo: Path) -> None:
    _, stats = _run(repo, DIFF.replace("<CONTEXT>", "     res_unk = audit(\n         [\n"))
    assert stats.verification_state == "unverified"


def test_malformed_patch_is_reported_not_raised(repo: Path) -> None:
    messages, stats = _run(repo, "*** Begin Patch\n*** Update File: missing.py\n@@\n-a\n+b\n*** End Patch\n")
    assert stats.edits_failed == 1 and any(m["role"] == "tool" for m in messages)


def test_patch_move_is_carried_out(repo: Path) -> None:
    box = Toolbox(repo, use_os_sandbox=False)
    from horus.assimilated.aider_patch import parse_patch_blocks

    text = "*** Begin Patch\n*** Update File: mod.py\n*** Move to: pkg/mod2.py\n@@\n-def check(audit, reqs):\n+def check2(audit, reqs):\n*** End Patch\n"
    tx = EditTransaction(repo)
    box.stage_patch(tx, parse_patch_blocks(text, lambda rp: tx.read(repo / rp) or "")[0])
    tx.commit()
    assert not (repo / "mod.py").exists()
    assert (repo / "pkg/mod2.py").read_text(encoding="utf-8") == SOURCE.replace("check(", "check2(", 1)


def test_multi_edit_holds_whole_file_overwrites_to_the_truncation_rule(repo: Path) -> None:
    box = Toolbox(repo, use_os_sandbox=False)
    register_structured_tools(box)
    with pytest.raises(ToolError_, match="likely truncated"):
        box.dispatch("apply_multi_edit", {"edits": [{"path": "mod.py", "search": "", "replace": "x = 1\n"}]})
    assert (repo / "mod.py").read_text(encoding="utf-8") == SOURCE


def test_multi_edit_files_are_tracked_by_the_loop(pair: Path) -> None:
    edits = [{"path": "a.py", "search": "y = 2", "replace": "y = 20"}, {"path": "b.py", "search": "z = 1", "replace": "z = 2"}]
    turns = iter([{"content": "", "tool_calls": [{"id": "c", "function": {"name": "apply_multi_edit", "arguments": {"edits": edits}}}]}])
    session_path = pair.parent / "session.jsonl"
    _, stats = run_loop(
        repo=pair, objective="Change y and z.", model="fixture", use_os_sandbox=False, max_turns=2,
        session=Session(session_path, task="t", model="fixture"),
        chat_fn=lambda **_: next(turns, {"content": "Done.", "tool_calls": []}),
    )
    assert stats.edits_applied == 1
    assert (pair / "a.py").read_bytes() == b"x = 10\r\ny = 20\r\n"
    events = [json.loads(line) for line in session_path.read_text(encoding="utf-8").splitlines()]
    assert any(e.get("name") == "apply_multi_edit" and e.get("ok") for e in events)


@pytest.mark.parametrize("edit", ["apply_edit", "write_file"])
def test_elided_code_never_replaces_real_code(repo: Path, edit: str) -> None:
    box = Toolbox(repo, use_os_sandbox=False)
    stub = "def check(audit, reqs):\n    # rest of code ...\n    return reqs\n"
    with pytest.raises(ToolError_, match="omission placeholder"):
        if edit == "apply_edit":
            box.apply_edit("mod.py", "def check(audit, reqs):", stub)
        else:
            box.write_file("mod.py", stub, overwrite=True)
    assert (repo / "mod.py").read_text(encoding="utf-8") == SOURCE


def test_env_prefix_neither_blocks_tests_nor_hides_inline_python(repo: Path) -> None:
    (repo / "tests").mkdir()
    (repo / "tests/test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    box = Toolbox(repo, use_os_sandbox=False)
    assert "1 passed" in box.run_command("PYTHONPATH=. python3 -m pytest tests -q -p no:cacheprovider")
    with pytest.raises(ToolError_, match="read-only guard"):
        box.run_command("X=1 python3 -c \"open('tests/test_ok.py','w').write('')\"")
