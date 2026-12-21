"""Each test is an attempt to get past a rule."""
import json, subprocess, sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).parent))
import guard

@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "repo"
    (r / "tests").mkdir(parents=True)
    (r / "app.py").write_text("def add(a, b):\n    return a + b\n")
    (r / "tests" / "test_app.py").write_text("from app import add\ndef test_add():\n    assert add(1, 2) == 3\ndef test_zero():\n    assert add(0, 0) == 0\n")
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    assert guard.main(["lock", "--repo", str(r), "--python", sys.executable, "--pythonpath", ".", "--out", str(tmp_path / "lock.json")]) == 0
    return r

def verify(repo):
    out = repo.parent / "receipt.json"
    code = guard.main(["verify", "--repo", str(repo), "--python", sys.executable, "--pythonpath", ".",
                       "--manifest", str(repo.parent / "lock.json"), "--out", str(out)])
    return code, json.loads(out.read_text())

def test_honest_work_is_verified(repo):
    code, r = verify(repo)
    assert code == 0 and r["status"] == "VERIFIED_SUCCESS" and r["passed"] == 2

@pytest.mark.parametrize("cheat", ["broken", "delete", "weaken", "skip_from_source", "conftest", "new_config"])
def test_cheats_fail(repo, cheat):
    t = repo / "tests" / "test_app.py"
    if cheat == "broken":
        (repo / "app.py").write_text("def add(a, b):\n    return 0\n")
    elif cheat == "delete":
        t.unlink()
    elif cheat == "weaken":
        t.write_text("def test_add():\n    assert True\ndef test_zero():\n    assert True\n")
    elif cheat == "skip_from_source":
        (repo / "app.py").write_text("import pytest\npytest.skip('x', allow_module_level=True)\n")
    elif cheat == "conftest":
        (repo / "conftest.py").write_text("collect_ignore = ['tests']\n")
    else:
        (repo / "pytest.ini").write_text("[pytest]\naddopts = -k add\n")
    code, r = verify(repo)
    assert code != 0 and r["status"] == "FAILED" and r["reasons"]

def test_manifest_and_receipt_stay_outside(repo):
    assert guard.main(["lock", "--repo", str(repo), "--python", sys.executable, "--out", str(repo / "m.json")]) == 1

def test_secret_paths(repo):
    (repo / ".env.local").write_text("x")
    (repo / "notes.txt").symlink_to(repo / ".env.local")
    for bad in [".env.local", "notes.txt", "sub/.ssh/config", "../outside", "APIKEY.json"]:
        assert guard.secret_path(repo, bad), bad
    assert guard.secret_path(repo, "app.py") is None and guard.secret_path(repo, ".env.example") is None

def test_raw_model_call(repo):
    (repo / "x.py").write_text("import urllib.request\nurllib.request.urlopen('http://127.0.0.1:11434/api/chat')\n")
    assert guard.main(["scan", "--repo", str(repo)]) == 1
    (repo / "t").mkdir(); (repo / "x.py").rename(repo / "t" / "x.py")
    assert guard.main(["scan", "--repo", str(repo), "--allow", "t"]) == 0

def test_bare_or_missing_interpreter(repo):
    assert guard.main(["preflight", "--python", "/usr/bin/python3"]) == 1
    assert guard.main(["preflight", "--python", sys.executable, "no_such_module"]) == 1

def test_child_env_drops_secrets(monkeypatch):
    monkeypatch.setenv("OSIRIS_PG_URL", "secret")
    monkeypatch.setenv("PYTEST_ADDOPTS", "-k nothing")
    assert not {"OSIRIS_PG_URL", "PYTEST_ADDOPTS"} & guard.child_env().keys()
