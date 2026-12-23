"""Bounded vertical-flight dynamics for offline policy learning.

This is a generic point-mass simulator. It has no aircraft, network, or file I/O
and is not a model of any specific commercial drone.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from enum import Enum, IntEnum
from typing import Final

DT_S: Final = 0.1
GRAVITY_MPS2: Final = 9.81
DRAG_PER_S: Final = 0.6
TARGET_ALTITUDE_M: Final = 1.0
POSITION_TOLERANCE_M: Final = 0.2
HOVER_SPEED_TOLERANCE_MPS: Final = 0.6
HOVER_REQUIRED_S: Final = 2.0
MAX_ALTITUDE_M: Final = 3.0
MAX_ABS_SPEED_MPS: Final = 2.5
MAX_LANDING_SPEED_MPS: Final = 0.8
MAX_EPISODE_S: Final = 30.0
THRUST_ACCELERATIONS_MPS2: Final = (7.0, 9.81, 12.5)


class FlightAction(IntEnum):
    """Discrete collective-thrust commands available to the learning agent."""

    DESCEND = 0
    HOLD = 1
    CLIMB = 2


class FlightPhase(str, Enum):
    TAKEOFF = "takeoff"
    HOVER = "hover"
    LAND = "land"


class FlightStatus(str, Enum):
    ACTIVE = "active"
    LANDED = "landed"
    CRASHED = "crashed"
    TIMEOUT = "timeout"
    OUT_OF_BOUNDS = "out_of_bounds"


@dataclass(frozen=True)
class FlightState:
    altitude_m: float = 0.0
    vertical_speed_mps: float = 0.0
    elapsed_s: float = 0.0
    hover_elapsed_s: float = 0.0
    phase: FlightPhase = FlightPhase.TAKEOFF
    status: FlightStatus = FlightStatus.ACTIVE
    reason: str = ""

    @property
    def active(self) -> bool:
        return self.status is FlightStatus.ACTIVE


@dataclass(frozen=True)
class FlightStep:
    state: FlightState
    reward: float
    done: bool


def _finite(value: float, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{field} must be a finite number")
    return float(value)


class VerticalFlightSimulator:
    """Semi-implicit Euler simulation with a fixed safety envelope."""

    def __init__(
        self,
        *,
        seed: int = 0,
        wind_accel_mps2: float = 0.25,
        max_episode_s: float = MAX_EPISODE_S,
    ) -> None:
        if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
            raise ValueError("seed must be a non-negative integer")
        self._wind = _finite(wind_accel_mps2, "wind_accel_mps2")
        if self._wind < 0 or self._wind > GRAVITY_MPS2:
            raise ValueError("wind_accel_mps2 must be between 0 and gravity")
        self._max_episode_s = _finite(max_episode_s, "max_episode_s")
        if not 0 < self._max_episode_s <= 120:
            raise ValueError("max_episode_s must be in (0, 120]")
        self._seed = seed
        self._rng = random.Random(seed)
        self._state = FlightState()

    @property
    def state(self) -> FlightState:
        return self._state

    @property
    def max_episode_s(self) -> float:
        return self._max_episode_s

    def reset(self) -> FlightState:
        """Reset to the grounded, stationary takeoff state and replay the seed."""
        self._rng.seed(self._seed)
        self._state = FlightState()
        return self._state

    def step(self, action: FlightAction | int) -> FlightStep:
        """Apply one collective-thrust command for DT_S seconds."""
        current = self._state
        if not current.active:
            raise RuntimeError("cannot step a terminated episode")
        try:
            if isinstance(action, bool) or not isinstance(action, int):
                raise ValueError("action must be an integer")
            command = FlightAction(action)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"unknown flight action: {action!r}") from exc

        wind = self._rng.uniform(-self._wind, self._wind)
        acceleration = (
            THRUST_ACCELERATIONS_MPS2[command]
            - GRAVITY_MPS2
            - DRAG_PER_S * current.vertical_speed_mps
            + wind
        )
        speed = current.vertical_speed_mps + acceleration * DT_S
        altitude = current.altitude_m + speed * DT_S
        elapsed = current.elapsed_s + DT_S
        phase = current.phase
        hover_elapsed = current.hover_elapsed_s
        status = FlightStatus.ACTIVE
        reason = ""
        reward = 0.0

        if altitude <= 0 and phase is FlightPhase.LAND:
            altitude = 0.0
            if speed < -MAX_LANDING_SPEED_MPS:
                status = FlightStatus.CRASHED
                reason = "hard_landing"
                reward = -100.0
            else:
                status = FlightStatus.LANDED
                reason = "soft_landing"
                reward = 100.0
        elif altitude <= 0 and current.altitude_m > 0:
            altitude = 0.0
            status = FlightStatus.CRASHED
            reason = "premature_landing"
            reward = -50.0
        elif altitude <= 0:
            altitude = 0.0
            speed = 0.0

        if status is FlightStatus.ACTIVE and abs(speed) > MAX_ABS_SPEED_MPS:
            status = FlightStatus.OUT_OF_BOUNDS
            reason = "speed_limit"
            reward = -100.0
        if status is FlightStatus.ACTIVE and altitude > MAX_ALTITUDE_M:
            status = FlightStatus.OUT_OF_BOUNDS
            reason = "ceiling"
            reward = -100.0

        if status is FlightStatus.ACTIVE and phase is FlightPhase.TAKEOFF:
            if (
                altitude >= TARGET_ALTITUDE_M - POSITION_TOLERANCE_M
                and abs(speed) <= HOVER_SPEED_TOLERANCE_MPS
            ):
                phase = FlightPhase.HOVER
                hover_elapsed = 0.0
        elif status is FlightStatus.ACTIVE and phase is FlightPhase.HOVER:
            in_hover_zone = (
                abs(altitude - TARGET_ALTITUDE_M) <= POSITION_TOLERANCE_M
                and abs(speed) <= HOVER_SPEED_TOLERANCE_MPS
            )
            if in_hover_zone:
                hover_elapsed += DT_S
            else:
                hover_elapsed = max(0.0, hover_elapsed - DT_S)
            if hover_elapsed >= HOVER_REQUIRED_S - 1e-9:
                phase = FlightPhase.LAND
                hover_elapsed = HOVER_REQUIRED_S

        if status is FlightStatus.ACTIVE:
            if current.phase is FlightPhase.TAKEOFF:
                reward = 0.5 - abs(altitude - TARGET_ALTITUDE_M) - 0.05 * abs(speed)
            elif current.phase is FlightPhase.HOVER:
                in_hover_zone = (
                    abs(altitude - TARGET_ALTITUDE_M) <= POSITION_TOLERANCE_M
                    and abs(speed) <= HOVER_SPEED_TOLERANCE_MPS
                )
                reward = (1.5 if in_hover_zone else -0.5) - 0.5 * abs(
                    altitude - TARGET_ALTITUDE_M
                ) - 0.05 * abs(speed)
            else:
                reward = (
                    0.2
                    - 0.1 * altitude
                    - 0.05 * abs(speed)
                    + (0.2 if speed < 0 else -0.2)
                )
            if phase is not current.phase:
                reward += 10.0
            if command is not FlightAction.HOLD:
                reward -= 0.01

        if status is FlightStatus.ACTIVE and elapsed >= self._max_episode_s - 1e-9:
            status = FlightStatus.TIMEOUT
            reason = "time_limit"
            reward = -50.0

        next_state = FlightState(
            altitude_m=altitude,
            vertical_speed_mps=speed,
            elapsed_s=elapsed,
            hover_elapsed_s=hover_elapsed,
            phase=phase,
            status=status,
            reason=reason,
        )
        self._state = next_state
        return FlightStep(state=next_state, reward=reward, done=not next_state.active)
