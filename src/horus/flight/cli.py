"""`horus flight` commands for offline simulation only."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from horus.flight.learning import (
    EXECUTION_CLASS,
    QLearningAgent,
    evaluate_policy,
    load_policy,
    save_policy,
    train_policy,
    validate_seed_disjoint,
)

_HELD_OUT_SEED_START: int = 9000


def _emit(payload: Any, *, as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True, allow_nan=False))


def _error(message: str, *, as_json: bool) -> int:
    if as_json:
        _emit({"error": message}, as_json=True)
    else:
        print(f"ERROR: {message}", file=sys.stderr)
    return 2


def _labels() -> dict[str, Any]:
    return {
        "execution_class": EXECUTION_CLASS,
        "hardware": False,
        "llm_weights_trained": False,
    }


def _seed_range(start: int, count: int) -> list[int]:
    if isinstance(start, bool) or not isinstance(start, int) or start < 0:
        raise ValueError("seed must be a non-negative integer")
    if isinstance(count, bool) or not isinstance(count, int) or not 1 <= count <= 1000:
        raise ValueError("episodes must be an integer in [1, 1000]")
    return list(range(start, start + count))


def _cmd_train(args: argparse.Namespace) -> int:
    as_json = bool(args.json)
    try:
        destination = Path(args.policy_out).expanduser()
        if destination.exists():
            raise FileExistsError(f"refusing to overwrite existing policy: {destination}")
        evaluation_seeds = _seed_range(_HELD_OUT_SEED_START, args.eval_episodes)
        validate_seed_disjoint(
            training_episodes=args.episodes,
            training_seed=args.seed,
            evaluation_seeds=evaluation_seeds,
        )
        result = train_policy(episodes=args.episodes, seed=args.seed)
        baseline = evaluate_policy(QLearningAgent(), evaluation_seeds)
        evaluation = evaluate_policy(result.agent, evaluation_seeds)
        save_policy(result.agent, destination)
    except (OSError, RuntimeError, ValueError) as exc:
        return _error(str(exc), as_json=as_json)

    recent = result.history[-20:]
    payload = {
        "training_completed": True,
        "training_episodes": args.episodes,
        "training_seed": args.seed,
        "policy_out": str(destination),
        "baseline": baseline,
        "evaluation": evaluation,
        "recent_training": {
            "episodes": len(recent),
            "successes": sum(item.outcome == "landed" for item in recent),
            "mean_reward": sum(item.reward for item in recent) / len(recent),
        },
        **_labels(),
    }
    if as_json:
        _emit(payload, as_json=True)
    else:
        print(
            f"Trained {args.episodes} simulated episodes; disjoint-seed success "
            f"{evaluation['successes']}/{evaluation['episodes']} "
            f"(baseline {baseline['successes']}/{baseline['episodes']}); "
            f"policy={destination}"
        )
        print("CLASSICAL_SIMULATOR | hardware=false | llm_weights_trained=false")
    return 0


def _cmd_evaluate(args: argparse.Namespace) -> int:
    as_json = bool(args.json)
    try:
        seeds = _seed_range(args.seed, args.episodes)
        agent = load_policy(args.policy)
        payload = evaluate_policy(agent, seeds)
    except (OSError, RuntimeError, ValueError) as exc:
        return _error(str(exc), as_json=as_json)
    payload.update(_labels())
    if as_json:
        _emit(payload, as_json=True)
    else:
        label = "Disjoint-seed" if payload["seed_disjoint_from_training"] else "Simulated"
        print(
            f"{label} success {payload['successes']}/{payload['episodes']} "
            f"({payload['success_rate']:.1%}); outcomes={payload['outcomes']}"
        )
        print("CLASSICAL_SIMULATOR | hardware=false | llm_weights_trained=false")
    return 0


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register offline flight simulation commands on the root HORUS parser."""
    parser = subparsers.add_parser(
        "flight",
        help="Train and evaluate flight policies offline; no aircraft I/O",
    )
    commands = parser.add_subparsers(dest="flight_command", required=True)

    train = commands.add_parser("train", help="Train a tabular policy in the bounded simulator")
    train.add_argument("--episodes", type=int, default=1500)
    train.add_argument("--seed", type=int, default=7)
    train.add_argument("--eval-episodes", type=int, default=10)
    train.add_argument("--policy-out", required=True, help="New policy JSON path; existing files are refused")
    train.add_argument("--json", action="store_true", help="Emit JSON results")
    train.set_defaults(func=_cmd_train)

    evaluate = commands.add_parser("evaluate", help="Evaluate a saved policy on explicit simulator seeds")
    evaluate.add_argument("--policy", required=True, help="Policy JSON created by `horus flight train`")
    evaluate.add_argument("--seed", type=int, default=_HELD_OUT_SEED_START)
    evaluate.add_argument("--episodes", type=int, default=10)
    evaluate.add_argument("--json", action="store_true", help="Emit JSON results")
    evaluate.set_defaults(func=_cmd_evaluate)
