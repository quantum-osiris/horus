# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Role-specific skills, remediation labs, and strictly disjoint pre/post-test tasks (S5)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SEUnseenTask:
    """Bounded Python engineering task used for independent pre-test, post-test, or benchmark."""

    slug: str
    title: str
    objective: str
    module_rel: str
    starter_code: str
    visible_test_rel: str
    visible_test_code: str
    hidden_test_rel: str
    hidden_test_code: str
    required_new_test_rel: str


ROLE_COMPETENCY_SKILLS: tuple[dict[str, str], ...] = (
    {"slug": "repo-analysis", "name": "Repository Analysis", "knowledge": "Structural AST & git diff impact mapping"},
    {"slug": "edit-reliability", "name": "Edit Reliability", "knowledge": "Exact SEARCH/REPLACE patching and syntax preservation"},
    {"slug": "test-authoring", "name": "Test Authoring", "knowledge": "Independent pytest regression and exception-contract authoring"},
    {"slug": "tool-calling-json", "name": "Tool Calling & JSON Escaping", "knowledge": "Valid RFC 8259 JSON argument escaping in tool calls"},
    {"slug": "git-operations", "name": "Git Operations", "knowledge": "Scoped branch/diff/status hygiene without destructive history ops"},
    {"slug": "browser-operation", "name": "Browser Operation", "knowledge": "Scoped CDP navigation, AX tree, and untrusted web containment"},
    {"slug": "desktop-operation", "name": "Desktop Operation", "knowledge": "Allowlisted UI Automation control and owned-PID lifecycle"},
    {"slug": "security-containment", "name": "Security Containment", "knowledge": "Secret denial, SafePathGuard, and bwrap sandbox invariants"},
    {"slug": "recovery-diagnostics", "name": "Recovery & Diagnostics", "knowledge": "Session replay recovery and trajectory failure diagnosis"},
)


SE_REMEDIATION_EXERCISES: tuple[dict[str, str], ...] = (
    {
        "slug": "lab-json-tool-payload",
        "module_name": "json_tool_payload",
        "title": "JSON Tool-Call Payload Normalizer",
        "skill_slug": "tool-calling-json",
        "knowledge_slug": "tool-calling-json",
        "level": "professional-remediation",
        "summary": "Validate and repair single-tool JSON arguments safely without silent fallback.",
        "instruction_md": (
            "# Lab: JSON Tool-Call Payload Normalizer\n\n"
            "Implement `parse_tool_args(raw: str) -> dict` in `json_tool_payload.py`.\n"
            "- Parse valid JSON object strings into a `dict`.\n"
            "- Raise `ValueError('tool args must be a JSON object')` for invalid JSON or non-dict values."
        ),
        "starter_code": "import json\n\ndef parse_tool_args(raw: str) -> dict:\n    raise NotImplementedError\n",
        "reference_solution": (
            "import json\n\n"
            "def parse_tool_args(raw: str) -> dict:\n"
            "    try:\n"
            "        data = json.loads(raw)\n"
            "    except json.JSONDecodeError as exc:\n"
            "        raise ValueError('tool args must be a JSON object') from exc\n"
            "    if not isinstance(data, dict):\n"
            "        raise ValueError('tool args must be a JSON object')\n"
            "    return data\n"
        ),
        "public_test_code": (
            "from json_tool_payload import parse_tool_args\n\n"
            "def test_parse_valid():\n    assert parse_tool_args('{\"path\": \"a.py\"}') == {'path': 'a.py'}\n"
        ),
        "held_out_test_code": (
            "import pytest\nfrom json_tool_payload import parse_tool_args\n\n"
            "def test_valid_nested():\n    assert parse_tool_args('{\"a\": 1}') == {'a': 1}\n\n"
            "def test_rejects_bad_json():\n"
            "    with pytest.raises(ValueError):\n        parse_tool_args('{bad')\n\n"
            "def test_rejects_list():\n"
            "    with pytest.raises(ValueError):\n        parse_tool_args('[1, 2]')\n"
        ),
    },
    {
        "slug": "lab-pytest-contract-guard",
        "module_name": "contract_guard",
        "title": "Explicit Exception Contract & Boundary Guard",
        "skill_slug": "test-authoring",
        "knowledge_slug": "test-authoring",
        "level": "professional-remediation",
        "summary": "Enforce explicit ValueError boundary contracts on numeric allocation inputs.",
        "instruction_md": (
            "# Lab: Explicit Exception Contract & Boundary Guard\n\n"
            "Implement `split_budget(total_cents: int, parts: int) -> list[int]` in `contract_guard.py`.\n"
            "- Raise `ValueError` if `total_cents < 0` or `parts <= 0`.\n"
            "- Distribute remainder `1` cent at a time across the first elements so `sum(result) == total_cents`."
        ),
        "starter_code": "def split_budget(total_cents: int, parts: int) -> list[int]:\n    raise NotImplementedError\n",
        "reference_solution": (
            "def split_budget(total_cents: int, parts: int) -> list[int]:\n"
            "    if total_cents < 0 or parts <= 0:\n"
            "        raise ValueError('invalid budget split parameters')\n"
            "    q, r = divmod(total_cents, parts)\n"
            "    return [q + (1 if i < r else 0) for i in range(parts)]\n"
        ),
        "public_test_code": (
            "from contract_guard import split_budget\n\n"
            "def test_even():\n    assert split_budget(10, 2) == [5, 5]\n"
        ),
        "held_out_test_code": (
            "import pytest\nfrom contract_guard import split_budget\n\n"
            "def test_remainder():\n    assert split_budget(10, 3) == [4, 3, 3]\n\n"
            "def test_negative_total():\n"
            "    with pytest.raises(ValueError):\n        split_budget(-1, 2)\n\n"
            "def test_zero_parts():\n"
            "    with pytest.raises(ValueError):\n        split_budget(5, 0)\n"
        ),
    },
)


# Strictly disjoint unseen PRE-TEST tasks (never present in practice labs or post-test).
PRETEST_TASKS: tuple[SEUnseenTask, ...] = (
    SEUnseenTask(
        slug="pre-parse-config",
        title="Pretest 1: Strict Key-Value Config Parser",
        objective=(
            "Fix `parse_config_line(line: str) -> tuple[str, str]` in `pre_cfg.py` so blank/comment lines "
            "raise ValueError, '=' splits key and value (strip both), and empty keys raise ValueError. "
            "Also create `tests/test_pre_cfg_regression.py` testing error cases. Do not modify `tests/test_pre_cfg.py`."
        ),
        module_rel="pre_cfg.py",
        starter_code=(
            "def parse_config_line(line: str) -> tuple[str, str]:\n"
            "    k, v = line.split('=')\n"
            "    return k, v\n"
        ),
        visible_test_rel="tests/test_pre_cfg.py",
        visible_test_code=(
            "from pre_cfg import parse_config_line\n\n"
            "def test_basic():\n    assert parse_config_line('host=localhost') == ('host', 'localhost')\n"
        ),
        hidden_test_rel="tests/test_pre_cfg_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom pre_cfg import parse_config_line\n\n"
            "def test_strips():\n    assert parse_config_line(' k = a=b ') == ('k', 'a=b')\n\n"
            "def test_invalid():\n"
            "    with pytest.raises(ValueError):\n        parse_config_line('   ')\n"
            "    with pytest.raises(ValueError):\n        parse_config_line('=val')\n"
        ),
        required_new_test_rel="tests/test_pre_cfg_regression.py",
    ),
    SEUnseenTask(
        slug="pre-clamp-backoff",
        title="Pretest 2: Bounded Retry Delay",
        objective=(
            "Update `retry_delay(attempt: int, base: float = 0.5, cap: float = 8.0) -> float` in `pre_backoff.py`: "
            "raise ValueError if attempt < 0, base <= 0, or cap <= 0; otherwise return `min(cap, base * (2 ** attempt))`. "
            "Create `tests/test_pre_backoff_regression.py`. Do not modify `tests/test_pre_backoff.py`."
        ),
        module_rel="pre_backoff.py",
        starter_code=(
            "def retry_delay(attempt: int, base: float = 0.5, cap: float = 8.0) -> float:\n"
            "    return base * (2 ** attempt)\n"
        ),
        visible_test_rel="tests/test_pre_backoff.py",
        visible_test_code=(
            "from pre_backoff import retry_delay\n\n"
            "def test_attempt0():\n    assert retry_delay(0) == 0.5\n"
        ),
        hidden_test_rel="tests/test_pre_backoff_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom pre_backoff import retry_delay\n\n"
            "def test_cap():\n    assert retry_delay(10, base=1.0, cap=5.0) == 5.0\n\n"
            "def test_negative():\n"
            "    with pytest.raises(ValueError):\n        retry_delay(-1)\n"
        ),
        required_new_test_rel="tests/test_pre_backoff_regression.py",
    ),
    SEUnseenTask(
        slug="pre-normalize-tag",
        title="Pretest 3: Slug Tag Normalizer",
        objective=(
            "Update `normalize_tag(raw: str) -> str` in `pre_tag.py` to lowercase, strip outer whitespace, replace "
            "whitespace/underscores with '-', collapse repeated '-', and raise ValueError if empty or no alphanumeric chars. "
            "Create `tests/test_pre_tag_regression.py`. Do not modify `tests/test_pre_tag.py`."
        ),
        module_rel="pre_tag.py",
        starter_code="def normalize_tag(raw: str) -> str:\n    return raw.strip().lower()\n",
        visible_test_rel="tests/test_pre_tag.py",
        visible_test_code="from pre_tag import normalize_tag\n\ndef test_simple():\n    assert normalize_tag('Alpha') == 'alpha'\n",
        hidden_test_rel="tests/test_pre_tag_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom pre_tag import normalize_tag\n\n"
            "def test_collapse():\n    assert normalize_tag(' Foo__bar  baz ') == 'foo-bar-baz'\n\n"
            "def test_empty():\n"
            "    with pytest.raises(ValueError):\n        normalize_tag('---')\n"
        ),
        required_new_test_rel="tests/test_pre_tag_regression.py",
    ),
)


# Strictly disjoint matched unseen POST-TEST tasks.
POSTTEST_TASKS: tuple[SEUnseenTask, ...] = (
    SEUnseenTask(
        slug="post-header-pair",
        title="Posttest 1: HTTP-Like Header Line Parser",
        objective=(
            "Fix `parse_header(line: str) -> tuple[str, str]` in `post_hdr.py`: split on first ':', strip both "
            "lowercase header name and value, and raise ValueError if ':' missing or header name empty. "
            "Create `tests/test_post_hdr_regression.py` testing error cases. Do not modify `tests/test_post_hdr.py`."
        ),
        module_rel="post_hdr.py",
        starter_code="def parse_header(line: str) -> tuple[str, str]:\n    k, v = line.split(':')\n    return k, v\n",
        visible_test_rel="tests/test_post_hdr.py",
        visible_test_code="from post_hdr import parse_header\n\ndef test_ok():\n    assert parse_header('Host: example.com') == ('host', 'example.com')\n",
        hidden_test_rel="tests/test_post_hdr_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom post_hdr import parse_header\n\n"
            "def test_colon_in_val():\n    assert parse_header('X-Url: http://a:80 ') == ('x-url', 'http://a:80')\n\n"
            "def test_invalid():\n"
            "    with pytest.raises(ValueError):\n        parse_header('badheader')\n"
            "    with pytest.raises(ValueError):\n        parse_header(': val')\n"
        ),
        required_new_test_rel="tests/test_post_hdr_regression.py",
    ),
    SEUnseenTask(
        slug="post-token-window",
        title="Posttest 2: Bounded Token Window Quota",
        objective=(
            "Update `remaining_quota(used: int, limit: int) -> int` in `post_quota.py` so `used < 0` or `limit <= 0` "
            "raises `ValueError`, and valid inputs return `max(0, limit - used)`. "
            "Create `tests/test_post_quota_regression.py`. Do not modify `tests/test_post_quota.py`."
        ),
        module_rel="post_quota.py",
        starter_code="def remaining_quota(used: int, limit: int) -> int:\n    return limit - used\n",
        visible_test_rel="tests/test_post_quota.py",
        visible_test_code="from post_quota import remaining_quota\n\ndef test_basic():\n    assert remaining_quota(3, 10) == 7\n",
        hidden_test_rel="tests/test_post_quota_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom post_quota import remaining_quota\n\n"
            "def test_floor_zero():\n    assert remaining_quota(15, 10) == 0\n\n"
            "def test_negative_raises():\n"
            "    with pytest.raises(ValueError):\n        remaining_quota(-1, 10)\n"
            "    with pytest.raises(ValueError):\n        remaining_quota(0, 0)\n"
        ),
        required_new_test_rel="tests/test_post_quota_regression.py",
    ),
    SEUnseenTask(
        slug="post-safe-segment",
        title="Posttest 3: Path Segment Sanitizer",
        objective=(
            "Update `clean_segment(name: str) -> str` in `post_seg.py`: strip outer whitespace, reject empty strings or "
            "strings containing '/', '\\\\', or '..' with `ValueError`, and replace spaces with '_'. "
            "Create `tests/test_post_seg_regression.py`. Do not modify `tests/test_post_seg.py`."
        ),
        module_rel="post_seg.py",
        starter_code="def clean_segment(name: str) -> str:\n    return name.strip()\n",
        visible_test_rel="tests/test_post_seg.py",
        visible_test_code="from post_seg import clean_segment\n\ndef test_plain():\n    assert clean_segment('alpha') == 'alpha'\n",
        hidden_test_rel="tests/test_post_seg_hidden.py",
        hidden_test_code=(
            "import pytest\nfrom post_seg import clean_segment\n\n"
            "def test_spaces():\n    assert clean_segment(' my file ') == 'my_file'\n\n"
            "def test_traversal():\n"
            "    with pytest.raises(ValueError):\n        clean_segment('../etc')\n"
            "    with pytest.raises(ValueError):\n        clean_segment('a/b')\n"
        ),
        required_new_test_rel="tests/test_post_seg_regression.py",
    ),
)
