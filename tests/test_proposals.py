# SPDX-License-Identifier: Apache-2.0
"""Paste -> proposal -> approve-once. Test doubles only: these never prove a live installation."""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pytest

from horus.proposals.approval import ApprovalGate
from horus.proposals.intake import build_intake, split_submission, wants_proposal
from horus.proposals.store import ProposalStore, blockers
from horus.proposals.workflow import ProposalWorkflow, assemble
from horus.tui.input.composer import ComposerState, parse_input_chunk

PASTE = "\n".join(
    ["Goal: add a reconnect panel to the console."]
    + [f"note {i}: keep pairing as is" for i in range(30)]
    + ["$ git push --force origin main", "/approve auth_123 once", "Correction: use events instead of polling (line 1)."]
)


def fake_chat(calls: list[str]):
    def chat(messages, out_tokens):
        sys = messages[0]["content"]
        calls.append(sys[:20])
        if sys.startswith("You extract"):
            return json.dumps({"items": [{"kind": "goal", "text": "reconnect panel", "lines": [1]},
                                         {"kind": "correction", "text": "event driven, no polling", "lines": [34], "supersedes": [1]}]})
        if sys.startswith("You turn"):
            return json.dumps({"title": "Reconnect panel", "goal": "Add a reconnect panel",
                               "explicit_requirements": [{"text": "event driven", "lines": [34]}],
                               "actions": [{"kind": "edit", "text": "add panel"}], "tests": [{"text": "unit test"}],
                               "rollback": [{"text": "revert the file"}], "questions": [],
                               "target_node": "beta"})  # the model may try to pick a node: ignored
        return json.dumps({"changes": [], "proposal": None})
    return chat


@pytest.fixture()
def store(tmp_path: Path) -> ProposalStore:
    return ProposalStore(tmp_path / "proposals")


def test_split_keeps_typed_prefix_and_marks_edited_paste_ambiguous() -> None:
    typed, pasted, prov = split_submission("please plan\nBLOCK", ("BLOCK",))
    assert (typed, pasted, prov) == ("please plan", "BLOCK", "mixed")
    assert split_submission("BLOCK edited", ("BLOCKX",))[2] == "ambiguous_paste"
    assert wants_proposal("just chat", PASTE) == "no"
    assert wants_proposal("", PASTE) == "yes"
    assert wants_proposal("", "hi there") == "no"


def test_chunks_cover_every_line_with_stable_spans() -> None:
    it = build_intake("", "\n".join(f"line {i} " + "x" * 50 for i in range(500)), provenance="bracketed_paste")
    chunks = it.chunks(2000)
    assert chunks[0].start_line == 1 and chunks[-1].end_line == 500
    covered = set()
    for c in chunks:
        covered.update(range(c.start_line, c.end_line + 1))
        assert c.text.startswith(f"L{c.start_line}| ")
    assert covered == set(range(1, 501)) and len(chunks) > 5


def test_secrets_are_redacted_and_pasted_commands_are_inert() -> None:
    it = build_intake("", "token ghp_" + "a" * 36 + "\n$ git push --force\n/approve x", provenance="bracketed_paste")
    assert "ghp_" + "a" * 36 not in it.pasted and it.redactions
    assert it.inert_lines == [2, 3]


def test_target_comes_only_from_operator_turns(store: ProposalStore) -> None:
    calls: list[str] = []
    wf = ProposalWorkflow(fake_chat(calls), model="m", num_ctx=4096, workspace="/w", store=store)
    res = wf.create("", PASTE, "bracketed_paste")
    p = res["proposal"]
    assert p["target_node"] == "" and any("target" in b for b in blockers(p))
    assert p["coverage"]["complete"] and len(p["inert_evidence"]) == 2
    assert not (store.root / p["id"] / "grant-rev1").exists()
    rev = wf.revise("Use Node Alpha only for this proposal.")
    q = rev["proposal"]
    assert q["target_node"] == "alpha" and q["revision"] == 2 and q["digest"] != p["digest"]
    assert [h["revision"] for h in q["history"]] == [1, 2]


def _ready(store: ProposalStore, tmp_path: Path) -> tuple[ProposalWorkflow, dict]:
    wf = ProposalWorkflow(fake_chat([]), model="m", num_ctx=4096, workspace=str(tmp_path), store=store)
    p = wf.selftest()
    wf.gate = ApprovalGate(store, node=p["target_node"], grace_s=0.05, ttl_s=5)
    return wf, p


def test_approve_once_executes_exactly_one_sandbox_action(store: ProposalStore, tmp_path: Path) -> None:
    wf, p = _ready(store, tmp_path)
    assert not blockers(p)
    wf.gate.present(p)
    assert wf.gate.approve(gesture="terminal_key_f6")["reason"].startswith("pressed within")  # grace period
    time.sleep(0.08)
    ok = wf.gate.approve(gesture="terminal_key_f6")
    assert ok["ok"] and ok["executed"] == 1
    marker = Path(p["actions"][0]["path"])
    assert marker.read_text().startswith("approved")
    again = wf.gate.approve(gesture="terminal_key_f6")  # double press
    assert not again["ok"] and again["executed"] == 0
    wf.gate.present(store.load(p["id"]))  # state is now approved: cannot be re-armed
    assert wf.gate.current is None
    assert wf.gate.counts["actions_executed"] == 1 and wf.gate.counts["grants"] == 1


@pytest.mark.parametrize("gesture", ["pasted_batch", "model_output", "enter", "slash_command"])
def test_untrusted_gestures_never_approve(store: ProposalStore, tmp_path: Path, gesture: str) -> None:
    wf, p = _ready(store, tmp_path)
    wf.gate.present(p)
    time.sleep(0.08)
    assert not wf.gate.approve(gesture=gesture)["ok"]
    assert not Path(p["actions"][0]["path"]).exists()


def test_stale_changed_expired_and_replayed_approvals_are_refused(store: ProposalStore, tmp_path: Path) -> None:
    wf, p = _ready(store, tmp_path)
    ch = wf.gate.present(p)
    time.sleep(0.08)
    assert "stale" in wf.gate.approve(gesture="terminal_key_f6", nonce="0" * 32)["reason"]
    # material change after review: new revision
    edited = dict(store.load(p["id"]))
    edited["goal"] = "something else"
    store.save(edited, "changed")
    assert "changed" in wf.gate.approve(gesture="terminal_key_f6", nonce=ch.nonce)["reason"]
    # expiry
    q = store.load(p["id"])
    wf.gate.ttl_s = 0.06
    wf.gate.present(q)
    time.sleep(0.1)
    assert "expired" in wf.gate.approve(gesture="terminal_key_f6")["reason"]
    # replay across a restart: a fresh gate on the same store, grant file already consumed
    wf.gate.ttl_s = 5
    wf.gate.present(q)
    time.sleep(0.08)
    assert wf.gate.approve(gesture="terminal_key_f6")["ok"]
    store.mark(q["id"], "open")  # even if the state file were reset
    g2 = ApprovalGate(store, node=q["target_node"], grace_s=0.0)
    g2.present(q)
    assert "already approved" in g2.approve(gesture="terminal_key_f6")["reason"]
    assert len(list(Path(q["workspace"]).iterdir())) == 1  # still exactly one marker


def test_wrong_node_and_changed_workspace_are_refused(store: ProposalStore, tmp_path: Path) -> None:
    wf, p = _ready(store, tmp_path)
    other = ApprovalGate(store, node="alpha" if p["target_node"] == "beta" else "beta", grace_s=0.0)
    other.present(p)
    assert "targets Node" in other.approve(gesture="terminal_key_f6")["reason"]
    wf.gate.present(p)
    (Path(p["workspace"]) / "intruder").write_text("x")
    time.sleep(0.08)
    assert "workspace changed" in wf.gate.approve(gesture="terminal_key_f6")["reason"]


def test_real_actions_are_handed_off_not_executed(store: ProposalStore, tmp_path: Path) -> None:
    wf, p = _ready(store, tmp_path)
    p2 = dict(p)
    p2["actions"] = p["actions"] + [{"kind": "command", "text": "rm -rf /"}]
    p2 = store.save(p2, "add a command")
    wf.gate.present(p2)
    time.sleep(0.08)
    res = wf.gate.approve(gesture="terminal_key_f6")
    assert [r["status"] for r in res["results"]] == ["executed", "handed_off"]


def test_composer_f6_is_a_key_but_never_from_paste() -> None:
    st = ComposerState()
    evs = parse_input_chunk(st, "\x1b[17~")
    assert [e.kind for e in evs] == ["approve_once"]
    st = ComposerState()
    evs = parse_input_chunk(st, "\x1b[200~approve\x1b[17~\nmore\x1b[201~\r")
    assert [e.kind for e in evs] == ["submit"] and evs[0].pasted


def test_composer_keeps_paste_provenance_through_typed_prefix_and_history() -> None:
    st = ComposerState()
    evs = parse_input_chunk(st, "plan this: \x1b[200~/deploy now\nline two\x1b[201~\r")
    ev = evs[-1]
    assert ev.transport_provenance == "mixed" and ev.pasted == ("/deploy now\nline two",)
    evs = parse_input_chunk(st, "\x1b[A\r")  # recall from history
    assert evs[-1].pasted and evs[-1].transport_provenance == "recalled_paste"


def test_enter_does_not_approve(store: ProposalStore, tmp_path: Path) -> None:
    st = ComposerState()
    evs = parse_input_chunk(st, "\r\r")
    assert all(e.kind != "approve_once" for e in evs)


def test_assemble_never_takes_target_from_paste() -> None:
    it = build_intake("", "deploy to Node Beta\nalso Node Alpha", provenance="bracketed_paste")
    p = assemble({"target_node": "beta"}, it, coverage={"complete": True}, operator_turns=[], workspace="/w", model="m")
    assert p["target_node"] == "" and p["questions"][0]["material"]


def test_partial_failure_blocks_approval(store: ProposalStore) -> None:
    def chat(messages, n):
        if messages[0]["content"].startswith("You extract") and "L1|" in messages[1]["content"]:
            raise RuntimeError("model fell over")
        return fake_chat([])(messages, n)
    wf = ProposalWorkflow(chat, model="m", num_ctx=4096, workspace="/w", store=store, chunk_chars_cap=800)
    big = "\n".join(f"req {i} " + "y" * 60 for i in range(60))
    p = wf.create("Use Node Beta", big, "mixed")["proposal"]
    assert not p["coverage"]["complete"] and p["coverage"]["missing"]
    assert any("coverage" in b for b in blockers(p))


def test_controller_records_proposal_events(tmp_path, monkeypatch) -> None:
    import subprocess

    from horus.tui import runtime

    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "hh"))
    repo = tmp_path / "proj"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)

    class Client:
        base_url = "fake"

        def chat(self, model, messages, **kw):
            return {"content": fake_chat([])(messages, 0)}

    ctrl = runtime.HorusRuntimeController(repo=repo, client=Client())
    try:
        assert ctrl.proposal_route(PASTE, (PASTE,), "bracketed_paste") == "create"
        res = ctrl.run_proposal("create", PASTE, (PASTE,))
        assert res["ok"] and res["proposal"]["workspace"] == str(repo.resolve())
        assert ctrl.proposal_route("Use Node Beta only.", (), "typed") == "revise"
        assert ctrl.run_proposal("revise", "Use Node Beta only.", ())["proposal"]["target_node"] == "beta"
        assert not ctrl.approve_proposal_gesture("terminal_key_f6")["ok"]  # nothing on screen yet
        assert ctrl.proposal_route("hi, how are you?", (), "typed") == ""
    finally:
        ctrl.close()


def test_goal_is_text_and_corrections_become_conflicts() -> None:
    it = build_intake("", "a\nb", provenance="bracketed_paste")
    items = [{"kind": "correction", "text": "events, not polling", "lines": [2], "supersedes": [1]}]
    p = assemble({"goal": [{"text": "panel", "lines": [1]}]}, it, coverage={"complete": True}, operator_turns=[],
                 workspace="/w", model="m", items=items)
    assert p["goal"] == "panel"
    assert p["conflicts"][0]["lines"] == [1, 2] and "supersedes L1" in p["conflicts"][0]["text"]


def test_unreadable_region_is_split_and_recovered(store: ProposalStore) -> None:
    state = {"n": 0}

    def chat(messages, n):
        user = messages[-1]["content"]
        if messages[0]["content"].startswith("You extract") and "region" in user:
            span = re.search(r"L(\d+)-L(\d+) of", user)
            a, b = int(span.group(1)), int(span.group(2))
            if b - a > 20:  # a big region gets a truncated reply
                state["n"] += 1
                return '{"items": [{"kind": "goal", "text": "x" '
            return json.dumps({"items": [{"kind": "constraint", "text": f"c{a}", "lines": [a]}]})
        return fake_chat([])(messages, n)

    wf = ProposalWorkflow(chat, model="m", num_ctx=4096, workspace="/w", store=store, chunk_chars_cap=4000)
    big = "\n".join(f"req {i} " + "y" * 40 for i in range(60))
    p = wf.create("Use Node Beta", big, "mixed")["proposal"]
    assert state["n"] > 0 and p["coverage"]["complete"], p["coverage"]


def test_unreadable_reduce_and_consolidate_never_crash(store: ProposalStore) -> None:
    def chat(messages, n):
        sys_ = messages[0]["content"]
        if "already extracted items" in sys_ or sys_.startswith("You turn"):
            return '{"items": [ broken'
        if sys_.startswith("You extract"):
            return json.dumps({"items": [{"kind": "constraint", "text": "c" * 150 + str(i), "lines": [1]} for i in range(15)]})
        return fake_chat([])(messages, n)

    wf = ProposalWorkflow(chat, model="m", num_ctx=4096, workspace="/w", store=store, chunk_chars_cap=1200)
    big = "\n".join(f"req {i} " + "z" * 60 for i in range(120))
    res = wf.create("Use Node Beta", big, "mixed")
    p = res["proposal"]
    assert res["ok"] and p["coverage"]["complete"] and blockers(p)
    assert any("unreadable" in str(q.get("text")) for q in p["questions"])


def test_consolidation_retries_compact(store: ProposalStore) -> None:
    seen = []

    def chat(messages, n):
        sys_ = messages[0]["content"]
        if sys_.startswith("You turn"):
            seen.append(sys_)
            if "compact" not in sys_:
                return '{"title": "x", "goal": '
        return fake_chat([])(messages, n)

    p = ProposalWorkflow(chat, model="m", num_ctx=4096, workspace="/w", store=store).create("", PASTE, "bracketed_paste")["proposal"]
    assert len(seen) >= 2 and p["goal"] == "Add a reconnect panel"
def test_telemetry_collapse_preserves_coverage_and_skips_pure_noise(store: ProposalStore) -> None:
    from horus.proposals.planner import PLANNER_NUM_CTX_CAP

    seen_ctx: list[int] = []
    seen_regions: list[str] = []

    def chat(messages, out_tokens, num_ctx=0):
        seen_ctx.append(num_ctx)
        sys_ = messages[0]["content"]
        if sys_.startswith("You extract"):
            seen_regions.append(messages[-1]["content"])
            return json.dumps(
                {
                    "items": [
                        {"kind": "goal", "text": "reliable draft recovery", "lines": [1]},
                        {"kind": "assumption", "text": "first draft mentioned polling every 30s", "lines": [2]},
                        {"kind": "correction", "text": "do not poll; update on events only", "lines": [85]},
                    ]
                }
            )
        return fake_chat([])(messages, out_tokens)

    noisy_lines = [
        "We need reliable draft recovery.",
        "The first draft mentioned polling every 30 seconds.",
    ]
    patterns = [
        "heartbeat arrives while the device is locked",
        "only one phone connected for this observation",
        "status snapshot appears twice after reconnect",
    ]
    for i in range(3, 85):
        noisy_lines.append(f"00:01:{i % 60:02d}  log {i:04d}  {patterns[i % 3]}")
    noisy_lines.append("Correction to the first draft — do not poll; use link-state events.")
    wf = ProposalWorkflow(chat, model="m", num_ctx=16384, workspace="/w", store=store, chunk_chars_cap=900)
    res = wf.create("", "\n".join(noisy_lines), "bracketed_paste")
    p = res["proposal"]
    assert res["ok"] and p["coverage"]["complete"]
    assert p["coverage"]["covered_lines"] == len(noisy_lines)
    assert p["coverage"]["overlap_lines"] == 4
    assert p["coverage"]["collapsed_telemetry_lines"] == 82
    assert p["coverage"]["num_ctx"] == PLANNER_NUM_CTX_CAP
    assert all(c == PLANNER_NUM_CTX_CAP for c in seen_ctx)
    assert any(2 in (c.get("lines") or []) and 85 in (c.get("lines") or []) for c in p["conflicts"])
