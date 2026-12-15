# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Synthetic, reproducible validations for the engineering lessons extracted from the
HORUS-QE-01 failed attempt (ACT-02). These checks use ONLY synthetic fixtures — they encode
the corrected engineering principle and deliberately contain no held-out examination material.

Each test is referenced by `reproducible_validation.nodeids` in the stored lessons, so lesson
validity is reproducible via: pytest tests/test_engineering_lessons.py
"""

from __future__ import annotations

import json
import math


# --- Lesson L1: strict return types (int, not str) in estimator contracts -------------

def test_lesson_strict_return_types():
    def majority_parity(bitstrings):
        pars = [sum(int(c) for c in b) % 2 for b in bitstrings]
        return 1 if sum(pars) * 2 > len(pars) else 0

    assert majority_parity(["1", "0"]) == 0 and isinstance(majority_parity(["1", "0"]), int)
    assert not isinstance(majority_parity(["1", "0"]), str)


# --- Lesson L2: fail-closed lookups raise ValueError, never bare KeyError ----------------

def test_lesson_fail_closed_lookup():
    def get_register(pub, name):
        regs = pub.get("registers", pub)
        if name not in regs:
            raise ValueError(f"register {name!r} not found")
        return regs[name]

    try:
        get_register({"registers": {"syn_r0": {}}}, "data")
    except ValueError:
        pass  # correct: explicit contract error
    except KeyError:
        raise AssertionError("must not leak bare KeyError")
    else:
        raise AssertionError("missing register must raise ValueError")


# --- Lesson L3: empty/blank inputs are rejected explicitly -----------------------------

def test_lesson_empty_input_guard():
    def hash_graph(dem_text):
        if not isinstance(dem_text, str) or not dem_text.strip():
            raise ValueError("empty detector graph")
        import hashlib

        return hashlib.sha256(dem_text.encode()).hexdigest()

    for bad in ("", "   ", "\n"):
        try:
            hash_graph(bad)
        except ValueError:
            continue
        raise AssertionError(f"blank input {bad!r} must raise ValueError")


# --- Lesson L4: statistics must handle degenerate groups (K==0 or K==N) -----------------

def test_lesson_stats_degenerate_groups():
    def chi2_homogeneity(groups):
        N = sum(n for _, n in groups)
        K = sum(k for k, _ in groups)
        if N == 0 or K == 0 or K == N:
            return (0.0, len(groups) - 1)
        p = K / N
        chi2 = sum((k - n * p) ** 2 / (n * p * (1 - p)) for k, n in groups)
        return (chi2, len(groups) - 1)

    chi2, df = chi2_homogeneity([(0, 10), (0, 10)])  # K == 0: no ZeroDivisionError
    assert chi2 == 0.0 and df == 1
    chi2, df = chi2_homogeneity([(3, 10), (3, 10), (3, 10)])  # homogeneous: chi2 == 0
    assert chi2 == 0.0 and df == 2
    chi2, df = chi2_homogeneity([(0, 10), (10, 10)])
    assert math.isfinite(chi2) and chi2 > 5.0


# --- Lesson L5: canonical JSON is RFC 8785 JCS (sorted keys, compact, object string) ---

def test_lesson_canonical_jcs():
    def jcs(obj):
        return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)

    out = jcs({"z": 1, "a": 2, "é": 3})
    assert out == '{"a":2,"z":1,"é":3}'  # codepoint order a < z < é; compact separators
    assert isinstance(out, str)


# --- Lesson L6: classification decision tables include direction and hard rules --------

def test_lesson_classification_decision_table():
    def verdict(ci_lo, ci_hi):
        if ci_hi < 1.0:
            return "REFUTED"  # CI excludes 1 in the OPPOSITE direction
        if ci_lo > 1.0:
            return "SUPPORTED"
        return "INCONCLUSIVE"

    assert verdict(0.8, 0.9) == "REFUTED"
    assert verdict(2.0, 4.0) == "SUPPORTED"
    assert verdict(0.9, 1.4) == "INCONCLUSIVE"

    def classify_receipt(rec):
        kind = rec.get("receipt_kind") or rec.get("receipt_type")  # both fields mapped
        return {"contemporaneous_submission": "CONTEMPORANEOUS",
                "retrospective_submission_recovery": "RETROSPECTIVE"}.get(kind, "UNKNOWN")

    assert classify_receipt({"receipt_type": "retrospective_submission_recovery"}) == "RETROSPECTIVE"

    def claim_verdict(text, ci):
        if "quantum advantage" in text.lower():
            return "UNSUPPORTED"  # hard rule: never from a single pilot
        return verdict(*ci)

    assert claim_verdict("demonstrates quantum advantage", (2.0, 4.0)) == "UNSUPPORTED"


# --- Lesson L7: validators must enforce invariants, not just shape --------------------

def test_lesson_invariant_validation():
    def brackets(windows, data_arm="data"):
        if data_arm not in windows:
            return "NOT_BRACKETED"
        d0, d1 = windows[data_arm]
        pre = any("echo" in k and b <= d0 for k, (a, b) in windows.items())
        post = any("echo" in k and a >= d1 for k, (a, b) in windows.items())
        return "BRACKETED" if (pre and post) else "NOT_BRACKETED"

    pre_only = {"echo": ("t0", "t1"), "data": ("t1", "t2")}
    assert brackets(pre_only) == "NOT_BRACKETED"  # pre-only is NOT bracketing
    both = {"echo_pre": ("t0", "t1"), "data": ("t1", "t2"), "echo_post": ("t2", "t3")}
    assert brackets(both) == "BRACKETED"
    assert brackets({"echo": ("t0", "t1")}) == "NOT_BRACKETED"  # missing data arm, no KeyError
