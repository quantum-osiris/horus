"""Learning, trajectory, and policy-integrity tests for offline flight training."""

from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from horus.flight.learning import (
    TRAINING_SEED_STRIDE,
    QLearningAgent,
    TrainingResult,
    discretize_state,
    evaluate_policy,
    load_policy,
    policy_from_dict,
    policy_to_dict,
    save_policy,
    train_policy,
)
from horus.flight.simulator import (
    FlightAction,
    FlightPhase,
    FlightState,
    FlightStatus,
    VerticalFlightSimulator,
)

_HELD_OUT_SEEDS = list(range(9000, 9010))


@pytest.fixture(scope="module")
def trained_result() -> TrainingResult:
    return train_policy(episodes=1500, seed=7)


def _run_trajectory(
    agent: QLearningAgent,
    seed: int,
    *,
    descend_in_land: bool = False,
) -> tuple[FlightState, set[FlightPhase], float]:
    simulator = VerticalFlightSimulator(seed=seed)
    action_rng = random.Random(seed + 5_000_003)
    state = simulator.reset()
    phases = {state.phase}
    maximum_altitude = state.altitude_m

    for _ in range(300):
        if descend_in_land and state.phase is FlightPhase.LAND:
            action = FlightAction.DESCEND
        else:
            action = agent.choose_action(
                discretize_state(state), action_rng, explore=False
            )
        result = simulator.step(action)
        state = result.state
        phases.add(state.phase)
        maximum_altitude = max(maximum_altitude, state.altitude_m)
        if result.done:
            break
    return state, phases, maximum_altitude


def test_preregistered_held_out_learning_acceptance(trained_result: TrainingResult) -> None:
    baseline = evaluate_policy(QLearningAgent(), _HELD_OUT_SEEDS)
    trained = evaluate_policy(trained_result.agent, _HELD_OUT_SEEDS)

    assert len(trained_result.history) == 1500
    assert trained_result.agent.training_episodes == 1500
    assert trained_result.agent.training_seed == 7
    assert trained["successes"] >= 8
    assert trained["success_rate"] > baseline["success_rate"]
    assert trained["mean_reward"] > baseline["mean_reward"]
    assert trained["seed_disjoint_from_training"] is True
    assert baseline["seed_disjoint_from_training"] is False
    for episode in trained["episode_results"]:
        if episode["outcome"] == FlightStatus.LANDED.value:
            assert {"takeoff", "hover", "land"}.issubset(episode["phases"])
            assert episode["max_altitude_m"] >= 0.8


def test_evaluation_does_not_mutate_policy() -> None:
    agent = QLearningAgent()
    before = json.dumps(policy_to_dict(agent), sort_keys=True)
    evaluate_policy(agent, [9100, 9101])
    after = json.dumps(policy_to_dict(agent), sort_keys=True)
    assert after == before


def test_evaluation_rejects_training_seed_overlap(trained_result: TrainingResult) -> None:
    first_training_seed = 7 * TRAINING_SEED_STRIDE
    with pytest.raises(ValueError, match="overlap"):
        evaluate_policy(trained_result.agent, [first_training_seed])


def test_learned_trajectory_takes_off_hovers_then_lands(trained_result: TrainingResult) -> None:
    state, phases, maximum_altitude = _run_trajectory(trained_result.agent, 9000)

    assert state.status is FlightStatus.LANDED
    assert state.reason == "soft_landing"
    assert FlightPhase.HOVER in phases
    assert FlightPhase.LAND in phases
    assert maximum_altitude >= 0.8


def test_full_descent_after_hover_causes_hard_landing(trained_result: TrainingResult) -> None:
    state, phases, _ = _run_trajectory(
        trained_result.agent,
        9000,
        descend_in_land=True,
    )

    assert FlightPhase.HOVER in phases
    assert FlightPhase.LAND in phases
    assert state.status is FlightStatus.CRASHED
    assert state.reason == "hard_landing"


def test_policy_round_trip_preserves_values_and_decisions(tmp_path: Path) -> None:
    agent = QLearningAgent(
        epsilon=0.05,
        q_values={
            (0, 1, 3, 0): [0.25, 1.5, -0.5],
            (1, 5, 3, 2): [-1.0, 0.0, 2.0],
            (2, 0, 1, 0): [3.0, 2.0, 1.0],
        },
        training_episodes=12,
        training_seed=7,
    )
    path = tmp_path / "nested" / "policy.json"
    save_policy(agent, path)
    loaded = load_policy(path)

    assert policy_to_dict(loaded) == policy_to_dict(agent)
    for key in agent.q_values:
        expected = agent.choose_action(key, random.Random(42), explore=False)
        actual = loaded.choose_action(key, random.Random(42), explore=False)
        assert actual == expected
    with pytest.raises(FileExistsError):
        save_policy(agent, path)


def test_policy_parser_rejects_unknown_fields_and_hardware_claims() -> None:
    payload = policy_to_dict(QLearningAgent())

    unknown = dict(payload)
    unknown["unexpected"] = True
    with pytest.raises(ValueError, match="fields mismatch"):
        policy_from_dict(unknown)

    hardware = dict(payload)
    hardware["hardware"] = True
    with pytest.raises(ValueError, match="hardware"):
        policy_from_dict(hardware)

    weights = dict(payload)
    weights["llm_weights_trained"] = True
    with pytest.raises(ValueError, match="LLM weight"):
        policy_from_dict(weights)


def test_policy_file_rejects_duplicate_fields(tmp_path: Path) -> None:
    path = tmp_path / "duplicate.json"
    path.write_text('{"schema": "one", "schema": "two"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate JSON field"):
        load_policy(path)


def test_policy_file_rejects_non_finite_numbers(tmp_path: Path) -> None:
    path = tmp_path / "non-finite.json"
    payload = policy_to_dict(QLearningAgent())
    payload["discount"] = float("nan")
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="non-finite|finite"):
        load_policy(path)


@pytest.mark.parametrize("action", [True, 1.0, 99])
def test_q_update_rejects_invalid_actions_without_mutation(action: object) -> None:
    agent = QLearningAgent()
    before = json.dumps(policy_to_dict(agent), sort_keys=True)
    with pytest.raises(ValueError, match="unknown flight action"):
        agent.update((0, 0, 0, 0), action, 0.0, (0, 0, 0, 0), done=True)  # type: ignore[arg-type]
    after = json.dumps(policy_to_dict(agent), sort_keys=True)
    assert after == before
