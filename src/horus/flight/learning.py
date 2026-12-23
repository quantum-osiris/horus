"""Tabular Q-learning and strict policy persistence for the flight simulator."""

from __future__ import annotations

import bisect
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Sequence

from horus.flight.simulator import (
    DT_S,
    MAX_EPISODE_S,
    FlightAction,
    FlightPhase,
    FlightState,
    FlightStatus,
    VerticalFlightSimulator,
)

POLICY_SCHEMA: str = "horus.flight-policy.v1"
POLICY_ALGORITHM: str = "tabular_q_learning"
EXECUTION_CLASS: str = "CLASSICAL_SIMULATOR"
MAX_POLICY_BYTES: int = 8 * 1024 * 1024
TRAINING_SEED_STRIDE: int = 20011

StateKey = tuple[int, int, int, int]
_SPEED_BINS: tuple[float, ...] = (-1.5, -0.75, -0.3, 0.3, 0.75, 1.5)
_PHASE_BINS: dict[FlightPhase, int] = {
    FlightPhase.TAKEOFF: 0,
    FlightPhase.HOVER: 1,
    FlightPhase.LAND: 2,
}
_POLICY_FIELDS: frozenset[str] = frozenset(
    {
        "schema",
        "algorithm",
        "execution_class",
        "hardware",
        "llm_weights_trained",
        "learning_rate",
        "discount",
        "epsilon",
        "min_epsilon",
        "epsilon_decay",
        "training_episodes",
        "training_seed",
        "q_values",
    }
)


@dataclass(frozen=True)
class EpisodeRecord:
    episode: int
    reward: float
    steps: int
    outcome: str
    epsilon: float


@dataclass(frozen=True)
class TrainingResult:
    agent: "QLearningAgent"
    history: tuple[EpisodeRecord, ...]


def _finite(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    return float(value)


def _non_negative_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{field} must be a non-negative integer")
    return value


def _validate_key(key: StateKey) -> StateKey:
    if not isinstance(key, tuple) or len(key) != 4:
        raise ValueError("state key must contain four integers")
    limits = (2, 15, 6, 4)
    for value, maximum in zip(key, limits, strict=True):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
            raise ValueError("state key value is outside its discretized range")
    return key


def discretize_state(state: FlightState) -> StateKey:
    """Map continuous simulator state onto the tabular agent's state key."""
    altitude_bin = min(15, max(0, int(state.altitude_m / 0.2)))
    speed_bin = bisect.bisect_left(_SPEED_BINS, state.vertical_speed_mps)
    hover_bin = (
        min(4, int(state.hover_elapsed_s / 0.5))
        if state.phase is FlightPhase.HOVER
        else 0
    )
    return (_PHASE_BINS[state.phase], altitude_bin, speed_bin, hover_bin)


class QLearningAgent:
    """A small tabular Q-learning policy; it does not modify LLM weights."""

    def __init__(
        self,
        *,
        learning_rate: float = 0.25,
        discount: float = 0.95,
        epsilon: float = 1.0,
        min_epsilon: float = 0.05,
        epsilon_decay: float = 0.995,
        q_values: dict[StateKey, list[float]] | None = None,
        training_episodes: int = 0,
        training_seed: int | None = None,
    ) -> None:
        self.learning_rate = _finite(learning_rate, "learning_rate")
        self.discount = _finite(discount, "discount")
        self.epsilon = _finite(epsilon, "epsilon")
        self.min_epsilon = _finite(min_epsilon, "min_epsilon")
        self.epsilon_decay = _finite(epsilon_decay, "epsilon_decay")
        if not 0 < self.learning_rate <= 1:
            raise ValueError("learning_rate must be in (0, 1]")
        if not 0 <= self.discount <= 1:
            raise ValueError("discount must be in [0, 1]")
        if not 0 <= self.min_epsilon <= self.epsilon <= 1:
            raise ValueError("epsilon values must satisfy 0 <= min_epsilon <= epsilon <= 1")
        if not 0 < self.epsilon_decay <= 1:
            raise ValueError("epsilon_decay must be in (0, 1]")
        self.training_episodes = _non_negative_int(training_episodes, "training_episodes")
        if training_seed is not None:
            training_seed = _non_negative_int(training_seed, "training_seed")
        self.training_seed = training_seed
        self.q_values: dict[StateKey, list[float]] = {}
        for key, values in (q_values or {}).items():
            checked_key = _validate_key(key)
            if not isinstance(values, list) or len(values) != len(FlightAction):
                raise ValueError("each Q-value entry must contain three numbers")
            self.q_values[checked_key] = [
                _finite(value, "Q value") for value in values
            ]

    def _values(self, key: StateKey) -> list[float]:
        checked = _validate_key(key)
        return self.q_values.setdefault(checked, [0.0] * len(FlightAction))

    def choose_action(
        self,
        key: StateKey,
        rng: random.Random,
        *,
        explore: bool,
    ) -> FlightAction:
        values = self.q_values.get(_validate_key(key), [0.0] * len(FlightAction))
        if explore and rng.random() < self.epsilon:
            return FlightAction(rng.randrange(len(values)))
        best = max(values)
        candidates = [index for index, value in enumerate(values) if value == best]
        return FlightAction(rng.choice(candidates))

    def update(
        self,
        key: StateKey,
        action: FlightAction,
        reward: float,
        next_key: StateKey,
        *,
        done: bool,
    ) -> None:
        checked_reward = _finite(reward, "reward")
        try:
            if isinstance(action, bool) or not isinstance(action, int):
                raise ValueError("action must be an integer")
            command = FlightAction(action)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"unknown flight action: {action!r}") from exc
        values = self._values(key)
        future = 0.0 if done else max(self._values(next_key))
        target = checked_reward + self.discount * future
        index = int(command)
        values[index] += self.learning_rate * (target - values[index])

    def decay_epsilon(self) -> None:
        self.epsilon = max(self.min_epsilon, self.epsilon * self.epsilon_decay)


def _validate_training_arguments(episodes: int, seed: int, max_steps: int) -> None:
    if isinstance(episodes, bool) or not isinstance(episodes, int) or not 1 <= episodes <= 20000:
        raise ValueError("episodes must be an integer in [1, 20000]")
    _non_negative_int(seed, "seed")
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) or not 1 <= max_steps <= 1000:
        raise ValueError("max_steps must be an integer in [1, 1000]")


def _evaluation_seed_tuple(seeds: Sequence[int]) -> tuple[int, ...]:
    if not isinstance(seeds, Sequence) or isinstance(seeds, (str, bytes)) or not seeds:
        raise ValueError("seeds must be a non-empty sequence")
    if len(seeds) > 1000:
        raise ValueError("at most 1000 evaluation seeds are allowed")
    return tuple(_non_negative_int(seed, "seed") for seed in seeds)


def validate_seed_disjoint(
    *,
    training_episodes: int,
    training_seed: int,
    evaluation_seeds: Sequence[int],
) -> tuple[int, ...]:
    """Reject evaluation seeds that reuse any training simulator seed."""
    _validate_training_arguments(training_episodes, training_seed, 300)
    checked = _evaluation_seed_tuple(evaluation_seeds)
    first_training_seed = training_seed * TRAINING_SEED_STRIDE
    last_training_seed = first_training_seed + training_episodes - 1
    overlap = sorted(
        {
            seed
            for seed in checked
            if first_training_seed <= seed <= last_training_seed
        }
    )
    if overlap:
        raise ValueError(f"evaluation seeds overlap training simulator seeds: {overlap[:8]}")
    return checked


def train_policy(
    *,
    episodes: int = 1500,
    seed: int = 7,
    max_steps: int = 300,
) -> TrainingResult:
    """Train from simulated episodes and return the policy plus every episode record."""
    _validate_training_arguments(episodes, seed, max_steps)
    agent = QLearningAgent()
    action_rng = random.Random(seed + 1_000_003)
    history: list[EpisodeRecord] = []
    episode_limit_s = min(MAX_EPISODE_S, max_steps * DT_S)

    for episode in range(episodes):
        simulator = VerticalFlightSimulator(
            seed=seed * TRAINING_SEED_STRIDE + episode,
            max_episode_s=episode_limit_s,
        )
        state = simulator.reset()
        total_reward = 0.0
        steps = 0
        for steps in range(1, max_steps + 1):
            key = discretize_state(state)
            action = agent.choose_action(key, action_rng, explore=True)
            result = simulator.step(action)
            agent.update(
                key,
                action,
                result.reward,
                discretize_state(result.state),
                done=result.done,
            )
            total_reward += result.reward
            state = result.state
            if result.done:
                break
        if state.active:
            raise RuntimeError("simulation episode ended without a terminal state")
        agent.decay_epsilon()
        history.append(
            EpisodeRecord(
                episode=episode,
                reward=total_reward,
                steps=steps,
                outcome=state.status.value,
                epsilon=agent.epsilon,
            )
        )

    agent.training_episodes = episodes
    agent.training_seed = seed
    return TrainingResult(agent=agent, history=tuple(history))


def evaluate_policy(
    agent: QLearningAgent,
    seeds: Sequence[int],
    *,
    max_steps: int = 300,
) -> dict[str, Any]:
    """Evaluate greedy policy decisions on explicit, reproducible simulator seeds."""
    checked_seeds = _evaluation_seed_tuple(seeds)
    if isinstance(max_steps, bool) or not isinstance(max_steps, int) or not 1 <= max_steps <= 1000:
        raise ValueError("max_steps must be an integer in [1, 1000]")
    if agent.training_episodes:
        if agent.training_seed is None:
            raise ValueError("trained policy is missing its training seed")
        checked_seeds = validate_seed_disjoint(
            training_episodes=agent.training_episodes,
            training_seed=agent.training_seed,
            evaluation_seeds=checked_seeds,
        )
    episode_limit_s = min(MAX_EPISODE_S, max_steps * DT_S)
    results: list[dict[str, Any]] = []
    outcomes: dict[str, int] = {}

    for seed in checked_seeds:
        simulator = VerticalFlightSimulator(seed=seed, max_episode_s=episode_limit_s)
        action_rng = random.Random(seed + 5_000_003)
        state = simulator.reset()
        phases = {state.phase}
        maximum_altitude = state.altitude_m
        total_reward = 0.0
        steps = 0
        for steps in range(1, max_steps + 1):
            action = agent.choose_action(
                discretize_state(state),
                action_rng,
                explore=False,
            )
            result = simulator.step(action)
            total_reward += result.reward
            state = result.state
            phases.add(state.phase)
            maximum_altitude = max(maximum_altitude, state.altitude_m)
            if result.done:
                break
        if state.active:
            raise RuntimeError("evaluation episode ended without a terminal state")
        outcome = state.status.value
        outcomes[outcome] = outcomes.get(outcome, 0) + 1
        results.append(
            {
                "seed": seed,
                "outcome": outcome,
                "reason": state.reason,
                "reward": total_reward,
                "steps": steps,
                "phases": sorted(phase.value for phase in phases),
                "max_altitude_m": maximum_altitude,
            }
        )

    successes = outcomes.get(FlightStatus.LANDED.value, 0)
    count = len(results)
    return {
        "episodes": count,
        "seed_disjoint_from_training": bool(agent.training_episodes),
        "successes": successes,
        "success_rate": successes / count,
        "mean_reward": sum(item["reward"] for item in results) / count,
        "mean_steps": sum(item["steps"] for item in results) / count,
        "outcomes": dict(sorted(outcomes.items())),
        "episode_results": results,
    }


def policy_to_dict(agent: QLearningAgent) -> dict[str, Any]:
    return {
        "schema": POLICY_SCHEMA,
        "algorithm": POLICY_ALGORITHM,
        "execution_class": EXECUTION_CLASS,
        "hardware": False,
        "llm_weights_trained": False,
        "learning_rate": agent.learning_rate,
        "discount": agent.discount,
        "epsilon": agent.epsilon,
        "min_epsilon": agent.min_epsilon,
        "epsilon_decay": agent.epsilon_decay,
        "training_episodes": agent.training_episodes,
        "training_seed": agent.training_seed,
        "q_values": [
            {"state": list(key), "values": agent.q_values[key]}
            for key in sorted(agent.q_values)
        ],
    }


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-finite JSON number: {value}")


def policy_from_dict(payload: Any) -> QLearningAgent:
    """Parse a policy fail-closed, rejecting unknown fields and hardware claims."""
    if not isinstance(payload, dict):
        raise ValueError("policy must be a JSON object")
    fields = set(payload)
    if fields != _POLICY_FIELDS:
        missing = sorted(_POLICY_FIELDS - fields)
        unknown = sorted(fields - _POLICY_FIELDS)
        raise ValueError(f"policy fields mismatch; missing={missing}, unknown={unknown}")
    if payload["schema"] != POLICY_SCHEMA or payload["algorithm"] != POLICY_ALGORITHM:
        raise ValueError("unsupported policy schema or algorithm")
    if payload["execution_class"] != EXECUTION_CLASS:
        raise ValueError("policy execution class must be CLASSICAL_SIMULATOR")
    if payload["hardware"] is not False or payload["llm_weights_trained"] is not False:
        raise ValueError("simulation policy cannot claim hardware execution or LLM weight training")

    raw_q_values = payload["q_values"]
    if not isinstance(raw_q_values, list):
        raise ValueError("q_values must be a list")
    q_values: dict[StateKey, list[float]] = {}
    for entry in raw_q_values:
        if not isinstance(entry, dict) or set(entry) != {"state", "values"}:
            raise ValueError("each q_values entry must contain only state and values")
        raw_key = entry["state"]
        if not isinstance(raw_key, list) or len(raw_key) != 4:
            raise ValueError("policy state must be a four-item list")
        key = _validate_key(tuple(raw_key))
        if key in q_values:
            raise ValueError("duplicate policy state")
        values = entry["values"]
        if not isinstance(values, list) or len(values) != len(FlightAction):
            raise ValueError("policy values must contain three numbers")
        q_values[key] = [_finite(value, "Q value") for value in values]

    return QLearningAgent(
        learning_rate=payload["learning_rate"],
        discount=payload["discount"],
        epsilon=payload["epsilon"],
        min_epsilon=payload["min_epsilon"],
        epsilon_decay=payload["epsilon_decay"],
        training_episodes=payload["training_episodes"],
        training_seed=payload["training_seed"],
        q_values=q_values,
    )


def save_policy(agent: QLearningAgent, path: str | Path) -> Path:
    """Create a new policy file without overwriting an existing file."""
    destination = Path(path).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    serialized = json.dumps(policy_to_dict(agent), indent=2, sort_keys=True, allow_nan=False) + "\n"
    with destination.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(serialized)
    return destination


def load_policy(path: str | Path) -> QLearningAgent:
    source = Path(path).expanduser()
    if source.stat().st_size > MAX_POLICY_BYTES:
        raise ValueError("policy file exceeds the 8 MiB limit")
    payload = json.loads(
        source.read_text(encoding="utf-8"),
        object_pairs_hook=_unique_object,
        parse_constant=_reject_json_constant,
    )
    return policy_from_dict(payload)
