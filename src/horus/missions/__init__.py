# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Native HORUS mission authorization (S11).

One signed horus.mission-manifest.v1 covers a defined engineering mission;
the enforcement boundary (capabilities.authorize_action) checks every mutating
operation against the activated mission instead of re-prompting the operator.
"""

from horus.missions.manifest import (
    MANIFEST_SCHEMA,
    MissionManifest,
    ManifestError,
    canonical_manifest_digest,
    validate_manifest,
)
from horus.missions.lifecycle import MissionState, TransitionError, transition
from horus.missions.authorization import (
    AuthorizationError,
    MissionStore,
    activate_mission,
    revoke_mission,
    cancel_mission,
    get_mission,
    sign_manifest,
    verify_signature,
)
from horus.missions.capabilities import (
    CAPABILITY_DENIED,
    NO_QUALIFIED_ENGINE,
    ActionRequest,
    ActionResult,
    EnforcementError,
    authorize_action,
)

__all__ = [
    "MANIFEST_SCHEMA",
    "MissionManifest",
    "ManifestError",
    "canonical_manifest_digest",
    "validate_manifest",
    "MissionState",
    "TransitionError",
    "transition",
    "AuthorizationError",
    "MissionStore",
    "activate_mission",
    "revoke_mission",
    "cancel_mission",
    "get_mission",
    "sign_manifest",
    "verify_signature",
    "CAPABILITY_DENIED",
    "NO_QUALIFIED_ENGINE",
    "ActionRequest",
    "ActionResult",
    "EnforcementError",
    "authorize_action",
]
