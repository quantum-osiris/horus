# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for core `horus` CLI commands and modular subparser registration."""

from __future__ import annotations

import json
from pathlib import Path

from horus.cli import _SUBPARSER_BUILDERS, build_parser, main, register_subparser
from horus.db import connect


def test_cli_init_doctor_and_infer(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "cli_horus.db"

    rc = main(["init", "--db", str(db_path), "--json"])
    assert rc == 0
    out_init = json.loads(capsys.readouterr().out)
    assert out_init["status"] == "initialized"
    assert Path(out_init["db_path"]).is_file()

    rc_doc = main(["doctor", "--db", str(db_path), "--json"])
    assert rc_doc == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["fts5_enabled"] is True
    assert doc["db_exists"] is True
    assert doc["providers"]["litert_lm"]["available"] is False
    assert doc["providers"]["litert_lm"]["capability_class"] == "unverified"
    assert doc["providers"]["fixture"]["capability_class"] == "fixture_driven"

    # --provider auto fails closed when no live provider is reachable.
    rc_auto = main(["infer", "--db", str(db_path), "--provider", "auto", "--prompt", "hello", "--json"])
    assert rc_auto == 2
    err_payload = json.loads(capsys.readouterr().out)
    assert err_payload["capability_class"] == "unverified"

    # --provider fixture succeeds and writes fixture_driven receipt.
    rc_fix = main(["infer", "--db", str(db_path), "--provider", "fixture", "--prompt", "hello", "--json"])
    assert rc_fix == 0
    fix_payload = json.loads(capsys.readouterr().out)
    assert fix_payload["provider"] == "fixture"
    assert fix_payload["capability_class"] == "fixture_driven"
    assert fix_payload["is_fixture"] is True
    assert fix_payload["receipt_id"].startswith("rcpt_")

    conn = connect(db_path)
    try:
        cnt = conn.execute("SELECT COUNT(*) FROM inference_receipts").fetchone()[0]
        assert cnt == 1
    finally:
        conn.close()


def test_cli_register_subparser_hook() -> None:
    called = []

    def _add_custom(subparsers) -> None:
        p = subparsers.add_parser("custom-hook-test")
        p.set_defaults(func=lambda args: 0)
        called.append("ok")

    register_subparser("custom-hook-test", _add_custom)
    try:
        parser = build_parser()
        args = parser.parse_args(["custom-hook-test"])
        assert called == ["ok"]
        assert args.command == "custom-hook-test"
    finally:
        _SUBPARSER_BUILDERS.pop("custom-hook-test", None)
