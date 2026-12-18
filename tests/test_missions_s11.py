# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""S11 native mission-authorization acceptance tests (directive §13).

Covers: manifest validation, signature tampering, wrong signer, duplicate
activation (nonce replay), valid repeated actions under one mission, idempotent
action replay, unauthorized repo/branch/deploy, denied capabilities, spend
limits, expiration, revocation, cancellation vs authorized rollback,
restart recovery, ledger integrity + checkpoint truncation detection, JSONL
export, CLI smoke, one-authorization end-to-end disposable-repo delivery, and
the antigravity adapter fail-closed path.
"""

from __future__ import annotations

import json
import os
import subprocess
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from horus.missions.authorization import (
    AuthorizationError,
    MissionStore,
    load_operator_key,
    recover_active,
    sign_manifest,
    sign_manifest_ed25519,
    verify_signature,
)
from horus.missions.capabilities import (
    CAPABILITY_DENIED,
    ActionRequest,
    authorize_action,
    authorize_recovery_action,
)
from horus.missions.lifecycle import MissionState
from horus.missions.manifest import (
    ManifestError,
    canonical_manifest_digest,
    validate_manifest,
)

from horus.db import connect, init_db
from horus.engines.base import (
    EngineCapabilities,
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
)
from horus.quality.orchestrator import orchestrate_engineering_task, select_qualified_worker
from horus.thoth.competencies import record_model_engine_competency

KEY = b"k" * 32
OTHER_KEY = b"x" * 32


def _manifest(**over) -> dict:
    now = datetime.now(timezone.utc)
    m = {
        "schema": "horus.mission-manifest.v1",
        "mission_id": str(uuid.uuid4()),
        "operator_id": "horus:operator:devin",
        "objective": "deliver demo mission",
        "deliverables": [{"id": "D1", "description": "ship it",
                          "verification": "independent",
                          "acceptance_criteria": ["receipt"]}],
        "scope": {
            "repositories": [{"repo": "demo/repo", "branches": ["main", "feat/*"],
                              "actions": ["read", "edit", "test", "commit"]}],
            "devices": [{"node": "node-beta", "actions": ["local_inference", "build", "test"]}],
            "explicitly_denied": ["force_push", "paid_api", "qpu_submit",
                                   "protected_test_modify", "evidence_tamper",
                                   "qualification_threshold_modify"],
        },
        "limits": {"max_spend_usd": 0, "max_runtime_s": 3600, "max_parallel_jobs": 1},
        "rollback_policy": {"strategy": "authorized_compensating_actions",
                              "restore_points": [], "allowed_actions": ["revert_commit"]},
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "nonce": uuid.uuid4().hex + uuid.uuid4().hex[:16],
    }
    m.update(over)
    return m


def _signed(**over) -> dict:
    return sign_manifest(_manifest(**over), KEY)


@pytest.fixture
def store(tmp_path: Path) -> MissionStore:
    s = MissionStore(tmp_path / "missions.db")
    yield s
    s.close()


def _activate(store: MissionStore, **over) -> dict:
    m = _signed(**over)
    digest = store.activate(m["mission_id"], m, KEY)
    return {"manifest": m, "digest": digest}


def _req(mission_id: str, op: str, **kw) -> ActionRequest:
    return ActionRequest(
        mission_id=mission_id,
        action_id=kw.pop("action_id", f"act_{uuid.uuid4().hex[:12]}"),
        idempotency_key=kw.pop("idempotency_key", f"ik_{uuid.uuid4().hex[:12]}"),
        op=op, **kw,
    )


# --- manifest validation ---

def test_manifest_rejects_bad_inputs():
    with pytest.raises(ManifestError):
        validate_manifest(_manifest(schema="wrong"))
    validate_manifest(_manifest())  # sanity: valid passes
    bad = _manifest()
    bad["scope"]["repositories"][0]["branches"] = ["../evil"]
    with pytest.raises(ManifestError):
        validate_manifest(bad)
    bad2 = _manifest()
    bad2["scope"]["repositories"][0]["actions"] = ["rm_rf"]
    with pytest.raises(ManifestError):
        validate_manifest(bad2)
    bad3 = _manifest()
    bad3["expires_at"] = bad3["created_at"]
    with pytest.raises(ManifestError):
        validate_manifest(bad3)


# --- signatures ---

def test_hmac_sign_verify_roundtrip_tamper_and_wrong_signer():
    m = _signed()
    assert verify_signature(m, KEY) == canonical_manifest_digest(m)
    tampered = json.loads(json.dumps(m))
    tampered["objective"] = "pwned"
    with pytest.raises(AuthorizationError):
        verify_signature(tampered, KEY)
    with pytest.raises(AuthorizationError):
        verify_signature(m, OTHER_KEY)


def test_ed25519_roundtrip_and_wrong_key():
    cryptography = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    priv = cryptography.Ed25519PrivateKey.generate()
    pub_hex = priv.public_key().public_bytes_raw().hex()
    m = sign_manifest_ed25519(_manifest(), priv, "horus:operator:devin")
    assert m["signature"]["alg"] == "Ed25519"
    # unpinned signer must be rejected even though the signature is valid
    with pytest.raises(AuthorizationError):
        verify_signature(m, b"unused-for-ed25519")
    with pytest.raises(AuthorizationError):
        verify_signature(m, b"unused-for-ed25519", trusted_ed25519_pubs={})
    # pinned trust anchor verifies
    assert verify_signature(m, b"unused-for-ed25519",
                            trusted_ed25519_pubs={"horus:operator:devin": pub_hex}) == canonical_manifest_digest(m)
    # wrong pinned key rejects
    other = cryptography.Ed25519PrivateKey.generate()
    with pytest.raises(AuthorizationError):
        verify_signature(m, b"x", trusted_ed25519_pubs={"horus:operator:devin": other.public_key().public_bytes_raw().hex()})
    # header pub mismatch vs pin rejects
    bad = sign_manifest_ed25519(_manifest(), other, "horus:operator:devin")
    bad["signature"]["pub"] = m["signature"]["pub"]
    with pytest.raises(AuthorizationError):
        verify_signature(bad, b"x", trusted_ed25519_pubs={"horus:operator:devin": pub_hex})


def test_ed25519_activation_requires_pinned_signer(store: MissionStore):
    cryptography = pytest.importorskip("cryptography.hazmat.primitives.asymmetric.ed25519")
    attacker = cryptography.Ed25519PrivateKey.generate()
    m = sign_manifest_ed25519(_manifest(), attacker, "horus:operator:devin")
    # self-signed manifest with attacker-embedded pubkey must NOT activate
    with pytest.raises(AuthorizationError):
        store.activate(m["mission_id"], m, KEY)
    # operator pins the real key -> activation succeeds
    real = cryptography.Ed25519PrivateKey.generate()
    store.pin_trusted_signer("horus:operator:devin", real.public_key().public_bytes_raw().hex())
    m2 = sign_manifest_ed25519(_manifest(), real, "horus:operator:devin")
    digest = store.activate(m2["mission_id"], m2, KEY)
    assert digest == canonical_manifest_digest(m2)
    # unpinning re-closes the door
    store.unpin_trusted_signer("horus:operator:devin")
    m3 = sign_manifest_ed25519(_manifest(), real, "horus:operator:devin")
    with pytest.raises(AuthorizationError):
        store.activate(m3["mission_id"], m3, KEY)


# --- activation / replay ---

def test_activation_consumes_nonce_once(store: MissionStore):
    act = _activate(store)
    m = act["manifest"]
    with pytest.raises(AuthorizationError):
        store.activate(m["mission_id"], m, KEY)  # duplicate activation = replay
    row = store.get(m["mission_id"])
    assert row["status"] == MissionState.AUTHORIZED.value
    assert store.verify_ledger_chain()


def test_activation_rejects_tampered_manifest(store: MissionStore):
    m = _signed()
    m["objective"] = "tampered"
    with pytest.raises(AuthorizationError):
        store.activate(m["mission_id"], m, KEY)


# --- boundary: authorize_action ---

def test_in_scope_actions_allowed_without_reprompt(store: MissionStore):
    act = _activate(store)
    mid = act["manifest"]["mission_id"]
    store.set_state(mid, MissionState.EXECUTING)
    for op in ("read", "edit", "test", "commit"):
        r = authorize_action(store, _req(mid, op, repo="demo/repo", branch="main"))
        assert r.allowed and r.code == "ALLOW", (op, r)
    # device op
    r = authorize_action(store, _req(mid, "build", device="node-beta"))
    assert r.allowed


def test_out_of_scope_repo_branch_and_action_denied_with_remediation(store: MissionStore):
    mid = _activate(store)["manifest"]["mission_id"]
    r = authorize_action(store, _req(mid, "push", repo="other/repo", branch="main"))
    assert not r.allowed and r.code == CAPABILITY_DENIED
    d = r.to_dict()
    assert d["rule"] and d["covered_by"] and d["remediation"]  # ACT-07 five fields
    r2 = authorize_action(store, _req(mid, "commit", repo="demo/repo", branch="hotfix/x"))
    assert not r2.allowed
    r3 = authorize_action(store, _req(mid, "pr_merge", repo="demo/repo", branch="main"))
    assert not r3.allowed  # not in granted actions


def test_explicitly_denied_always_loses(store: MissionStore):
    mid = _activate(store)["manifest"]["mission_id"]
    r = authorize_action(store, _req(mid, "force_push", repo="demo/repo", branch="main",
                                    detail={"capability": "force_push"}))
    assert not r.allowed and r.code == CAPABILITY_DENIED


def test_spend_limit_enforced(store: MissionStore):
    mid = _activate(store)["manifest"]["mission_id"]
    r = authorize_action(store, _req(mid, "edit", repo="demo/repo", branch="main", cost_usd=5.0))
    assert not r.allowed and r.code == "SPEND_LIMIT"


def test_idempotent_action_replay(store: MissionStore):
    mid = _activate(store)["manifest"]["mission_id"]
    ik = "ik_fixed"
    req = _req(mid, "commit", repo="demo/repo", branch="main", idempotency_key=ik)
    r = authorize_action(store, req)
    assert r.allowed
    assert store.record_action(mid, req.action_id, "commit", ik, "DONE", {"ok": True})
    again = authorize_action(store, _req(mid, "commit", repo="demo/repo", branch="main",
                                         idempotency_key=ik))
    assert again.allowed and again.replayed and again.code == "REPLAY"
    # duplicate record is rejected by the UNIQUE idempotency key
    assert store.record_action(mid, "act_other", "commit", ik, "DONE", {}) is False


def test_expired_and_revoked_denied(store: MissionStore):
    past = datetime.now(timezone.utc) - timedelta(hours=2)
    m = _signed(created_at=(past - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                expires_at=past.strftime("%Y-%m-%dT%H:%M:%SZ"))
    store.activate(m["mission_id"], m, KEY)
    r = authorize_action(store, _req(m["mission_id"], "edit", repo="demo/repo", branch="main"))
    assert not r.allowed and r.code == "EXPIRED"

    mid2 = _activate(store)["manifest"]["mission_id"]
    store.revoke(mid2)
    r2 = authorize_action(store, _req(mid2, "edit", repo="demo/repo", branch="main"))
    assert not r2.allowed and r2.code == "REVOKED"


def test_cancel_blocks_forward_but_allows_authorized_rollback(store: MissionStore):
    mid = _activate(store)["manifest"]["mission_id"]
    store.set_state(mid, MissionState.EXECUTING)
    store.cancel(mid)
    fwd = authorize_action(store, _req(mid, "commit", repo="demo/repo", branch="main"))
    assert not fwd.allowed and fwd.code == "NOT_ACTIVE"
    ok = authorize_recovery_action(store, _req(mid, "revert_commit", repo="demo/repo", branch="main"))
    assert ok.allowed and ok.code == "ALLOW_RECOVERY"
    bad = authorize_recovery_action(store, _req(mid, "push", repo="demo/repo", branch="main"))
    assert not bad.allowed and bad.code == "RECOVERY_NOT_AUTHORIZED"
    denied = authorize_recovery_action(store, _req(mid, "force_push", repo="demo/repo", branch="main"))
    assert not denied.allowed and denied.code == CAPABILITY_DENIED


def test_recovery_action_target_scope_and_revoke_enforced(store: MissionStore):
    mid = _activate(store)["manifest"]["mission_id"]
    store.set_state(mid, MissionState.EXECUTING)
    store.cancel(mid)
    # rollback op against an out-of-scope repo must be denied
    out = authorize_recovery_action(store, _req(mid, "revert_commit", repo="other/repo", branch="main"))
    assert not out.allowed and out.code == "RECOVERY_TARGET_OUT_OF_SCOPE"
    # out-of-scope branch
    out_b = authorize_recovery_action(store, _req(mid, "revert_commit", repo="demo/repo", branch="hotfix/x"))
    assert not out_b.allowed and out_b.code == "RECOVERY_TARGET_OUT_OF_SCOPE"
    # out-of-scope device
    out_d = authorize_recovery_action(store, _req(mid, "revert_commit", device="node-alpha"))
    assert not out_d.allowed and out_d.code == "RECOVERY_TARGET_OUT_OF_SCOPE"
    # hard revoke kills recovery too
    store.revoke(mid)
    rev = authorize_recovery_action(store, _req(mid, "revert_commit", repo="demo/repo", branch="main"))
    assert not rev.allowed and rev.code == "REVOKED"


def test_restart_recovery_from_durable_store(store: MissionStore, tmp_path: Path):
    mid = _activate(store)["manifest"]["mission_id"]
    store.set_state(mid, MissionState.EXECUTING)
    store.close()
    reopened = MissionStore(tmp_path / "missions.db")
    try:
        active = recover_active(reopened)
        assert any(m["mission_id"] == mid for m in active)
        r = authorize_action(reopened, _req(mid, "edit", repo="demo/repo", branch="main"))
        assert r.allowed
        assert reopened.verify_ledger_chain()
    finally:
        reopened.close()


# --- evidence: checkpoint truncation detection + JSONL export ---

def test_checkpoint_detects_truncation(store: MissionStore):
    ev_key = b"e" * 32
    mid = _activate(store)["manifest"]["mission_id"]
    store.set_state(mid, MissionState.EXECUTING)
    cp = store.add_checkpoint(ev_key)
    ok = store.verify_ledger_chain_with_checkpoint(key=ev_key)
    assert ok["ok"] and ok["checkpoint"]["event_hash"] == cp["event_hash"]
    # simulate truncation/replacement: delete events past the checkpoint
    store._db.execute("DELETE FROM events WHERE seq > (SELECT MAX(seq) FROM events) - 1")
    store._db.commit()
    bad = store.verify_ledger_chain_with_checkpoint(key=ev_key)
    assert not bad["ok"] and bad["reason"]


def test_export_events_jsonl_roundtrip(store: MissionStore, tmp_path: Path):
    from horus.engine.bridge_receipts import receipt_event_hash

    mid = _activate(store)["manifest"]["mission_id"]
    out = tmp_path / "ledger.jsonl"
    n = store.export_events_jsonl(out)
    lines = out.read_bytes().splitlines()
    assert n == len(lines) >= 1
    import hashlib
    prev = hashlib.sha256(b"").hexdigest()  # EMPTY_SHA genesis
    for line in lines:
        rec = json.loads(line)
        assert rec["prev_hash"] == prev
        expect = receipt_event_hash({"kind": rec["kind"], "mission_id": rec["mission_id"],
                                     "payload": rec["payload_json"], "prev_hash": prev})
        assert expect == rec["event_hash"]
        prev = rec["event_hash"]
    # repeated export is idempotent: no duplicated seqs
    store.set_state(mid, MissionState.EXECUTING)
    n2 = store.export_events_jsonl(out)
    lines2 = out.read_bytes().splitlines()
    assert n2 == len(lines2) - len(lines)  # only the new STATE event appended
    seqs = [json.loads(l)["seq"] for l in lines2]
    assert seqs == sorted(set(seqs))


# --- CLI smoke ---

def test_mission_cli_create_sign_authorize_status(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys):
    from horus.cli import main

    monkeypatch.setenv("HORUS_OPERATOR_KEY", KEY.decode())
    mid = str(uuid.uuid4())
    rc = main(["mission", "create", "--objective", "demo", "--mission-id", mid,
               "--repo", "demo/repo", "--action", "edit", "--action", "commit",
               "--deny", "force_push", "--json"])
    assert rc == 0
    capsys.readouterr()
    manifest_path = Path(os.environ["HORUS_HOME"]) / "missions" / f"{mid}.manifest.json"
    assert manifest_path.exists()
    rc = main(["mission", "sign", "--manifest", str(manifest_path),
               "--out", str(tmp_path / "signed.json"), "--json"])
    assert rc == 0
    capsys.readouterr()
    rc = main(["mission", "authorize", "--manifest", str(tmp_path / "signed.json"), "--json"])
    assert rc == 0
    capsys.readouterr()
    rc = main(["mission", "start", "--mission-id", mid, "--json"])
    assert rc == 0
    capsys.readouterr()
    rc = main(["mission", "status", "--mission-id", mid, "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "EXECUTING" and payload["ledger_chain_ok"] is True
    # replay of the same signed manifest is rejected (nonce consumed once)
    rc = main(["mission", "authorize", "--manifest", str(tmp_path / "signed.json")])
    assert rc == 2
    capsys.readouterr()


# --- end-to-end: one authorization, disposable repo, local git ops ---

def test_e2e_disposable_repo_single_authorization(store: MissionStore, tmp_path: Path):
    repo = tmp_path / "demo_repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "t"], check=True)
    (repo / "hello.py").write_text("def hello():\n    return 'hi'\n", encoding="utf-8")

    mid = _activate(store)["manifest"]["mission_id"]
    store.set_state(mid, MissionState.EXECUTING)
    activations = 1  # exactly one operator authorization for the whole mission

    steps = [("read", "demo/repo", "main"), ("edit", "demo/repo", "main"),
             ("test", "demo/repo", "main"), ("commit", "demo/repo", "main")]
    for i, (op, r, b) in enumerate(steps):
        req = _req(mid, op, repo=r, branch=b)
        res = authorize_action(store, req)
        assert res.allowed, (op, res)
        if op == "edit":
            (repo / "hello.py").write_text("def hello():\n    return 'hi v2'\n", encoding="utf-8")
        if op == "test":
            subprocess.run([os.environ.get("PYTHON", "python3"), "-c",
                            "import sys; sys.path.insert(0, %r); from hello import hello; assert hello() == 'hi v2'" % str(repo)],
                           check=True)
        if op == "commit":
            subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-q", "-m", "mission change"], check=True)
        assert store.record_action(mid, req.action_id, op, req.idempotency_key, "DONE", {"step": i})

    # unauthorized op: merge PR on a repo outside scope
    denied = authorize_action(store, _req(mid, "pr_merge", repo="other/repo", branch="main"))
    assert not denied.allowed and denied.code == CAPABILITY_DENIED

    assert activations == 1
    assert store.verify_ledger_chain()
    head = subprocess.run(["git", "-C", str(repo), "log", "--oneline"],
                          capture_output=True, text=True, check=True).stdout
    assert "mission change" in head


# --- antigravity adapter ---

def test_antigravity_adapter_registered_and_fails_closed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    from horus.engines import registry
    from horus.engines.base import EngineTaskSpec

    assert "antigravity" in registry.list_engines()
    monkeypatch.delenv("HORUS_ANTIGRAVITY_BIN", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))  # no agy binary on PATH
    engine = registry.get_engine("antigravity")
    caps = engine.probe_capabilities()
    if not caps.available:  # expected in this sandbox
        result = engine.execute(EngineTaskSpec(task_id="t1", workspace=tmp_path, objective="x"))
        assert result.outcome.value == "ENGINE_UNAVAILABLE"
        assert "antigravity" in (result.error or "")


# --- Step 9: mission -> THOTH competency routing ---


def _step9_activate(store: MissionStore, *, required=None, allowed=None, max_spend=None) -> dict:
    manifest = _manifest()
    if max_spend is not None:
        manifest["limits"]["max_spend_usd"] = max_spend
    manifest["scope"]["required_competencies"] = list(required or [])
    manifest["scope"]["allowed_engines"] = list(allowed or [])
    signed = sign_manifest(manifest, KEY)
    store.activate(manifest["mission_id"], signed, KEY)
    return manifest


def _step9_engines() -> list[dict]:
    return [
        {
            "engine_id": engine_id,
            "available": True,
            "supported_languages": ("python",),
            "supports_bwrap_isolation": True,
        }
        for engine_id in ("native_horus", "aider", "opencode")
    ]


def _step9_qualify(conn, engine_id: str, model: str = "m1", competency: str = "source_editing") -> None:
    record_model_engine_competency(
        conn,
        engine_id=engine_id,
        model=model,
        model_digest="digest-" + engine_id,
        competency=competency,
        trials_passed=5,
        trials_total=5,
        capability_class="live_inference",
        verification_receipt_id="vrcpt_step9_" + engine_id,
    )


def _step9_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "step9_repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "app.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text(
        "from app import f\ndef test_f():\n    assert f() == 1\n", encoding="utf-8"
    )
    (repo / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\npythonpath = ["."]\ntestpaths = ["tests"]\n',
        encoding="utf-8",
    )
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=step9@t", "-c", "user.name=step9",
         "commit", "-q", "-m", "init"],
        check=True,
    )
    return repo


class _Step9Provider(EngineProvider):
    def __init__(self, engine_id: str, callback) -> None:
        self.engine_id = engine_id
        self.display_name = engine_id
        self._callback = callback

    def probe_capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.engine_id,
            available=True,
            status="AVAILABLE",
        )

    def execute(self, spec: EngineTaskSpec, **kwargs):
        return self._callback(self, spec)


def _step9_accepted_review(**kwargs) -> dict:
    return {
        "content": (
            '{"requirement_audit":[{"requirement_id":"R1","met":true,'
            '"path":"app.py","observed":"unchanged","expected":""}],"verdict":"accepted"}'
        ),
        "prompt_eval_count": 1,
        "eval_count": 1,
    }


def test_step9_manifest_routing_defaults_and_validation():
    manifest = _manifest()
    validated = validate_manifest(manifest)
    assert validated.required_competencies == []
    assert validated.allowed_engines == []

    manifest["scope"]["required_competencies"] = ["source_editing"]
    manifest["scope"]["allowed_engines"] = ["native_horus"]
    validated = validate_manifest(manifest)
    assert validated.required_competencies == ["source_editing"]
    assert validated.allowed_engines == ["native_horus"]

    policy_manifest = _manifest(policy={"required_competencies": ["regression_testing"]})
    assert validate_manifest(policy_manifest).required_competencies == ["regression_testing"]
    bad = _manifest()
    bad["scope"]["allowed_engines"] = "native_horus"
    with pytest.raises(ManifestError):
        validate_manifest(bad)


def test_step9_trust_events_and_export_tail_verification(store: MissionStore, tmp_path: Path):
    store.trust_key("horus:operator:step9", "a" * 64)
    store.untrust_key("horus:operator:step9")
    kinds = [row["kind"] for row in store._db.execute("SELECT kind FROM events ORDER BY seq")]
    assert kinds[-2:] == ["TRUST_KEY", "UNTRUST_KEY"]
    assert store.verify_ledger_chain()

    out = tmp_path / "step9-events.jsonl"
    assert store.export_events_jsonl(out) >= 2
    records = [json.loads(line) for line in out.read_bytes().splitlines()]
    records[-1]["event_hash"] = "0" * 64
    out.write_bytes(b"\n".join(json.dumps(record, sort_keys=True).encode() for record in records) + b"\n")
    before = out.read_bytes()
    with pytest.raises(AuthorizationError, match="tail event_hash"):
        store.export_events_jsonl(out)
    assert out.read_bytes() == before


def test_step9_selection_filters_unqualified_primary_and_escalation(tmp_path: Path):
    conn = connect(init_db(tmp_path / "step9-selection.db"))
    try:
        _step9_qualify(conn, "aider")
        _step9_qualify(conn, "opencode")
        sel = select_qualified_worker(
            "defect_repair",
            "python",
            available_engines=_step9_engines(),
            available_models=["m1", "m2"],
            conn=conn,
            required_competencies=["source_editing"],
            allowed_engines=["native_horus", "aider", "opencode"],
        )
        assert sel["available"]
        assert sel["engine_id"] in {"aider", "opencode"}
        assert sel["secondary_engine_id"] in {"aider", "opencode"}
        assert "native_horus" not in {sel["engine_id"], sel["secondary_engine_id"]}
        assert sel["model"] == "m1" and sel["secondary_model"] == "m1"

        _step9_qualify(conn, "native_horus")
        qualified = select_qualified_worker(
            "defect_repair",
            "python",
            available_engines=_step9_engines(),
            available_models=["m1", "m2"],
            conn=conn,
            required_competencies=["source_editing"],
            allowed_engines=["native_horus", "aider", "opencode"],
        )
        assert qualified["engine_id"] == "native_horus"
        assert qualified["secondary_engine_id"] in {"aider", "opencode", "native_horus"}
    finally:
        conn.close()


def test_step9_zero_qualified_engine_fail_closed(store: MissionStore, tmp_path: Path):
    manifest = _step9_activate(store, required=["source_editing"], allowed=["native_horus"])
    conn = connect(init_db(tmp_path / "step9-empty.db"))
    calls = []
    try:
        result = orchestrate_engineering_task(
            workspace=_step9_repo(tmp_path),
            task_id="zero-qualified",
            objective="- R1 Repair app.",
            mission_id=manifest["mission_id"],
            mission_store=store,
            repo="demo/repo",
            branch="main",
            available_engines=_step9_engines(),
            available_models=["m1"],
            conn=conn,
            engine_factory=lambda engine_id: calls.append(engine_id),
            use_os_sandbox=False,
        )
        assert result["outcome"] == CAPABILITY_DENIED
        assert result["code"] == "NO_QUALIFIED_ENGINE"
        assert result["allowed"] is False
        assert result["rule"] and result["covered_by"] and result["remediation"]
        assert calls == []
        assert store.action_by_idempotency(
            f"{manifest['mission_id']}:zero-qualified:attempt:1"
        ) is None
        missing = orchestrate_engineering_task(
            workspace=tmp_path,
            task_id="missing-store",
            objective="x",
            mission_id=manifest["mission_id"],
            mission_store=None,
        )
        assert missing["outcome"] == CAPABILITY_DENIED
        assert missing["code"] == "MISSION_STORE_REQUIRED"
    finally:
        conn.close()


def test_step9_qualified_primary_e2e_and_attempt_ledger(store: MissionStore, tmp_path: Path):
    manifest = _step9_activate(store, required=["source_editing"], allowed=["native_horus"])
    conn = connect(init_db(tmp_path / "step9-success.db"))
    _step9_qualify(conn, "native_horus")
    calls = []

    def execute(provider, spec):
        calls.append((provider.engine_id, spec.task_id))
        return EngineRunResult(
            engine_id=provider.engine_id,
            model=spec.model,
            outcome=EngineOutcome.VERIFIED_SUCCESS,
            changed_files=[],
        )

    try:
        result = orchestrate_engineering_task(
            workspace=_step9_repo(tmp_path),
            task_id="qualified-primary",
            objective="- R1 Keep behavior unchanged.",
            mission_id=manifest["mission_id"],
            mission_store=store,
            repo="demo/repo",
            branch="main",
            available_engines=_step9_engines(),
            available_models=["m1"],
            conn=conn,
            engine_factory=lambda engine_id: _Step9Provider(engine_id, execute),
            reviewer_chat_fn=_step9_accepted_review,
            use_os_sandbox=False,
            expect_no_change=True,
            protected_tests=("tests/test_app.py",),
            max_revisions=1,
        )
        assert result["outcome"] == "VERIFIED_SUCCESS"
        assert result["accepted"] is True
        assert calls == [("native_horus", "qualified-primary_att1")]
        key = f"{manifest['mission_id']}:qualified-primary:attempt:1"
        dispatch = store.action_by_idempotency(key)
        assert dispatch is not None and dispatch["status"] == "DISPATCHED"
        assert store.get(manifest["mission_id"])["status"] == MissionState.COMPLETED.value
        assert store.verify_ledger_chain()
    finally:
        conn.close()


@pytest.mark.parametrize("mode", ["revoke", "cancel"])
def test_step9_mid_escalation_revocation_blocks_attempt_2(
    store: MissionStore, tmp_path: Path, mode: str
):
    manifest = _step9_activate(
        store, required=["source_editing"], allowed=["native_horus", "aider"]
    )
    conn = connect(init_db(tmp_path / f"step9-{mode}.db"))
    _step9_qualify(conn, "native_horus")
    _step9_qualify(conn, "aider")
    worker_calls = []

    def execute(provider, spec):
        worker_calls.append((provider.engine_id, spec.task_id))
        # Keep tests green but produce a real diff so the independent QCA
        # reviewer runs; it then revokes/cancels before attempt 2 can escalate.
        (spec.workspace / "app.py").write_text(
            "# candidate revision\ndef f():\n    return 1\n", encoding="utf-8"
        )
        return EngineRunResult(
            engine_id=provider.engine_id,
            model=spec.model,
            outcome=EngineOutcome.ENGINEERING_FAILURE,
            changed_files=["app.py"],
        )

    def review(**kwargs):
        if mode == "revoke":
            store.revoke(manifest["mission_id"])
        else:
            store.cancel(manifest["mission_id"])
        return {
            "content": (
                '{"requirement_audit":[{"requirement_id":"R1","met":false,'
                '"path":"app.py","observed":"broken","expected":"valid Python"}],'
                '"verdict":"rejected"}'
            ),
            "prompt_eval_count": 1,
            "eval_count": 1,
        }

    try:
        result = orchestrate_engineering_task(
            workspace=_step9_repo(tmp_path),
            task_id=f"mid-escalation-{mode}",
            objective="- R1 Repair app.",
            mission_id=manifest["mission_id"],
            mission_store=store,
            repo="demo/repo",
            branch="main",
            available_engines=_step9_engines(),
            available_models=["m1"],
            conn=conn,
            engine_factory=lambda engine_id: _Step9Provider(engine_id, execute),
            reviewer_chat_fn=review,
            use_os_sandbox=False,
            max_revisions=2,
        )
        assert result["outcome"] == CAPABILITY_DENIED
        assert result["code"] == ("REVOKED" if mode == "revoke" else "NOT_ACTIVE")
        assert len(worker_calls) == 1
        assert store.action_by_idempotency(
            f"{manifest['mission_id']}:mid-escalation-{mode}:attempt:2"
        ) is None
        assert store.get(manifest["mission_id"])["status"] == MissionState.CANCELLED.value
    finally:
        conn.close()


def test_step9_retry_rechecks_thoth_and_escalates_to_qualified_engine(
    store: MissionStore, tmp_path: Path
):
    manifest = _step9_activate(
        store, required=["source_editing"], allowed=["native_horus", "aider"]
    )
    conn = connect(init_db(tmp_path / "step9-retry-qualification.db"))
    _step9_qualify(conn, "native_horus")
    _step9_qualify(conn, "aider")
    calls = []

    def execute(provider, spec):
        calls.append((provider.engine_id, spec.task_id))
        (spec.workspace / "app.py").write_text(
            "# candidate revision\ndef f():\n    return 1\n", encoding="utf-8"
        )
        return EngineRunResult(
            engine_id=provider.engine_id,
            model=spec.model,
            outcome=EngineOutcome.ENGINEERING_FAILURE,
            changed_files=["app.py"],
        )

    def review(**kwargs):
        # Downgrade the primary after attempt 1.  Attempt 2 must not reuse it.
        record_model_engine_competency(
            conn,
            engine_id="native_horus",
            model="m1",
            model_digest="digest-native_horus",
            competency="source_editing",
            trials_passed=0,
            trials_total=5,
            capability_class="live_inference",
            verification_receipt_id="vrcpt_step9_downgrade",
        )
        return {
            "content": (
                '{"requirement_audit":[{"requirement_id":"R1","met":false,'
                '"path":"app.py","observed":"bad","expected":"good"}],"verdict":"rejected"}'
            ),
            "prompt_eval_count": 1,
            "eval_count": 1,
        }

    try:
        result = orchestrate_engineering_task(
            workspace=_step9_repo(tmp_path),
            task_id="retry-qualification",
            objective="- R1 Repair app.",
            mission_id=manifest["mission_id"],
            mission_store=store,
            repo="demo/repo",
            branch="main",
            available_engines=_step9_engines(),
            available_models=["m1"],
            conn=conn,
            engine_factory=lambda engine_id: _Step9Provider(engine_id, execute),
            reviewer_chat_fn=review,
            use_os_sandbox=False,
            max_revisions=2,
        )
        assert calls == [
            ("native_horus", "retry-qualification_att1"),
            ("aider", "retry-qualification_att2"),
        ]
        assert result["mission_status"] == MissionState.RECOVERY_REQUIRED.value
        for attempt in (1, 2):
            assert store.action_by_idempotency(
                f"{manifest['mission_id']}:retry-qualification:attempt:{attempt}"
            ) is not None
    finally:
        conn.close()


def test_step9_signed_activation_and_replay_binding(store: MissionStore):
    pending = _manifest()
    store.insert_pending(pending, "horus:operator:devin", canonical_manifest_digest(pending))
    updated = json.loads(json.dumps(pending))
    updated["scope"]["required_competencies"] = ["source_editing"]
    updated["scope"]["allowed_engines"] = ["native_horus"]
    signed = sign_manifest(updated, KEY)
    store.activate(updated["mission_id"], signed, KEY)
    row = store.get(updated["mission_id"])
    assert json.loads(row["manifest_json"])["scope"]["allowed_engines"] == ["native_horus"]
    assert json.loads(row["manifest_json"])["scope"]["required_competencies"] == ["source_editing"]

    req = _req(updated["mission_id"], "commit", repo="demo/repo", branch="main")
    assert authorize_action(store, req).allowed
    assert store.record_action(
        updated["mission_id"], req.action_id, req.op, req.idempotency_key, "DONE", {}, request=req
    )
    assert authorize_action(store, req).replayed
    other = _req(
        updated["mission_id"], "commit", repo="demo/repo", branch="hotfix/x",
        action_id="different-action", idempotency_key=req.idempotency_key,
    )
    denied = authorize_action(store, other)
    assert not denied.allowed and denied.code == "IDEMPOTENCY_CONFLICT"


def test_step9_conflicting_routing_policy_and_missing_branch_fail_closed(store: MissionStore):
    conflict = _manifest()
    conflict["scope"]["allowed_engines"] = []
    conflict["policy"] = {"allowed_engines": ["native_horus"]}
    with pytest.raises(ManifestError, match="conflicting allowed_engines"):
        validate_manifest(conflict)

    mid = _activate(store)["manifest"]["mission_id"]
    denied = authorize_action(store, _req(mid, "push", repo="demo/repo", branch=None))
    assert not denied.allowed and denied.code == CAPABILITY_DENIED


def test_step9_export_rejects_earlier_tamper_and_handles_missing_newline(store: MissionStore, tmp_path: Path):
    mid = _activate(store)["manifest"]["mission_id"]
    tampered = tmp_path / "tampered.jsonl"
    store.export_events_jsonl(tampered)
    records = [json.loads(line) for line in tampered.read_bytes().splitlines()]
    records[0]["event_hash"] = "0" * 64
    tampered.write_bytes(b"\n".join(json.dumps(record).encode() for record in records))
    before = tampered.read_bytes()
    with pytest.raises(AuthorizationError):
        store.export_events_jsonl(tampered)
    assert tampered.read_bytes() == before

    out = tmp_path / "newline.jsonl"
    store.export_events_jsonl(out)
    store.set_state(mid, MissionState.EXECUTING)
    out.write_bytes(out.read_bytes().rstrip(b"\n"))
    assert store.export_events_jsonl(out) == 1
    assert len(out.read_bytes().splitlines()) == 2
    assert store.verify_ledger_chain()


def test_step9_cumulative_spend_blocks_second_attempt(store: MissionStore, tmp_path: Path):
    manifest = _step9_activate(
        store,
        required=["source_editing"],
        allowed=["native_horus", "aider"],
        max_spend=1.0,
    )
    conn = connect(init_db(tmp_path / "step9-spend.db"))
    _step9_qualify(conn, "native_horus")
    _step9_qualify(conn, "aider")
    calls = []

    def execute(provider, spec):
        calls.append(provider.engine_id)
        (spec.workspace / "app.py").write_text(
            "# candidate revision\ndef f():\n    return 1\n", encoding="utf-8"
        )
        return EngineRunResult(
            engine_id=provider.engine_id,
            model=spec.model,
            outcome=EngineOutcome.ENGINEERING_FAILURE,
            changed_files=["app.py"],
        )

    def review(**kwargs):
        return {
            "content": (
                '{"requirement_audit":[{"requirement_id":"R1","met":false,'
                '"path":"app.py","observed":"bad","expected":"good"}],"verdict":"rejected"}'
            ),
            "prompt_eval_count": 1,
            "eval_count": 1,
        }

    try:
        result = orchestrate_engineering_task(
            workspace=_step9_repo(tmp_path),
            task_id="cumulative-spend",
            objective="- R1 Repair app.",
            mission_id=manifest["mission_id"],
            mission_store=store,
            repo="demo/repo",
            branch="main",
            available_engines=_step9_engines(),
            available_models=["m1"],
            conn=conn,
            engine_factory=lambda engine_id: _Step9Provider(engine_id, execute),
            reviewer_chat_fn=review,
            use_os_sandbox=False,
            max_revisions=2,
            cost_usd=0.6,
        )
        assert result["code"] == "SPEND_LIMIT"
        assert len(calls) == 1
        assert store.action_by_idempotency(
            f"{manifest['mission_id']}:cumulative-spend:attempt:1"
        ) is not None
        assert store.action_by_idempotency(
            f"{manifest['mission_id']}:cumulative-spend:attempt:2"
        ) is None
    finally:
        conn.close()


def test_step9_unbound_legacy_replay_is_denied(store: MissionStore):
    mid = _activate(store)["manifest"]["mission_id"]
    req = _req(mid, "commit", repo="demo/repo", branch="main")
    assert store.record_action(mid, req.action_id, req.op, req.idempotency_key, "DONE", {})
    denied = authorize_action(store, req)
    assert not denied.allowed and denied.code == "IDEMPOTENCY_CONFLICT"


def test_step9_atomic_spend_recheck(store: MissionStore, tmp_path: Path):
    manifest = _step9_activate(store, max_spend=1.0)
    mid = manifest["mission_id"]
    other = MissionStore(store.path)
    first = _req(mid, "edit", repo="demo/repo", branch="main", cost_usd=0.6,
                 idempotency_key="spend-race-1")
    second = _req(mid, "edit", repo="demo/repo", branch="main", cost_usd=0.6,
                  idempotency_key="spend-race-2")
    try:
        assert authorize_action(store, first).allowed
        assert authorize_action(other, second).allowed
        assert store.record_action(
            mid, first.action_id, first.op, first.idempotency_key, "DONE", {}, request=first
        )
        with pytest.raises(AuthorizationError, match="spend limit"):
            other.record_action(
                mid, second.action_id, second.op, second.idempotency_key, "DONE", {}, request=second
            )
        assert store.recorded_spend(mid) == pytest.approx(0.6)
    finally:
        other.close()


def test_step9_nonfinite_and_recovery_spend_denied(store: MissionStore):
    mid = _activate(store)["manifest"]["mission_id"]
    for bad_cost in (float("nan"), float("inf"), float("-inf")):
        result = authorize_action(
            store,
            _req(mid, "edit", repo="demo/repo", branch="main", cost_usd=bad_cost),
        )
        assert not result.allowed and result.code == "SPEND_LIMIT"

    store.set_state(mid, MissionState.EXECUTING)
    store.cancel(mid)
    recovery = authorize_recovery_action(
        store,
        _req(mid, "revert_commit", repo="demo/repo", branch="main", cost_usd=1.0),
    )
    assert not recovery.allowed and recovery.code == "SPEND_LIMIT"


def test_step9_thoth_digest_and_score_gate(tmp_path: Path):
    conn = connect(init_db(tmp_path / "step9-digest.db"))
    _step9_qualify(conn, "native_horus")
    kwargs = {
        "available_engines": _step9_engines(),
        "available_models": ["m1"],
        "conn": conn,
        "required_competencies": ["source_editing"],
        "allowed_engines": ["native_horus"],
    }
    try:
        stale = select_qualified_worker(
            "defect_repair", "python", current_model_digests={"m1": "wrong-digest"}, **kwargs
        )
        assert not stale["available"] and stale["code"] == "NO_QUALIFIED_ENGINE"
        conn.execute(
            "UPDATE thoth_engine_competencies SET score=0.5"
            " WHERE engine_id='native_horus' AND model='m1'"
        )
        conn.commit()
        low_score = select_qualified_worker(
            "defect_repair", "python",
            current_model_digests={"m1": "digest-native_horus"}, **kwargs
        )
        assert not low_score["available"] and low_score["code"] == "NO_QUALIFIED_ENGINE"
    finally:
        conn.close()


def test_step9_export_refuses_database_gap(store: MissionStore, tmp_path: Path):
    mid = _activate(store)["manifest"]["mission_id"]
    store.set_state(mid, MissionState.EXECUTING)
    store._db.execute("DELETE FROM events WHERE seq=1")
    store._db.commit()
    with pytest.raises(AuthorizationError, match="chain"):
        store.export_events_jsonl(tmp_path / "gap.jsonl")


def test_step9_toolbox_replay_skips_side_effect(
    store: MissionStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    manifest = _activate(store)["manifest"]
    mid = manifest["mission_id"]
    monkeypatch.setenv("HORUS_MISSION_ID", mid)
    monkeypatch.setenv("HORUS_MISSION_DB", str(store.path))
    monkeypatch.setenv("HORUS_MISSION_REPO", "demo/repo")
    monkeypatch.setenv("HORUS_MISSION_BRANCH", "main")
    from horus.engine.tools import Toolbox

    repo = tmp_path / "toolbox-replay"
    repo.mkdir()
    box = Toolbox(repo, use_os_sandbox=False)
    box.write_file("note.txt", "hello")
    replay = box.write_file("note.txt", "hello")
    assert "DONE" in replay
    assert (repo / "note.txt").read_text(encoding="utf-8") == "hello"
    assert store._db.execute("SELECT COUNT(*) FROM actions").fetchone()[0] == 1

    box.write_file("note.txt", "hello again", overwrite=True)
    assert (repo / "note.txt").read_text(encoding="utf-8") == "hello again"
    assert store._db.execute("SELECT COUNT(*) FROM actions").fetchone()[0] == 2
