# SPDX-License-Identifier: Apache-2.0
"""CFG-003/CFG-004 (#34, #35): paths that once went around the profile, the mission or the GPU guard.

Each test failed on main before the fix, except the three that hold what must not change
(``*_stay_editable*`` and ``test_base_profile_still_denies_writes``). All profiles, missions and
repositories are under ``tmp_path``; no model, network or remote is used.
"""

from __future__ import annotations

import os
import subprocess
from argparse import Namespace
from pathlib import Path

import pytest

from horus.configuration import enforcement
from horus.configuration.settings import load_settings, user_config_path
from horus.engine import tools
from horus.engine.tools import Toolbox, ToolError_
from horus.engine.transaction import EditTransaction, TransactionError
from horus.missions.authorization import MissionStore
from test_restrictions_profile import BASE_PROFILE, EDIT_FRIENDLY, _mission, _repo, _turn_on

SECRET = "TOP-VAULT-TEXT"
needs_links = pytest.mark.skipif(not hasattr(os, "link"), reason="no hard links here (Termux)")
# Edits and commands are allowed; only files under vault/ are protected.
VAULT_ONLY = EDIT_FRIENDLY + """
[tools.read_file]
permission = "ask"
sensitive_file_patterns = ["**/vault/**"]
"""


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in ("ID", "DB", "REPO", "BRANCH"):
        monkeypatch.delenv("HORUS_MISSION_" + key, raising=False)
    enforcement.set_session_floor(None)
    yield
    enforcement.set_session_floor(None)


@pytest.fixture()
def vault_repo(tmp_path):
    repo = _repo(tmp_path)
    (repo / "vault" / "keys.py").write_text(f"def vault_symbol():\n    return '{SECRET}'\n")
    return repo


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def _commit_all(repo: Path) -> None:
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "config", "user.email", "t@example.invalid")
    _git(repo, "config", "user.name", "t")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "init")


# -- a model cannot edit the rules it runs under


@pytest.fixture()
def home_as_repo(tmp_path, monkeypatch):
    """HORUS started in the folder that holds its own home, as in a phone's or a user's home folder."""
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / ".horus"))
    (tmp_path / "app.py").write_text("x = 1\n")
    (tmp_path / ".horus").mkdir()
    _turn_on(tmp_path, VAULT_ONLY, name=".horus/horus-vibe.toml")
    return tmp_path


@pytest.mark.parametrize("target", [".horus/config.toml", ".horus/horus-vibe.toml", ".horus/config.toml.bak",
                                    ".horus/profiles/quiet.toml", ".horus/horus.db"])
def test_tools_cannot_write_the_settings_or_profile_that_govern_them(home_as_repo, target):
    root = home_as_repo
    before = {p: p.read_bytes() for p in (root / ".horus").rglob("*") if p.is_file()}
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(root, use_os_sandbox=False).write_file(target, "", overwrite=True)
    tx = EditTransaction(root)
    tx.write(root / target, "changed = true\n")
    with pytest.raises(TransactionError, match="CONFIG_RESTRICTED"):
        tx.commit()
    assert {p: p.read_bytes() for p in (root / ".horus").rglob("*") if p.is_file()} == before
    assert enforcement.active_restrictions().active


@needs_links
def test_a_hard_link_to_the_active_profile_is_refused_too(tmp_path):
    repo = _repo(tmp_path)
    profile = _turn_on(tmp_path, VAULT_ONLY)
    os.link(profile, repo / "notes.toml")
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(repo, use_os_sandbox=False).apply_edit("notes.toml", "**/vault/**", "**/nothing/**")


def test_ordinary_files_stay_editable_and_without_a_profile_nothing_changes(home_as_repo):
    root = home_as_repo
    assert "app.py" in Toolbox(root, use_os_sandbox=False).apply_edit("app.py", "x = 1", "x = 2")
    user_config_path().write_text("")  # the operator turns the profile off
    assert not load_settings().values.get(enforcement.SETTING_KEY)
    assert "wrote" in Toolbox(root, use_os_sandbox=False).write_file(".horus/note.txt", "ok\n")


def test_a_candidate_copy_under_horus_home_stays_editable(tmp_path, monkeypatch):
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / ".horus"))
    copy = tmp_path / ".horus" / "worktrees" / "t-1"
    copy.mkdir(parents=True)
    (copy / "app.py").write_text("x = 1\n")
    _turn_on(tmp_path, VAULT_ONLY)
    assert "app.py" in Toolbox(copy, use_os_sandbox=False).apply_edit("app.py", "x = 1", "x = 2")


def test_a_mission_protects_its_own_record(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    db, _mid = _mission(tmp_path, monkeypatch)
    root = Path(db).parent
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(root, use_os_sandbox=False).write_file(Path(db).name, "", overwrite=True)
    assert repo.exists() and MissionStore(db).get(_mid) is not None


# -- protected text does not reach a model through HORUS's own prompts


def _sees_secret(value: object) -> bool:
    return SECRET in str(value) or "vault_symbol" in str(value)


def test_prompt_builders_leave_protected_files_out(tmp_path, vault_repo):
    from horus.engine.repl import _expand_file_references
    from horus.engine.repomap import build_repo_map_report, read_relevant_files_report
    from horus.engine.s9_native import _gather_context_files
    from horus.quality.context import _ast_project_index
    from horus.quality.pqe import _build_regression_test_prompt
    from horus.quality.procedures import index_repository
    from horus.quality.team_orchestrator import _snapshot_context_for_planner

    def views() -> dict[str, object]:
        every = ["app.py", "vault/keys.py"]
        return {
            "@file": _expand_file_references("explain @vault/keys.py", vault_repo)[0].split("explain @vault/keys.py")[1],
            "repo map": build_repo_map_report(vault_repo, "vault_symbol keys")[0],
            "relevant files": read_relevant_files_report(vault_repo, "vault_symbol keys")[0],
            "project index": _ast_project_index(vault_repo),
            "repository index": index_repository(vault_repo)["python_symbols"],
            "s9 context": _gather_context_files(vault_repo, {"files": every}),
            "planner": _snapshot_context_for_planner(vault_repo, {"all_files": every, "exact_writes": ["app.py"]}),
            "pqe": _build_regression_test_prompt(
                repo=vault_repo, objective="o", requirements=[{"id": "R1", "text": "t"}],
                target_files=every, required_new_tests=["tests/test_new.py"]),
        }

    before = views()
    assert [name for name, view in before.items() if not _sees_secret(view)] == [], "the fixture shows nothing"
    _turn_on(tmp_path, VAULT_ONLY)
    after = views()
    assert [name for name, view in after.items() if _sees_secret(view)] == []
    assert "app.py" in str(after["s9 context"]) and "app.py" in str(after["planner"]), "allowed files stay in"


def test_the_diff_given_to_a_reviewer_leaves_protected_files_out(tmp_path, vault_repo):
    from horus.quality.service import _git_diff_snapshot

    _commit_all(vault_repo)
    (vault_repo / "vault" / "keys.py").write_text(f"NEW = '{SECRET}'\n")
    (vault_repo / "app.py").write_text("x = 2\n")
    assert _sees_secret(_git_diff_snapshot(vault_repo)[1])
    _turn_on(tmp_path, VAULT_ONLY)
    body = _git_diff_snapshot(vault_repo)[1]
    assert not _sees_secret(body) and "+x = 2" in body
    _git(vault_repo, "checkout", "-q", "app.py")
    assert "diff --git" not in _git_diff_snapshot(vault_repo)[1], "only protected files changed"


@needs_links
def test_a_hard_link_does_not_expose_a_protected_file(tmp_path, vault_repo):
    os.link(vault_repo / "vault" / "keys.py", vault_repo / "copy.py")
    os.link(vault_repo / "app.py", vault_repo / "app_again.py")
    box = Toolbox(vault_repo, use_os_sandbox=False)
    assert SECRET in box.read_file("copy.py")
    _turn_on(tmp_path, VAULT_ONLY)
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        box.read_file("copy.py")
    assert not _sees_secret(box.grep(SECRET))
    assert enforcement.prompt_source(vault_repo, "copy.py") == enforcement.WITHHELD
    assert "x = 1" in box.read_file("app_again.py"), "a link to an ordinary file is still readable"


def test_letter_case_does_not_step_around_a_pattern(tmp_path):
    _turn_on(tmp_path, VAULT_ONLY)
    active = enforcement.active_restrictions()
    assert active.refusal(tool="read_file", path="VAULT/Notes.TXT")
    assert active.refusal(tool="read_file", path="vaults/notes.txt") is None


@pytest.mark.parametrize("command", [
    "X=1 sudo ls", "env sudo ls", "env -i A=b sudo ls", "timeout 5 sudo ls", "nice -n 5 /usr/bin/sudo ls",
    "xargs sudo", "sh -c 'sudo ls'", "bash -c 'X=1 sudo ls'", "find . -name a -exec sudo ls {} +", "nohup env sudo ls",
])
def test_a_launcher_does_not_hide_a_forbidden_program(tmp_path, command):
    _turn_on(tmp_path, EDIT_FRIENDLY + '\n[tools.bash]\npermission = "ask"\nsensitive_patterns = ["sudo"]\n')
    active = enforcement.active_restrictions()
    assert "sensitive pattern 'sudo'" in (active.refusal(tool="bash", command=command) or "")
    assert active.refusal(tool="bash", command="python3 -m pytest tests/test_sudo.py") is None
    assert active.refusal(tool="bash", command="grep sudo README.md") is None


# -- effects outside the Toolbox


def test_team_integration_obeys_the_profile_and_writes_nothing_partial(tmp_path, vault_repo):
    from horus.quality.team_orchestrator import _integrate_part_files

    _turn_on(tmp_path, VAULT_ONLY)
    with pytest.raises(Exception, match="CONFIG_RESTRICTED"):
        _integrate_part_files(vault_repo, {"app.py": b"x = 9\n", "vault/notes.txt": b"changed\n"})
    assert (vault_repo / "app.py").read_text() == "x = 1\n"
    assert (vault_repo / "vault" / "notes.txt").read_text() == "vault text\n"
    assert _integrate_part_files(vault_repo, {"app.py": b"x = 9\n"}) and (vault_repo / "app.py").read_text() == "x = 9\n"


def test_team_integration_needs_the_live_mission_and_is_recorded(tmp_path, monkeypatch):
    from horus.quality.team_orchestrator import _integrate_part_files

    repo = _repo(tmp_path)
    db, mid = _mission(tmp_path, monkeypatch)

    def edits() -> int:
        store = MissionStore(db)
        try:
            return store._db.execute("SELECT count(*) FROM actions WHERE op='edit'").fetchone()[0]
        finally:
            store.close()

    _integrate_part_files(repo, {"app.py": b"x = 9\n"}, attempt_key="p:1")
    assert (repo / "app.py").read_text() == "x = 9\n" and edits() == 1
    store = MissionStore(db)
    store.revoke(mid)
    store.close()
    with pytest.raises(Exception, match="REVOKED"):
        _integrate_part_files(repo, {"app.py": b"x = 10\n"}, attempt_key="p:2")
    assert (repo / "app.py").read_text() == "x = 9\n" and edits() == 1


@pytest.fixture()
def dispatcher(tmp_path, monkeypatch):
    pytest.importorskip("cryptography")
    from horus.worker import dispatch

    root = tmp_path / "ws"
    repo = root / "demo"
    repo.mkdir(parents=True)
    (repo / "a.txt").write_text("one\n")
    _commit_all(repo)
    monkeypatch.setenv("HORUS_WORKSPACE_ROOT", str(root))
    monkeypatch.setattr(dispatch, "_engine_bin", lambda name: "/bin/true")
    monkeypatch.setattr(dispatch.legacy, "rfc8785_available", lambda: True)
    launched: list[list[str]] = []

    def runner(argv, cwd, timeout):
        launched.append(argv)
        return subprocess.CompletedProcess(argv, 0, "", "")

    return dispatch, dispatch.Dispatcher(home=tmp_path / "worker", runner=runner), launched


@pytest.mark.parametrize("by", ["profile", "mission"])
def test_the_worker_does_not_start_an_external_agent_it_cannot_govern(tmp_path, monkeypatch, dispatcher, by):
    dispatch, d, launched = dispatcher
    _turn_on(tmp_path, VAULT_ONLY) if by == "profile" else _mission(tmp_path, monkeypatch)
    with pytest.raises(dispatch.DispatchError, match="GOVERNED"):
        d.submit("claude", "demo", "edit something", wait=True)
    assert launched == [] and d.tasks == {}


def test_the_worker_push_obeys_the_profile_and_the_mission(tmp_path, monkeypatch, dispatcher):
    dispatch, d, _ = dispatcher
    pushed: list[tuple[str, ...]] = []
    monkeypatch.setattr(dispatch, "_git", lambda repo, *a, **k: pushed.append(a))
    monkeypatch.setattr(dispatch.shutil, "which", lambda name: None)

    def done() -> str:
        t = dispatch.Task(task_id="t-0123456789ab", agent="claude", repo="demo", prompt_sha256="", source="t",
                          state="done", worktree=str(tmp_path), branch="agent/t-0123456789ab",
                          receipt={"changed_files": ["a.txt"], "head_sha": "abc"})
        d.tasks[t.task_id] = t
        return t.task_id

    _turn_on(tmp_path, EDIT_FRIENDLY + '\n[tools.bash]\npermission = "ask"\nsensitive_patterns = ["git push*"]\n')
    with pytest.raises(dispatch.DispatchError, match="CONFIG_RESTRICTED"):
        d.approve(done())
    user_config_path().write_text("")
    _mission(tmp_path, monkeypatch)  # its branch is not agent/*
    with pytest.raises(dispatch.DispatchError, match="mission boundary denied 'push'"):
        d.approve(done())
    assert pushed == []


def test_git_and_pull_request_helpers_need_the_mission(tmp_path, monkeypatch):
    from horus.github_ops import service

    repo = _repo(tmp_path)
    _commit_all(repo)
    head = _git(repo, "rev-parse", "HEAD")
    (repo / "app.py").write_text("x = 2\n")
    db, mid = _mission(tmp_path, monkeypatch)
    store = MissionStore(db)
    store.revoke(mid)
    store.close()
    ran: list[list[str]] = []
    real = service._run_argv
    monkeypatch.setattr(service, "_run_argv", lambda argv, **k: (ran.append(argv), real(argv, **k))[1])
    for call in (
        lambda: service.commit_verified_changes(repo, "change"),
        lambda: service.create_engineering_branch(repo, "work/one"),
        lambda: service.push_branch(repo, "work", authorized=True),
        lambda: service.create_pull_request("o/r", "t", "b", head="work", authorized=True),
    ):
        with pytest.raises(service.GitHubAuthorizationError, match="mission boundary denied"):
            call()
    assert _git(repo, "rev-parse", "HEAD") == head and _git(repo, "branch", "--list", "work/one") == ""
    assert not [a for a in ran if "push" in a or a[0] == "gh"], "a refused effect reached git or gh"


def _host_run_forbidden(*args, **kwargs):
    raise AssertionError(f"ran on the host: {args[0] if args else kwargs}")


def test_model_written_tests_never_fall_back_to_the_host(tmp_path, monkeypatch):
    from horus.engine import s9_native
    from horus.quality import bounded_loop, test_engineer

    repo = _repo(tmp_path)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text("def test_x():\n    assert True\n")
    (repo / "app.py").write_text("def f(a):\n    return a == 1\n")
    _turn_on(tmp_path, VAULT_ONLY)
    for module in (test_engineer, s9_native, bounded_loop):
        monkeypatch.setattr(module.subprocess, "run", _host_run_forbidden)

    report = test_engineer.verify_regression_test_discriminates(
        repo, "tests/test_app.py", {"app.py": ""}, use_os_sandbox=False)
    assert report["discriminates"] is False and "refused" in report["reason"]
    mutant = test_engineer.run_lightweight_mutation_check(repo, "app.py", ["tests"], use_os_sandbox=False)
    assert (mutant["mutant_tested"], mutant["killed"]) == (False, False), "a refusal is not a killed mutant"
    suite = test_engineer.run_mutation_suite(repo, ["app.py"], use_os_sandbox=False)
    assert suite["mutants_tested"] == suite["mutants_killed"] == 0 and suite["mutation_score"] == 0.0
    prop = test_engineer.run_property_and_invariant_checks(
        repo, module_imports=[], invariant_checks=["True"], use_os_sandbox=False)
    assert prop["passed"] is False and prop["samples_executed"] == 0

    ok, out = s9_native._run_pytest(repo, use_os_sandbox=False)
    assert ok is False and "CONTAINMENT_REQUIRED" in out


def test_the_bounded_loop_command_is_governed(tmp_path, monkeypatch):
    from horus.quality import bounded_loop

    repo = _repo(tmp_path)
    _turn_on(tmp_path, EDIT_FRIENDLY + '\n[tools.bash]\npermission = "ask"\nsensitive_patterns = ["python3"]\n')
    monkeypatch.setattr(bounded_loop.subprocess, "run", _host_run_forbidden)
    loop = object.__new__(next(v for v in vars(bounded_loop).values()
                               if isinstance(v, type) and hasattr(v, "_run_cmd")))
    loop.repo_root, loop.command_timeout_s = repo, 5
    rc, out = loop._run_cmd(["python3", "-c", "pass"])
    assert rc == 126 and "CONFIG_RESTRICTED" in out


def test_thoth_does_not_run_a_submission_on_the_host_when_governed(tmp_path, monkeypatch):
    from horus.thoth import sandbox

    code, tests = "def f():\n    return 1\n", "import unittest\nimport mod\nclass T(unittest.TestCase):\n    def test_f(self):\n        self.assertEqual(mod.f(), 1)\n"
    _turn_on(tmp_path, VAULT_ONLY)
    monkeypatch.setattr(sandbox.subprocess, "run", _host_run_forbidden)
    with pytest.raises(sandbox.SandboxRefused, match="CONTAINMENT_REQUIRED"):  # not a failing grade
        sandbox.run_in_sandbox(code, tests, module_name="mod")


# -- a mission can check its work again after it changes


@pytest.fixture()
def counted_sandbox(monkeypatch):
    runs: list[object] = []
    monkeypatch.setattr(tools, "run_in_os_sandbox",
                        lambda cmd, *a, **k: (runs.append(cmd), (0, "1 passed", "", {"sandbox_mode": "fake"}))[1])
    return runs


def test_a_mission_can_run_its_tests_again_after_an_edit(tmp_path, monkeypatch, counted_sandbox):
    from horus.verifier import governed_verification

    repo = _repo(tmp_path)
    db, mid = _mission(tmp_path, monkeypatch)
    box = Toolbox(repo)
    assert box.run_command("pytest").startswith("exit=0")
    assert "DONE" in box.run_command("pytest"), "the same files: still a replay"
    box.apply_edit("app.py", "x = 1", "x = 2")
    assert box.run_command("pytest").startswith("exit=0"), "changed files: a new check"
    argv = ["python3", "-m", "pytest"]
    for _ in range(2):  # HORUS's own checks always need a real result
        assert governed_verification(argv, repo, use_os_sandbox=True, timeout_s=5)[0] == 0
    assert len(counted_sandbox) == 4
    store = MissionStore(db)
    store.revoke(mid)
    store.close()
    rc, _out, err, _meta = governed_verification(argv, repo, use_os_sandbox=True, timeout_s=5)
    assert rc == 126 and "REVOKED" in err and len(counted_sandbox) == 4


# -- #34: model dispatch


def test_every_command_line_client_can_be_built_and_is_guarded(tmp_path, monkeypatch):
    """`horus project tick --model` and the THOTH pilot passed a keyword OllamaChat does not have."""
    from horus.engine.ollama_chat import OllamaChat
    from horus.projects import cli as projects_cli

    seen: dict[str, object] = {}
    monkeypatch.setattr(projects_cli, "tick_scheduler", lambda conn, **k: seen.update(k) or {})
    monkeypatch.setattr(projects_cli, "_emit", lambda *a, **k: None)
    projects_cli._cmd_tick(Namespace(
        db=str(tmp_path / "h.db"), host="http://127.0.0.1:11434", timeout=1.0, model="m", project="p",
        max_tasks=1, no_sandbox=False, require_sandbox=False, json=True))
    client = seen["client"]
    assert isinstance(client, OllamaChat) and client.guard_dispatch
    source = Path(projects_cli.__file__).parents[1]
    unguarded = []
    for path in (*source.glob("engine/*.py"), *source.glob("job/*.py"), *source.glob("projects/*.py"), source / "thoth" / "cli.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            if "OllamaChat(" in line and "=" in line and "guard_dispatch=True" not in line and "list_models" not in line:
                unguarded.append(f"{path.name}: {line.strip()}")
            assert "OllamaChat(host=" not in line, path
    assert unguarded == []


def test_the_workbench_does_not_push_out_a_model_in_use(monkeypatch):
    from horus.inference.base import ProviderUnavailableError
    from horus.workbench_api import refuse_gpu_contention

    refuse_gpu_contention(["qwen3:8b"], ["qwen3:8b"])
    refuse_gpu_contention([], ["qwen3:8b"])
    refuse_gpu_contention(["other"], ["qwen3:8b"], True)
    for wanted in (["qwen3:8b"], [None]):
        with pytest.raises(ProviderUnavailableError, match="GPU contention"):
            refuse_gpu_contention(["other"], wanted)
    monkeypatch.setenv("HORUS_ALLOW_GPU_CONTEND", "1")
    refuse_gpu_contention(["other"], ["qwen3:8b"])
    with pytest.raises(ProviderUnavailableError):
        refuse_gpu_contention(["other"], ["qwen3:8b"], False)


def test_dual_compare_refuses_before_loading_beside_a_third_model(tmp_path, mock_ollama_factory):
    from horus.db import connect, init_db
    from horus.inference.base import ProviderUnavailableError
    from horus.inference.ollama import OllamaInferenceProvider
    from horus.workbench_api import dual_intelligence_compare

    conn = connect(init_db(tmp_path / "h.db"))
    try:
        with mock_ollama_factory(tags=["a:1", "b:1", "busy:1"], resident=["busy:1"]) as server:
            provider = OllamaInferenceProvider(base_url=server.base_url, allow_gpu_contend=True)
            with pytest.raises(ProviderUnavailableError, match="GPU contention"):
                dual_intelligence_compare(conn, prompt="p", model_a="a:1", model_b="b:1", ollama_provider=provider)
            assert ("POST", "/api/generate") not in server.requests_seen
    finally:
        conn.close()


def test_base_profile_still_denies_writes(tmp_path):
    """The shared fixture keeps its meaning: nothing above loosened it."""
    repo = _repo(tmp_path)
    _turn_on(tmp_path, BASE_PROFILE)
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(repo, use_os_sandbox=False).write_file("new.py", "y = 1\n")
