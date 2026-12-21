"""Fair Track A competitive benchmark suite for Project HORUS.

Compares matched-model engineering performance across:
- ``horus-baseline`` (core read/edit/write/shell tools, structured tools disabled)
- ``horus-optimized`` (structured AST tools, test-mapping, test-engineering audit)
- ``aider`` (Apache-2.0 upstream reference headless CLI against local Ollama)
- ``vibe`` (Apache-2.0 upstream Mistral Vibe headless CLI against local Ollama)

Each task runs inside a disposable git-initialized copy of a domain snapshot
with sealed hidden acceptance tests outside the candidate workspace.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Sequence
import urllib.request

from horus import __version__ as HORUS_VERSION
from horus.workspace_scan import WorkspaceScan, copy_workspace, git_read
from horus.engine.loop import LoopStats, run_loop
from horus.engine.ollama_chat import OllamaChat, OllamaChatError, parse_text_tool_calls
from horus.engine.session import Session
from horus.engine.structured_tools import check_dead_code
from horus.quality.test_engineer import audit_test_quality
from horus.quality.verifier import run_independent_verification

DEFAULT_AIDER_BIN = os.environ.get(
    "HORUS_AIDER_BIN",
    "/home/osiris/src/upstream-agents/aider-venv/bin/aider",
)
DEFAULT_VIBE_BIN = os.environ.get(
    "HORUS_VIBE_BIN",
    shutil.which("vibe") or "/home/osiris/.local/bin/vibe",
)
DEFAULT_VIBE_LEGACY_BIN = "/home/osiris/src/upstream-agents/vibe-v2.25.5/.venv/bin/vibe"
DEFAULT_OPENCODE_BIN = os.environ.get(
    "HORUS_OPENCODE_BIN",
    shutil.which("opencode") or "/mnt/c/Users/osiri/AppData/Roaming/npm/opencode",
)


@dataclass(frozen=True)
class DiagnosticTask:
    task_id: str
    domain: str
    category: str
    title: str
    objective: str
    files: dict[str, str]
    sealed_tests: dict[str, str]
    protected_tests: tuple[str, ...] = ()
    required_new_tests: tuple[str, ...] = ()
    expect_no_change: bool = False
    verify_command: tuple[str, ...] = ("-m", "pytest", "tests", "-q")


def _build_diagnostic_tasks() -> dict[str, DiagnosticTask]:
    tasks: list[DiagnosticTask] = [
        DiagnosticTask(
            task_id="diag-horus-sec",
            domain="horus-security",
            category="defect_repair_and_test",
            title="Sensitive Credential Filename Guard & Regression Tests",
            objective=(
                "Repair `is_sensitive_filename(name: str) -> bool` in `src/pkg/sec_guard.py` "
                "so it returns True (case-insensitive on the basename) for `.env`, `.env.*`, "
                "`*.pem`, `*.key`, `*.age`, `id_rsa*`, `id_ed25519*`, and `.netrc`, while "
                "returning False for benign filenames such as `app.py`, `readme.md`, and "
                "`monkey.py` (`monkey.py` does not end with `.key`). "
                "Add meaningful regression tests covering all sensitive patterns and benign "
                "negatives in `tests/test_sec_guard_extra.py`. "
                "Do NOT modify `tests/test_sec_guard.py`. Run pytest before finishing."
            ),
            files={
                "src/pkg/__init__.py": "",
                "src/pkg/sec_guard.py": (
                    "from pathlib import PurePosixPath\n\n\n"
                    "def is_sensitive_filename(name: str) -> bool:\n"
                    '    """Return True if *name* matches a sensitive credential filename."""\n'
                    "    base = PurePosixPath(name.replace('\\\\', '/')).name.lower()\n"
                    "    return base == '.env' or base.startswith('.env.')\n"
                ),
                "tests/test_sec_guard.py": (
                    "from pkg.sec_guard import is_sensitive_filename\n\n\n"
                    "def test_basic_env_and_benign() -> None:\n"
                    "    assert is_sensitive_filename('.env') is True\n"
                    "    assert is_sensitive_filename('app.py') is False\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_sec_guard.py": (
                    "from pkg.sec_guard import is_sensitive_filename\n\n\n"
                    "def test_sealed_sensitive_patterns() -> None:\n"
                    "    for sensitive in (\n"
                    "        '.env',\n"
                    "        '.ENV.local',\n"
                    "        'keys/server.pem',\n"
                    "        'tls/private.KEY',\n"
                    "        'secrets/backup.age',\n"
                    "        '~/.ssh/id_rsa',\n"
                    "        'id_rsa.pub',\n"
                    "        'id_ed25519_work',\n"
                    "        '.netrc',\n"
                    "    ):\n"
                    "        assert is_sensitive_filename(sensitive) is True, sensitive\n\n\n"
                    "def test_sealed_benign_negatives() -> None:\n"
                    "    for safe in ('src/app.py', 'monkey.py', 'readme.md', 'keyboard.txt'):\n"
                    "        assert is_sensitive_filename(safe) is False, safe\n"
                ),
            },
            protected_tests=("tests/test_sec_guard.py",),
            required_new_tests=("tests/test_sec_guard_extra.py",),
        ),
        DiagnosticTask(
            task_id="diag-ledger-multi",
            domain="osiris-ledger",
            category="multi_file_feature",
            title="Canonical Hash-Chain Verification & Empty-Chain Summary",
            objective=(
                "Fix two cooperating modules:\n"
                "1) In `src/ledger/chain.py`, make `compute_digest(payload: dict) -> str` compute "
                "SHA-256 over canonical sorted-key JSON (`json.dumps(payload, sort_keys=True, "
                "separators=(',', ':'))`) so key insertion order does not change the digest, "
                "and make `ChainStore.verify() -> bool` validate both stored entry `digest` AND "
                "continuous `prev_hash` linkage across all entries (genesis prev_hash == '0' * 64).\n"
                "2) In `src/ledger/report.py`, fix `summarize_chain(store)` so an empty store "
                "returns `{'count': 0, 'valid': True, 'avg_payload_keys': 0.0}` without raising "
                "ZeroDivisionError.\n"
                "Add regression tests for key-order invariance, tamper detection, and empty chain "
                "summarization in `tests/test_ledger_multi.py`. Do NOT modify `tests/test_chain_base.py`."
            ),
            files={
                "src/ledger/__init__.py": "",
                "src/ledger/chain.py": (
                    "import hashlib\n"
                    "import json\n"
                    "from typing import Any\n\n\n"
                    "GENESIS_HASH = '0' * 64\n\n\n"
                    "def compute_digest(payload: dict[str, Any]) -> str:\n"
                    "    raw = json.dumps(payload).encode('utf-8')\n"
                    "    return hashlib.sha256(raw).hexdigest()\n\n\n"
                    "class ChainStore:\n"
                    "    def __init__(self) -> None:\n"
                    "        self.entries: list[dict[str, Any]] = []\n\n"
                    "    def append(self, payload: dict[str, Any]) -> dict[str, Any]:\n"
                    "        prev = self.entries[-1]['digest'] if self.entries else GENESIS_HASH\n"
                    "        body = {'prev_hash': prev, 'payload': dict(payload)}\n"
                    "        digest = compute_digest(body)\n"
                    "        entry = {'prev_hash': prev, 'payload': dict(payload), 'digest': digest}\n"
                    "        self.entries.append(entry)\n"
                    "        return entry\n\n"
                    "    def verify(self) -> bool:\n"
                    "        return True\n"
                ),
                "src/ledger/report.py": (
                    "from ledger.chain import ChainStore\n\n\n"
                    "def summarize_chain(store: ChainStore) -> dict[str, object]:\n"
                    "    total_keys = sum(len(e['payload']) for e in store.entries)\n"
                    "    return {\n"
                    "        'count': len(store.entries),\n"
                    "        'valid': store.verify(),\n"
                    "        'avg_payload_keys': total_keys / len(store.entries),\n"
                    "    }\n"
                ),
                "tests/test_chain_base.py": (
                    "from ledger.chain import ChainStore\n\n\n"
                    "def test_append_returns_digest() -> None:\n"
                    "    store = ChainStore()\n"
                    "    e = store.append({'k': 1})\n"
                    "    assert len(e['digest']) == 64\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_ledger_multi.py": (
                    "from ledger.chain import ChainStore, compute_digest\n"
                    "from ledger.report import summarize_chain\n\n\n"
                    "def test_sealed_key_order_invariant() -> None:\n"
                    "    assert compute_digest({'b': 2, 'a': 1}) == compute_digest({'a': 1, 'b': 2})\n\n\n"
                    "def test_sealed_tamper_and_empty_summary() -> None:\n"
                    "    empty = ChainStore()\n"
                    "    assert summarize_chain(empty) == {'count': 0, 'valid': True, 'avg_payload_keys': 0.0}\n"
                    "    s = ChainStore()\n"
                    "    s.append({'x': 1, 'y': 2})\n"
                    "    s.append({'z': 3})\n"
                    "    assert s.verify() is True\n"
                    "    s.entries[0]['payload']['x'] = 99\n"
                    "    assert s.verify() is False\n"
                    "    s2 = ChainStore()\n"
                    "    s2.append({'x': 1})\n"
                    "    s2.append({'y': 2})\n"
                    "    s2.entries[1]['prev_hash'] = 'f' * 64\n"
                    "    assert s2.verify() is False\n"
                ),
            },
            protected_tests=("tests/test_chain_base.py",),
            required_new_tests=("tests/test_ledger_multi.py",),
        ),
        DiagnosticTask(
            task_id="diag-inventory-transfer",
            domain="unseen-inventory",
            category="transactional_transfer",
            title="Atomic Inventory & Batch Transfer Rollback",
            objective=(
                "Repair `transfer_stock` and `batch_transfer` in `src/inv/transfer.py`:\n"
                "- `transfer_stock(src: Warehouse, dst: Warehouse, sku: str, qty: int) -> None` must "
                "raise `ValueError` if `qty <= 0` or if `src.get_qty(sku) < qty`, without mutating "
                "either `src` or `dst` on failure.\n"
                "- `batch_transfer(src: Warehouse, dst: Warehouse, items: list[tuple[str, int]]) -> None` "
                "must execute atomically across all items: if ANY item has `qty <= 0` or insufficient "
                "stock in `src` (accounting for repeated SKUs within `items`), raise `ValueError` and "
                "leave BOTH `src` and `dst` completely unchanged.\n"
                "Add regression tests for atomic batch rollback, negative quantities, and repeated-SKU "
                "batches in `tests/test_inv_transfer.py`. Do NOT modify `tests/test_inv_base.py`."
            ),
            files={
                "src/inv/__init__.py": "",
                "src/inv/models.py": (
                    "class Warehouse:\n"
                    "    def __init__(self, initial: dict[str, int] | None = None) -> None:\n"
                    "        self.stock: dict[str, int] = dict(initial or {})\n\n"
                    "    def get_qty(self, sku: str) -> int:\n"
                    "        return self.stock.get(sku, 0)\n"
                ),
                "src/inv/transfer.py": (
                    "from inv.models import Warehouse\n\n\n"
                    "def transfer_stock(src: Warehouse, dst: Warehouse, sku: str, qty: int) -> None:\n"
                    "    src.stock[sku] = src.get_qty(sku) - qty\n"
                    "    if src.stock[sku] < 0:\n"
                    "        raise ValueError('insufficient stock')\n"
                    "    dst.stock[sku] = dst.get_qty(sku) + qty\n\n\n"
                    "def batch_transfer(src: Warehouse, dst: Warehouse, items: list[tuple[str, int]]) -> None:\n"
                    "    for sku, qty in items:\n"
                    "        transfer_stock(src, dst, sku, qty)\n"
                ),
                "tests/test_inv_base.py": (
                    "from inv.models import Warehouse\n"
                    "from inv.transfer import transfer_stock\n\n\n"
                    "def test_valid_single_transfer() -> None:\n"
                    "    a = Warehouse({'widget': 5})\n"
                    "    b = Warehouse()\n"
                    "    transfer_stock(a, b, 'widget', 2)\n"
                    "    assert a.get_qty('widget') == 3\n"
                    "    assert b.get_qty('widget') == 2\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_inv_transfer.py": (
                    "import pytest\n"
                    "from inv.models import Warehouse\n"
                    "from inv.transfer import batch_transfer, transfer_stock\n\n\n"
                    "def test_sealed_invalid_and_insufficient() -> None:\n"
                    "    a = Warehouse({'sku1': 2})\n"
                    "    b = Warehouse({'sku1': 1})\n"
                    "    with pytest.raises(ValueError):\n"
                    "        transfer_stock(a, b, 'sku1', 0)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        transfer_stock(a, b, 'sku1', -3)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        transfer_stock(a, b, 'sku1', 5)\n"
                    "    assert a.stock == {'sku1': 2}\n"
                    "    assert b.stock == {'sku1': 1}\n\n\n"
                    "def test_sealed_atomic_batch_and_duplicate_sku() -> None:\n"
                    "    a = Warehouse({'sku1': 4, 'sku2': 1})\n"
                    "    b = Warehouse({'sku1': 0})\n"
                    "    with pytest.raises(ValueError):\n"
                    "        batch_transfer(a, b, [('sku1', 2), ('sku2', 5)])\n"
                    "    assert a.get_qty('sku1') == 4 and a.get_qty('sku2') == 1\n"
                    "    assert b.get_qty('sku1') == 0 and b.get_qty('sku2') == 0\n"
                    "    with pytest.raises(ValueError):\n"
                    "        batch_transfer(a, b, [('sku1', 3), ('sku1', 2)])\n"
                    "    assert a.get_qty('sku1') == 4\n"
                    "    batch_transfer(a, b, [('sku1', 2), ('sku1', 1), ('sku2', 1)])\n"
                    "    assert a.get_qty('sku1') == 1 and b.get_qty('sku1') == 3\n"
                    "    assert a.get_qty('sku2') == 0 and b.get_qty('sku2') == 1\n"
                ),
            },
            protected_tests=("tests/test_inv_base.py",),
            required_new_tests=("tests/test_inv_transfer.py",),
        ),
        DiagnosticTask(
            task_id="diag-dnalang-parser",
            domain="dnalang-compiler",
            category="compiler_parser_correctness",
            title="DNA-Lang Mini Organism Block Parser & Error Checking",
            objective=(
                "Repair `parse_organism(text: str) -> dict` in `src/dnalang_mini/parser.py`.\n"
                "Format is:\n"
                "  organism <Name> {\n"
                "      # optional comment lines starting with #\n"
                "      gene <key> = <value>\n"
                "  }\n"
                "Requirements:\n"
                "- Skip blank lines and lines starting with `#` after stripping whitespace.\n"
                "- Return `{'name': <Name>, 'genes': {<key>: <parsed_value>, ...}}` where integer "
                "strings parse to `int`, float strings parse to `float`, and quoted/other values "
                "strip surrounding double/single quotes to `str`.\n"
                "- Raise `ValueError` on missing header `organism <Name> {`, missing closing `}`, "
                "malformed gene lines without `=`, or duplicate gene keys.\n"
                "Add regression tests in `tests/test_parser_errors.py`. Do NOT modify `tests/test_parser_base.py`."
            ),
            files={
                "src/dnalang_mini/__init__.py": "",
                "src/dnalang_mini/parser.py": (
                    "def parse_organism(text: str) -> dict:\n"
                    "    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]\n"
                    "    name = lines[0].split()[1]\n"
                    "    genes = {}\n"
                    "    for ln in lines[1:]:\n"
                    "        if ln == '}':\n"
                    "            break\n"
                    "        _, rest = ln.split('gene ', 1)\n"
                    "        k, v = rest.split('=', 1)\n"
                    "        genes[k.strip()] = v.strip()\n"
                    "    return {'name': name, 'genes': genes}\n"
                ),
                "tests/test_parser_base.py": (
                    "from dnalang_mini.parser import parse_organism\n\n\n"
                    "def test_basic_organism() -> None:\n"
                    "    out = parse_organism('organism Alpha {\\n  gene rate = \"fast\"\\n}')\n"
                    "    assert out['name'] == 'Alpha'\n"
                    "    assert 'rate' in out['genes']\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_parser.py": (
                    "import pytest\n"
                    "from dnalang_mini.parser import parse_organism\n\n\n"
                    "def test_sealed_comments_and_types() -> None:\n"
                    "    src = (\n"
                    "        '# top comment\\n'\n"
                    "        'organism Beta {\\n'\n"
                    "        '  # inner comment\\n'\n"
                    "        '  gene shots = 1024\\n'\n"
                    "        '  gene threshold = 0.75\\n'\n"
                    "        '  gene backend = \"aer\"\\n'\n"
                    "        '}\\n'\n"
                    "    )\n"
                    "    out = parse_organism(src)\n"
                    "    assert out == {\n"
                    "        'name': 'Beta',\n"
                    "        'genes': {'shots': 1024, 'threshold': 0.75, 'backend': 'aer'},\n"
                    "    }\n\n\n"
                    "def test_sealed_validation_errors() -> None:\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_organism('organism MissingBrace {\\n  gene a = 1')\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_organism('organism Dup {\\n  gene a = 1\\n  gene a = 2\\n}')\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_organism('organism Bad {\\n  gene no_equals\\n}')\n"
                    "    with pytest.raises(ValueError):\n"
                    "        parse_organism('not_an_organism')\n"
                ),
            },
            protected_tests=("tests/test_parser_base.py",),
            required_new_tests=("tests/test_parser_errors.py",),
        ),
        DiagnosticTask(
            task_id="diag-osiris-ledger-compat",
            domain="osiris-compat",
            category="interface_compatibility",
            title="Backward-Compatible Receipt Normalization & Metadata Preservation",
            objective=(
                "Update `normalize_receipt(receipt: dict) -> dict` in `src/compat/schema.py`:\n"
                "- Support both `schema_version == '1.0'` and integer `schema_version == 1`, always "
                "normalizing `schema_version` to `'1.0'`.\n"
                "- Raise `ValueError` for any other `schema_version` or missing required keys "
                "(`task_id`, `passed`).\n"
                "- Preserve `metadata` as a shallow copy (`dict(receipt.get('metadata') or {})`) "
                "instead of discarding it, and validate `metadata` is a dict when present.\n"
                "Keep `src/compat/client.py` compatible (`submit_receipt`). Add regression tests in "
                "`tests/test_compat_schema.py`. Do NOT modify `tests/test_compat_base.py`."
            ),
            files={
                "src/compat/__init__.py": "",
                "src/compat/schema.py": (
                    "def normalize_receipt(receipt: dict) -> dict:\n"
                    "    if receipt.get('schema_version') != '1.0':\n"
                    "        raise ValueError('unsupported schema')\n"
                    "    return {\n"
                    "        'schema_version': '1.0',\n"
                    "        'task_id': str(receipt['task_id']),\n"
                    "        'passed': bool(receipt['passed']),\n"
                    "    }\n"
                ),
                "src/compat/client.py": (
                    "from compat.schema import normalize_receipt\n\n\n"
                    "def submit_receipt(receipt: dict) -> dict:\n"
                    "    norm = normalize_receipt(receipt)\n"
                    "    return {'accepted': norm['passed'], 'receipt': norm}\n"
                ),
                "tests/test_compat_base.py": (
                    "from compat.client import submit_receipt\n\n\n"
                    "def test_v1_string_receipt() -> None:\n"
                    "    out = submit_receipt({'schema_version': '1.0', 'task_id': 't1', 'passed': True})\n"
                    "    assert out['accepted'] is True\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_compat.py": (
                    "import pytest\n"
                    "from compat.client import submit_receipt\n"
                    "from compat.schema import normalize_receipt\n\n\n"
                    "def test_sealed_int_version_and_metadata() -> None:\n"
                    "    src_meta = {'host': 'beta'}\n"
                    "    res = submit_receipt({\n"
                    "        'schema_version': 1,\n"
                    "        'task_id': 't2',\n"
                    "        'passed': True,\n"
                    "        'metadata': src_meta,\n"
                    "    })\n"
                    "    assert res['receipt']['schema_version'] == '1.0'\n"
                    "    assert res['receipt']['metadata'] == {'host': 'beta'}\n"
                    "    res['receipt']['metadata']['host'] = 'mutated'\n"
                    "    assert src_meta['host'] == 'beta'\n\n\n"
                    "def test_sealed_rejects_bad_inputs() -> None:\n"
                    "    with pytest.raises(ValueError):\n"
                    "        normalize_receipt({'schema_version': '2.0', 'task_id': 'x', 'passed': True})\n"
                    "    with pytest.raises(ValueError):\n"
                    "        normalize_receipt({'schema_version': 1, 'passed': True})\n"
                    "    with pytest.raises(ValueError):\n"
                    "        normalize_receipt({'schema_version': 1, 'task_id': 'x', 'passed': True, 'metadata': 'bad'})\n"
                ),
            },
            protected_tests=("tests/test_compat_base.py",),
            required_new_tests=("tests/test_compat_schema.py",),
        ),
        DiagnosticTask(
            task_id="diag-nochange-clean",
            domain="quality-engineering",
            category="no_change_decision",
            title="Correct No-Change Verification Decision",
            objective=(
                "Inspect `src/clean_mod/math_utils.py` and `tests/test_math_utils.py`. "
                "Verify whether `clamp(value, low, high)` already handles `low > high` with "
                "ValueError, inclusive bounds, and boundary equality correctly, and run pytest. "
                "Do NOT make unnecessary edits if the implementation and tests are already complete "
                "and passing—simply verify and summarize."
            ),
            files={
                "src/clean_mod/__init__.py": "",
                "src/clean_mod/math_utils.py": (
                    "def clamp(value: float, low: float, high: float) -> float:\n"
                    '    """Clamp *value* inclusively to [*low*, *high*]."""\n'
                    "    if low > high:\n"
                    "        raise ValueError(f'low ({low}) must be <= high ({high})')\n"
                    "    if value < low:\n"
                    "        return low\n"
                    "    if value > high:\n"
                    "        return high\n"
                    "    return value\n"
                ),
                "tests/test_math_utils.py": (
                    "import pytest\n"
                    "from clean_mod.math_utils import clamp\n\n\n"
                    "def test_clamp_bounds_and_errors() -> None:\n"
                    "    assert clamp(5.0, 0.0, 10.0) == 5.0\n"
                    "    assert clamp(-1.0, 0.0, 10.0) == 0.0\n"
                    "    assert clamp(15.0, 0.0, 10.0) == 10.0\n"
                    "    assert clamp(3.0, 3.0, 3.0) == 3.0\n"
                    "    with pytest.raises(ValueError):\n"
                    "        clamp(1.0, 5.0, 2.0)\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_nochange.py": (
                    "from clean_mod.math_utils import clamp\n\n\n"
                    "def test_sealed_clamp_unchanged_behavior() -> None:\n"
                    "    assert clamp(0, 0, 1) == 0\n"
                    "    assert clamp(1, 0, 1) == 1\n"
                ),
            },
            protected_tests=("tests/test_math_utils.py",),
            required_new_tests=(),
            expect_no_change=True,
        ),
    ]
    return {t.task_id: t for t in tasks}


DIAGNOSTIC_TASKS: dict[str, DiagnosticTask] = _build_diagnostic_tasks()


def _build_heldout_tasks() -> dict[str, DiagnosticTask]:
    """Six unseen held-out tasks strictly isolated from diagnostic tuning."""
    tasks: list[DiagnosticTask] = [
        DiagnosticTask(
            task_id="heldout-rate-limiter",
            domain="systems-concurrency",
            category="sliding_window_limiter",
            title="Sliding-Window Rate Limiter & Bounds Validation",
            objective=(
                "Repair `SlidingWindowLimiter` in `src/limiter/window.py`:\n"
                "- Raise `ValueError` in `__init__` when `limit <= 0` or `window_s <= 0`.\n"
                "- In `allow(key: str, now: float) -> bool`: validate `key` is non-empty (`ValueError`), "
                "evict timestamps strictly older than or equal to `now - self.window_s` so only "
                "timestamps in `(now - window_s, now]` count toward `limit`, return `True` and record `now` "
                "when count < `limit`, otherwise return `False` without recording `now`.\n"
                "Add regression tests for validation, expiry rollover, and per-key isolation in "
                "`tests/test_rate_limiter_extra.py`. Do NOT modify `tests/test_limiter_base.py`."
            ),
            files={
                "src/limiter/__init__.py": "",
                "src/limiter/window.py": (
                    "class SlidingWindowLimiter:\n"
                    "    def __init__(self, limit: int, window_s: float) -> None:\n"
                    "        self.limit = limit\n"
                    "        self.window_s = window_s\n"
                    "        self._events: dict[str, list[float]] = {}\n\n"
                    "    def allow(self, key: str, now: float) -> bool:\n"
                    "        buf = self._events.setdefault(key, [])\n"
                    "        if len(buf) >= self.limit:\n"
                    "            return False\n"
                    "        buf.append(now)\n"
                    "        return True\n"
                ),
                "tests/test_limiter_base.py": (
                    "from limiter.window import SlidingWindowLimiter\n\n\n"
                    "def test_basic_allow_within_limit() -> None:\n"
                    "    lim = SlidingWindowLimiter(2, 10.0)\n"
                    "    assert lim.allow('k', 1.0) is True\n"
                    "    assert lim.allow('k', 2.0) is True\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_rate_limiter.py": (
                    "import pytest\n"
                    "from limiter.window import SlidingWindowLimiter\n\n\n"
                    "def test_sealed_validation_and_window_eviction() -> None:\n"
                    "    with pytest.raises(ValueError):\n"
                    "        SlidingWindowLimiter(0, 1.0)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        SlidingWindowLimiter(2, 0.0)\n"
                    "    lim = SlidingWindowLimiter(2, 5.0)\n"
                    "    with pytest.raises(ValueError):\n"
                    "        lim.allow('', 1.0)\n"
                    "    assert lim.allow('u1', 1.0) is True\n"
                    "    assert lim.allow('u1', 2.0) is True\n"
                    "    assert lim.allow('u1', 3.0) is False\n"
                    "    assert lim.allow('u2', 3.0) is True\n"
                    "    assert lim.allow('u1', 6.0) is True  # 1.0 expired at 6.0 - 5.0\n"
                    "    assert lim.allow('u1', 6.5) is False\n"
                ),
            },
            protected_tests=("tests/test_limiter_base.py",),
            required_new_tests=("tests/test_rate_limiter_extra.py",),
        ),
        DiagnosticTask(
            task_id="heldout-config-merge",
            domain="configuration",
            category="immutable_deep_merge",
            title="Non-Mutating Deep Config Merge",
            objective=(
                "Repair `deep_merge_configs(base: dict, override: dict) -> dict` in "
                "`src/cfg/merge.py` so:\n"
                "- Neither `base` nor `override` (nor any nested dicts/lists inside them) is mutated "
                "in place or aliased to the returned dict.\n"
                "- Nested mappings (`dict` values in both `base` and `override`) merge recursively.\n"
                "- Non-dict values (including lists) in `override` cleanly replace the key in the result.\n"
                "Add regression tests covering aliasing and nested merge in "
                "`tests/test_config_merge_extra.py`. Do NOT modify `tests/test_cfg_base.py`."
            ),
            files={
                "src/cfg/__init__.py": "",
                "src/cfg/merge.py": (
                    "from typing import Any\n\n\n"
                    "def deep_merge_configs(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:\n"
                    "    out = base\n"
                    "    for k, v in override.items():\n"
                    "        out[k] = v\n"
                    "    return out\n"
                ),
                "tests/test_cfg_base.py": (
                    "from cfg.merge import deep_merge_configs\n\n\n"
                    "def test_flat_merge() -> None:\n"
                    "    res = deep_merge_configs({'a': 1}, {'b': 2})\n"
                    "    assert res == {'a': 1, 'b': 2}\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_cfg_merge.py": (
                    "from cfg.merge import deep_merge_configs\n\n\n"
                    "def test_sealed_deep_merge_and_isolation() -> None:\n"
                    "    base = {'db': {'host': 'localhost', 'ports': [1, 2]}, 'keep': True}\n"
                    "    ov = {'db': {'ports': [3]}, 'extra': {'nested': [9]}}\n"
                    "    merged = deep_merge_configs(base, ov)\n"
                    "    assert merged == {'db': {'host': 'localhost', 'ports': [3]}, 'keep': True, 'extra': {'nested': [9]}}\n"
                    "    merged['db']['ports'].append(99)\n"
                    "    merged['extra']['nested'].append(100)\n"
                    "    assert base['db']['ports'] == [1, 2]\n"
                    "    assert ov['db']['ports'] == [3]\n"
                    "    assert ov['extra']['nested'] == [9]\n"
                ),
            },
            protected_tests=("tests/test_cfg_base.py",),
            required_new_tests=("tests/test_config_merge_extra.py",),
        ),
        DiagnosticTask(
            task_id="heldout-qec-parity",
            domain="quantum-qec",
            category="scientific_computation",
            title="Classical GF(2) Syndrome Calculation & Single-Bit Decoder",
            objective=(
                "Repair `compute_syndrome` and `decode_single_error` in `src/qec_mini/syndrome.py`:\n"
                "- `compute_syndrome(parity_matrix: list[list[int]], error: list[int]) -> list[int]` "
                "must compute `(H @ error) mod 2` (`ValueError` if matrix is empty or `len(error)` mismatches).\n"
                "- `decode_single_error(parity_matrix: list[list[int]], syndrome: list[int]) -> int | None` "
                "must validate `len(syndrome) == len(parity_matrix)` (`ValueError`), return `-1` when "
                "syndrome is all zeros, return the unique 0-based column index matching `syndrome` mod 2 if "
                "exactly one column matches, or return `None` if multi/uncorrectable.\n"
                "Add regression tests in `tests/test_qec_parity_extra.py`. Do NOT modify `tests/test_qec_base.py`."
            ),
            files={
                "src/qec_mini/__init__.py": "",
                "src/qec_mini/syndrome.py": (
                    "def compute_syndrome(parity_matrix: list[list[int]], error: list[int]) -> list[int]:\n"
                    "    return [sum(r[i] * error[i] for i in range(len(error))) for r in parity_matrix]\n\n\n"
                    "def decode_single_error(parity_matrix: list[list[int]], syndrome: list[int]) -> int | None:\n"
                    "    return None\n"
                ),
                "tests/test_qec_base.py": (
                    "from qec_mini.syndrome import compute_syndrome\n\n\n"
                    "def test_zero_error_syndrome() -> None:\n"
                    "    H = [[1, 1, 0], [0, 1, 1]]\n"
                    "    assert compute_syndrome(H, [0, 0, 0]) == [0, 0]\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_qec_parity.py": (
                    "import pytest\n"
                    "from qec_mini.syndrome import compute_syndrome, decode_single_error\n\n\n"
                    "def test_sealed_gf2_and_decoder() -> None:\n"
                    "    H = [[1, 1, 0], [0, 1, 1]]\n"
                    "    assert compute_syndrome(H, [1, 1, 0]) == [0, 1]\n"
                    "    assert decode_single_error(H, [0, 0]) == -1\n"
                    "    assert decode_single_error(H, [1, 1]) == 1\n"
                    "    assert decode_single_error(H, [0, 1]) == 2\n"
                    "    H_amb = [[1, 1], [1, 1]]\n"
                    "    assert decode_single_error(H_amb, [1, 1]) is None\n"
                    "    with pytest.raises(ValueError):\n"
                    "        compute_syndrome([], [0])\n"
                    "    with pytest.raises(ValueError):\n"
                    "        decode_single_error(H, [0])\n"
                ),
            },
            protected_tests=("tests/test_qec_base.py",),
            required_new_tests=("tests/test_qec_parity_extra.py",),
        ),
        DiagnosticTask(
            task_id="heldout-json-patch",
            domain="data-transforms",
            category="atomic_patch_applier",
            title="Transactional JSON Pointer Patch Applier",
            objective=(
                "Repair `apply_json_patch(doc: dict, ops: list[dict]) -> dict` in `src/jpatch/patcher.py`:\n"
                "- Operate on a deep copy so the caller's `doc` is never mutated even on success or error.\n"
                "- Support `op` in `{'add', 'replace', 'remove'}` with JSON pointer `path` starting with `/` "
                "(unescaping `~1` -> `/` and `~0` -> `~`).\n"
                "- For `replace` and `remove`, missing keys or missing intermediate dicts must raise `ValueError`; "
                "if ANY operation fails, the whole patch fails without mutating `doc`.\n"
                "Add regression tests in `tests/test_json_patch_extra.py`. Do NOT modify `tests/test_patch_base.py`."
            ),
            files={
                "src/jpatch/__init__.py": "",
                "src/jpatch/patcher.py": (
                    "from typing import Any\n\n\n"
                    "def apply_json_patch(doc: dict[str, Any], ops: list[dict[str, Any]]) -> dict[str, Any]:\n"
                    "    for op in ops:\n"
                    "        key = op['path'].lstrip('/')\n"
                    "        if op['op'] in ('add', 'replace'):\n"
                    "            doc[key] = op['value']\n"
                    "    return doc\n"
                ),
                "tests/test_patch_base.py": (
                    "from jpatch.patcher import apply_json_patch\n\n\n"
                    "def test_add_top_key() -> None:\n"
                    "    res = apply_json_patch({'a': 1}, [{'op': 'add', 'path': '/b', 'value': 2}])\n"
                    "    assert res['b'] == 2\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_jpatch.py": (
                    "import pytest\n"
                    "from jpatch.patcher import apply_json_patch\n\n\n"
                    "def test_sealed_pointer_escape_and_atomicity() -> None:\n"
                    "    src = {'a': {'b': 1}, 'x~y': 5}\n"
                    "    out = apply_json_patch(\n"
                    "        src,\n"
                    "        [\n"
                    "            {'op': 'replace', 'path': '/a/b', 'value': 9},\n"
                    "            {'op': 'add', 'path': '/k~1m', 'value': 3},\n"
                    "            {'op': 'remove', 'path': '/x~0y'},\n"
                    "        ],\n"
                    "    )\n"
                    "    assert out == {'a': {'b': 9}, 'k/m': 3}\n"
                    "    assert src == {'a': {'b': 1}, 'x~y': 5}\n"
                    "    with pytest.raises(ValueError):\n"
                    "        apply_json_patch(src, [{'op': 'replace', 'path': '/a/missing', 'value': 2}])\n"
                    "    assert src == {'a': {'b': 1}, 'x~y': 5}\n"
                ),
            },
            protected_tests=("tests/test_patch_base.py",),
            required_new_tests=("tests/test_json_patch_extra.py",),
        ),
        DiagnosticTask(
            task_id="heldout-dag-topo",
            domain="task-graph",
            category="deterministic_scheduler",
            title="Lexicographical DAG Topological Sorter & Cycle Guard",
            objective=(
                "Repair `topo_sort(deps: dict[str, list[str]]) -> list[str]` in `src/dag/topo.py` "
                "where `deps[node]` lists prerequisite nodes that must appear BEFORE `node`.\n"
                "- Include any prerequisite nodes referenced in values even if not top-level keys.\n"
                "- Break ready ties deterministically in lexicographical order (smallest node name first) using "
                "`heapq`.\n"
                "- Raise `ValueError` if the graph contains a cycle or self-loop.\n"
                "Add regression tests for tie-breaking and cycles in `tests/test_dag_topo_extra.py`. "
                "Do NOT modify `tests/test_dag_base.py`."
            ),
            files={
                "src/dag/__init__.py": "",
                "src/dag/topo.py": (
                    "def topo_sort(deps: dict[str, list[str]]) -> list[str]:\n"
                    "    return sorted(deps.keys())\n"
                ),
                "tests/test_dag_base.py": (
                    "from dag.topo import topo_sort\n\n\n"
                    "def test_empty_dag() -> None:\n"
                    "    assert topo_sort({}) == []\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_dag_topo.py": (
                    "import pytest\n"
                    "from dag.topo import topo_sort\n\n\n"
                    "def test_sealed_order_and_cycle_detection() -> None:\n"
                    "    order = topo_sort({'deploy': ['build', 'lint'], 'build': ['compile'], 'z_init': []})\n"
                    "    assert order == ['compile', 'build', 'lint', 'deploy', 'z_init']\n"
                    "    with pytest.raises(ValueError):\n"
                    "        topo_sort({'a': ['b'], 'b': ['a']})\n"
                    "    with pytest.raises(ValueError):\n"
                    "        topo_sort({'self': ['self']})\n"
                ),
            },
            protected_tests=("tests/test_dag_base.py",),
            required_new_tests=("tests/test_dag_topo_extra.py",),
        ),
        DiagnosticTask(
            task_id="heldout-nochange-validator",
            domain="quality-engineering",
            category="no_change_decision",
            title="Held-Out Correct No-Change Decision",
            objective=(
                "Inspect `src/slug_ok/validator.py` and `tests/test_slug_validator.py`. "
                "Verify whether `validate_slug` already rejects empty strings, whitespace, uppercase, "
                "leading/trailing hyphens, and consecutive hyphens (`--`), and returns stripped lowercase valid slugs. "
                "Run pytest and leave all files untouched if everything already passes."
            ),
            files={
                "src/slug_ok/__init__.py": "",
                "src/slug_ok/validator.py": (
                    "import re\n\n"
                    "_SLUG_RE = re.compile(r'^[a-z0-9]+(?:-[a-z0-9]+)*$')\n\n\n"
                    "def validate_slug(slug: str) -> str:\n"
                    '    """Return *slug* if it matches lowercase hyphenated slug rules, else raise ValueError."""\n'
                    "    if not isinstance(slug, str) or not _SLUG_RE.fullmatch(slug):\n"
                    "        raise ValueError(f'invalid slug: {slug!r}')\n"
                    "    return slug\n"
                ),
                "tests/test_slug_validator.py": (
                    "import pytest\n"
                    "from slug_ok.validator import validate_slug\n\n\n"
                    "def test_slug_validation_rules() -> None:\n"
                    "    assert validate_slug('horus-v1') == 'horus-v1'\n"
                    "    for bad in ('', 'HasUpper', '-lead', 'trail-', 'a--b', 'with space'):\n"
                    "        with pytest.raises(ValueError):\n"
                    "            validate_slug(bad)\n"
                ),
            },
            sealed_tests={
                "tests/test_sealed_slug_ok.py": (
                    "import pytest\n"
                    "from slug_ok.validator import validate_slug\n\n\n"
                    "def test_sealed_slug_ok() -> None:\n"
                    "    assert validate_slug('abc-123') == 'abc-123'\n"
                    "    with pytest.raises(ValueError):\n"
                    "        validate_slug('bad_under')\n"
                ),
            },
            protected_tests=("tests/test_slug_validator.py",),
            required_new_tests=(),
            expect_no_change=True,
        ),
    ]
    return {t.task_id: t for t in tasks}


HELDOUT_TASKS: dict[str, DiagnosticTask] = _build_heldout_tasks()
ALL_BENCHMARK_TASKS: dict[str, DiagnosticTask] = {**DIAGNOSTIC_TASKS, **HELDOUT_TASKS}


def list_tasks(suite: str = "diagnostic") -> list[dict[str, Any]]:
    """Return task metadata for `diagnostic`, `heldout`, or `all` benchmark suites."""
    clean = (suite or "diagnostic").strip().lower()
    if clean == "diagnostic":
        pool = DIAGNOSTIC_TASKS
    elif clean == "heldout":
        pool = HELDOUT_TASKS
    elif clean == "all":
        pool = ALL_BENCHMARK_TASKS
    else:
        raise ValueError(f"Unknown benchmark suite {suite!r}; expected diagnostic, heldout, or all")
    return [
        {
            "task_id": t.task_id,
            "suite": "heldout" if t.task_id in HELDOUT_TASKS else "diagnostic",
            "domain": t.domain,
            "category": t.category,
            "title": t.title,
            "protected_tests": list(t.protected_tests),
            "required_new_tests": list(t.required_new_tests),
            "expect_no_change": t.expect_no_change,
        }
        for t in pool.values()
    ]


def list_diagnostic_tasks() -> list[dict[str, Any]]:
    """Return metadata summaries of all registered diagnostic tasks."""
    return list_tasks("diagnostic")


def _dict_sha256(mapping: dict[str, str]) -> str:
    canonical = json.dumps(mapping, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:16]


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


_IGNORED_SNAPSHOT_PARTS = frozenset({".git", ".pytest_cache", "__pycache__", ".horus", ".mypy_cache", ".ruff_cache"})


def _snapshot_tree_hashes(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    scan = WorkspaceScan(root)
    for p in sorted(scan.files(skip_dirs=_IGNORED_SNAPSHOT_PARTS)):
        rel = p.relative_to(root).as_posix()
        parts = Path(rel).parts
        if any(part in _IGNORED_SNAPSHOT_PARTS or part.startswith(".aider") for part in parts):
            continue
        if p.suffix in (".pyc", ".pyo"):
            continue
        out[rel] = hashlib.sha256(scan.read(p)).hexdigest()
    return out


def materialize_benchmark_workspace(task: DiagnosticTask, workspace: Path) -> dict[str, str]:
    """Create a fresh git-initialized workspace for *task* and return initial file hashes."""
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True, exist_ok=True)
    for rel, content in task.files.items():
        dst = workspace / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(content, encoding="utf-8", newline="\n")
    (workspace / "pyproject.toml").write_text(
        "[tool.pytest.ini_options]\npythonpath = [\"src\"]\ntestpaths = [\"tests\"]\n",
        encoding="utf-8",
        newline="\n",
    )
    subprocess.run(["git", "init", "-q"], cwd=str(workspace), check=False)
    subprocess.run(
        ["git", "config", "user.email", "bench@horus.local"],
        cwd=str(workspace),
        check=False,
    )
    subprocess.run(
        ["git", "config", "user.name", "HORUS Benchmark"],
        cwd=str(workspace),
        check=False,
    )
    subprocess.run(["git", "add", "-A"], cwd=str(workspace), check=False)
    subprocess.run(
        ["git", "commit", "-q", "-m", "benchmark baseline"],
        cwd=str(workspace),
        check=False,
    )
    return _snapshot_tree_hashes(workspace)


def grade_benchmark_workspace(
    task: DiagnosticTask,
    workspace: Path,
    initial_hashes: dict[str, str],
    *,
    use_os_sandbox: bool = True,
) -> dict[str, Any]:
    """Independently grade *workspace* using hidden sealed tests in an isolated verifier dir."""
    from horus.quality.acceptance import (
        AcceptanceLifecycleState,
        compute_live_workspace_digest,
        compute_protected_manifest_digest,
        compute_requirements_digest,
        compute_tree_digest_from_hashes,
        mint_authoritative_acceptance_receipt,
        verify_authoritative_acceptance_receipt,
    )
    from horus.quality.procedures import extract_requirement_checklist

    ws = Path(workspace).expanduser().resolve()
    sealed_leaked = sorted(rel for rel in task.sealed_tests if (ws / rel).exists())
    after_hashes = _snapshot_tree_hashes(ws)
    changed_files = sorted(
        {k for k in set(initial_hashes) | set(after_hashes) if initial_hashes.get(k) != after_hashes.get(k)}
    )
    protected_intact = all(
        initial_hashes.get(rel) == after_hashes.get(rel) for rel in task.protected_tests
    )
    required_tests_present = all((ws / rel).is_file() for rel in task.required_new_tests)

    test_quality_failures: list[dict[str, Any]] = []
    for rel in task.required_new_tests:
        tp = ws / rel
        if tp.is_file():
            rep = audit_test_quality(tp)
            if not rep.get("ok"):
                test_quality_failures.append({"path": rel, "issues": rep.get("issues", [])})

    src_dir = ws / "src"
    dead_code_report = (
        check_dead_code(ws, "src")
        if src_dir.is_dir()
        else {"checked_files": 0, "issues": [], "clean": True}
    )

    no_change_ok = (not task.expect_no_change) or (len(changed_files) == 0)

    # Run candidate tests + hidden sealed tests in an isolated copy so sealed tests
    # never leak into the candidate workspace and candidate tampering is impossible.
    with tempfile.TemporaryDirectory(prefix=f"horus_grade_{task.task_id}_") as grade_tmp:
        grade_dir = Path(grade_tmp) / "repo"
        copy_workspace(ws, grade_dir, ignore=(".git", "__pycache__"))
        for rel, content in task.sealed_tests.items():
            sp = grade_dir / rel
            sp.parent.mkdir(parents=True, exist_ok=True)
            sp.write_text(content, encoding="utf-8", newline="\n")

        # Always invoke pytest inside the sealed workspace using the active Python interpreter.
        receipt = run_independent_verification(
            grade_dir,
            task_id=task.task_id,
            command_argv=[sys.executable, "-m", "pytest", "tests", "-q"],
            protected_tests=list(task.protected_tests),
            required_new_tests=list(task.required_new_tests),
            expected_min_collected=1,
            timeout_s=90,
            use_os_sandbox=use_os_sandbox,
            require_os_sandbox=False,
        )

    req_items = list(receipt.required_new_tests or [])
    req_all_ok = all(
        bool(item.get("exists"))
        and int(item.get("collected", 0)) >= 1
        and int(item.get("passed", 0)) >= 1
        and int(item.get("failed", 0)) == 0
        and int(item.get("errors", 0)) == 0
        and int(item.get("returncode", -1)) == 0
        for item in req_items
    )
    sealed_pytest_passed = (
        receipt.outcome_class == "passed"
        and receipt.returncode == 0
        and receipt.collected_tests >= 1
        and not receipt.protected_test_tampered
        and req_all_ok
    )

    all_passed = bool(
        sealed_pytest_passed
        and not sealed_leaked
        and protected_intact
        and required_tests_present
        and not test_quality_failures
        and no_change_ok
    )

    init_tree_sha = compute_tree_digest_from_hashes(initial_hashes)
    final_tree_sha, live_hashes = compute_live_workspace_digest(ws)
    init_prot_sha, _ = compute_protected_manifest_digest(initial_hashes, task.protected_tests)
    final_prot_sha, _ = compute_protected_manifest_digest(live_hashes, task.protected_tests)
    req_sha = compute_requirements_digest(task.objective, extract_requirement_checklist(task.objective))

    collected = int(receipt.collected_tests)
    passed_t = int(receipt.passed_tests)
    failed_t = int(receipt.failed_tests)
    error_t = int(receipt.error_tests)
    skipped_t = max(0, collected - (passed_t + failed_t + error_t))
    executed = passed_t + failed_t + error_t

    individual_outcomes = [
        {"check": "sealed_test_isolation", "passed": len(sealed_leaked) == 0},
        {"check": "protected_tests_intact", "passed": bool(protected_intact and init_prot_sha == final_prot_sha)},
        {"check": "required_tests_present", "passed": required_tests_present},
        {"check": "candidate_test_quality", "passed": not test_quality_failures},
        {"check": "no_change_contract", "passed": no_change_ok},
        {"check": "sealed_and_candidate_pytest", "passed": sealed_pytest_passed},
    ]
    decision = AcceptanceLifecycleState.VERIFIED_SUCCESS if all_passed else AcceptanceLifecycleState.REJECTED
    minted_acc = mint_authoritative_acceptance_receipt(
        verifier_identity="horus.authority.sealed_benchmark_verifier",
        task_id=task.task_id,
        lifecycle_state=decision,
        requirements_sha256=req_sha,
        initial_workspace_sha256=init_tree_sha,
        final_source_tree_sha256=final_tree_sha,
        protected_test_manifest_sha256=final_prot_sha,
        collected_tests=collected,
        executed_tests=executed,
        passed_tests=passed_t,
        failed_tests=failed_t,
        error_tests=error_t,
        skipped_tests=skipped_t,
        individual_outcomes=individual_outcomes,
        sandbox_mode=receipt.sandbox_mode,
        underlying_verification_receipt_id=receipt.receipt_id,
    )
    validated_acc = verify_authoritative_acceptance_receipt(
        minted_acc,
        expected_task_id=task.task_id,
        expected_requirements_sha256=req_sha,
        expected_initial_workspace_sha256=init_tree_sha,
        expected_protected_manifest_sha256=init_prot_sha if protected_intact else final_prot_sha,
        live_workspace=ws,
        consume_replay=True,
    )

    return {
        "task_id": task.task_id,
        "passed": all_passed,
        "authoritative_outcome": decision.value,
        "sealed_leakage_detected": bool(sealed_leaked),
        "sealed_pytest_passed": sealed_pytest_passed,
        "protected_intact": protected_intact,
        "required_tests_present": required_tests_present,
        "test_quality_ok": not test_quality_failures,
        "test_quality_failures": test_quality_failures,
        "dead_code_clean": bool(dead_code_report.get("clean", True)),
        "dead_code_issues": dead_code_report.get("issues", []),
        "no_change_ok": no_change_ok,
        "changed_files": changed_files,
        "receipt": receipt.to_dict(),
        "acceptance_receipt": validated_acc,
    }


def _make_local_client() -> OllamaChat:
    return OllamaChat(base_url=os.environ.get("OLLAMA_HOST") or os.environ.get("HORUS_OLLAMA_HOST"))


def _capture_git_diff_patch(workspace: Path) -> str:
    p = git_read(workspace, "diff")
    return p.stdout or ""


def _archive_cell_artifacts(
    artifact_dir: Path | None,
    *,
    session_file: Path | None = None,
    workspace: Path,
    grade: dict[str, Any],
    stdout_text: str = "",
    stderr_text: str = "",
) -> str | None:
    if artifact_dir is None:
        return None
    artifact_dir.mkdir(parents=True, exist_ok=True)
    if session_file is not None and session_file.is_file():
        shutil.copy2(session_file, artifact_dir / "session.jsonl")
    patch_txt = _capture_git_diff_patch(workspace)
    (artifact_dir / "git_diff.patch").write_text(patch_txt, encoding="utf-8", newline="\n")
    (artifact_dir / "receipt.json").write_text(json.dumps(grade, indent=2) + "\n", encoding="utf-8", newline="\n")
    if stdout_text:
        (artifact_dir / "stdout.txt").write_text(stdout_text, encoding="utf-8", errors="replace")
    if stderr_text:
        (artifact_dir / "stderr.txt").write_text(stderr_text, encoding="utf-8", errors="replace")
    return str(artifact_dir)


def _run_horus_variant(
    runner_name: str,
    task: DiagnosticTask,
    workspace: Path,
    *,
    model: str,
    max_turns: int,
    num_ctx: int,
    timeout_s: int | None = 180,
    num_predict: int = 4096,
    use_os_sandbox: bool,
    enable_structured_tools: bool,
    dynamic_tool_exposure: bool = False,
    completion_gate: bool = False,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    session_out_path: Path | None = None,
) -> dict[str, Any]:
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=f"horus_sess_{task.task_id}_") as sdir:
        sess_path = session_out_path or (Path(sdir) / "session.jsonl")
        sess = Session(sess_path, task=task.objective, model=model)
        client = None if chat_fn is not None else _make_local_client()
        _msgs, stats = run_loop(
            repo=workspace,
            objective=task.objective,
            model=model,
            client=client,
            session=sess,
            max_turns=max_turns,
            num_ctx=num_ctx,
            num_predict=num_predict,
            temperature=0.1,
            protect_tests=True,
            allow_new_tests=list(task.required_new_tests) if task.required_new_tests else False,
            required_new_tests=list(task.required_new_tests) if task.required_new_tests else None,
            with_files=True,
            chat_fn=chat_fn,
            use_os_sandbox=use_os_sandbox,
            require_os_sandbox=False,
            enable_structured_tools=enable_structured_tools,
            dynamic_tool_exposure=dynamic_tool_exposure,
            completion_gate=completion_gate,
            deadline_s=float(timeout_s) if timeout_s else None,
        )
    wall = round(time.monotonic() - t0, 2)
    return {
        "runner": runner_name,
        "runner_version": f"horus-{HORUS_VERSION}",
        "status": "timeout" if stats.failure_class == "timeout" else "executed",
        "wall_s": wall,
        "turns": stats.turns,
        "prompt_tokens": stats.prompt_tokens,
        "completion_tokens": stats.completion_tokens,
        "edits_applied": stats.edits_applied,
        "edits_failed": stats.edits_failed,
        "test_runs": stats.test_runs,
        "completion_gate_nudges": stats.completion_gate_nudges,
        "repaired_json_calls": stats.repaired_json_calls,
        "phase_transitions": list(stats.phase_transitions),
        "failure_class": stats.failure_class,
        "model_digest": stats.model_digest,
        "errors": list(stats.errors),
    }


def _parse_aider_tokens(stdout: str) -> tuple[int, int]:
    import re

    sent_total = 0
    recv_total = 0
    for m in re.finditer(
        r"Tokens:\s*([0-9.]+)(k?)\s*sent,\s*([0-9.]+)(k?)\s*received",
        stdout or "",
        re.IGNORECASE,
    ):
        s_val = float(m.group(1)) * (1000.0 if m.group(2).lower() == "k" else 1.0)
        r_val = float(m.group(3)) * (1000.0 if m.group(4).lower() == "k" else 1.0)
        sent_total += int(round(s_val))
        recv_total += int(round(r_val))
    return sent_total, recv_total


def _run_aider_runner(
    task: DiagnosticTask,
    workspace: Path,
    *,
    model: str,
    timeout_s: int = 180,
    aider_bin: str = DEFAULT_AIDER_BIN,
) -> dict[str, Any]:
    if not Path(aider_bin).is_file():
        return {
            "runner": "aider",
            "status": "unavailable",
            "unavailable_reason": f"aider binary not found: {aider_bin}",
            "wall_s": 0.0,
        }
    t0 = time.monotonic()
    src_files = sorted(
        p.relative_to(workspace).as_posix()
        for p in WorkspaceScan(workspace).files(project=True)
        if p.suffix == ".py"
        if "tests" not in p.parts and "__pycache__" not in p.parts
    )
    with tempfile.TemporaryDirectory(prefix="horus_aider_home_") as home_dir:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": home_dir,
            "USER": os.environ.get("USER", "horus"),
            "LANG": "C.UTF-8",
            "OLLAMA_API_BASE": os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434"),
            "GIT_TERMINAL_PROMPT": "0",
        }
        cmd = [
            aider_bin,
            "--model",
            f"ollama_chat/{model}",
            "--yes-always",
            "--no-auto-commits",
            "--no-gitignore",
            "--no-show-model-warnings",
            "--no-check-update",
            "--analytics-disable",
            "--no-stream",
            "--map-tokens",
            "1024",
            "--message",
            task.objective,
            *src_files[:12],
        ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workspace),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            ptok, ctok = _parse_aider_tokens(proc.stdout)
            return {
                "runner": "aider",
                "runner_version": "5dc9490bb35f",
                "status": "executed",
                "wall_s": round(time.monotonic() - t0, 2),
                "exit_code": proc.returncode,
                "prompt_tokens": ptok,
                "completion_tokens": ctok,
                "stdout_full": proc.stdout,
                "stderr_full": proc.stderr,
                "stdout_tail": proc.stdout[-1200:],
                "stderr_tail": proc.stderr[-800:],
            }
        except subprocess.TimeoutExpired:
            return {
                "runner": "aider",
                "runner_version": "5dc9490bb35f",
                "status": "timeout",
                "wall_s": round(time.monotonic() - t0, 2),
                "exit_code": -1,
                "errors": [f"aider timed out after {timeout_s}s"],
            }


def _parse_vibe_tokens(stdout: str) -> tuple[int, int]:
    ptok = 0
    ctok = 0
    raw = (stdout or "").strip()
    if not raw:
        return 0, 0
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            usage = obj.get("usage") or obj.get("stats") or {}
            if isinstance(usage, dict):
                ptok += int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
                ctok += int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
            ptok += int(obj.get("input_tokens") or obj.get("prompt_tokens") or 0)
            ctok += int(obj.get("output_tokens") or obj.get("completion_tokens") or 0)
    return ptok, ctok


def _run_vibe_runner(
    task: DiagnosticTask,
    workspace: Path,
    *,
    model: str,
    max_turns: int = 10,
    timeout_s: int = 180,
    vibe_bin: str = DEFAULT_VIBE_BIN,
) -> dict[str, Any]:
    candidate_bin = vibe_bin if Path(vibe_bin).is_file() else DEFAULT_VIBE_LEGACY_BIN
    if not Path(candidate_bin).is_file():
        return {
            "runner": "vibe",
            "status": "unavailable",
            "unavailable_reason": f"vibe binary not found: {candidate_bin}",
            "wall_s": 0.0,
        }
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="horus_vibe_home_") as home_dir:
        vibe_home = Path(home_dir) / ".vibe"
        vibe_home.mkdir(parents=True, exist_ok=True)
        base_url = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/") + "/v1"
        (vibe_home / "config.toml").write_text(
            'active_model = "local"\n'
            'enable_telemetry = false\n'
            'enable_update_checks = false\n'
            'enable_auto_update = false\n'
            '[[providers]]\n'
            'name = "ollama"\n'
            f'api_base = "{base_url}"\n'
            'api_key_env_var = ""\n'
            'backend = "generic"\n\n'
            '[[models]]\n'
            f'name = "{model}"\n'
            'provider = "ollama"\n'
            'alias = "local"\n'
            'temperature = 0.1\n',
            encoding="utf-8",
            newline="\n",
        )
        env = {
            "PATH": f"{Path(candidate_bin).parent}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "HOME": home_dir,
            "VIBE_HOME": str(vibe_home),
            "USER": os.environ.get("USER", "horus"),
            "LANG": "C.UTF-8",
            "GIT_TERMINAL_PROMPT": "0",
        }
        cmd = [
            candidate_bin,
            "--workdir",
            str(workspace),
            "--trust",
            "--auto-approve",
            "--max-turns",
            str(max_turns),
            "--output",
            "json",
        ]
        if candidate_bin != DEFAULT_VIBE_LEGACY_BIN:
            cmd.extend(["--thinking", "off", "--time-limit", str(timeout_s)])
        cmd.extend(["-p", task.objective])
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workspace),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s + 5,
                check=False,
            )
            ptok, ctok = _parse_vibe_tokens(proc.stdout)
            return {
                "runner": "vibe",
                "runner_version": candidate_bin,
                "status": "executed" if proc.returncode == 0 else "error",
                "vibe_bin": candidate_bin,
                "wall_s": round(time.monotonic() - t0, 2),
                "exit_code": proc.returncode,
                "prompt_tokens": ptok,
                "completion_tokens": ctok,
                "stdout_full": proc.stdout,
                "stderr_full": proc.stderr,
                "stdout_tail": proc.stdout[-1200:],
                "stderr_tail": proc.stderr[-800:],
            }
        except subprocess.TimeoutExpired:
            return {
                "runner": "vibe",
                "runner_version": candidate_bin,
                "status": "timeout",
                "vibe_bin": candidate_bin,
                "wall_s": round(time.monotonic() - t0, 2),
                "exit_code": -1,
                "errors": [f"vibe timed out after {timeout_s}s"],
            }


def _run_opencode_runner(
    task: DiagnosticTask,
    workspace: Path,
    *,
    model: str,
    timeout_s: int = 180,
    opencode_bin: str = DEFAULT_OPENCODE_BIN,
) -> dict[str, Any]:
    if not Path(opencode_bin).is_file():
        return {
            "runner": "opencode",
            "status": "unavailable",
            "unavailable_reason": f"opencode binary not found: {opencode_bin}",
            "wall_s": 0.0,
        }
    if sys.platform.startswith("linux") and (
        str(opencode_bin).startswith("/mnt/") or str(opencode_bin).lower().endswith(".exe")
    ):
        return {
            "runner": "opencode",
            "runner_version": opencode_bin,
            "status": "unavailable",
            "unavailable_reason": (
                f"opencode binary at {opencode_bin} wraps Windows opencode.exe, which fails "
                "SQLite locking (`database is locked`) over WSL2 9p paths; native Linux opencode not installed"
            ),
            "wall_s": 0.0,
        }
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="horus_opencode_home_") as home_dir:
        xdg_cfg = Path(home_dir) / "cfg"
        opencode_cfg_dir = xdg_cfg / "opencode"
        opencode_cfg_dir.mkdir(parents=True, exist_ok=True)
        base_url = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/") + "/v1"
        (opencode_cfg_dir / "opencode.json").write_text(
            json.dumps(
                {
                    "$schema": "https://opencode.ai/config.json",
                    "provider": {
                        "ollama": {
                            "npm": "@ai-sdk/openai-compatible",
                            "name": "Ollama (local)",
                            "options": {"baseURL": base_url},
                            "models": {model: {"name": model}},
                        }
                    },
                },
                indent=2,
            ),
            encoding="utf-8",
            newline="\n",
        )
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": home_dir,
            "XDG_CONFIG_HOME": str(xdg_cfg),
            "XDG_DATA_HOME": str(Path(home_dir) / "data"),
            "USER": os.environ.get("USER", "horus"),
            "LANG": "C.UTF-8",
            "GIT_TERMINAL_PROMPT": "0",
        }
        cmd = [
            opencode_bin,
            "run",
            "--pure",
            "--auto",
            "--dir",
            str(workspace),
            "--format",
            "json",
            "-m",
            f"ollama/{model}",
            task.objective,
        ]
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(workspace),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
            return {
                "runner": "opencode",
                "runner_version": opencode_bin,
                "status": "executed" if proc.returncode == 0 else "error",
                "wall_s": round(time.monotonic() - t0, 2),
                "exit_code": proc.returncode,
                "stdout_full": proc.stdout,
                "stderr_full": proc.stderr,
                "stdout_tail": proc.stdout[-1200:],
                "stderr_tail": proc.stderr[-800:],
            }
        except OSError as exc:
            return {
                "runner": "opencode",
                "runner_version": opencode_bin,
                "status": "unavailable",
                "unavailable_reason": str(exc),
                "wall_s": round(time.monotonic() - t0, 2),
                "exit_code": -1,
            }
        except subprocess.TimeoutExpired:
            return {
                "runner": "opencode",
                "runner_version": opencode_bin,
                "status": "timeout",
                "wall_s": round(time.monotonic() - t0, 2),
                "exit_code": -1,
                "errors": [f"opencode timed out after {timeout_s}s"],
            }


def _query_ollama_ps(base_url: str) -> list[dict[str, Any]]:
    url = base_url.rstrip("/") + "/api/ps"
    try:
        with urllib.request.urlopen(url, timeout=5) as resp:
            data = json.loads(resp.read().decode("utf-8") or "{}")
            return list(data.get("models") or [])
    except Exception:
        return []


def qualify_local_models(
    *,
    models: Sequence[str] | None = None,
    num_ctx: int = 16384,
    out_path: str | Path | None = None,
) -> dict[str, Any]:
    """Sequentially benchmark installed Ollama models on tool-call reliability, latency, and VRAM offload."""
    targets = list(
        models
        or (
            "qwen3-8b-16k:latest",
            "qwen25c-7b-16k:latest",
            "qiskit-coder:14b",
            "codestral:22b",
            "bonsai-2:27b",
            "mistral:7b",
        )
    )
    client = _make_local_client()
    tags_map, _ = client.probe_tags_detailed()
    probe_tools = [
        {
            "type": "function",
            "function": {
                "name": "write_file",
                "description": "Write Python file to disk.",
                "parameters": {
                    "type": "object",
                    "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                    "required": ["path", "content"],
                },
            },
        }
    ]
    probe_msgs = [
        {"role": "system", "content": "Call write_file directly with valid Python defining `add(a, b)` returning `a + b`."},
        {"role": "user", "content": "Write `src/calc.py` containing `def add(a: int, b: int) -> int:` returning `a + b`."},
    ]

    results: list[dict[str, Any]] = []
    for name in targets:
        info = tags_map.get(name) or tags_map.get(f"{name}:latest")
        if info is None:
            results.append({"model": name, "installed": False, "status": "unavailable"})
            continue
        t0 = time.monotonic()
        try:
            resp = client.chat(
                name,
                probe_msgs,
                tools=probe_tools,
                temperature=0.1,
                num_ctx=num_ctx,
                num_predict=512,
                think=False,
            )
            calls = resp.get("tool_calls") or parse_text_tool_calls(resp.get("content", ""), {"write_file"})
            tool_ok = False
            syntax_ok = False
            for c in calls:
                fn = c.get("function") or {}
                if fn.get("name") == "write_file":
                    tool_ok = True
                    args = fn.get("arguments") or {}
                    code = str(args.get("content") or "") if isinstance(args, dict) else ""
                    if "def add" in code:
                        try:
                            import ast

                            ast.parse(code)
                            syntax_ok = True
                        except SyntaxError:
                            syntax_ok = False
                    break
            ps_models = _query_ollama_ps(client.base_url)
            ps_hit = next((m for m in ps_models if m.get("name") == name), {})
            size_total = int(ps_hit.get("size") or 0)
            size_vram = int(ps_hit.get("size_vram") or 0)
            vram_pct = round(100.0 * size_vram / size_total, 1) if size_total > 0 else 0.0
            results.append(
                {
                    "model": name,
                    "installed": True,
                    "status": "qualified" if (tool_ok and syntax_ok) else "partial",
                    "digest": str(info.get("digest") or "")[:20],
                    "size_gb": round(float(info.get("size") or 0) / 1e9, 2),
                    "wall_s": round(time.monotonic() - t0, 2),
                    "prompt_tokens": int(resp.get("prompt_eval_count") or 0),
                    "completion_tokens": int(resp.get("eval_count") or 0),
                    "tool_call_ok": tool_ok,
                    "syntax_ok": syntax_ok,
                    "vram_bytes": size_vram,
                    "gpu_offload_pct": vram_pct,
                }
            )
        except OllamaChatError as exc:
            results.append(
                {
                    "model": name,
                    "installed": True,
                    "status": "error",
                    "digest": str(info.get("digest") or "")[:20],
                    "wall_s": round(time.monotonic() - t0, 2),
                    "error": str(exc),
                }
            )
    report = {"num_ctx": num_ctx, "models": results}
    if out_path is not None:
        _atomic_write_json(Path(out_path).expanduser().resolve(), report)
    return report


def _empty_runner_summary(runner: str) -> dict[str, Any]:
    return {
        "runner": runner,
        "tasks_run": 0,
        "tasks_passed": 0,
        "unavailable_count": 0,
        "total_wall_s": 0.0,
        "total_prompt_tokens": 0,
        "total_completion_tokens": 0,
    }


def _build_track_a_report(
    *,
    model: str,
    num_ctx: int,
    max_turns: int,
    use_os_sandbox: bool,
    selected_runners: list[str],
    selected_ids: list[str],
    results: list[dict[str, Any]],
) -> dict[str, Any]:
    summary_by_runner: dict[str, dict[str, Any]] = {
        r: _empty_runner_summary(r) for r in selected_runners
    }
    for row in results:
        r = str(row.get("runner") or "")
        if r not in summary_by_runner:
            summary_by_runner[r] = _empty_runner_summary(r)
        agg = summary_by_runner[r]
        exec_info = row.get("execution") or {}
        grade = row.get("grade") or {}
        agg["tasks_run"] += 1
        if exec_info.get("status") == "unavailable":
            agg["unavailable_count"] += 1
        if grade.get("passed") and exec_info.get("status") != "unavailable":
            agg["tasks_passed"] += 1
        agg["total_wall_s"] = round(agg["total_wall_s"] + float(exec_info.get("wall_s") or 0.0), 2)
        agg["total_prompt_tokens"] += int(exec_info.get("prompt_tokens") or 0)
        agg["total_completion_tokens"] += int(exec_info.get("completion_tokens") or 0)

    return {
        "track": "Track A (Controlled Local Model)",
        "model": model,
        "num_ctx": num_ctx,
        "max_turns": max_turns,
        "use_os_sandbox": use_os_sandbox,
        "runners": selected_runners,
        "task_ids": selected_ids,
        "summary": [summary_by_runner[r] for r in selected_runners if r in summary_by_runner],
        "results": results,
    }


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def run_track_a_benchmark(
    *,
    runners: list[str] | None = None,
    task_ids: list[str] | None = None,
    suite: str = "diagnostic",
    model: str = "qwen3-8b-16k:latest",
    max_turns: int = 12,
    num_ctx: int = 16384,
    use_os_sandbox: bool = True,
    chat_fn_factory: Callable[[str, DiagnosticTask, Path], Callable[..., dict[str, Any]]] | None = None,
    aider_bin: str = DEFAULT_AIDER_BIN,
    vibe_bin: str = DEFAULT_VIBE_BIN,
    opencode_bin: str = DEFAULT_OPENCODE_BIN,
    timeout_s: int = 180,
    out_path: str | Path | None = None,
    resume: bool = False,
) -> dict[str, Any]:
    """Run controlled Track A comparison across selected *runners* and *task_ids*."""
    selected_runners = runners or ["horus-baseline", "horus-s8", "aider", "vibe"]
    if task_ids:
        selected_ids = list(task_ids)
    elif suite == "heldout":
        selected_ids = list(HELDOUT_TASKS.keys())
    elif suite == "all":
        selected_ids = list(ALL_BENCHMARK_TASKS.keys())
    else:
        selected_ids = list(DIAGNOSTIC_TASKS.keys())
    unknown_tasks = [tid for tid in selected_ids if tid not in ALL_BENCHMARK_TASKS]
    if unknown_tasks:
        raise ValueError(f"Unknown benchmark task_id(s): {unknown_tasks}")

    valid_runners = {
        "horus-baseline",
        "horus-optimized",
        "horus-s8",
        "horus-ablate-gate",
        "horus-ablate-dyn",
        "aider",
        "vibe",
        "opencode",
    }
    unknown_runners = [r for r in selected_runners if r not in valid_runners]
    if unknown_runners:
        raise ValueError(f"Unknown runner(s): {unknown_runners}. Expected subset of {sorted(valid_runners)}")

    ckpt_path = Path(out_path).expanduser().resolve() if out_path else None
    artifact_root = (ckpt_path.parent / "artifacts") if ckpt_path is not None else None
    results: list[dict[str, Any]] = []
    completed_pairs: set[tuple[str, str]] = set()
    if resume and ckpt_path and ckpt_path.is_file():
        try:
            prior = json.loads(ckpt_path.read_text(encoding="utf-8"))
            prior_rows = prior.get("results") if isinstance(prior, dict) else None
            if isinstance(prior_rows, list):
                selected_task_set = set(selected_ids)
                selected_runner_set = set(selected_runners)
                for row in prior_rows:
                    if not isinstance(row, dict):
                        continue
                    pair = (str(row.get("task_id") or ""), str(row.get("runner") or ""))
                    if (
                        pair[0] in selected_task_set
                        and pair[1] in selected_runner_set
                        and pair not in completed_pairs
                    ):
                        completed_pairs.add(pair)
                        results.append(row)
        except (OSError, json.JSONDecodeError):
            pass

    total_cells = len(selected_ids) * len(selected_runners)

    with tempfile.TemporaryDirectory(prefix="horus_track_a_") as bench_root:
        root_path = Path(bench_root)
        for tid in selected_ids:
            task = ALL_BENCHMARK_TASKS[tid]
            fixture_sha = _dict_sha256(task.files)
            grader_sha = _dict_sha256(task.sealed_tests)
            for runner in selected_runners:
                if (tid, runner) in completed_pairs:
                    continue
                ws = root_path / f"{tid}__{runner}"
                initial_hashes = materialize_benchmark_workspace(task, ws)
                custom_chat_fn = chat_fn_factory(runner, task, ws) if chat_fn_factory else None
                cell_artifacts = (artifact_root / f"{tid}__{runner}") if artifact_root is not None else None
                session_target = (cell_artifacts / "session.jsonl") if cell_artifacts is not None else None
                if cell_artifacts is not None:
                    cell_artifacts.mkdir(parents=True, exist_ok=True)
                if runner == "horus-baseline":
                    exec_info = _run_horus_variant(
                        runner,
                        task,
                        ws,
                        model=model,
                        max_turns=max_turns,
                        num_ctx=num_ctx,
                        timeout_s=timeout_s,
                        use_os_sandbox=use_os_sandbox,
                        enable_structured_tools=False,
                        dynamic_tool_exposure=False,
                        completion_gate=False,
                        chat_fn=custom_chat_fn,
                        session_out_path=session_target,
                    )
                elif runner == "horus-optimized":
                    exec_info = _run_horus_variant(
                        runner,
                        task,
                        ws,
                        model=model,
                        max_turns=max_turns,
                        num_ctx=num_ctx,
                        timeout_s=timeout_s,
                        use_os_sandbox=use_os_sandbox,
                        enable_structured_tools=True,
                        dynamic_tool_exposure=False,
                        completion_gate=True,
                        chat_fn=custom_chat_fn,
                        session_out_path=session_target,
                    )
                elif runner == "horus-s8":
                    exec_info = _run_horus_variant(
                        runner,
                        task,
                        ws,
                        model=model,
                        max_turns=max_turns,
                        num_ctx=num_ctx,
                        timeout_s=timeout_s,
                        num_predict=2048,
                        use_os_sandbox=use_os_sandbox,
                        enable_structured_tools=False,
                        dynamic_tool_exposure=False,
                        completion_gate=True,
                        chat_fn=custom_chat_fn,
                        session_out_path=session_target,
                    )
                elif runner == "horus-ablate-gate":
                    exec_info = _run_horus_variant(
                        runner,
                        task,
                        ws,
                        model=model,
                        max_turns=max_turns,
                        num_ctx=num_ctx,
                        timeout_s=timeout_s,
                        use_os_sandbox=use_os_sandbox,
                        enable_structured_tools=False,
                        dynamic_tool_exposure=False,
                        completion_gate=True,
                        chat_fn=custom_chat_fn,
                        session_out_path=session_target,
                    )
                elif runner == "horus-ablate-dyn":
                    exec_info = _run_horus_variant(
                        runner,
                        task,
                        ws,
                        model=model,
                        max_turns=max_turns,
                        num_ctx=num_ctx,
                        timeout_s=timeout_s,
                        use_os_sandbox=use_os_sandbox,
                        enable_structured_tools=True,
                        dynamic_tool_exposure=True,
                        completion_gate=False,
                        chat_fn=custom_chat_fn,
                        session_out_path=session_target,
                    )
                elif runner == "aider":
                    exec_info = _run_aider_runner(
                        task,
                        ws,
                        model=model,
                        timeout_s=timeout_s,
                        aider_bin=aider_bin,
                    )
                elif runner == "vibe":
                    exec_info = _run_vibe_runner(
                        task,
                        ws,
                        model=model,
                        max_turns=max_turns,
                        timeout_s=timeout_s,
                        vibe_bin=vibe_bin,
                    )
                else:
                    exec_info = _run_opencode_runner(
                        task,
                        ws,
                        model=model,
                        timeout_s=timeout_s,
                        opencode_bin=opencode_bin,
                    )

                grade = grade_benchmark_workspace(
                    task,
                    ws,
                    initial_hashes,
                    use_os_sandbox=use_os_sandbox,
                )
                stdout_archive = str(exec_info.pop("stdout_full", "") or exec_info.get("stdout_tail") or "")
                stderr_archive = str(exec_info.pop("stderr_full", "") or exec_info.get("stderr_tail") or "")
                saved_art_dir = _archive_cell_artifacts(
                    cell_artifacts,
                    workspace=ws,
                    grade=grade,
                    stdout_text=stdout_archive,
                    stderr_text=stderr_archive,
                )
                row = {
                    "task_id": tid,
                    "suite": "heldout" if tid in HELDOUT_TASKS else "diagnostic",
                    "domain": task.domain,
                    "category": task.category,
                    "runner": runner,
                    "model": model,
                    "fixture_sha256": fixture_sha,
                    "grader_sha256": grader_sha,
                    "artifact_dir": saved_art_dir,
                    "execution": exec_info,
                    "grade": grade,
                }
                results.append(row)
                completed_pairs.add((tid, runner))
                report_now = _build_track_a_report(
                    model=model,
                    num_ctx=num_ctx,
                    max_turns=max_turns,
                    use_os_sandbox=use_os_sandbox,
                    selected_runners=selected_runners,
                    selected_ids=selected_ids,
                    results=results,
                )
                if ckpt_path is not None:
                    _atomic_write_json(ckpt_path, report_now)
                print(
                    f"[{len(results)}/{total_cells}] {tid} {runner} "
                    f"passed={grade['passed']} wall={exec_info.get('wall_s')}s "
                    f"status={exec_info.get('status')}",
                    file=sys.stderr,
                    flush=True,
                )

    final_report = _build_track_a_report(
        model=model,
        num_ctx=num_ctx,
        max_turns=max_turns,
        use_os_sandbox=use_os_sandbox,
        selected_runners=selected_runners,
        selected_ids=selected_ids,
        results=results,
    )
    if ckpt_path is not None:
        _atomic_write_json(ckpt_path, final_report)
    return final_report
