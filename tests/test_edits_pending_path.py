"""Regression tests: pending_path label must never leak across unrelated structure.

Scope: parse_search_replace_blocks in src/horus/engine/edits.py.
Repo-relative POSIX paths only.
"""

from horus.engine.edits import parse_search_replace_blocks

BLOCK_OLD_NEW = "<<<<<<< SEARCH\nold\n=======\nnew\n>>>>>>> REPLACE\n"
BLOCK_X_Y = "<<<<<<< SEARCH\nx\n=======\ny\n>>>>>>> REPLACE\n"


def test_file_header_binds_immediately_following_block():
    text = "Here is the fix:\nFile: a.py\n" + BLOCK_OLD_NEW
    assert parse_search_replace_blocks(text) == [("a.py", "old", "new")]


def test_blank_line_between_header_and_block_still_binds():
    text = "File: a.py\n\n" + BLOCK_OLD_NEW
    assert parse_search_replace_blocks(text) == [("a.py", "old", "new")]


def test_shell_fence_between_header_and_block_prevents_leak():
    text = (
        "File: a.py\n"
        "```sh\n"
        "echo hello\n"
        "```\n"
        + BLOCK_X_Y
    )
    assert parse_search_replace_blocks(text) == [(None, "x", "y")]


def test_file_looking_line_inside_fence_is_content_not_label():
    text = (
        "```sh\n"
        "File: evil.py\n"
        "echo hi\n"
        "```\n"
        + BLOCK_X_Y
    )
    assert parse_search_replace_blocks(text) == [(None, "x", "y")]


def test_block_after_closed_fence_does_not_inherit_stale_label():
    text = (
        "File: a.py\n"
        "```\n"
        "some code sample\n"
        "```\n"
        + BLOCK_X_Y
    )
    assert parse_search_replace_blocks(text) == [(None, "x", "y")]


def test_intervening_prose_clears_pending_label():
    text = "File: a.py\nWait, actually let me explain first.\n" + BLOCK_X_Y
    assert parse_search_replace_blocks(text) == [(None, "x", "y")]


def test_two_labeled_blocks_each_bind_their_own_path():
    text = (
        "File: a.py\n" + BLOCK_OLD_NEW
        + "File: b.py\n" + BLOCK_X_Y
    )
    assert parse_search_replace_blocks(text) == [("a.py", "old", "new"), ("b.py", "x", "y")]


def test_second_block_after_labeled_block_is_unlabeled():
    text = "File: a.py\n" + BLOCK_OLD_NEW + BLOCK_X_Y
    assert parse_search_replace_blocks(text) == [("a.py", "old", "new"), (None, "x", "y")]


def test_fence_wrapped_edit_block_still_parses_but_unlabeled():
    text = "```\n" + BLOCK_OLD_NEW + "```\n"
    assert parse_search_replace_blocks(text) == [(None, "old", "new")]


def test_json_tool_fence_does_not_create_pending_path():
    text = (
        '```json\n{"name": "write_file", "arguments": {"path": "t.py"}}\n```\n'
        + BLOCK_X_Y
    )
    assert parse_search_replace_blocks(text) == [(None, "x", "y")]


def test_shell_fence_after_labeled_block_then_unlabeled_block():
    """A labeled block binds; a later shell fence must not resurrect any label."""
    text = (
        "File: a.py\n" + BLOCK_OLD_NEW
        + "```sh\nls\n```\n"
        + BLOCK_X_Y
    )
    assert parse_search_replace_blocks(text) == [("a.py", "old", "new"), (None, "x", "y")]
