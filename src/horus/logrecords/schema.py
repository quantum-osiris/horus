# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Check records against the shipped JSON Schema with the standard library.

Supports only the keywords that file uses and refuses a schema that uses any other, so an
unsupported keyword cannot pass silently.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from importlib import resources
from typing import Any

_TYPES = {"object": dict, "array": list, "string": str, "integer": int, "boolean": bool, "null": type(None)}
_KNOWN = {"$schema", "$id", "$defs", "$ref", "title", "description", "type", "required", "additionalProperties", "properties",
          "items", "minItems", "maxItems", "enum", "const", "pattern", "minimum", "minLength"}


@lru_cache(maxsize=1)
def record_schema() -> dict[str, Any]:
    return json.loads(resources.files("horus.logrecords").joinpath("intent-record.schema.json").read_text(encoding="utf-8"))


def _is(value: Any, name: str) -> bool:
    if name == "integer" and isinstance(value, bool):
        return False
    return isinstance(value, _TYPES[name])


def errors(value: Any, schema: dict[str, Any] | None = None, *, root: dict[str, Any] | None = None, at: str = "$") -> list[str]:
    schema = record_schema() if schema is None else schema
    root = root or schema
    if extra := set(schema) - _KNOWN:
        raise ValueError(f"schema uses keywords this checker does not support: {sorted(extra)}")
    if ref := schema.get("$ref"):
        return errors(value, root["$defs"][ref.rsplit("/", 1)[1]], root=root, at=at)
    out: list[str] = []
    if types := schema.get("type"):
        names = [types] if isinstance(types, str) else types
        if not any(_is(value, n) for n in names):
            return [f"{at}: expected {'/'.join(names)}, found {type(value).__name__}"]
    if "enum" in schema and value not in schema["enum"]:
        out.append(f"{at}: {value!r} is not one of the allowed values")
    if "const" in schema and value != schema["const"]:
        out.append(f"{at}: must be {schema['const']!r}")
    if isinstance(value, str):
        if len(value) < schema.get("minLength", 0):
            out.append(f"{at}: is empty")
        if (pat := schema.get("pattern")) and not re.search(pat, value):
            out.append(f"{at}: does not match {pat}")
    if isinstance(value, int) and not isinstance(value, bool) and value < schema.get("minimum", value):
        out.append(f"{at}: below {schema['minimum']}")
    if isinstance(value, dict):
        props = schema.get("properties", {})
        out += [f"{at}: missing {k}" for k in schema.get("required", []) if k not in value]
        if schema.get("additionalProperties") is False:
            out += [f"{at}: unexpected {k}" for k in value if k not in props]
        for k, sub in props.items():
            if k in value:
                out += errors(value[k], sub, root=root, at=f"{at}.{k}")
    if isinstance(value, list):
        if len(value) < schema.get("minItems", 0) or len(value) > schema.get("maxItems", len(value)):
            out.append(f"{at}: has {len(value)} items")
        if "items" in schema:
            for i, v in enumerate(value):
                out += errors(v, schema["items"], root=root, at=f"{at}[{i}]")
    return out
