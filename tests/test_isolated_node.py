# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Offline checks on the isolated CI launcher's policy. No binary is executed."""

import hashlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


# SHA-256 of bin/node from node-v24.22.3-linux-x64.tar.xz and actions/node-versions
# 24.22.3-43134179821. These pins must be reviewed independently of the launcher.
UPSTREAM = "a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01"
LOCAL = "acbe4b8d9153b841ed0697cbfc4f93e767386620edb745ab9358306c0a6f31aa"


@pytest.fixture
def runner(tmp_path):
    path = Path(__file__).resolve().parents[1] / "scripts" / "test_isolated.py"
    spec = importlib.util.spec_from_file_location("isolated_runner", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Isolate the runner's bindings without changing pytest's own interpreter or PATH.
    module.sys = SimpleNamespace(prefix=str(tmp_path), base_prefix=sys.base_prefix, executable=sys.executable)
    node = tmp_path / "node"
    node.write_bytes(b"unrecognized executable")
    module.shutil = SimpleNamespace(which=lambda name: str(tmp_path / name), copyfile=module.shutil.copyfile)
    module.run_in_os_sandbox = Mock()
    module.subprocess = SimpleNamespace(run=Mock(return_value=SimpleNamespace(returncode=7)))
    return module


def install_probe(runner, digest, *, rc=0, version="v24.22.3", **flags):
    # Substitute only the digest result for accepted binaries. The rejection
    # case below hashes the actual unrecognized file with SHA-256.
    runner.hashlib = Mock()
    runner.hashlib.file_digest.return_value.hexdigest.return_value = digest

    def probe(command, cwd, *, env, require_os_sandbox, allow_network, workspace_read_only):
        runner.subprocess.run.assert_not_called()
        assert command[0] == "node"
        assert require_os_sandbox and workspace_read_only and not allow_network
        binary = Path(env["PATH"].split(":")[0]) / "node"
        assert binary.is_file() and binary.parent.parent == Path(runner.sys.prefix)
        meta = {"network_isolated": True, "pid_isolated": True, "sandbox_mode": "bwrap_isolated"}
        return rc, f"{binary} {version}\n", "", meta | flags

    runner.run_in_os_sandbox.side_effect = probe


@pytest.mark.parametrize("digest", [UPSTREAM, LOCAL])
def test_pinned_node_requires_isolated_probe_before_pytest(runner, capsys, digest):
    assert runner.NODE_SHA256 == {UPSTREAM, LOCAL}
    install_probe(runner, digest)
    assert runner.main(["-x"]) == 7
    assert runner.hashlib.file_digest.call_args.args[1] == "sha256"
    runner.run_in_os_sandbox.assert_called_once()
    runner.subprocess.run.assert_called_once()
    assert f"Verified v24.22.3 sha256={digest} bwrap_isolated" in capsys.readouterr().out


def test_unknown_binary_never_reaches_probe_or_pytest(runner):
    digest = hashlib.sha256(b"unrecognized executable").hexdigest()
    with pytest.raises(SystemExit, match="Refusing unpinned Node executable") as refusal:
        runner.main([])
    assert digest in str(refusal.value)
    runner.run_in_os_sandbox.assert_not_called()
    runner.subprocess.run.assert_not_called()


@pytest.mark.parametrize("failure", [
    {"sandbox_mode": "host"},
    {"network_isolated": False},
    {"pid_isolated": False},
    {"version": "v24.22.2"},
    {"rc": 1},
])
def test_allowed_hash_does_not_override_failed_probe(runner, failure):
    install_probe(runner, UPSTREAM, **failure)
    with pytest.raises(SystemExit, match="Isolated Node check failed"):
        runner.main([])
    runner.subprocess.run.assert_not_called()
