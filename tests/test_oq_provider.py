# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Open Quantum SDK wire tests. Never connect to a provider or upload service."""

import hashlib
import io
import json
from importlib.util import find_spec

import pytest

pytest.importorskip("openquantum_sdk")
import requests
from openquantum_sdk.enums import ExecutionPlanType, QueuePriorityType

BACKEND = "11111111-1111-4111-8111-111111111111"
ORG = "22222222-2222-4222-8222-222222222222"
PREP = "33333333-3333-4333-8333-333333333333"
JOB = "44444444-4444-4444-8444-444444444444"
UPLOAD = "55555555-5555-4555-8555-555555555555"
PRIVATE = ExecutionPlanType.PRIVATE.value
STANDARD = QueuePriorityType.STANDARD.value
QASM = 'OPENQASM 2.0;\ninclude "qelib1.inc";\nqreg q[1];\ngate ident a { x a; x a; }\nident q[0];\n'
STORAGE = "https://objects.example.net/put?signature=synthetic"
AUTH = "https://id.openquantum.com/realms/platform/protocol/openid-connect/token"
MANAGEMENT = "https://management.openquantum.com/v1/backends/classes?limit=20"
JOBS = "https://scheduler.openquantum.com/v1/jobs"


def test_lab_has_open_quantum_adapter():
    assert find_spec("horus.research.oq_provider"), "Missing Open Quantum Lab provider"


@pytest.fixture
def oq(monkeypatch):
    from horus.research import oq_provider

    monkeypatch.setenv("HORUS_OPEN_QUANTUM", "1")
    monkeypatch.setenv("OPENQUANTUM_CLIENT_ID", "s_" + BACKEND)
    monkeypatch.setenv("OPENQUANTUM_CLIENT_SECRET", "synthetic-secret")
    monkeypatch.setenv("OPENQUANTUM_ORGANIZATION_ID", ORG)
    monkeypatch.setenv("OPENQUANTUM_UPLOAD_HOST", "objects.example.net")
    monkeypatch.setenv("OPENQUANTUM_SCHEDULER_URL", "https://invalid.example.net")
    monkeypatch.setenv("HTTPS_PROXY", "https://invalid.example.net")
    return oq_provider


@pytest.fixture
def wire(monkeypatch):
    device = {
        "id": BACKEND,
        "name": "Test QPU",
        "type": "QPU",
        "status": "Online",
        "description": "private metadata",
        "provider_id": JOB,
        "accepting_jobs": True,
    }
    replies = {
        AUTH: {"access_token": "synthetic-bearer", "expires_in": 300},
        MANAGEMENT: {
            "backend_classes": [
                device,
                device | {"id": ORG, "accepting_jobs": False},
                device | {"id": JOB, "status": "Offline"},
                device | {"id": UPLOAD, "constraint_data": {"supported_formats": ["qblox"]}},
            ]
        },
        JOBS + "/upload": {"id": UPLOAD, "url": STORAGE},
        STORAGE: {},
        JOBS + "/prepare": {"id": PREP},
        JOBS + "/prepare/" + PREP: {
            "organization_id": ORG,
            "backend_class_id": BACKEND,
            "shots": 256,
            "configuration_data": {"shots": 256},
            "input_format": "qasm",
            "status": "Completed",
            "quote": [
                {
                    "execution_plan_id": PRIVATE,
                    "price": 7,
                    "queue_priorities": [
                        {"queue_priority_id": STANDARD, "price_increase": 2},
                    ],
                }
            ],
        },
        JOBS: {
            "id": JOB,
            "job_preparation_id": PREP,
            "execution_plan_id": PRIVATE,
            "queue_priority_id": STANDARD,
            "status": "Queued",
            "input_data_url": "sensitive",
        },
    }
    calls = []

    def send(session, req, **kw):
        assert not session.trust_env and not kw["allow_redirects"] and kw["stream"]
        assert kw["timeout"] and not kw["proxies"]
        calls.append((req.method, req.url))
        if req.url in (AUTH, STORAGE):
            assert "Authorization" not in req.headers
        else:
            assert req.headers["Authorization"] == "Bearer synthetic-bearer"
        if req.url == STORAGE:
            assert req.body == QASM.encode() and "Cookie" not in req.headers
        if req.url == JOBS + "/prepare":
            body = json.loads(req.body)
            assert body["shots"] == body["configuration_data"]["shots"] == 256
            assert body["upload_endpoint_id"] == UPLOAD and body["backend_class_id"] == BACKEND
            assert body["organization_id"] == ORG and body["input_format"] == "qasm"
            replies[req.url + "/" + PREP]["name"] = body["name"]
        if req.url == JOBS:
            assert json.loads(req.body) == {
                "job_preparation_id": PREP,
                "execution_plan_id": PRIVATE,
                "queue_priority_id": STANDARD,
                "organization_id": ORG,
            }
        result = replies[req.url]
        if isinstance(result, Exception):
            raise result
        response = requests.Response()
        response.status_code = result if isinstance(result, int) else 200
        response.raw = io.BytesIO(result if isinstance(result, bytes) else json.dumps(result).encode())
        return response

    monkeypatch.setattr(requests.Session, "send", send)
    return replies, calls


def test_approval_separates_preview_from_exact_job(oq, wire):
    _, calls = wire
    assert oq.catalog() == [{"id": BACKEND, "name": "Test QPU", "type": "qpu"}]
    calls.clear()
    preview = oq.quote(BACKEND, 256, QASM)
    assert preview == {
        "backend": BACKEND,
        "name": "Test QPU",
        "type": "qpu",
        "shots": 256,
        "organization": ORG,
        "plan": "private",
        "priority": "standard",
        "preparation": PREP,
        "credits": 9,
        "qasmSha256": hashlib.sha256(QASM.encode()).hexdigest(),
    }
    assert calls == [
        ("POST", AUTH),
        ("GET", MANAGEMENT),
        ("POST", JOBS + "/upload"),
        ("PUT", STORAGE),
        ("POST", JOBS + "/prepare"),
        ("GET", JOBS + "/prepare/" + PREP),
    ]
    calls.clear()
    assert oq.submit(preview, 256, QASM, before_dispatch=lambda: calls.append("approved")) == JOB
    assert calls == [
        ("POST", AUTH),
        ("GET", MANAGEMENT),
        ("GET", JOBS + "/prepare/" + PREP),
        "approved",
        ("POST", JOBS),
    ]


def test_closed_without_operator_configuration(oq, wire, monkeypatch):
    _, calls = wire
    for key in ("HORUS_OPEN_QUANTUM", "OPENQUANTUM_CLIENT_SECRET", "OPENQUANTUM_ORGANIZATION_ID"):
        with monkeypatch.context() as env:
            env.delenv(key)
            with pytest.raises(ValueError):
                oq.quote(BACKEND, 256, QASM)
    assert calls == []


@pytest.mark.parametrize("bad", [True, -1, 2**53, None, 1.1, "1", float("nan")])
def test_invalid_price_cannot_be_previewed(oq, wire, bad):
    replies, calls = wire
    replies[JOBS + "/prepare/" + PREP]["quote"][0]["price"] = bad
    with pytest.raises(ValueError):
        oq.quote(BACKEND, 256, QASM)
    assert ("POST", JOBS) not in calls


@pytest.mark.parametrize(
    "change",
    [
        "price",
        "missing",
        "fallback",
        "duplicate",
        "circuit",
        "name",
        "credits",
        "shots",
        "configuration",
        "offline",
        "organization",
        "backend",
    ],
)
def test_no_dispatch_or_approval_on_drift(oq, wire, change):
    replies, calls = wire
    preview = oq.quote(BACKEND, 256, QASM)
    prep = replies[JOBS + "/prepare/" + PREP]
    plan = prep["quote"][0]
    circuit = QASM
    if change == "price":
        plan["price"] = 8
    elif change == "missing":
        del plan["queue_priorities"][0]["price_increase"]
    elif change == "fallback":
        plan["execution_plan_id"] = ExecutionPlanType.PUBLIC.value
    elif change == "duplicate":
        prep["quote"].append(plan)
    elif change == "circuit":
        circuit += "// new"
    elif change == "name":
        prep["name"] = "different"
    elif change == "credits":
        preview["credits"] = 0
    elif change == "shots":
        prep["shots"] += 1
    elif change == "configuration":
        prep["configuration_data"]["shots"] += 1
    elif change == "offline":
        replies[MANAGEMENT]["backend_classes"][0]["status"] = "Offline"
    elif change == "organization":
        prep["organization_id"] = JOB
    else:
        prep["backend_class_id"] = JOB
    with pytest.raises(oq.QuoteChanged):
        oq.submit(preview, 256, circuit, before_dispatch=lambda: pytest.fail("Unexpected approval"))
    assert ("POST", JOBS) not in calls


def test_zero_credit_job_still_needs_durable_approval(oq, wire):
    replies, calls = wire
    plan = replies[JOBS + "/prepare/" + PREP]["quote"][0]
    plan["price"] = plan["queue_priorities"][0]["price_increase"] = 0
    preview = oq.quote(BACKEND, 256, QASM)
    assert preview["credits"] == 0

    def deny():
        raise PermissionError("Could not record approval")

    with pytest.raises(PermissionError):
        oq.submit(preview, 256, QASM, before_dispatch=deny)
    assert ("POST", JOBS) not in calls


@pytest.mark.parametrize(
    "url",
    [
        "http://objects.example.net/a?query",
        "https://objects.example.net.invalid/a?query",
        "https://evil.example@objects.example.net/a?query",
        "https://objects.example.net:8080/a?query",
        "https://objects.example.net/a",
        "https://127.0.0.1/a?query",
        "https://objects.example.net/a?q#frag",
    ],
)
def test_upload_host_is_exact(oq, wire, url):
    replies, calls = wire
    replies[JOBS + "/upload"]["url"] = url
    with pytest.raises(ValueError):
        oq.quote(BACKEND, 256, QASM)
    assert calls[-1] == ("POST", JOBS + "/upload")


@pytest.mark.parametrize(
    "response", [401, 307, 500, requests.Timeout("sensitive"), b"{}", b'{"id":1,"id":2}']
)
def test_ambiguous_job_is_never_retried_and_errors_are_redacted(oq, wire, response):
    replies, calls = wire
    preview = oq.quote(BACKEND, 256, QASM)
    replies[JOBS] = response
    with pytest.raises(RuntimeError, match="^Open Quantum submission outcome unknown$"):
        oq.submit(preview, 256, QASM, before_dispatch=lambda: calls.append("approved"))
    assert calls[-2:] == ["approved", ("POST", JOBS)]
    assert calls.count(("POST", JOBS)) == 1


def test_fractional_balance_and_malformed_responses(oq, wire):
    replies, calls = wire
    url = f"https://management.openquantum.com/v1/organizations/{ORG}/transactions/balance"
    replies[url] = {"spark_credits": 200, "full_credits": 5.7}
    assert oq.full_balance(ORG) == 5
    assert calls == [("POST", AUTH), ("GET", url)]
    for response in [
        b'{"spark_credits":0, "full_credits":0.999999999999999999}',
        {"spark_credits": 0},
        {"full_credits": True, "spark_credits": 0},
        {"full_credits": -1, "spark_credits": 0},
        {"full_credits": float("inf"), "spark_credits": 0},
    ]:
        replies[url] = response
        with pytest.raises(ValueError):
            oq.full_balance(ORG)
    calls.clear()
    with pytest.raises(ValueError):
        oq.full_balance(JOB)
    assert calls == []


def test_bounded_responses_and_no_duplicate_keys(oq, wire):
    replies, _ = wire
    for response in [
        b'{"backend_classes":[], "backend_classes":[]}',
        b" " * 524288 + b'{"backend_classes":[]}',
    ]:
        replies[MANAGEMENT] = response
        with pytest.raises(ValueError):
            oq.catalog()


@pytest.mark.parametrize(
    "patch",
    [
        {"job_preparation_id": JOB},
        {"execution_plan_id": ExecutionPlanType.PUBLIC.value},
        {"queue_priority_id": QueuePriorityType.PRIORITY.value},
        {"id": "bad"},
        {"status": []},
        {"organization_id": BACKEND},
        {"backend_class_id": ORG},
    ],
)
def test_reject_unrelated_or_invalid_job(oq, wire, patch):
    replies, calls = wire
    preview = oq.quote(BACKEND, 256, QASM)
    replies[JOBS].update(patch)
    with pytest.raises(RuntimeError):
        oq.submit(preview, 256, QASM, before_dispatch=lambda: calls.append("approved"))
    assert calls[-2:] == ["approved", ("POST", JOBS)]


def test_preparation_polling_is_bounded(oq, wire, monkeypatch):
    replies, calls = wire
    monkeypatch.setattr(oq.time, "sleep", lambda _: None)
    path = JOBS + "/prepare/" + PREP
    complete = replies[path]
    initial = iter([404, {"status": "Running"}, complete])
    original_send = requests.Session.send

    def delayed(session, request, **kwargs):
        if request.url == path:
            replies[path] = next(initial)
        return original_send(session, request, **kwargs)

    monkeypatch.setattr(requests.Session, "send", delayed)
    preview = oq.quote(BACKEND, 256, QASM)
    assert calls.count(("GET", path)) == 3
    monkeypatch.setattr(requests.Session, "send", original_send)
    replies[path] = {"status": "Running"}
    calls.clear()
    with pytest.raises(oq.QuoteChanged):
        oq.submit(preview, 256, QASM, before_dispatch=lambda: pytest.fail("Unexpected approval"))
    assert calls.count(("GET", path)) == 1
    calls.clear()
    with pytest.raises(ValueError):
        oq.quote(BACKEND, 256, QASM)
    assert calls.count(("GET", path)) == 10
    assert ("POST", JOBS) not in calls


def test_storage_probe_returns_only_dns_without_upload(oq, wire, monkeypatch):
    replies, calls = wire
    monkeypatch.delenv("OPENQUANTUM_UPLOAD_HOST")
    assert oq.upload_host() == "objects.example.net"
    assert calls == [("POST", AUTH), ("POST", JOBS + "/upload")]
    replies[JOBS + "/upload"]["url"] = "https://token@example.org/a?private"
    with pytest.raises(ValueError):
        oq.upload_host()
    assert all(url in (AUTH, JOBS + "/upload") for _, url in calls)
