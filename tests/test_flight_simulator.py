"""Safety-envelope tests for the generic vertical-flight simulator."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from horus.flight.simulator import (
    FlightAction,
    FlightPhase,
    FlightState,
    FlightStatus,
    FlightStep,
    VerticalFlightSimulator,
)


def _run_until_done(
    simulator: VerticalFlightSimulator,
    choose_action: Callable[[FlightState], FlightAction],
) -> FlightStep:
    for _ in range(300):
        result = simulator.step(choose_action(simulator.state))
        if result.done:
            return result
    raise AssertionError("episode did not terminate within 300 steps")


def test_ground_hold_and_initial_climb() -> None:
    simulator = VerticalFlightSimulator(seed=0, wind_accel_mps2=0)
    assert simulator.reset().altitude_m == 0

    held = simulator.step(FlightAction.HOLD)
    assert held.state.altitude_m == 0
    assert held.state.vertical_speed_mps == 0
    assert held.done is False

    climbed = simulator.step(FlightAction.CLIMB)
    assert climbed.state.altitude_m > 0
    assert climbed.state.vertical_speed_mps > 0


def test_reset_restores_ground_state_and_seed_without_state_injection() -> None:
    simulator = VerticalFlightSimulator(seed=42, wind_accel_mps2=0.25)
    first = simulator.step(FlightAction.CLIMB)
    simulator.step(FlightAction.HOLD)

    assert simulator.reset() == FlightState()
    assert simulator.step(FlightAction.CLIMB) == first
    with pytest.raises(TypeError):
        simulator.reset(FlightState(phase=FlightPhase.LAND))


def test_ceiling_limit_is_reachable_without_state_injection() -> None:
    simulator = VerticalFlightSimulator(seed=0, wind_accel_mps2=0)
    simulator.reset()
    result = _run_until_done(
        simulator,
        lambda state: (
            FlightAction.CLIMB if state.vertical_speed_mps < 1.0 else FlightAction.HOLD
        ),
    )

    assert result.state.status is FlightStatus.OUT_OF_BOUNDS
    assert result.state.reason == "ceiling"
    with pytest.raises(RuntimeError, match="terminated"):
        simulator.step(FlightAction.HOLD)


def test_speed_limit_is_reachable_without_state_injection() -> None:
    simulator = VerticalFlightSimulator(seed=0, wind_accel_mps2=0)
    simulator.reset()
    result = _run_until_done(simulator, lambda state: FlightAction.CLIMB)

    assert result.state.status is FlightStatus.OUT_OF_BOUNDS
    assert result.state.reason == "speed_limit"


def test_premature_landing_is_reachable_without_state_injection() -> None:
    simulator = VerticalFlightSimulator(seed=0, wind_accel_mps2=0)
    simulator.reset()
    simulator.step(FlightAction.CLIMB)
    result = _run_until_done(simulator, lambda state: FlightAction.DESCEND)

    assert result.state.status is FlightStatus.CRASHED
    assert result.state.reason == "premature_landing"


def test_timeout_is_reachable_from_the_ground() -> None:
    simulator = VerticalFlightSimulator(seed=0, wind_accel_mps2=0, max_episode_s=0.3)
    simulator.reset()
    result = _run_until_done(simulator, lambda state: FlightAction.HOLD)

    assert result.state.status is FlightStatus.TIMEOUT
    assert result.state.reason == "time_limit"
    assert result.state.elapsed_s >= 0.3


@pytest.mark.parametrize("action", [99, True, False, 1.0, 0.0])
def test_invalid_actions_fail_closed(action: object) -> None:
    simulator = VerticalFlightSimulator(seed=0)
    with pytest.raises(ValueError, match="unknown flight action"):
        simulator.step(action)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"seed": -1},
        {"wind_accel_mps2": -0.1},
        {"wind_accel_mps2": float("nan")},
        {"max_episode_s": 0},
    ],
)
def test_invalid_constructor_arguments_fail_closed(kwargs: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        VerticalFlightSimulator(**kwargs)  # type: ignore[arg-type]
