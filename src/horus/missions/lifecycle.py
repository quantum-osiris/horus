# SPDX-License-Identifier: Apache-2.0
"""Mission lifecycle states and legal transitions (S11 §12)."""

from __future__ import annotations

import enum


class MissionState(str, enum.Enum):
    DRAFT = "DRAFT"
    AWAITING_AUTHORIZATION = "AWAITING_AUTHORIZATION"
    AUTHORIZED = "AUTHORIZED"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    DELIVERING = "DELIVERING"
    COMPLETED = "COMPLETED"
    BLOCKED = "BLOCKED"
    CANCELLED = "CANCELLED"
    RECOVERING = "RECOVERING"
    ROLLED_BACK = "ROLLED_BACK"
    RECOVERY_REQUIRED = "RECOVERY_REQUIRED"


ALLOWED: dict[MissionState, frozenset[MissionState]] = {
    MissionState.DRAFT: frozenset({MissionState.AWAITING_AUTHORIZATION, MissionState.CANCELLED}),
    MissionState.AWAITING_AUTHORIZATION: frozenset({MissionState.AUTHORIZED, MissionState.CANCELLED}),
    MissionState.AUTHORIZED: frozenset({MissionState.EXECUTING, MissionState.CANCELLED}),
    MissionState.EXECUTING: frozenset({MissionState.VERIFYING, MissionState.BLOCKED, MissionState.CANCELLED}),
    MissionState.VERIFYING: frozenset({
        MissionState.DELIVERING, MissionState.COMPLETED, MissionState.RECOVERY_REQUIRED,
        MissionState.BLOCKED, MissionState.CANCELLED,
    }),
    MissionState.DELIVERING: frozenset({MissionState.COMPLETED, MissionState.BLOCKED, MissionState.RECOVERY_REQUIRED}),
    MissionState.BLOCKED: frozenset({MissionState.EXECUTING, MissionState.CANCELLED, MissionState.RECOVERY_REQUIRED}),
    MissionState.CANCELLED: frozenset({MissionState.RECOVERING}),
    MissionState.RECOVERING: frozenset({MissionState.ROLLED_BACK, MissionState.RECOVERY_REQUIRED, MissionState.CANCELLED}),
    MissionState.COMPLETED: frozenset(),
    MissionState.ROLLED_BACK: frozenset(),
    MissionState.RECOVERY_REQUIRED: frozenset({MissionState.EXECUTING, MissionState.RECOVERING, MissionState.CANCELLED}),
}


class TransitionError(ValueError):
    pass


def transition(current: MissionState, target: MissionState) -> MissionState:
    if target not in ALLOWED.get(current, frozenset()):
        raise TransitionError(f"illegal transition {current.value} -> {target.value}")
    return target
