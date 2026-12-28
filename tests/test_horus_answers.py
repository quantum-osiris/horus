# SPDX-License-Identifier: Apache-2.0
"""Regression cases for the inline console on Node Beta and a missing Ollama tag on Node Alpha."""
from horus.tui import runtime
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.views.inline import run_inline_console

PROMISE = ("Understood. I will inspect the repository using the provided read-only tools and "
           "answer the objective directly from verified repository facts without modifying any files. "
           "Please let me know what specific information or analysis you need.")
HAND_BACK = ("Sure, I can answer the objective directly based on the repository map provided. "
             "Please let me know what specific information or analysis you need.")


class Client:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []

    def chat(self, model, messages, *, on_token=None, **kw):
        self.requests.append((model, str(messages), kw.get("tools")))
        content = self.replies.pop(0)
        if isinstance(content, Exception):
            raise content
        if on_token:
            on_token(content)
        return {"content": content}


def test_retries_do_not_leak_partial_replies(tmp_path):
    (tmp_path / "app.py").write_text("VALUE = 1")
    client = Client(PROMISE, "app.py defines VALUE = 1.")
    ctrl = runtime.HorusRuntimeController(repo=tmp_path, client=client)
    deltas = []
    try:
        result = ctrl.run_conversational_objective("develop deep understanding", on_delta=deltas.append)
        assert result["ok"] and result["content"] == "app.py defines VALUE = 1."
        assert "".join(deltas) == result["content"]
        assert "entry points" in client.requests[0][1]
        assert ctrl.checkpointer.count == 0
    finally:
        ctrl.close()


def test_repeated_deferrals_do_not_become_a_proposal(tmp_path):
    client = Client(PROMISE, HAND_BACK, PROMISE, PROMISE)
    ctrl = runtime.HorusRuntimeController(repo=tmp_path, client=client)
    output = []
    try:
        run_inline_console(ctrl, force_plain=True, scripted_inputs=["develop deep understanding", "/exit"],
                           output_fn=output.append)
        assert len(client.requests) == 2
        assert "NO_ANSWER" in str(output)
        assert "proposal recorded" not in str(output)
        assert PROMISE not in str(output) and HAND_BACK not in str(output)
        assert not any(ev.event_type == "stream.completed" for ev in ctrl.journal.load_durable_events())
    finally:
        ctrl.close()


def test_a_real_answer_is_preserved(tmp_path):
    answer = "I will inspect app.py. Its entry point is main(), defined at app.py:1."
    client = Client(answer, answer, answer, answer)
    ctrl = runtime.HorusRuntimeController(repo=tmp_path, client=client)
    try:
        r = ctrl.run_conversational_objective("? What is the entry point?")
        assert r["ok"] and r["content"] == answer
    finally:
        ctrl.close()


def test_404_names_the_model_and_requires_explicit_selection(tmp_path):
    err = runtime.OllamaChatError("Ollama HTTP 404 on /api/chat: Not Found")
    client = Client(err, err, err, "OK")
    ctrl = runtime.HorusRuntimeController(repo=tmp_path, model="qwen25c-7b-16k:latest", client=client)
    try:
        # Built-in capability help no longer exercises the configured model.
        result = ctrl.run_conversational_objective("? Explain the difference between a qubit and a bit.")
        assert result["code"] == "UNAVAILABLE" and not result["ok"]
        assert "/model" in result["error"] and "qwen25c-7b-16k:latest" in result["error"]
        assert {r[0] for r in client.requests} == {"qwen25c-7b-16k:latest"}
        selected = execute_slash_command("/model qwen2.5-coder:7b", ctrl, detect_render_profile(force_plain=True))
        assert selected.ok
        assert ctrl.run_conversational_objective("? Reply only OK.")["content"] == "OK"
        assert client.requests[-1][0] == "qwen2.5-coder:7b"
    finally:
        ctrl.close()
