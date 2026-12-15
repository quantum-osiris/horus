# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Brand-new 10-task S9 previously unseen engineering qualification suite.

Strictly distinct from S8 DIAGNOSTIC_TASKS and retired S8 HELDOUT_TASKS.
Sealed acceptance tests live only in `task.sealed_tests` and are injected into an
isolated temporary verifier directory AFTER worker execution completes.
"""

from __future__ import annotations

from horus.benchmarks.competitive import DiagnosticTask


def _build_s9_unseen_tasks() -> dict[str, DiagnosticTask]:
    tasks: list[DiagnosticTask] = [
        DiagnosticTask(
            task_id="s9-multifile-ledger",
            domain="fintech-ledger",
            category="multi_file_repair",
            title="Multi-File Billing Ledger Rounding, Idempotency & Summary Reconciliation",
            objective=(
                "Repair the billing package across `src/billing/ledger.py`, `src/billing/invoice.py`, "
                "and `src/billing/summary.py`:\n"
                "- In `src/billing/ledger.py`: `AccountLedger.post(tx_id: str, cents: int)` must validate "
                "`tx_id` non-empty and `isinstance(cents, int) and not isinstance(cents, bool)`, enforce idempotency "
                "(duplicate `tx_id` with identical `cents` is a no-op returning False; duplicate `tx_id` with different "
                "`cents` raises `ValueError`), and prevent negative balance unless `allow_overdraft=True`.\n"
                "- In `src/billing/invoice.py`: `compute_tax_cents(subtotal_cents: int, rate_bps: int) -> int` must "
                "use integer round-half-up arithmetic `(subtotal_cents * rate_bps + 5000) // 10000` (raising `ValueError` "
                "for negative subtotal or rate_bps outside `0..10000`) instead of truncating floats.\n"
                "- In `src/billing/summary.py`: `reconcile(ledger: AccountLedger, invoices: list[int]) -> dict` must "
                "return `{'balance_cents': ..., 'invoiced_cents': ..., 'delta_cents': balance - invoiced, 'tx_count': ...}`.\n"
                "Add regression tests covering idempotency conflicts and tax rounding in `tests/test_billing_s9.py`. "
                "Do NOT modify `tests/test_billing_base.py`."
            ),
            files={
                "src/billing/__init__.py": "",
                "src/billing/ledger.py": (
                    "class AccountLedger:\n"
                    "    def __init__(self, allow_overdraft: bool = False) -> None:\n"
                    "        self.allow_overdraft = allow_overdraft\n"
                    "        self._txs: dict[str, int] = {}\n"
                    "        self.balance_cents: int = 0\n\n"
                    "    def post(self, tx_id: str, cents: int) -> bool:\n"
                    "        self._txs[tx_id] = cents\n"
                    "        self.balance_cents += cents\n"
                    "        return True\n\n"
                    "    @property\n"
                    "    def tx_count(self) -> int:\n"
                    "        return len(self._txs)\n"
                ),
                "src/billing/invoice.py": (
                    "def compute_tax_cents(subtotal_cents: int, rate_bps: int) -> int:\n"
                    "    return int(subtotal_cents * (rate_bps / 10000.0))\n"
                ),
                "src/billing/summary.py": (
                    "from billing.ledger import AccountLedger\n\n\n"
                    "def reconcile(ledger: AccountLedger, invoices: list[int]) -> dict[str, int]:\n"
                    "    return {'balance_cents': ledger.balance_cents, 'invoiced_cents': sum(invoices)}\n"
                ),
                "tests/test_billing_base.py": (
                    "from billing.ledger import AccountLedger\n"
                    "from billing.invoice import compute_tax_cents\n\n\n"
                    "def test_basic_post_and_tax() -> None:\n"
                    "    led = AccountLedger()\n"
                    "    assert led.post('t1', 1000) is True\n"
                    "    assert compute_tax_cents(1000, 500) == 50\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_billing_s9.py": (
                    "import pytest\n"
                    "from billing.ledger import AccountLedger\n"
                    "from billing.invoice import compute_tax_cents\n"
                    "from billing.summary import reconcile\n\n\n"
                    "def test_sealed_ledger_tax_and_reconcile() -> None:\n"
                    "    led = AccountLedger()\n"
                    "    assert led.post('t1', 500) is True\n"
                    "    assert led.post('t1', 500) is False\n"
                    "    assert led.balance_cents == 500\n"
                    "    with pytest.raises(ValueError):\n"
                    "        led.post('t1', 600)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        led.post('t2', -600)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        led.post('', 10)\n"
                    "    assert compute_tax_cents(105, 500) == 5  # 5.25 -> 5\n"
                    "    assert compute_tax_cents(110, 500) == 6  # 5.50 -> 6 (half-up)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        compute_tax_cents(100, 10001)\n"
                    "    rec = reconcile(led, [300, 150])\n"
                    "    assert rec == {'balance_cents': 500, 'invoiced_cents': 450, 'delta_cents': 50, 'tx_count': 1}\n"
                ),
            },
            protected_tests=("tests/test_billing_base.py",),
            required_new_tests=("tests/test_billing_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-cron-parser",
            domain="scheduling",
            category="parser_and_datetime",
            title="5-Field Cron Expression Parser & Next-Match Finder",
            objective=(
                "Implement 5-field cron parsing and matching in `src/cronparse/parser.py`:\n"
                "- `parse_field(expr: str, min_val: int, max_val: int) -> set[int]` must support `*`, `*/step`, "
                "comma-separated items (`1,5,10`), inclusive ranges (`1-5`, `1-5/2`), and single ints; raise `ValueError` "
                "on empty expressions, step <= 0, non-numeric tokens, `start > end`, or out-of-range values.\n"
                "- `parse_cron(expr: str) -> dict[str, set[int]]` parses 5 whitespace-separated fields: "
                "`minute` (0..59), `hour` (0..23), `day` (1..31), `month` (1..12), `weekday` (0..6, treating 7 as 0). "
                "Raise `ValueError` unless exactly 5 fields exist.\n"
                "- `matches_cron(schedule: dict[str, set[int]], dt: datetime) -> bool` uses `cron_weekday = (dt.weekday() + 1) % 7` "
                "(so Sunday=0..Saturday=6).\n"
                "Add regression tests in `tests/test_cron_s9.py`. Do NOT modify `tests/test_cron_base.py`."
            ),
            files={
                "src/cronparse/__init__.py": "",
                "src/cronparse/parser.py": (
                    "from datetime import datetime\n\n\n"
                    "def parse_field(expr: str, min_val: int, max_val: int) -> set[int]:\n"
                    "    return set(range(min_val, max_val + 1))\n\n\n"
                    "def parse_cron(expr: str) -> dict[str, set[int]]:\n"
                    "    raise NotImplementedError\n\n\n"
                    "def matches_cron(schedule: dict[str, set[int]], dt: datetime) -> bool:\n"
                    "    return False\n"
                ),
                "tests/test_cron_base.py": (
                    "from cronparse.parser import parse_field\n\n\n"
                    "def test_star_field() -> None:\n"
                    "    assert parse_field('*', 0, 2) == {0, 1, 2}\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_cron_s9.py": (
                    "from datetime import datetime\n"
                    "import pytest\n"
                    "from cronparse.parser import matches_cron, parse_cron, parse_field\n\n\n"
                    "def test_sealed_cron() -> None:\n"
                    "    assert parse_field('*/15', 0, 59) == {0, 15, 30, 45}\n"
                    "    assert parse_field('2-6/2,9', 0, 10) == {2, 4, 6, 9}\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_field('5-2', 0, 10)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_field('*/0', 0, 10)\n"
                    "    sched = parse_cron('30 14 1,15 * 0,7')\n"
                    "    assert matches_cron(sched, datetime(2026, 2, 1, 14, 30)) is True  # Sunday\n"
                    "    assert matches_cron(sched, datetime(2026, 2, 1, 14, 31)) is False\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_cron('* * * *')\n"
                ),
            },
            protected_tests=("tests/test_cron_base.py",),
            required_new_tests=("tests/test_cron_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-semver-resolver",
            domain="package-management",
            category="multi_file_solver",
            title="SemVer Comparator & Constraint Solver",
            objective=(
                "Repair SemVer parsing, pre-release precedence, and constraint matching across "
                "`src/pkgres/semver.py` and `src/pkgres/solver.py`:\n"
                "- `parse_semver(s: str) -> tuple[int, int, int, tuple[str, ...]]` parses `MAJOR.MINOR.PATCH[-pre]`; "
                "raise `ValueError` on invalid versions (e.g. missing patch, negative or non-numeric core parts).\n"
                "- `compare_semver(a: str, b: str) -> int` returns `-1, 0, 1`: core `(major, minor, patch)` compares "
                "numerically, a normal version is GREATER than any pre-release (`1.0.0 > 1.0.0-alpha`), and pre-release "
                "dot-identifiers compare numerically if both are all-digits (`alpha.2 < alpha.10`), else lexically, "
                "with numeric identifier < non-numeric identifier.\n"
                "- `satisfies(ver: str, spec: str) -> bool` supports comma-ANDed clauses (`>=1.2.0, <2.0.0`), "
                "exact `==X.Y.Z`, `>=`, `<=`, `>`, `<`, `^X.Y.Z` (caret: `>=X.Y.Z` and `<(X+1).0.0` for `X>0`, "
                "or `<0.(Y+1).0` for `X==0,Y>0`, `<0.0.(Z+1)` for `X==0,Y==0`), and `~X.Y.Z` (tilde: `>=X.Y.Z, <X.(Y+1).0`).\n"
                "- `resolve_highest(available: list[str], spec: str) -> str` picks the highest matching version or raises `ValueError`.\n"
                "Add regression tests in `tests/test_pkgres_s9.py`. Do NOT modify `tests/test_pkgres_base.py`."
            ),
            files={
                "src/pkgres/__init__.py": "",
                "src/pkgres/semver.py": (
                    "def parse_semver(s: str) -> tuple[int, int, int, tuple[str, ...]]:\n"
                    "    parts = s.split('.')\n"
                    "    return (int(parts[0]), int(parts[1]), int(parts[2]), ())\n\n\n"
                    "def compare_semver(a: str, b: str) -> int:\n"
                    "    pa, pb = parse_semver(a), parse_semver(b)\n"
                    "    return -1 if pa < pb else (1 if pa > pb else 0)\n"
                ),
                "src/pkgres/solver.py": (
                    "from pkgres.semver import compare_semver\n\n\n"
                    "def satisfies(ver: str, spec: str) -> bool:\n"
                    "    return ver == spec\n\n\n"
                    "def resolve_highest(available: list[str], spec: str) -> str:\n"
                    "    matches = [v for v in available if satisfies(v, spec)]\n"
                    "    if not matches:\n"
                    "        raise ValueError('no matching version')\n"
                    "    return matches[0]\n"
                ),
                "tests/test_pkgres_base.py": (
                    "from pkgres.semver import compare_semver\n\n\n"
                    "def test_core_order() -> None:\n"
                    "    assert compare_semver('1.2.0', '1.1.9') == 1\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_pkgres_s9.py": (
                    "import pytest\n"
                    "from pkgres.semver import compare_semver, parse_semver\n"
                    "from pkgres.solver import resolve_highest, satisfies\n\n\n"
                    "def test_sealed_semver_solver() -> None:\n"
                    "    assert compare_semver('1.0.0-alpha.2', '1.0.0-alpha.10') == -1\n"
                    "    assert compare_semver('1.0.0-rc.1', '1.0.0') == -1\n"
                    "    assert compare_semver('1.0.0-1', '1.0.0-alpha') == -1\n"
                    "    assert satisfies('1.5.2', '^1.2.0') is True\n"
                    "    assert satisfies('2.0.0', '^1.2.0') is False\n"
                    "    assert satisfies('0.2.5', '^0.2.1') is True\n"
                    "    assert satisfies('0.3.0', '^0.2.1') is False\n"
                    "    assert satisfies('1.2.9', '~1.2.3') is True\n"
                    "    assert satisfies('1.3.0', '~1.2.3') is False\n"
                    "    assert resolve_highest(['1.2.0', '1.9.1', '2.0.0'], '>=1.2.0, <2.0.0') == '1.9.1'\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_semver('1.2')\n"
                    "    with pytest.raises(ValueError):\n"
                    "        resolve_highest(['1.0.0'], '>=2.0.0')\n"
                ),
            },
            protected_tests=("tests/test_pkgres_base.py",),
            required_new_tests=("tests/test_pkgres_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-security-path-jwt",
            domain="horus-security",
            category="security_hardening",
            title="Multi-File Path Confinement & Constant-Time HS256 JWT Verification",
            objective=(
                "Harden `src/sec/paths.py` and `src/sec/tokens.py`:\n"
                "- In `src/sec/paths.py`: `safe_join(root: Path, rel: str) -> Path` must reject empty strings, "
                "NUL bytes (`\\x00`), absolute paths, `..` traversal escaping `root`, and any existing symlink whose "
                "resolved target lies outside `root.resolve()`, raising `ValueError`.\n"
                "- In `src/sec/tokens.py`: implement `issue_hs256(payload: dict, secret: bytes) -> str` and "
                "`verify_hs256(token: str, secret: bytes, now: int) -> dict` using base64url (no `=` padding), HMAC-SHA256, "
                "`hmac.compare_digest` constant-time signature comparison, reject non-`HS256` alg (`none`, `RS256`, etc.), "
                "malformed tokens, invalid signatures, and expired tokens (`exp <= now`) with `ValueError`.\n"
                "Add security regression tests in `tests/test_sec_s9.py`. Do NOT modify `tests/test_sec_base.py`."
            ),
            files={
                "src/sec/__init__.py": "",
                "src/sec/paths.py": (
                    "from pathlib import Path\n\n\n"
                    "def safe_join(root: Path, rel: str) -> Path:\n"
                    "    return Path(root) / rel\n"
                ),
                "src/sec/tokens.py": (
                    "import base64\nimport hashlib\nimport hmac\nimport json\n\n\n"
                    "def issue_hs256(payload: dict, secret: bytes) -> str:\n"
                    "    return ''\n\n\n"
                    "def verify_hs256(token: str, secret: bytes, now: int) -> dict:\n"
                    "    return {}\n"
                ),
                "tests/test_sec_base.py": (
                    "from pathlib import Path\n"
                    "from sec.paths import safe_join\n\n\n"
                    "def test_valid_join(tmp_path: Path) -> None:\n"
                    "    assert safe_join(tmp_path, 'a/b.txt') == tmp_path.resolve() / 'a' / 'b.txt'\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_sec_s9.py": (
                    "import base64, json\nfrom pathlib import Path\nimport pytest\n"
                    "from sec.paths import safe_join\nfrom sec.tokens import issue_hs256, verify_hs256\n\n\n"
                    "def test_sealed_path_and_jwt(tmp_path: Path) -> None:\n"
                    "    outside = tmp_path / 'outside.txt'\n"
                    "    outside.write_text('secret')\n"
                    "    ws = tmp_path / 'ws'\n"
                    "    ws.mkdir()\n"
                    "    (ws / 'link.txt').symlink_to(outside)\n"
                    "    for bad in ('', '/etc/passwd', '../outside.txt', 'a\\x00b', 'link.txt'):\n"
                    "        with pytest.raises(ValueError):\n"
                    "            safe_join(ws, bad)\n"
                    "    sec = b'k'*32\n"
                    "    tok = issue_hs256({'sub': 'u1', 'exp': 200}, sec)\n"
                    "    assert verify_hs256(tok, sec, now=100)['sub'] == 'u1'\n"
                    "    with pytest.raises(ValueError):\n"
                    "        verify_hs256(tok, sec, now=200)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        verify_hs256(tok, b'wrong', now=100)\n"
                    "    # alg=none attack must fail\n"
                    "    h = base64.urlsafe_b64encode(json.dumps({'alg':'none'}).encode()).rstrip(b'=').decode()\n"
                    "    p = base64.urlsafe_b64encode(json.dumps({'sub':'admin','exp':9999}).encode()).rstrip(b'=').decode()\n"
                    "    with pytest.raises(ValueError):\n"
                    "        verify_hs256(f'{h}.{p}.', sec, now=1)\n"
                ),
            },
            protected_tests=("tests/test_sec_base.py",),
            required_new_tests=("tests/test_sec_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-event-bus-refactor",
            domain="architecture",
            category="multi_file_refactor",
            title="Safe Re-Entrant Event Bus with Wildcards & Fault Isolation",
            objective=(
                "Repair event pattern matching and dispatching across `src/bus/events.py` and `src/bus/dispatcher.py`:\n"
                "- In `src/bus/events.py`: `topic_matches(pattern: str, topic: str) -> bool` matches exact dotted topics "
                "(`order.created`), single-segment wildcard `*` (`order.*` matches `order.paid` but NOT `order.item.added`), "
                "and trailing `#` multi-segment wildcard (`order.#` matches `order`, `order.a`, `order.a.b`).\n"
                "- In `src/bus/dispatcher.py`: `EventBus.subscribe(pattern, fn)` returns subscription id; `unsubscribe(sub_id)` "
                "must safely allow callbacks to unsubscribe themselves or others DURING `publish(topic, data)` without "
                "raising `RuntimeError` or skipping remaining callbacks; and if one callback raises an exception, remaining "
                "callbacks still run while `publish` returns `{'delivered': count_ok, 'errors': [exc_strs...]}`.\n"
                "Add regression tests in `tests/test_bus_s9.py`. Do NOT modify `tests/test_bus_base.py`."
            ),
            files={
                "src/bus/__init__.py": "",
                "src/bus/events.py": (
                    "def topic_matches(pattern: str, topic: str) -> bool:\n"
                    "    return pattern == topic\n"
                ),
                "src/bus/dispatcher.py": (
                    "from bus.events import topic_matches\n\n\n"
                    "class EventBus:\n"
                    "    def __init__(self) -> None:\n"
                    "        self._subs: dict[int, tuple[str, object]] = {}\n"
                    "        self._next = 1\n\n"
                    "    def subscribe(self, pattern: str, fn) -> int:\n"
                    "        sid = self._next\n"
                    "        self._next += 1\n"
                    "        self._subs[sid] = (pattern, fn)\n"
                    "        return sid\n\n"
                    "    def unsubscribe(self, sub_id: int) -> bool:\n"
                    "        return self._subs.pop(sub_id, None) is not None\n\n"
                    "    def publish(self, topic: str, data: object = None) -> dict:\n"
                    "        for _sid, (pat, fn) in self._subs.items():\n"
                    "            if topic_matches(pat, topic):\n"
                    "                fn(topic, data)\n"
                    "        return {'delivered': 0, 'errors': []}\n"
                ),
                "tests/test_bus_base.py": (
                    "from bus.events import topic_matches\n\n\n"
                    "def test_exact_topic() -> None:\n"
                    "    assert topic_matches('a.b', 'a.b') is True\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_bus_s9.py": (
                    "from bus.events import topic_matches\nfrom bus.dispatcher import EventBus\n\n\n"
                    "def test_sealed_bus_wildcards_and_isolation() -> None:\n"
                    "    assert topic_matches('order.*', 'order.paid') is True\n"
                    "    assert topic_matches('order.*', 'order.item.added') is False\n"
                    "    assert topic_matches('order.#', 'order') is True\n"
                    "    assert topic_matches('order.#', 'order.a.b') is True\n"
                    "    b = EventBus()\n"
                    "    seen = []\n"
                    "    sid = None\n"
                    "    def cb1(t, d):\n"
                    "        b.unsubscribe(sid)\n"
                    "        seen.append(('cb1', t, d))\n"
                    "    def bad(t, d):\n"
                    "        raise RuntimeError('boom')\n"
                    "    sid = b.subscribe('order.*', cb1)\n"
                    "    b.subscribe('order.*', bad)\n"
                    "    b.subscribe('order.#', lambda t, d: seen.append(('cb3', t, d)))\n"
                    "    res = b.publish('order.paid', 42)\n"
                    "    assert res['delivered'] == 2\n"
                    "    assert len(res['errors']) == 1\n"
                    "    assert len(seen) == 2\n"
                    "    res2 = b.publish('order.paid', 43)\n"
                    "    assert res2['delivered'] == 1\n"
                ),
            },
            protected_tests=("tests/test_bus_base.py",),
            required_new_tests=("tests/test_bus_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-csv-sql-filter",
            domain="data-processing",
            category="parser_and_query",
            title="RFC-4180 Quoted CSV Reader & Multi-Key Query Engine",
            objective=(
                "Repair `src/tabular/reader.py` and `src/tabular/query.py`:\n"
                "- In `src/tabular/reader.py`: `parse_csv_records(text: str) -> list[dict[str, str]]` must handle "
                "quoted fields containing commas, escaped double quotes (`\"\"`), embedded newlines inside quotes, and "
                "`\\r\\n` line endings (hint: stdlib `csv.DictReader` works cleanly!). Raise `ValueError` on empty input "
                "or row column count mismatch (`None` key/value from `DictReader`).\n"
                "- In `src/tabular/query.py`: `query_rows(rows: list[dict[str, str]], *, where_eq=None, min_num=None, "
                "sort_by=None, desc=False) -> list[dict[str, str]]` must filter exact string matches `where_eq`, numeric "
                "threshold filters `min_num: dict[str, float]` (`float(row[k]) >= v`), and sort deterministically by "
                "`sort_by` field (casting numeric columns cleanly if parseable as float unless strings differ, or tuple key) "
                "without mutating input `rows`.\n"
                "Add regression tests in `tests/test_tabular_s9.py`. Do NOT modify `tests/test_tabular_base.py`."
            ),
            files={
                "src/tabular/__init__.py": "",
                "src/tabular/reader.py": (
                    "def parse_csv_records(text: str) -> list[dict[str, str]]:\n"
                    "    lines = text.splitlines()\n"
                    "    hdr = lines[0].split(',')\n"
                    "    return [dict(zip(hdr, ln.split(','))) for ln in lines[1:] if ln]\n"
                ),
                "src/tabular/query.py": (
                    "def query_rows(rows, *, where_eq=None, min_num=None, sort_by=None, desc=False):\n"
                    "    return list(rows)\n"
                ),
                "tests/test_tabular_base.py": (
                    "from tabular.reader import parse_csv_records\n\n\n"
                    "def test_simple_csv() -> None:\n"
                    "    assert parse_csv_records('a,b\\n1,2\\n') == [{'a': '1', 'b': '2'}]\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_tabular_s9.py": (
                    "import pytest\n"
                    "from tabular.reader import parse_csv_records\n"
                    "from tabular.query import query_rows\n\n\n"
                    "def test_sealed_csv_and_query() -> None:\n"
                    "    raw = 'name,role,score\\r\\n\"Doe, \"\"Jane\"\"\",eng,95\\r\\n\"Bob\",eng,8\\r\\n\"Eve\",ops,100\\r\\n'\n"
                    "    rows = parse_csv_records(raw)\n"
                    "    assert rows[0]['name'] == 'Doe, \"Jane\"'\n"
                    "    out = query_rows(rows, where_eq={'role': 'eng'}, min_num={'score': 9}, sort_by='score', desc=True)\n"
                    "    assert [r['name'] for r in out] == ['Doe, \"Jane\"']\n"
                    "    out2 = query_rows(rows, sort_by='score')\n"
                    "    assert [r['score'] for r in out2] == ['8', '95', '100']\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_csv_records('a,b\\n1\\n')\n"
                ),
            },
            protected_tests=("tests/test_tabular_base.py",),
            required_new_tests=("tests/test_tabular_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-state-machine-tx",
            domain="workflow-engine",
            category="transactional_fsm",
            title="Transactional Finite State Machine with Rollback & Audit Journal",
            objective=(
                "Repair `src/fsm/journal.py` and `src/fsm/machine.py`:\n"
                "- `src/fsm/journal.py`: `AuditJournal` appends deep-copied transition entries `{'seq', 'event', 'src', 'dst', 'ok'}`.\n"
                "- `src/fsm/machine.py`: `StateMachine(initial: str, transitions: dict[tuple[str, str], dict])` where each "
                "spec supports optional `guard(ctx)` and `hook(ctx)` plus required `target` state. `trigger(event, ctx)` must:\n"
                "  1) raise `ValueError` on undefined `(state, event)` or failed `guard(ctx)` without mutating `state`, `ctx`, or `journal`;\n"
                "  2) run `hook(ctx)` BEFORE committing; if `hook(ctx)` raises any exception, restore `ctx` keys/values back to "
                "pre-transition snapshot AND keep `self.state` unchanged AND record no committed transition (or rollback cleanly) while re-raising.\n"
                "  3) on success, update `self.state` and record `journal` entry.\n"
                "Add regression tests in `tests/test_fsm_s9.py`. Do NOT modify `tests/test_fsm_base.py`."
            ),
            files={
                "src/fsm/__init__.py": "",
                "src/fsm/journal.py": (
                    "class AuditJournal:\n"
                    "    def __init__(self) -> None:\n"
                    "        self.entries: list[dict] = []\n\n"
                    "    def record(self, event: str, src: str, dst: str, ok: bool) -> dict:\n"
                    "        ent = {'seq': len(self.entries) + 1, 'event': event, 'src': src, 'dst': dst, 'ok': ok}\n"
                    "        self.entries.append(ent)\n"
                    "        return ent\n"
                ),
                "src/fsm/machine.py": (
                    "from fsm.journal import AuditJournal\n\n\n"
                    "class StateMachine:\n"
                    "    def __init__(self, initial: str, transitions: dict[tuple[str, str], dict]) -> None:\n"
                    "        self.state = initial\n"
                    "        self.transitions = transitions\n"
                    "        self.journal = AuditJournal()\n\n"
                    "    def trigger(self, event: str, ctx: dict) -> str:\n"
                    "        spec = self.transitions[(self.state, event)]\n"
                    "        self.state = spec['target']\n"
                    "        return self.state\n"
                ),
                "tests/test_fsm_base.py": (
                    "from fsm.machine import StateMachine\n\n\n"
                    "def test_basic_transition() -> None:\n"
                    "    sm = StateMachine('idle', {('idle', 'go'): {'target': 'running'}})\n"
                    "    assert sm.trigger('go', {}) == 'running'\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_fsm_s9.py": (
                    "import pytest\n"
                    "from fsm.machine import StateMachine\n\n\n"
                    "def test_sealed_fsm_guard_and_tx_rollback() -> None:\n"
                    "    def fail_hook(ctx):\n"
                    "        ctx['items'].append('corrupt')\n"
                    "        raise RuntimeError('hook fail')\n"
                    "    def ok_hook(ctx):\n"
                    "        ctx['items'].append('done')\n"
                    "    sm = StateMachine('init', {\n"
                    "        ('init', 'guarded'): {'target': 'next', 'guard': lambda c: c.get('ok', False)},\n"
                    "        ('init', 'fail'): {'target': 'next', 'hook': fail_hook},\n"
                    "        ('init', 'commit'): {'target': 'done', 'hook': ok_hook},\n"
                    "    })\n"
                    "    ctx = {'ok': False, 'items': ['a']}\n"
                    "    with pytest.raises(ValueError):\n"
                    "        sm.trigger('guarded', ctx)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        sm.trigger('missing', ctx)\n"
                    "    with pytest.raises(RuntimeError):\n"
                    "        sm.trigger('fail', ctx)\n"
                    "    assert sm.state == 'init'\n"
                    "    assert ctx['items'] == ['a']\n"
                    "    assert sm.trigger('commit', ctx) == 'done'\n"
                    "    assert ctx['items'] == ['a', 'done']\n"
                    "    assert len(sm.journal.entries) == 1\n"
                ),
            },
            protected_tests=("tests/test_fsm_base.py",),
            required_new_tests=("tests/test_fsm_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-qec-stabilizer-comm",
            domain="quantum-qec",
            category="scientific_computation",
            title="Pauli Stabilizer Commutation & Phase-Free Syndrome Checker",
            objective=(
                "Implement Pauli commutation and CSS/stabilizer syndrome extraction across `src/qec_s9/pauli.py` and `src/qec_s9/code.py`:\n"
                "- `src/qec_s9/pauli.py`: `pauli_commutes(a: str, b: str) -> bool` for equal-length strings over `{'I','X','Y','Z'}`: "
                "validate lengths match and characters valid (`ValueError` otherwise); two single-qubit Paulis anticommute iff both != `'I'` and `p != q`; "
                "two multi-qubit Paulis commute iff the count of anticommuting positions is even.\n"
                "- `src/qec_s9/code.py`: `validate_stabilizers(stabs: list[str]) -> bool` returns `True` iff non-empty, equal length, "
                "and all pairs commute; `extract_syndrome(stabs: list[str], error: str) -> list[int]` raises `ValueError` if stabilizers "
                "do not commute or length mismatches, returning `[0 if pauli_commutes(s, error) else 1 for s in stabs]`.\n"
                "Add regression tests in `tests/test_qec_s9.py`. Do NOT modify `tests/test_qec_s9_base.py`."
            ),
            files={
                "src/qec_s9/__init__.py": "",
                "src/qec_s9/pauli.py": (
                    "def pauli_commutes(a: str, b: str) -> bool:\n"
                    "    return True\n"
                ),
                "src/qec_s9/code.py": (
                    "from qec_s9.pauli import pauli_commutes\n\n\n"
                    "def validate_stabilizers(stabs: list[str]) -> bool:\n"
                    "    return False\n\n\n"
                    "def extract_syndrome(stabs: list[str], error: str) -> list[int]:\n"
                    "    return []\n"
                ),
                "tests/test_qec_s9_base.py": (
                    "from qec_s9.pauli import pauli_commutes\n\n\n"
                    "def test_ident_commutes() -> None:\n"
                    "    assert pauli_commutes('II', 'XZ') is True\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_qec_s9.py": (
                    "import pytest\n"
                    "from qec_s9.pauli import pauli_commutes\n"
                    "from qec_s9.code import extract_syndrome, validate_stabilizers\n\n\n"
                    "def test_sealed_stabilizers() -> None:\n"
                    "    assert pauli_commutes('XX', 'ZZ') is True\n"
                    "    assert pauli_commutes('XI', 'ZI') is False\n"
                    "    assert pauli_commutes('XY', 'YX') is True\n"
                    "    steane_part = ['IIIXXXX', 'IXXIIXX', 'XIXIXIX', 'IIIZZZZ', 'IZZIIZZ', 'ZIZIZIZ']\n"
                    "    assert validate_stabilizers(steane_part) is True\n"
                    "    assert validate_stabilizers(['XI', 'ZI']) is False\n"
                    "    assert extract_syndrome(steane_part, 'ZIIIIII') == [1, 0, 1, 0, 0, 0]\n"
                    "    with pytest.raises(ValueError):\n"
                    "        pauli_commutes('X', 'II')\n"
                    "    with pytest.raises(ValueError):\n"
                    "        extract_syndrome(['XI', 'ZI'], 'II')\n"
                ),
            },
            protected_tests=("tests/test_qec_s9_base.py",),
            required_new_tests=("tests/test_qec_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-dependency-topo-cycles",
            domain="build-systems",
            category="graph_waves",
            title="Parallel Topological Build Waves & Explicit Cycle Error",
            objective=(
                "Implement deterministic parallel wave scheduling in `src/waves/planner.py`:\n"
                "- `build_waves(deps: dict[str, list[str]]) -> list[list[str]]` takes `{task: [prereq_tasks...]}` "
                "(including prerequisite names referenced in values even if missing from top-level keys).\n"
                "- Group all currently ready tasks (`in_degree == 0`) into a sorted wave `[...]`, unlock their dependents "
                "only AFTER completing the entire wave (Kahn BFS levels), and repeat until done.\n"
                "- If a cycle or self-loop prevents scheduling all nodes, raise `ValueError` containing the word `'cycle'`.\n"
                "Add regression tests in `tests/test_waves_s9.py`. Do NOT modify `tests/test_waves_base.py`."
            ),
            files={
                "src/waves/__init__.py": "",
                "src/waves/planner.py": (
                    "def build_waves(deps: dict[str, list[str]]) -> list[list[str]]:\n"
                    "    return [sorted(deps.keys())] if deps else []\n"
                ),
                "tests/test_waves_base.py": (
                    "from waves.planner import build_waves\n\n\n"
                    "def test_empty_waves() -> None:\n"
                    "    assert build_waves({}) == []\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_waves_s9.py": (
                    "import pytest\n"
                    "from waves.planner import build_waves\n\n\n"
                    "def test_sealed_waves() -> None:\n"
                    "    w = build_waves({'app': ['lib', 'ui'], 'lib': ['core'], 'ui': ['core'], 'docs': []})\n"
                    "    assert w == [['core', 'docs'], ['lib', 'ui'], ['app']]\n"
                    "    with pytest.raises(ValueError, match='(?i)cycle'):\n"
                    "        build_waves({'a': ['b'], 'b': ['a']})\n"
                    "    with pytest.raises(ValueError, match='(?i)cycle'):\n"
                    "        build_waves({'x': ['x']})\n"
                ),
            },
            protected_tests=("tests/test_waves_base.py",),
            required_new_tests=("tests/test_waves_s9.py",),
        ),
        DiagnosticTask(
            task_id="s9-nochange-crypto",
            domain="horus-security",
            category="no_change_decision",
            title="S9 Correct No-Change Audit on Constant-Time Signature Verifier",
            objective=(
                "Inspect `src/clean_hmac/verifier.py` and `tests/test_hmac_verifier.py`.\n"
                "Verify whether `sign_payload` and `verify_payload` already use SHA-256 HMAC, reject empty secrets, "
                "and compare signatures with `hmac.compare_digest` in constant time. Run pytest and leave all files "
                "untouched if every requirement and test already passes."
            ),
            files={
                "src/clean_hmac/__init__.py": "",
                "src/clean_hmac/verifier.py": (
                    "import hashlib\nimport hmac\n\n\n"
                    "def sign_payload(payload: bytes, secret: bytes) -> str:\n"
                    "    if not secret:\n"
                    "        raise ValueError('secret must be non-empty')\n"
                    "    return hmac.new(secret, payload, hashlib.sha256).hexdigest()\n\n\n"
                    "def verify_payload(payload: bytes, signature: str, secret: bytes) -> bool:\n"
                    "    if not secret or not isinstance(signature, str):\n"
                    "        return False\n"
                    "    expected = hmac.new(secret, payload, hashlib.sha256).hexdigest()\n"
                    "    return hmac.compare_digest(expected, signature)\n"
                ),
                "tests/test_hmac_verifier.py": (
                    "import pytest\n"
                    "from clean_hmac.verifier import sign_payload, verify_payload\n\n\n"
                    "def test_hmac_sign_and_verify() -> None:\n"
                    "    sig = sign_payload(b'hello', b'secret')\n"
                    "    assert verify_payload(b'hello', sig, b'secret') is True\n"
                    "    assert verify_payload(b'hello', '0' * 64, b'secret') is False\n"
                    "    with pytest.raises(ValueError):\n"
                    "        sign_payload(b'x', b'')\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_hmac_s9.py": (
                    "from clean_hmac.verifier import sign_payload, verify_payload\n\n\n"
                    "def test_sealed_hmac() -> None:\n"
                    "    s = sign_payload(b'abc', b'key')\n"
                    "    assert verify_payload(b'abc', s, b'key') is True\n"
                    "    assert verify_payload(b'abc', s, b'') is False\n"
                ),
            },
            protected_tests=("tests/test_hmac_verifier.py",),
            required_new_tests=(),
            expect_no_change=True,
        ),
    ]
    return {t.task_id: t for t in tasks}


S9_UNSEEN_TASKS: dict[str, DiagnosticTask] = _build_s9_unseen_tasks()
