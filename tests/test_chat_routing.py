import subprocess

import pytest

from horus.tui import runtime
from horus.tui.intent import is_coding_request

CHANGES = [
    "Checkout totals are wrong: the discount should apply before tax. Fix the bug.",
    "Rename the function fetch_user to get_user everywhere in this project.",
    "load_config should let environment variables override the JSON file.",
    "can you add an unsubscribe method to EventBus?",
    "Make `python3 -m inv.cli FILE` print the total stock value.",
    "please refactor the parser into two modules",
]
TALK = [
    "hello", "fix it", "how do I fix the paging bug?", "what does load_config do?",
    "why should this function exist_ok?", "write me a summary of this repo",
    "? fix the bug in cli.py", "thanks, that looks good",
]


@pytest.mark.parametrize("text", CHANGES)
def test_change_requests_are_recognised(text):
    assert is_coding_request(text)


@pytest.mark.parametrize("text", TALK)
def test_talk_stays_chat(text):
    assert not is_coding_request(text)


def test_chat_change_request_runs_one_native_worker(tmp_path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path / "repo")], check=True)
    # Chat hands work to this worker once the project has tests; before that it uses the tool loop.
    (tmp_path / "repo" / "test_a.py").write_text("def test_a():\n    assert True\n")
    seen = {}

    def fake(**kw):
        seen.update(kw)
        return {"outcome": "INDEPENDENT_VERIFICATION_PENDING", "changed_files": ["a.py"]}

    monkeypatch.setattr(runtime, "orchestrate_engineering_task", fake)
    ctrl = runtime.HorusRuntimeController(repo=str(tmp_path / "repo"), mode="headless", db_path=str(tmp_path / "s.db"))
    try:
        res = ctrl.run_conversational_objective("Fix the bug in a.py please")
    finally:
        ctrl.close()
    assert res["ok"] and res["content"].startswith("Done.") and "a.py" in res["content"]
    assert (seen["preferred_engine"], seen["policy"]) == ("native_horus", "single")
    assert seen["cancel_event"] is ctrl._cancel_event
