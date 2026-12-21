# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Numerical-domain validator and versioned IEEE-754 drift remediation for archived ideal results."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from horus.engine.bridge_receipts import jcs_dumps

SCHEMA_V2 = "horus.ideal-reference-derivative.v2"
DEFAULT_IEEE_DRIFT = 1e-12
DEFAULT_SUM_TOL = 1e-9


def _is_real_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool)


def validate_record(
    record: Mapping[str, Any],
    *,
    sum_tol: float = DEFAULT_SUM_TOL,
) -> list[str]:
    """Validate strict mathematical domains: probabilities in [0, 1], expectations in [-1, 1], sum == 1."""
    errors: list[str] = []
    for key in ("p_zero", "p_all_one"):
        if key in record:
            val = record[key]
            if not _is_real_number(val) or not math.isfinite(float(val)):
                errors.append(f"{key}: non-finite value {val!r}")
            elif not (0.0 <= float(val) <= 1.0):
                errors.append(f"{key}: out of [0, 1] domain ({val!r})")
    if "parity" in record:
        val = record["parity"]
        if not _is_real_number(val) or not math.isfinite(float(val)):
            errors.append(f"parity: non-finite value {val!r}")
        elif not (-1.0 <= float(val) <= 1.0):
            errors.append(f"parity: out of [-1, 1] domain ({val!r})")
    for idx, val in enumerate(record.get("z") or []):
        if not _is_real_number(val) or not math.isfinite(float(val)):
            errors.append(f"z[{idx}]: non-finite value {val!r}")
        elif not (-1.0 <= float(val) <= 1.0):
            errors.append(f"z[{idx}]: out of [-1, 1] domain ({val!r})")
    dist = record.get("distribution")
    if not isinstance(dist, Mapping) or not dist:
        errors.append("distribution: expected non-empty mapping")
    else:
        total = 0.0
        for bits, val in dist.items():
            if not _is_real_number(val) or not math.isfinite(float(val)):
                errors.append(f"distribution[{bits!r}]: non-finite value {val!r}")
                continue
            fv = float(val)
            if not (0.0 <= fv <= 1.0):
                errors.append(f"distribution[{bits!r}]: out of [0, 1] domain ({fv!r})")
            total += fv
        if math.isfinite(total) and abs(total - 1.0) > sum_tol:
            errors.append(f"distribution: probability sum {total!r} deviates from 1.0 beyond {sum_tol}")
    return errors


def audit_records(
    records: Sequence[Mapping[str, Any]],
    *,
    sum_tol: float = DEFAULT_SUM_TOL,
) -> dict[str, Any]:
    """Return an index-keyed audit summary for a sequence of ideal result records."""
    violations: list[dict[str, Any]] = []
    for idx, rec in enumerate(records):
        errs = validate_record(rec, sum_tol=sum_tol)
        if errs:
            violations.append({"index": idx, "path": rec.get("path"), "errors": errs})
    return {
        "total_records": len(records),
        "valid_records": len(records) - len(violations),
        "violation_count": len(violations),
        "violations": violations,
    }


def _clamp_unit_interval(val: float, lo: float, hi: float, max_ieee_drift: float, label: str) -> float:
    if not math.isfinite(val):
        raise ValueError(f"{label}: non-finite float {val!r} cannot be remediated")
    if val < lo - max_ieee_drift or val > hi + max_ieee_drift:
        raise ValueError(
            f"{label}: value {val!r} exceeds allowed IEEE-754 drift {max_ieee_drift} outside [{lo}, {hi}]"
        )
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def build_versioned_derivative(
    source_path: Path,
    out_path: Path,
    *,
    max_ieee_drift: float = DEFAULT_IEEE_DRIFT,
    sum_tol: float = DEFAULT_SUM_TOL,
) -> dict[str, Any]:
    """Create a strictly validated v2 derivative from an immutable archived ideal_results.json."""
    raw_bytes = source_path.read_bytes()
    parent_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    raw_records = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(raw_records, list):
        raise ValueError("Expected JSON array of archived ideal result records")

    remediated_indices: list[int] = []
    new_records: list[dict[str, Any]] = []

    for idx, rec in enumerate(raw_records):
        if not isinstance(rec, Mapping):
            raise ValueError(f"Record {idx} is not a JSON object")
        pre_errors = validate_record(rec, sum_tol=sum_tol)
        item = dict(rec)
        if pre_errors:
            remediated_indices.append(idx)
            for key in ("p_zero", "p_all_one"):
                if key in item:
                    item[key] = _clamp_unit_interval(float(item[key]), 0.0, 1.0, max_ieee_drift, f"[{idx}].{key}")
            if "parity" in item:
                item["parity"] = _clamp_unit_interval(
                    float(item["parity"]), -1.0, 1.0, max_ieee_drift, f"[{idx}].parity"
                )
            if "z" in item and isinstance(item["z"], list):
                item["z"] = [
                    _clamp_unit_interval(float(v), -1.0, 1.0, max_ieee_drift, f"[{idx}].z[{zi}]")
                    for zi, v in enumerate(item["z"])
                ]
            dist = item.get("distribution")
            if not isinstance(dist, Mapping) or not dist:
                raise ValueError(f"[{idx}].distribution missing or empty")
            clamped_dist = {
                str(k): _clamp_unit_interval(float(v), 0.0, 1.0, max_ieee_drift, f"[{idx}].distribution[{k!r}]")
                for k, v in dist.items()
            }
            total = sum(clamped_dist.values())
            if abs(total - 1.0) > sum_tol:
                raise ValueError(f"[{idx}].distribution sum {total!r} deviates beyond {sum_tol}")
            item["distribution"] = clamped_dist

        post_errors = validate_record(item, sum_tol=sum_tol)
        if post_errors:
            raise ValueError(f"Record {idx} still fails validation after remediation: {post_errors}")
        new_records.append(item)

    payload: dict[str, Any] = {
        "schema": SCHEMA_V2,
        "parent_file": source_path.name,
        "parent_sha256": parent_sha256,
        "remediated_indices": remediated_indices,
        "max_ieee_drift": max_ieee_drift,
        "sum_tolerance": sum_tol,
        "records": new_records,
    }
    payload["receipt_sha256"] = hashlib.sha256(jcs_dumps(payload)).hexdigest()
    out_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return payload
