"""Resource bounds for authoritative independent-verification source digests."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest

from horus.repository import TraversalLimits
from horus.verifier import _bounded_git_output, _git_source_diff_digest, run_independent_verification


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, check=True,
    )


def test_git_digest_within_budget_matches_legacy_payload(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@horus.local")
    _git(repo, "config", "user.name", "HORUS Test")
    (repo / "a.txt").write_text("before\n", encoding="utf-8")
    _git(repo, "add", "a.txt")
    _git(repo, "commit", "-m", "baseline")
    (repo / "a.txt").write_text("after\n", encoding="utf-8")
    (repo / "untracked.txt").write_text("new\n", encoding="utf-8")

    diff = _git(repo, "diff", "HEAD").stdout
    status = _git(repo, "status", "--porcelain", "--untracked-files=all").stdout
    expected = hashlib.sha256(diff + b"\n===UNTRACKED===\n" + status).hexdigest()
    actual, is_git = _git_source_diff_digest(
        repo, limits=TraversalLimits(max_bytes=1_000_000, max_seconds=10.0),
    )
    assert is_git is True
    assert actual == expected


def test_non_git_digest_is_deterministic_and_excludes_generated_directories(tmp_path: Path) -> None:
    repo = tmp_path / "plain"
    (repo / "nested").mkdir(parents=True)
    (repo / "node_modules").mkdir()
    (repo / "a.txt").write_bytes(b"alpha\n")
    (repo / "nested" / "b.py").write_bytes(b"beta\n")
    (repo / "node_modules" / "ignored.js").write_bytes(b"not source\n")
    expected_chunks = [
        f"a.txt:{hashlib.sha256(b'alpha\n').hexdigest()}",
        f"nested/b.py:{hashlib.sha256(b'beta\n').hexdigest()}",
    ]
    expected = hashlib.sha256("\n".join(expected_chunks).encode("utf-8")).hexdigest()
    actual, is_git = _git_source_diff_digest(
        repo, limits=TraversalLimits(max_bytes=100_000, max_seconds=10.0),
    )
    assert is_git is False
    assert actual == expected


def test_sparse_non_git_file_refuses_verification_before_command_dispatch(tmp_path: Path) -> None:
    repo = tmp_path / "sparse"
    repo.mkdir()
    with (repo / "huge.bin").open("wb") as handle:
        handle.seek(3 * 1024**3)
        handle.write(b"x")
    marker = repo / "command-ran"
    with pytest.raises(ValueError, match="coverage is partial"):
        run_independent_verification(
            repo,
            task_id="bounded-sparse",
            command_argv=[
                sys.executable,
                "-c",
                "from pathlib import Path; Path('command-ran').write_text('ran')",
            ],
            use_os_sandbox=False,
            repository_limits=TraversalLimits(
                max_depth=2,
                max_files=4,
                max_directories=4,
                max_bytes=1024,
                max_file_bytes=1024,
                max_seconds=2.0,
                max_context_tokens=100,
            ),
        )
    assert not marker.exists()


def test_git_diff_over_byte_budget_fails_closed(tmp_path: Path) -> None:
    repo = tmp_path / "git-large"
    repo.mkdir()
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@horus.local")
    _git(repo, "config", "user.name", "HORUS Test")
    (repo / "large.txt").write_text("before\n", encoding="utf-8")
    _git(repo, "add", "large.txt")
    _git(repo, "commit", "-m", "baseline")
    (repo / "large.txt").write_text("x" * 20_000 + "\n", encoding="utf-8")
    # The rev-parse probe consumes five bytes (b"true\n") from the shared budget.
    with pytest.raises(ValueError, match="exceeded 4091 bytes"):
        _git_source_diff_digest(
            repo, limits=TraversalLimits(max_bytes=4096, max_seconds=10.0),
        )


def test_missing_git_binary_has_structured_coverage_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(*args, **kwargs):
        raise FileNotFoundError("git missing")

    monkeypatch.setattr("horus.verifier.subprocess.Popen", missing)
    with pytest.raises(ValueError, match="coverage is partial"):
        _bounded_git_output(tmp_path, ["status"], max_bytes=1024, timeout_s=1.0)
