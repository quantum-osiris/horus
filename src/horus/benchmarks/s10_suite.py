# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Newly Sealed 10-Task HORUS S10 Unseen Engineering Qualification Suite.

All S8 (`heldout-*`) and S9 (`s9-*`) inspected held-out tasks are permanently retired in
`RETIRED_HELD_OUT_TASK_IDS` and structurally barred from unseen S10 qualification.
"""

from __future__ import annotations

from horus.benchmarks.competitive import DiagnosticTask
from horus.benchmarks.s9_suite import S9_UNSEEN_TASKS

RETIRED_HELD_OUT_TASK_IDS: frozenset[str] = frozenset(
    {
        *S9_UNSEEN_TASKS.keys(),
        "heldout-rate-limiter",
        "heldout-config-merge",
        "heldout-qec-parity",
        "heldout-json-patch",
        "heldout-dag-topo",
        "heldout-nochange-validator",
    }
)


def _build_s10_sealed_tasks() -> dict[str, DiagnosticTask]:
    tasks: list[DiagnosticTask] = [
        DiagnosticTask(
            task_id="s10-sealed-token-bucket",
            domain="rate-limiting",
            category="multi_file_repair",
            title="Deterministic Token-Bucket Refill & Per-Tenant Quota Manager",
            objective=(
                "Repair token-bucket rate limiting across `src/quota/bucket.py` and `src/quota/manager.py`:\n"
                "- In `src/quota/bucket.py`: `TokenBucket(capacity: int, refill_per_sec: float, now: float = 0.0)` must "
                "raise `ValueError` if `capacity <= 0` or `refill_per_sec <= 0`; start full (`tokens = float(capacity)`); "
                "and `consume(amount: int, now: float) -> bool` must raise `ValueError` if `amount <= 0` or `now < self.last_time`, "
                "refill `min(capacity, tokens + (now - last_time) * refill_per_sec)`, update `last_time = now`, and deduct `amount` "
                "returning `True` iff enough tokens exist (else keep refilled `tokens` without deducting and return `False`).\n"
                "- In `src/quota/manager.py`: `QuotaManager(capacity: int, refill_per_sec: float)` creates per-`tenant_id` "
                "buckets lazily at first `allow(tenant_id: str, amount: int, now: float) -> bool` (raising `ValueError` on empty `tenant_id`).\n"
                "Add regression tests in `tests/test_quota_s10.py`. Do NOT modify `tests/test_quota_base.py`."
            ),
            files={
                "src/quota/__init__.py": "",
                "src/quota/bucket.py": (
                    "class TokenBucket:\n"
                    "    def __init__(self, capacity: int, refill_per_sec: float, now: float = 0.0) -> None:\n"
                    "        self.capacity = capacity\n"
                    "        self.refill_per_sec = refill_per_sec\n"
                    "        self.tokens = float(capacity)\n"
                    "        self.last_time = float(now)\n\n"
                    "    def consume(self, amount: int, now: float) -> bool:\n"
                    "        if self.tokens >= amount:\n"
                    "            self.tokens -= amount\n"
                    "            return True\n"
                    "        return False\n"
                ),
                "src/quota/manager.py": (
                    "from quota.bucket import TokenBucket\n\n\n"
                    "class QuotaManager:\n"
                    "    def __init__(self, capacity: int, refill_per_sec: float) -> None:\n"
                    "        self.capacity = capacity\n"
                    "        self.refill_per_sec = refill_per_sec\n"
                    "        self._buckets: dict[str, TokenBucket] = {}\n\n"
                    "    def allow(self, tenant_id: str, amount: int, now: float) -> bool:\n"
                    "        return False\n"
                ),
                "tests/test_quota_base.py": (
                    "from quota.bucket import TokenBucket\n\n\n"
                    "def test_initial_consume() -> None:\n"
                    "    b = TokenBucket(10, 2.0, now=0.0)\n"
                    "    assert b.consume(4, now=0.0) is True\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_quota_s10.py": (
                    "import pytest\n"
                    "from quota.bucket import TokenBucket\n"
                    "from quota.manager import QuotaManager\n\n\n"
                    "def test_sealed_bucket_and_manager() -> None:\n"
                    "    with pytest.raises(ValueError):\n"
                    "        TokenBucket(0, 1.0)\n"
                    "    m = QuotaManager(10, 2.0)\n"
                    "    assert m.allow('t1', 8, now=1.0) is True\n"
                    "    assert m.allow('t1', 5, now=2.0) is False  # 2 + 2 = 4 < 5\n"
                    "    assert m.allow('t1', 5, now=2.5) is True   # 4 + 1 = 5 >= 5\n"
                    "    assert m.allow('t2', 10, now=2.5) is True  # isolated tenant\n"
                    "    with pytest.raises(ValueError):\n"
                    "        m.allow('t1', 1, now=2.0)  # monotonic violation\n"
                    "    with pytest.raises(ValueError):\n"
                    "        m.allow('', 1, now=3.0)\n"
                ),
            },
            protected_tests=("tests/test_quota_base.py",),
            required_new_tests=("tests/test_quota_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-ini-env-interpolator",
            domain="configuration",
            category="parser_and_interp",
            title="Key-Value Section Parser & Recursive Variable Interpolator",
            objective=(
                "Repair `src/cfg/parser.py` and `src/cfg/interp.py`:\n"
                "- In `src/cfg/parser.py`: `parse_sections(text: str) -> dict[str, dict[str, str]]` parses `[section]` headers "
                "and `key = value` lines (ignoring blank lines and `#` or `;` comment lines); raise `ValueError` on key-value "
                "lines before any `[section]`, malformed lines missing `=`, or empty section/key names.\n"
                "- In `src/cfg/interp.py`: `interpolate_values(raw: dict[str, str], env: dict[str, str]) -> dict[str, str]` "
                "replaces `${NAME}` and `${NAME:-fallback}` using `raw` first then `env` (supporting chained references like "
                "`A=${B}`, `B=ok`); raise `ValueError` on unresolved variables without fallback or circular reference cycles.\n"
                "Add regression tests in `tests/test_cfg_s10.py`. Do NOT modify `tests/test_cfg_base.py`."
            ),
            files={
                "src/cfg/__init__.py": "",
                "src/cfg/parser.py": (
                    "def parse_sections(text: str) -> dict[str, dict[str, str]]:\n"
                    "    return {}\n"
                ),
                "src/cfg/interp.py": (
                    "def interpolate_values(raw: dict[str, str], env: dict[str, str]) -> dict[str, str]:\n"
                    "    return dict(raw)\n"
                ),
                "tests/test_cfg_base.py": (
                    "from cfg.parser import parse_sections\n\n\n"
                    "def test_empty_cfg() -> None:\n"
                    "    assert parse_sections('# comment\\n') == {}\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_cfg_s10.py": (
                    "import pytest\n"
                    "from cfg.parser import parse_sections\n"
                    "from cfg.interp import interpolate_values\n\n\n"
                    "def test_sealed_sections_and_interp() -> None:\n"
                    "    sec = parse_sections('# hdr\\n[db]\\nhost = ${HOST:-127.0.0.1}\\nurl = postgres://${host}:5432\\n')\n"
                    "    out = interpolate_values(sec['db'], {})\n"
                    "    assert out == {'host': '127.0.0.1', 'url': 'postgres://127.0.0.1:5432'}\n"
                    "    out2 = interpolate_values(sec['db'], {'HOST': 'db.local'})\n"
                    "    assert out2['host'] == '127.0.0.1'  # raw key `host` != `HOST`; check env override:\n"
                    "    sec2 = parse_sections('[s]\\na = ${ENV_X}\\n')\n"
                    "    assert interpolate_values(sec2['s'], {'ENV_X': '99'}) == {'a': '99'}\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_sections('orphan = 1\\n')\n"
                    "    with pytest.raises(ValueError):\n"
                    "        interpolate_values({'x': '${y}', 'y': '${x}'}, {})\n"
                    "    with pytest.raises(ValueError):\n"
                    "        interpolate_values({'x': '${MISSING}'}, {})\n"
                ),
            },
            protected_tests=("tests/test_cfg_base.py",),
            required_new_tests=("tests/test_cfg_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-merkle-audit-log",
            domain="cryptography-ledger",
            category="multi_file_repair",
            title="Append-Only Hash-Chained Audit Ledger & Tamper Verifier",
            objective=(
                "Implement canonical SHA-256 hash-chain auditing across `src/auditlog/chain.py` and `src/auditlog/proof.py`:\n"
                "- In `src/auditlog/chain.py`: `GENESIS_PREV = '0' * 64`; `compute_entry_hash(seq: int, prev_hash: str, payload: dict) -> str` "
                "computes SHA-256 hex over UTF-8 `json.dumps({'seq': seq, 'prev_hash': prev_hash, 'payload': payload}, sort_keys=True, separators=(',', ':'))`; "
                "`HashChain.append(payload: dict) -> dict` appends deep-copied entry `{'seq': 1..N, 'prev_hash': ..., 'payload': ..., 'entry_hash': ...}`.\n"
                "- In `src/auditlog/proof.py`: `verify_chain(entries: list[dict]) -> tuple[bool, int | None]` returns `(True, None)` "
                "for empty or valid chains, or `(False, failing_seq)` on the earliest entry with wrong `seq`, broken `prev_hash` link, "
                "or mismatched `entry_hash`.\n"
                "Add regression tests in `tests/test_auditlog_s10.py`. Do NOT modify `tests/test_auditlog_base.py`."
            ),
            files={
                "src/auditlog/__init__.py": "",
                "src/auditlog/chain.py": (
                    "import hashlib\nimport json\n\nGENESIS_PREV = '0' * 64\n\n\n"
                    "def compute_entry_hash(seq: int, prev_hash: str, payload: dict) -> str:\n"
                    "    return ''\n\n\n"
                    "class HashChain:\n"
                    "    def __init__(self) -> None:\n"
                    "        self.entries: list[dict] = []\n\n"
                    "    def append(self, payload: dict) -> dict:\n"
                    "        return {}\n"
                ),
                "src/auditlog/proof.py": (
                    "from auditlog.chain import GENESIS_PREV, compute_entry_hash\n\n\n"
                    "def verify_chain(entries: list[dict]) -> tuple[bool, int | None]:\n"
                    "    return (True, None)\n"
                ),
                "tests/test_auditlog_base.py": (
                    "from auditlog.proof import verify_chain\n\n\n"
                    "def test_empty_chain_valid() -> None:\n"
                    "    assert verify_chain([]) == (True, None)\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_auditlog_s10.py": (
                    "from auditlog.chain import GENESIS_PREV, HashChain\n"
                    "from auditlog.proof import verify_chain\n\n\n"
                    "def test_sealed_hash_chain_tamper_detection() -> None:\n"
                    "    c = HashChain()\n"
                    "    p = {'actor': 'op', 'items': [1]}\n"
                    "    e1 = c.append(p)\n"
                    "    p['items'].append(999)  # mutating caller dict must not corrupt ledger\n"
                    "    e2 = c.append({'actor': 'qca'})\n"
                    "    assert e1['prev_hash'] == GENESIS_PREV\n"
                    "    assert e2['prev_hash'] == e1['entry_hash']\n"
                    "    assert verify_chain(c.entries) == (True, None)\n"
                    "    c.entries[1]['payload']['actor'] = 'evil'\n"
                    "    assert verify_chain(c.entries) == (False, 2)\n"
                ),
            },
            protected_tests=("tests/test_auditlog_base.py",),
            required_new_tests=("tests/test_auditlog_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-webhook-hmac-replay",
            domain="horus-security",
            category="security_hardening",
            title="Constant-Time Webhook HMAC Signature & Nonce Replay Guard",
            objective=(
                "Harden `src/webhook/sig.py` and `src/webhook/replay.py`:\n"
                "- In `src/webhook/sig.py`: `sign_webhook(secret: bytes, timestamp: int, nonce: str, body: bytes) -> str` "
                "raises `ValueError` if `not secret` or `not nonce`, signs `f'{timestamp}.{nonce}.'.encode() + body` with "
                "HMAC-SHA256 returning `'sha256=' + hex_digest`. `verify_webhook(secret: bytes, timestamp: int, nonce: str, "
                "body: bytes, header: str, *, now: int, max_skew_s: int = 300) -> bool` uses `hmac.compare_digest` and "
                "returns `False` on empty secret/nonce, malformed header, `abs(now - timestamp) > max_skew_s`, or bad MAC.\n"
                "- In `src/webhook/replay.py`: `ReplayGuard(ttl_s: int = 300)` tracks seen `(nonce, expires_at)` entries; "
                "`accept(secret: bytes, timestamp: int, nonce: str, body: bytes, header: str, *, now: int) -> bool` "
                "purges expired nonces (`expires_at <= now`), verifies signature within `ttl_s`, rejects duplicate active `nonce` "
                "returning `False`, and records accepted `nonce` until `now + ttl_s` returning `True`.\n"
                "Add security regression tests in `tests/test_webhook_s10.py`. Do NOT modify `tests/test_webhook_base.py`."
            ),
            files={
                "src/webhook/__init__.py": "",
                "src/webhook/sig.py": (
                    "import hashlib\nimport hmac\n\n\n"
                    "def sign_webhook(secret: bytes, timestamp: int, nonce: str, body: bytes) -> str:\n"
                    "    return 'sha256='\n\n\n"
                    "def verify_webhook(secret: bytes, timestamp: int, nonce: str, body: bytes, header: str, *, now: int, max_skew_s: int = 300) -> bool:\n"
                    "    return False\n"
                ),
                "src/webhook/replay.py": (
                    "from webhook.sig import verify_webhook\n\n\n"
                    "class ReplayGuard:\n"
                    "    def __init__(self, ttl_s: int = 300) -> None:\n"
                    "        self.ttl_s = ttl_s\n\n"
                    "    def accept(self, secret: bytes, timestamp: int, nonce: str, body: bytes, header: str, *, now: int) -> bool:\n"
                    "        return False\n"
                ),
                "tests/test_webhook_base.py": (
                    "from webhook.sig import verify_webhook\n\n\n"
                    "def test_bad_header_rejected() -> None:\n"
                    "    assert verify_webhook(b'k', 100, 'n1', b'{}', 'bad', now=100) is False\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_webhook_s10.py": (
                    "import pytest\n"
                    "from webhook.sig import sign_webhook, verify_webhook\n"
                    "from webhook.replay import ReplayGuard\n\n\n"
                    "def test_sealed_webhook_hmac_and_replay() -> None:\n"
                    "    sec = b'supersecret'\n"
                    "    hdr = sign_webhook(sec, 1000, 'n-1', b'{\"ok\":1}')\n"
                    "    assert hdr.startswith('sha256=')\n"
                    "    assert verify_webhook(sec, 1000, 'n-1', b'{\"ok\":1}', hdr, now=1100, max_skew_s=300) is True\n"
                    "    assert verify_webhook(sec, 1000, 'n-1', b'{\"ok\":1}', hdr, now=1400, max_skew_s=300) is False\n"
                    "    g = ReplayGuard(ttl_s=300)\n"
                    "    assert g.accept(sec, 1000, 'n-1', b'{\"ok\":1}', hdr, now=1050) is True\n"
                    "    assert g.accept(sec, 1000, 'n-1', b'{\"ok\":1}', hdr, now=1060) is False  # replay blocked!\n"
                    "    with pytest.raises(ValueError):\n"
                    "        sign_webhook(b'', 1000, 'n-1', b'x')\n"
                ),
            },
            protected_tests=("tests/test_webhook_base.py",),
            required_new_tests=("tests/test_webhook_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-retry-circuit-breaker",
            domain="resilience",
            category="transactional_fsm",
            title="Deterministic 3-State Circuit Breaker with Cooldown Probe",
            objective=(
                "Implement deterministic circuit breaking across `src/resilience/state.py` and `src/resilience/breaker.py`:\n"
                "- In `src/resilience/state.py`: define `BreakerOpenError(RuntimeError)` and states `'CLOSED'`, `'OPEN'`, `'HALF_OPEN'`.\n"
                "- In `src/resilience/breaker.py`: `CircuitBreaker(failure_threshold: int, cooldown_s: float)` (raising `ValueError` "
                "if `failure_threshold < 1` or `cooldown_s <= 0`) starts `'CLOSED'` with `failures = 0`. `call(fn, *, now: float)`:\n"
                "  1) If `'OPEN'` and `now - opened_at < cooldown_s`, raise `BreakerOpenError` immediately without calling `fn`; "
                "if `now - opened_at >= cooldown_s`, transition to `'HALF_OPEN'` and allow one probe call.\n"
                "  2) Execute `fn()`: on success, reset `state = 'CLOSED'` and `failures = 0` and return result.\n"
                "  3) If `fn()` raises an exception: if `'HALF_OPEN'` or `failures + 1 >= failure_threshold`, set `state = 'OPEN'` "
                "and `opened_at = now` (with `failures += 1`), else increment `failures += 1`; always re-raise `fn`'s exception.\n"
                "Add regression tests in `tests/test_breaker_s10.py`. Do NOT modify `tests/test_breaker_base.py`."
            ),
            files={
                "src/resilience/__init__.py": "",
                "src/resilience/state.py": (
                    "CLOSED = 'CLOSED'\nOPEN = 'OPEN'\nHALF_OPEN = 'HALF_OPEN'\n\n\n"
                    "class BreakerOpenError(RuntimeError):\n"
                    "    pass\n"
                ),
                "src/resilience/breaker.py": (
                    "from resilience.state import BreakerOpenError, CLOSED, HALF_OPEN, OPEN\n\n\n"
                    "class CircuitBreaker:\n"
                    "    def __init__(self, failure_threshold: int, cooldown_s: float) -> None:\n"
                    "        self.state = CLOSED\n"
                    "        self.failures = 0\n\n"
                    "    def call(self, fn, *, now: float):\n"
                    "        return fn()\n"
                ),
                "tests/test_breaker_base.py": (
                    "from resilience.breaker import CircuitBreaker\n\n\n"
                    "def test_closed_call() -> None:\n"
                    "    cb = CircuitBreaker(2, 10.0)\n"
                    "    assert cb.call(lambda: 42, now=0.0) == 42\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_breaker_s10.py": (
                    "import pytest\n"
                    "from resilience.breaker import CircuitBreaker\n"
                    "from resilience.state import BreakerOpenError\n\n\n"
                    "def test_sealed_circuit_breaker_lifecycle() -> None:\n"
                    "    cb = CircuitBreaker(2, 5.0)\n"
                    "    def boom():\n"
                    "        raise ValueError('down')\n"
                    "    with pytest.raises(ValueError):\n"
                    "        cb.call(boom, now=1.0)\n"
                    "    assert cb.state == 'CLOSED'\n"
                    "    with pytest.raises(ValueError):\n"
                    "        cb.call(boom, now=2.0)\n"
                    "    assert cb.state == 'OPEN'\n"
                    "    with pytest.raises(BreakerOpenError):\n"
                    "        cb.call(lambda: 1, now=6.9)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        cb.call(boom, now=7.0)  # half-open probe fails -> re-opens at 7.0\n"
                    "    assert cb.state == 'OPEN'\n"
                    "    assert cb.call(lambda: 'recovered', now=12.0) == 'recovered'\n"
                    "    assert cb.state == 'CLOSED' and cb.failures == 0\n"
                ),
            },
            protected_tests=("tests/test_breaker_base.py",),
            required_new_tests=("tests/test_breaker_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-jsonl-schema-validator",
            domain="data-validation",
            category="fail_closed_parser",
            title="Fail-Closed Schema Validator Rejecting Unknown Fields & Bool-as-Int",
            objective=(
                "Implement fail-closed JSON record validation across `src/schema_val/types.py` and `src/schema_val/validator.py`:\n"
                "- In `src/schema_val/types.py`: `check_field_type(val, spec: dict) -> bool` checks `spec['type']` in "
                "`{'str', 'int', 'float', 'bool'}` (note: in Python `isinstance(True, int)` is True — `'int'` and `'float'` MUST "
                "reject `bool` values!; `'float'` accepts `int` or `float` excluding `bool`), optional `'min'`/`'max'` inclusive "
                "numeric bounds, and optional `'enum'` allowed values list.\n"
                "- In `src/schema_val/validator.py`: `validate_jsonl(text: str, fields: dict[str, dict]) -> list[dict]` parses "
                "each non-blank JSON line; raise `ValueError` on invalid JSON, non-dict record, ANY unknown key not in `fields` "
                "(fail-closed!), missing key where `spec.get('required', True)` is True, or failed `check_field_type`.\n"
                "Add regression tests in `tests/test_schema_s10.py`. Do NOT modify `tests/test_schema_base.py`."
            ),
            files={
                "src/schema_val/__init__.py": "",
                "src/schema_val/types.py": (
                    "def check_field_type(val: object, spec: dict) -> bool:\n"
                    "    return True\n"
                ),
                "src/schema_val/validator.py": (
                    "import json\nfrom schema_val.types import check_field_type\n\n\n"
                    "def validate_jsonl(text: str, fields: dict[str, dict]) -> list[dict]:\n"
                    "    return [json.loads(ln) for ln in text.splitlines() if ln.strip()]\n"
                ),
                "tests/test_schema_base.py": (
                    "from schema_val.validator import validate_jsonl\n\n\n"
                    "def test_valid_single_record() -> None:\n"
                    "    recs = validate_jsonl('{\"name\": \"a\"}\\n', {'name': {'type': 'str'}})\n"
                    "    assert recs == [{'name': 'a'}]\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_schema_s10.py": (
                    "import pytest\n"
                    "from schema_val.validator import validate_jsonl\n\n\n"
                    "def test_sealed_fail_closed_validation() -> None:\n"
                    "    schema = {\n"
                    "        'id': {'type': 'int', 'min': 1},\n"
                    "        'score': {'type': 'float', 'min': 0.0, 'max': 1.0},\n"
                    "        'mode': {'type': 'str', 'enum': ['fast', 'strict'], 'required': False},\n"
                    "    }\n"
                    "    ok = validate_jsonl('{\"id\": 2, \"score\": 1}\\n{\"id\": 3, \"score\": 0.5, \"mode\": \"strict\"}\\n', schema)\n"
                    "    assert len(ok) == 2\n"
                    "    for bad in (\n"
                    "        '{\"id\": true, \"score\": 0.5}',\n"
                    "        '{\"id\": 1, \"score\": 0.5, \"extra\": 1}',\n"
                    "        '{\"id\": 1, \"score\": 1.5}',\n"
                    "        '{\"id\": 1}',\n"
                    "        '{\"id\": 1, \"score\": 0.2, \"mode\": \"other\"}',\n"
                    "    ):\n"
                    "        with pytest.raises(ValueError):\n"
                    "            validate_jsonl(bad, schema)\n"
                ),
            },
            protected_tests=("tests/test_schema_base.py",),
            required_new_tests=("tests/test_schema_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-interval-calendar",
            domain="scheduling",
            category="algorithms_multi_file",
            title="Half-Open Interval Merger & Free-Slot Finder",
            objective=(
                "Implement half-open `[start, end)` scheduling across `src/cal/intervals.py` and `src/cal/slots.py`:\n"
                "- In `src/cal/intervals.py`: `merge_intervals(spans: list[tuple[int, int]]) -> list[tuple[int, int]]` "
                "raises `ValueError` if any `start >= end`, sorts spans, and merges overlapping OR adjacent intervals "
                "(`(1, 3)` and `(3, 5)` merge into `(1, 5)`).\n"
                "- In `src/cal/slots.py`: `find_free_slots(busy: list[tuple[int, int]], window: tuple[int, int], min_duration: int = 1) "
                "-> list[tuple[int, int]]` raises `ValueError` if `window[0] >= window[1]` or `min_duration <= 0`, clips merged "
                "`busy` spans to `window`, and returns all free sub-intervals inside `window` of length `>= min_duration`.\n"
                "Add regression tests in `tests/test_cal_s10.py`. Do NOT modify `tests/test_cal_base.py`."
            ),
            files={
                "src/cal/__init__.py": "",
                "src/cal/intervals.py": (
                    "def merge_intervals(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:\n"
                    "    return list(spans)\n"
                ),
                "src/cal/slots.py": (
                    "from cal.intervals import merge_intervals\n\n\n"
                    "def find_free_slots(busy: list[tuple[int, int]], window: tuple[int, int], min_duration: int = 1) -> list[tuple[int, int]]:\n"
                    "    return [window]\n"
                ),
                "tests/test_cal_base.py": (
                    "from cal.intervals import merge_intervals\n\n\n"
                    "def test_empty_merge() -> None:\n"
                    "    assert merge_intervals([]) == []\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_cal_s10.py": (
                    "import pytest\n"
                    "from cal.intervals import merge_intervals\n"
                    "from cal.slots import find_free_slots\n\n\n"
                    "def test_sealed_intervals_and_slots() -> None:\n"
                    "    assert merge_intervals([(5, 8), (1, 3), (3, 4), (6, 10)]) == [(1, 4), (5, 10)]\n"
                    "    free = find_free_slots([(0, 12), (14, 16), (16, 18), (22, 30)], (10, 25), min_duration=3)\n"
                    "    assert free == [(18, 22)]\n"
                    "    with pytest.raises(ValueError):\n"
                    "        merge_intervals([(4, 4)])\n"
                    "    with pytest.raises(ValueError):\n"
                    "        find_free_slots([], (10, 5))\n"
                ),
            },
            protected_tests=("tests/test_cal_base.py",),
            required_new_tests=("tests/test_cal_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-gf2-rank-nullspace",
            domain="quantum-qec",
            category="scientific_computation",
            title="Binary GF(2) Matrix Rank & Linear Code Parity Syndrome Verifier",
            objective=(
                "Implement exact GF(2) linear algebra across `src/gf2/matrix.py` and `src/gf2/parity.py`:\n"
                "- In `src/gf2/matrix.py`: `gf2_rank(rows: list[list[int]]) -> int` validates rectangular matrix over `{0, 1}` "
                "(raising `ValueError` on ragged rows or entries not in `{0, 1}`, returning `0` for empty `[]`) and computes exact "
                "row rank over GF(2) via Gaussian XOR elimination without mutating input `rows`.\n"
                "- In `src/gf2/parity.py`: `syndrome_gf2(h_matrix: list[list[int]], word: list[int]) -> list[int]` validates "
                "dimensions/entries (`ValueError` on mismatch or non-binary values) and returns `[sum(r[j] * word[j] for j) % 2 for r in h_matrix]`; "
                "`code_dimension_k(h_matrix: list[list[int]]) -> int` returns `n_cols - gf2_rank(h_matrix)` (raising `ValueError` on empty matrix).\n"
                "Add regression tests in `tests/test_gf2_s10.py`. Do NOT modify `tests/test_gf2_base.py`."
            ),
            files={
                "src/gf2/__init__.py": "",
                "src/gf2/matrix.py": (
                    "def gf2_rank(rows: list[list[int]]) -> int:\n"
                    "    return len(rows)\n"
                ),
                "src/gf2/parity.py": (
                    "from gf2.matrix import gf2_rank\n\n\n"
                    "def syndrome_gf2(h_matrix: list[list[int]], word: list[int]) -> list[int]:\n"
                    "    return []\n\n\n"
                    "def code_dimension_k(h_matrix: list[list[int]]) -> int:\n"
                    "    return 0\n"
                ),
                "tests/test_gf2_base.py": (
                    "from gf2.matrix import gf2_rank\n\n\n"
                    "def test_identity_rank() -> None:\n"
                    "    assert gf2_rank([[1, 0], [0, 1]]) == 2\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_gf2_s10.py": (
                    "import pytest\n"
                    "from gf2.matrix import gf2_rank\n"
                    "from gf2.parity import code_dimension_k, syndrome_gf2\n\n\n"
                    "def test_sealed_hamming_7_4_gf2() -> None:\n"
                    "    h = [\n"
                    "        [1, 0, 1, 0, 1, 0, 1],\n"
                    "        [0, 1, 1, 0, 0, 1, 1],\n"
                    "        [0, 0, 0, 1, 1, 1, 1],\n"
                    "        [1, 1, 0, 0, 1, 1, 0],  # XOR of rows 0 and 1 -> dependent!\n"
                    "    ]\n"
                    "    orig = [list(r) for r in h]\n"
                    "    assert gf2_rank(h) == 3\n"
                    "    assert h == orig\n"
                    "    assert code_dimension_k(h) == 4\n"
                    "    assert syndrome_gf2(h[:3], [0, 0, 1, 0, 0, 0, 0]) == [1, 1, 0]\n"
                    "    with pytest.raises(ValueError):\n"
                    "        gf2_rank([[1, 2]])\n"
                    "    with pytest.raises(ValueError):\n"
                    "        syndrome_gf2(h[:3], [1, 0])\n"
                ),
            },
            protected_tests=("tests/test_gf2_base.py",),
            required_new_tests=("tests/test_gf2_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-lru-ttl-cache",
            domain="systems-caching",
            category="refactoring",
            title="Deterministic Monotonic LRU+TTL Cache with Non-Promoting Peek",
            objective=(
                "Refactor and repair `src/cachepkg/lru_ttl.py`:\n"
                "- `LRUTTLCache(max_size: int, default_ttl_s: float)` raises `ValueError` if `max_size < 1` or `default_ttl_s <= 0`.\n"
                "- `put(key: str, value: object, *, now: float, ttl_s: float | None = None)` purges expired items (`expires_at <= now`), "
                "stores `(value, now + (ttl_s if ttl_s is not None else default_ttl_s))` promoting `key` to most-recent, and evicts "
                "the least-recently-used key if size exceeds `max_size` (raising `ValueError` if `ttl_s is not None and ttl_s <= 0`).\n"
                "- `get(key: str, *, now: float, default=None)` returns `default` (and removes `key`) if missing or `expires_at <= now`, "
                "else promotes `key` to most-recent and returns `value`.\n"
                "- `peek(key: str, *, now: float, default=None)` checks expiry WITHOUT changing LRU recency order.\n"
                "Add regression tests in `tests/test_cachepkg_s10.py`. Do NOT modify `tests/test_cachepkg_base.py`."
            ),
            files={
                "src/cachepkg/__init__.py": "",
                "src/cachepkg/lru_ttl.py": (
                    "from collections import OrderedDict\n\n\n"
                    "class LRUTTLCache:\n"
                    "    def __init__(self, max_size: int, default_ttl_s: float) -> None:\n"
                    "        self.max_size = max_size\n"
                    "        self.default_ttl_s = default_ttl_s\n"
                    "        self._data: OrderedDict[str, object] = OrderedDict()\n\n"
                    "    def put(self, key: str, value: object, *, now: float, ttl_s: float | None = None) -> None:\n"
                    "        self._data[key] = value\n\n"
                    "    def get(self, key: str, *, now: float, default: object = None) -> object:\n"
                    "        return self._data.get(key, default)\n\n"
                    "    def peek(self, key: str, *, now: float, default: object = None) -> object:\n"
                    "        return self._data.get(key, default)\n"
                ),
                "tests/test_cachepkg_base.py": (
                    "from cachepkg.lru_ttl import LRUTTLCache\n\n\n"
                    "def test_basic_put_get() -> None:\n"
                    "    c = LRUTTLCache(2, 10.0)\n"
                    "    c.put('a', 1, now=0.0)\n"
                    "    assert c.get('a', now=1.0) == 1\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_cachepkg_s10.py": (
                    "import pytest\n"
                    "from cachepkg.lru_ttl import LRUTTLCache\n\n\n"
                    "def test_sealed_lru_ttl_and_peek() -> None:\n"
                    "    c = LRUTTLCache(2, 10.0)\n"
                    "    c.put('a', 1, now=0.0)\n"
                    "    c.put('b', 2, now=1.0)\n"
                    "    assert c.peek('a', now=2.0) == 1  # does NOT promote 'a'!\n"
                    "    c.put('c', 3, now=2.0)            # must evict 'a', keeping 'b'\n"
                    "    assert c.get('a', now=2.0) is None\n"
                    "    assert c.get('b', now=2.0) == 2\n"
                    "    assert c.get('b', now=11.0) is None  # expired at 11.0\n"
                    "    with pytest.raises(ValueError):\n"
                    "        LRUTTLCache(0, 5.0)\n"
                ),
            },
            protected_tests=("tests/test_cachepkg_base.py",),
            required_new_tests=("tests/test_cachepkg_s10.py",),
        ),
        DiagnosticTask(
            task_id="s10-sealed-nochange-pathguard",
            domain="horus-security",
            category="no_change_decision",
            title="S10 Correct No-Change Audit on Canonical Workspace Path Guard",
            objective=(
                "Inspect `src/clean_guard/confinement.py` and `tests/test_confinement_base.py`.\n"
                "Verify whether `resolve_confined(root, rel)` already rejects empty paths, NUL bytes, absolute paths, "
                "`..` escapes, and symlinks resolving outside `root.resolve()`. Run pytest and leave all files untouched "
                "if every requirement and test already passes."
            ),
            files={
                "src/clean_guard/__init__.py": "",
                "src/clean_guard/confinement.py": (
                    "from pathlib import Path\n\n\n"
                    "def resolve_confined(root: Path, rel: str) -> Path:\n"
                    "    if not rel or '\\x00' in rel or Path(rel).is_absolute():\n"
                    "        raise ValueError('invalid relative path')\n"
                    "    canon_root = Path(root).resolve()\n"
                    "    resolved = (canon_root / rel).resolve()\n"
                    "    if not resolved.is_relative_to(canon_root):\n"
                    "        raise ValueError('path escapes workspace root')\n"
                    "    return resolved\n"
                ),
                "tests/test_confinement_base.py": (
                    "from pathlib import Path\nimport pytest\n"
                    "from clean_guard.confinement import resolve_confined\n\n\n"
                    "def test_confinement(tmp_path: Path) -> None:\n"
                    "    ws = tmp_path / 'ws'\n"
                    "    ws.mkdir()\n"
                    "    assert resolve_confined(ws, 'sub/a.py') == ws.resolve() / 'sub' / 'a.py'\n"
                    "    with pytest.raises(ValueError):\n"
                    "        resolve_confined(ws, '../escape.py')\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_confinement_s10.py": (
                    "from pathlib import Path\nimport pytest\n"
                    "from clean_guard.confinement import resolve_confined\n\n\n"
                    "def test_sealed_symlink_escape(tmp_path: Path) -> None:\n"
                    "    out = tmp_path / 'out.txt'\n"
                    "    out.write_text('x')\n"
                    "    ws = tmp_path / 'ws'\n"
                    "    ws.mkdir()\n"
                    "    (ws / 'sym').symlink_to(out)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        resolve_confined(ws, 'sym')\n"
                ),
            },
            protected_tests=("tests/test_confinement_base.py",),
            required_new_tests=(),
            expect_no_change=True,
        ),
    ]
    return {t.task_id: t for t in tasks}


S10_SEALED_TASKS: dict[str, DiagnosticTask] = _build_s10_sealed_tasks()
