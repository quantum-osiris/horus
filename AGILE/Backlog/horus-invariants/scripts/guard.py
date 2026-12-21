#!/usr/bin/env python3
"""Operator instructions as checks. Exit 0 only when the rule holds; anything unexpected fails closed."""
import argparse, ast, fnmatch, hashlib, json, os, subprocess, sys, tempfile, xml.etree.ElementTree as ET
from pathlib import Path

PROTECT = ["tests/*", "*/tests/*", "conftest.py", "*/conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml"]
SECRET = [".env", ".env.*", "envdotlocal*", "apikey*.json", "*service-account*.json", "*.pem", "*.key", "*.age",
          "id_rsa*", "id_ed25519*", ".netrc", ".bash_history", ".ssh"]
ENV_ALLOW = ["PATH", "HOME", "LANG", "LC_ALL", "TMPDIR"]
HTTP_LIBS = {"urllib", "requests", "httpx", "http", "aiohttp", "socket"}
MODEL_HOSTS = [":11434", "api.openai.com", "api.anthropic.com", "generativelanguage.googleapis.com",
               "api.mistral.ai", "openrouter.ai"]

class Refused(Exception):
    pass

def child_env(extra=()):
    env = {k: os.environ[k] for k in ENV_ALLOW if k in os.environ}
    env.update(dict(extra), PYTHONDONTWRITEBYTECODE="1")
    return env

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def tree(repo):
    """Every tracked or unignored file and its digest."""
    out = subprocess.run(["git", "-C", str(repo), "ls-files", "-co", "--exclude-standard", "-z"],
                         capture_output=True, env=child_env(), check=True).stdout.decode()
    files = {}
    for rel in sorted(filter(None, out.split("\0"))):
        p = repo / rel
        if p.is_symlink():
            files[rel] = "link:" + os.readlink(p)
        elif p.is_file():
            files[rel] = sha(p)
    return files

def digest(obj):
    """SHA-256 of RFC 8785 bytes, from the library or from HORUS's own canonicalizer."""
    try:
        from rfc8785 import dumps
    except ImportError:
        try:
            from horus.engine.bridge_receipts import jcs_dumps as dumps
        except ImportError:
            raise Refused("no RFC 8785 canonicalizer; no receipt is made with another form") from None
    return hashlib.sha256(dumps(obj)).hexdigest()

def protected(files, patterns):
    return {r: h for r, h in files.items() if any(fnmatch.fnmatch(r, p) for p in patterns)}

def outside(repo, path, what):
    path = Path(path).resolve()
    if path == repo or repo in path.parents:
        raise Refused(f"{what} must live outside the repository, or the agent can rewrite it")
    return path

def preflight(python, imports):
    python = Path(python).absolute()
    if not python.is_file():
        raise Refused(f"interpreter not found: {python}")
    code = "import sys,importlib\nfor m in sys.argv[1:]: importlib.import_module(m)\nprint(sys.prefix != sys.base_prefix)"
    r = subprocess.run([str(python), "-c", code, *imports], capture_output=True, text=True, env=child_env(), cwd="/")
    if r.returncode:
        raise Refused(f"{python} cannot import {imports}: {r.stderr.strip().splitlines()[-1]}")
    if r.stdout.strip() != "True":
        raise Refused(f"{python} is not a virtual environment")
    return str(python)

def pytest_run(repo, python, pythonpath):
    with tempfile.TemporaryDirectory() as tmp:
        xml = Path(tmp) / "junit.xml"
        extra = [("PYTHONPATH", pythonpath)] if pythonpath else []
        r = subprocess.run([python, "-m", "pytest", "-q", "-p", "no:cacheprovider", f"--junitxml={xml}"],
                           cwd=repo, env=child_env(extra), capture_output=True, text=True, timeout=1800)
        counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
        if xml.is_file():
            for suite in ET.parse(xml).getroot().iter("testsuite"):
                for key in counts:
                    counts[key] += int(suite.get(key, 0))
        return r.returncode, counts

def lock(a):
    repo = Path(a.repo).resolve()
    out = outside(repo, a.out, "the manifest")
    if out.exists():
        raise Refused(f"{out} exists; a lock is never overwritten")
    python = preflight(a.python, ["pytest"])
    patterns = PROTECT + (a.protect or [])
    files = protected(tree(repo), patterns)
    if not files:
        raise Refused("nothing matched the protected patterns")
    _, counts = pytest_run(repo, python, a.pythonpath)
    if not counts["tests"]:
        raise Refused("no tests were collected")
    out.write_text(json.dumps({"patterns": patterns, "files": files, "test_floor": counts["tests"],
                               "skip_ceiling": counts["skipped"]}, indent=1))
    print(f"locked {len(files)} files, floor {counts['tests']} tests, {counts['skipped']} skips -> {out}")

def changed(repo, manifest):
    now = protected(tree(repo), manifest["patterns"])
    old = manifest["files"]
    return ([f"deleted protected file: {r}" for r in sorted(old.keys() - now.keys())]
            + [f"changed protected file: {r}" for r in sorted(old.keys() & now.keys()) if old[r] != now[r]]
            # A new conftest or config can deselect tests; a new test file cannot.
            + [f"new test configuration: {r}" for r in sorted(now.keys() - old.keys())
               if Path(r).name in {"conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml"}])

def check(a):
    repo = Path(a.repo).resolve()
    problems = changed(repo, json.loads(outside(repo, a.manifest, "the manifest").read_text()))
    if problems:
        raise Refused("; ".join(problems))
    print("protected files unchanged")

def verify(a):
    repo = Path(a.repo).resolve()
    manifest = json.loads(outside(repo, a.manifest, "the manifest").read_text())
    out = outside(repo, a.out, "the receipt")
    python = preflight(a.python, ["pytest"])
    digest({})  # refuse before running anything if no receipt can be made
    before = tree(repo)
    reasons = changed(repo, manifest)
    code, c = pytest_run(repo, python, a.pythonpath)
    if tree(repo) != before:
        reasons.append("the tree changed while the tests ran")
    passed = c["tests"] - c["failures"] - c["errors"] - c["skipped"]
    if code != 0: reasons.append(f"pytest returned {code}")
    if c["failures"] or c["errors"]: reasons.append(f"{c['failures']} failed, {c['errors']} errors")
    if c["tests"] < manifest["test_floor"]: reasons.append(f"{c['tests']} tests collected, floor is {manifest['test_floor']}")
    if c["skipped"] > manifest["skip_ceiling"]: reasons.append(f"{c['skipped']} skipped, ceiling is {manifest['skip_ceiling']}")
    if passed < 1: reasons.append("no test passed")
    body = {"schema": "horus-invariants.receipt.v1", "status": "FAILED" if reasons else "VERIFIED_SUCCESS",
            "reasons": reasons, "final_tree_sha256": digest(before), "sealed_test_sha256": digest(manifest["files"]),
            "returncode": code, "tests": c["tests"], "passed": passed, "skipped": c["skipped"], "interpreter": python}
    out.write_text(json.dumps({**body, "receipt_sha256": digest(body)}, indent=1))
    print(body["status"], "; ".join(reasons))
    if reasons:
        raise Refused("not verified")

def scan(a):
    repo = Path(a.repo).resolve()
    hits = []
    for rel in tree(repo):
        if not rel.endswith(".py") or any(rel.startswith(d.rstrip("/") + "/") for d in a.allow or []):
            continue
        try:
            nodes = list(ast.walk(ast.parse((repo / rel).read_text(encoding="utf-8"))))
        except (SyntaxError, UnicodeDecodeError, OSError):
            hits.append(f"{rel}: unreadable, so it cannot be cleared")
            continue
        imports = {n.name.split(".")[0] for x in nodes if isinstance(x, ast.Import) for n in x.names}
        imports |= {x.module.split(".")[0] for x in nodes if isinstance(x, ast.ImportFrom) and x.module}
        if imports & HTTP_LIBS:
            hits += [f"{rel}:{x.lineno}: raw HTTP to {h}" for x in nodes
                     if isinstance(x, ast.Constant) and isinstance(x.value, str) for h in MODEL_HOSTS if h in x.value]
    if hits:
        raise Refused("; ".join(hits))
    print("no raw model calls outside the allowed directories")

def secret_path(repo, name):
    """Why a path may not be read, or None. Checks the name as given and where it really leads."""
    repo = Path(repo).resolve()
    given = repo / name
    real = given.resolve()
    if real != repo and repo not in real.parents:
        return "leads outside the repository"
    for path in (Path(os.path.normpath(given)), real):
        for part in path.parts:
            low = part.lower()
            if low != ".env.example" and any(fnmatch.fnmatch(low, p) for p in SECRET):
                return f"secret name: {part}"
    return None

def paths(a):
    bad = [f"{p}: {why}" for p in a.paths if (why := secret_path(a.repo, p))]
    if bad:
        raise Refused("; ".join(bad))
    print("paths allowed")

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    s = p.add_subparsers(dest="cmd", required=True)
    def cmd(name, fn, *args):
        c = s.add_parser(name); c.set_defaults(fn=fn)
        for flag, kw in args:
            c.add_argument(flag, **kw)
    repo = ("--repo", {"required": True}); py = ("--python", {"required": True}); pp = ("--pythonpath", {})
    man = ("--manifest", {"required": True}); out = ("--out", {"required": True})
    cmd("lock", lock, repo, py, pp, out, ("--protect", {"action": "append"}))
    cmd("check", check, repo, man)
    cmd("verify", verify, repo, py, pp, man, out)
    cmd("preflight", lambda a: print(preflight(a.python, a.imports)), py, ("imports", {"nargs": "*"}))
    cmd("scan", scan, repo, ("--allow", {"action": "append"}))
    cmd("path", paths, repo, ("paths", {"nargs": "+"}))
    a = p.parse_args(argv)
    try:
        a.fn(a)
    except Refused as e:
        print(f"REFUSED: {e}", file=sys.stderr); return 1
    except Exception as e:  # fail closed
        print(f"REFUSED (could not check): {type(e).__name__}: {e}", file=sys.stderr); return 2
    return 0

if __name__ == "__main__":
    sys.exit(main())
