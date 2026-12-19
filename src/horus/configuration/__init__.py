# SPDX-License-Identifier: Apache-2.0
"""HORUS configuration package (HORUS-CONFIG-001 / spec HORUS-CONFIG-001).

Vibe-compatible TOML profile -> validated HORUS configuration.

Design principle: configuration expresses preferences and restrictions. It
never independently grants execution authority. The mission boundary
(``horus.missions.capabilities.authorize_action``) remains the single
authorization mechanism; :mod:`horus.configuration.policy` composes
configuration restrictions *under* it.
"""

from horus.configuration.models import (
    CONFIG_SCHEMA_VERSION,
    PERMISSION_VALUES,
    EffectiveConfiguration,
    ModelAvailability,
    ModelDef,
    ProviderDef,
    SessionLoggingPrefs,
    ToolPermissionDef,
    TuiPreferences,
    UnsupportedSetting,
    UtilityModelSlots,
)
from horus.configuration.schema import (
    ConfigError,
    ConfigSchemaError,
    ConfigSemanticError,
    ConfigSyntaxError,
)
from horus.configuration.loader import load_toml_file, parse_toml_bytes
from horus.configuration.vibe_adapter import (
    ModelRegistryReport,
    TuiPreferenceResolution,
    VibeProfileAdapter,
)
from horus.configuration.validator import (
    ConfigurationPreview,
    RuntimeValidationReport,
    preview,
    validate_runtime,
    validate_semantics,
    validate_syntax,
)
from horus.configuration.policy import (
    CONFIG_RESTRICTED,
    CONTAINMENT_REQUIRED,
    ConfigurationPolicy,
    configuration_change_expands_permissions,
)

__all__ = [
    "CONFIG_RESTRICTED",
    "CONFIG_SCHEMA_VERSION",
    "CONTAINMENT_REQUIRED",
    "ConfigError",
    "ConfigSchemaError",
    "ConfigSemanticError",
    "ConfigSyntaxError",
    "ConfigurationPolicy",
    "ConfigurationPreview",
    "EffectiveConfiguration",
    "ModelAvailability",
    "ModelDef",
    "ModelRegistryReport",
    "PERMISSION_VALUES",
    "ProviderDef",
    "RuntimeValidationReport",
    "SessionLoggingPrefs",
    "ToolPermissionDef",
    "TuiPreferenceResolution",
    "TuiPreferences",
    "UnsupportedSetting",
    "UtilityModelSlots",
    "VibeProfileAdapter",
    "configuration_change_expands_permissions",
    "load_toml_file",
    "parse_toml_bytes",
    "preview",
    "validate_runtime",
    "validate_semantics",
    "validate_syntax",
]
