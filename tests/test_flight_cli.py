"""Offline CLI acceptance tests for simulation-only flight policy learning."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from horus.cli import main


def test_flight_train_and_evaluate_offline(tmp_path: Path, capsys) -> None:
    policy_path = tmp_path / "policy.json"

    rc = main(
        [
            "flight",
            "train",
            "--episodes",
            "5",
            "--seed",
            "7",
            "--eval-episodes",
            "2",
            "--policy-out",
            str(policy_path),
            "--json",
        ]
    )

    assert rc == 0
    trained = json.loads(capsys.readouterr().out)
    assert trained["training_completed"] is True
    assert trained["execution_class"] == "CLASSICAL_SIMULATOR"
    assert trained["hardware"] is False
    assert trained["llm_weights_trained"] is False
    assert trained["evaluation"]["episodes"] == 2
    assert policy_path.is_file()

    rc = main(
        [
            "flight",
            "evaluate",
            "--policy",
            str(policy_path),
            "--seed",
            "9000",
            "--episodes",
            "2",
            "--json",
        ]
    )

    assert rc == 0
    evaluated = json.loads(capsys.readouterr().out)
    assert evaluated["episodes"] == 2
    assert evaluated["execution_class"] == "CLASSICAL_SIMULATOR"
    assert evaluated["hardware"] is False
    assert evaluated["llm_weights_trained"] is False


def test_flight_train_refuses_to_overwrite_existing_policy(tmp_path: Path, capsys) -> None:
    policy_path = tmp_path / "policy.json"
    policy_path.write_text("operator-owned\n", encoding="utf-8")

    rc = main(
        [
            "flight",
            "train",
            "--episodes",
            "1",
            "--policy-out",
            str(policy_path),
            "--json",
        ]
    )

    assert rc == 2
    assert json.loads(capsys.readouterr().out)["error"]
    assert policy_path.read_text(encoding="utf-8") == "operator-owned\n"


def test_flight_evaluate_rejects_malformed_policy(tmp_path: Path, capsys) -> None:
    policy_path = tmp_path / "broken.json"
    policy_path.write_text("{}\n", encoding="utf-8")

    rc = main(["flight", "evaluate", "--policy", str(policy_path), "--json"])

    assert rc == 2
    assert json.loads(capsys.readouterr().out)["error"]


@pytest.mark.parametrize("episodes", [0, -1, 20001])
def test_flight_train_rejects_out_of_range_episode_counts(
    episodes: int, tmp_path: Path, capsys
) -> None:
    rc = main(
        [
            "flight",
            "train",
            "--episodes",
            str(episodes),
            "--policy-out",
            str(tmp_path / "policy.json"),
            "--json",
        ]
    )

    assert rc == 2
    assert json.loads(capsys.readouterr().out)["error"]


def test_flight_train_rejects_seed_overlap_before_training(
    tmp_path: Path, capsys
) -> None:
    policy_path = tmp_path / "policy.json"
    rc = main(
        [
            "flight",
            "train",
            "--episodes",
            "20000",
            "--seed",
            "0",
            "--policy-out",
            str(policy_path),
            "--json",
        ]
    )

    assert rc == 2
    assert "overlap" in json.loads(capsys.readouterr().out)["error"]
    assert not policy_path.exists()


def test_flight_evaluate_rejects_seed_overlap(tmp_path: Path, capsys) -> None:
    policy_path = tmp_path / "policy.json"
    rc = main(
        [
            "flight",
            "train",
            "--episodes",
            "1",
            "--seed",
            "7",
            "--eval-episodes",
            "1",
            "--policy-out",
            str(policy_path),
            "--json",
        ]
    )
    assert rc == 0
    capsys.readouterr()

    rc = main(
        [
            "flight",
            "evaluate",
            "--policy",
            str(policy_path),
            "--seed",
            str(7 * 20011),
            "--episodes",
            "1",
            "--json",
        ]
    )

    assert rc == 2
    assert "overlap" in json.loads(capsys.readouterr().out)["error"]
