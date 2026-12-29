# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Open Quantum SDK boundary for the operator-approved Lab workflow.

Pricing requires a real upload and preparation. Never use SDK submit_job (auto-approval),
upload_job_input (rewrites gates and follows arbitrary URLs) or its zero-default price parser.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
from collections.abc import Callable
from contextlib import contextmanager
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from horus.research.backends import _UUID, _sdk_credentials, _unique

_AUTH = "https://id.openquantum.com/realms/platform/protocol/openid-connect/token"
_MANAGEMENT = "https://management.openquantum.com/v1"
_JOBS = "https://scheduler.openquantum.com/v1/jobs"
_MAX_CREDITS = 2**53 - 1


class QuoteChanged(ValueError):
    """Revalidation failed before the application was asked to commit approval."""


class _NotFound(ValueError):
    """The SDK documents brief propagation delays after creating a preparation."""


def _id(value: str) -> str:
    if not isinstance(value, str) or not _UUID.fullmatch(value):
        raise ValueError("Invalid provider ID")
    return value


def _organization() -> str:
    return _id(os.getenv("OPENQUANTUM_ORGANIZATION_ID", ""))


def _check_status(response, **_):
    # Reject even redirects before requests reads a redirect body or the SDK retries a 401.
    if response.status_code not in (200, 201, 204):
        response.close()
        if response.status_code == 404:
            raise _NotFound()
        raise ValueError("Unexpected HTTP status")


@contextmanager
def _scheduler():
    import requests
    from openquantum_sdk.auth import ClientCredentials, ClientCredentialsAuth
    from openquantum_sdk.clients import SchedulerClient

    keys = _sdk_credentials()
    if os.getenv("HORUS_OPEN_QUANTUM") != "1" or not keys:
        raise ValueError("Open Quantum disabled")

    class Session(requests.Session):
        def request(self, method, url, **kwargs):
            if not (
                (method == "POST" and url in (_AUTH, _JOBS + "/upload", _JOBS + "/prepare", _JOBS))
                or (
                    method == "GET"
                    and (
                        url == _MANAGEMENT + "/backends/classes"
                        or re.fullmatch(re.escape(_JOBS) + r"/(?:prepare/)?" + _UUID.pattern, url)
                        or url == f"{_MANAGEMENT}/organizations/{_organization()}/transactions/balance"
                    )
                )
            ):
                raise ValueError("Unexpected SDK operation")
            kwargs.update(allow_redirects=False, timeout=8, stream=True)
            with super().request(method, url, **kwargs) as response:
                _check_status(response)
                payload = bytearray()
                limit = (32 if url == _AUTH else 512) * 1024
                for chunk in response.iter_content(8192):
                    if len(payload) + len(chunk) > limit:
                        raise ValueError("Response too large")
                    payload.extend(chunk)
                # Preserve the bounded body for SDK Response.json().
                response._content = bytes(payload)
                response.encoding = "utf-8"
                data = json.loads(payload.decode("utf-8"), object_pairs_hook=_unique, parse_float=Decimal)
                if not isinstance(data, dict):
                    raise TypeError("Invalid response")
                if url == _AUTH:
                    expires = data.get("expires_in", 300)
                    if (
                        not re.fullmatch("[!-~]{8,16384}", data["access_token"])
                        or str(data.get("token_type", "Bearer")).lower() != "bearer"
                        or type(expires) is not int
                        or expires <= 0
                    ):
                        raise ValueError("Invalid token")
                if url.endswith("/balance"):
                    # Reject precision loss that would round a fractional balance up to a whole credit.
                    amount = data["full_credits"]
                    if (
                        type(amount) not in (int, Decimal)
                        or not 0 <= amount <= _MAX_CREDITS
                        or int(response.json()["full_credits"]) != int(amount)
                    ):
                        raise ValueError("Invalid balance")
                return response

    with Session() as session:
        session.trust_env = False
        session.headers["Accept-Encoding"] = "identity"
        session.hooks["response"].append(_check_status)
        client = SchedulerClient(auth=ClientCredentialsAuth(creds=ClientCredentials(*keys), session=session))
        client.close()
        client.management.close()
        client.session = client.management.session = session
        yield client


def _catalog(client) -> list[dict[str, str]]:
    devices = []
    seen = set()
    page = client.management.list_backend_classes(limit=20)
    if len(page.backend_classes) > 20:
        raise ValueError("Unexpected catalog size")
    for device in page.backend_classes:
        key = _id(device.id)
        if key in seen:
            raise ValueError("Ambiguous backend")
        seen.add(key)
        kind = device.type.lower()
        # SDK 1.2.3 defaults to QASM when no constraint is advertised.
        formats = device.extra.get("constraint_data", {}).get("supported_formats", ["qasm"])
        if (
            device.accepting_jobs is True
            and str(device.status).lower() == "online"
            and kind in ("qpu", "simulator")
            and isinstance(formats, list)
            and "qasm" in formats
            and 1 <= len(device.name.strip()) <= 100
            and device.name.isprintable()
        ):
            devices.append({"id": key, "name": device.name.strip(), "type": kind})
    return devices


def catalog() -> list[dict[str, str]]:
    try:
        with _scheduler() as client:
            return _catalog(client)
    except Exception:  # noqa: BLE001 - SDK diagnostics may include credentials or signed URLs
        raise ValueError("Open Quantum catalog unavailable") from None


def full_balance(organization: str) -> int:
    """Whole Full credits only. Promotional Spark balances cannot fund a private plan."""
    try:
        if organization != _organization():
            raise ValueError("Organization changed")
        with _scheduler() as client:
            return int(client.management.get_credit_balance(organization).full_credits)
    except Exception:  # noqa: BLE001 - SDK diagnostics may include credentials or signed URLs
        raise ValueError("Open Quantum balance unavailable") from None


def _ticket(client) -> tuple[str, str, str]:
    upload = client._request("POST", "/v1/jobs/upload")
    url = upload["url"]
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or not parts.path
        or not parts.query
        or parts.fragment
        or len(parts.netloc) > 253
        or not re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z]{2,63}", parts.netloc)
        or not re.fullmatch(r"[!-~]{1,16384}", url)
        or "\\" in url
    ):
        raise ValueError("Unexpected storage location")
    return parts.netloc, url, _id(upload["id"])


def upload_host() -> str:
    """Request an unused upload ticket and discard everything except its DNS name."""
    try:
        with _scheduler() as client:
            return _ticket(client)[0]
    except Exception:  # noqa: BLE001 - SDK diagnostics may include credentials or signed URLs
        raise ValueError("Open Quantum upload host unavailable") from None


def _upload(client, content: bytes) -> str:
    import requests

    expected = os.getenv("OPENQUANTUM_UPLOAD_HOST")
    if not expected:
        raise ValueError("Configure the storage hostname")
    host, url, ref = _ticket(client)
    if host != expected:
        raise ValueError("Unexpected storage location")
    # Never forward API credentials, cookies, proxy settings or a reserialized circuit.
    with requests.Session() as storage:
        storage.trust_env = False
        storage.hooks["response"].append(_check_status)
        with storage.put(
            url,
            data=content,
            headers={"Content-Type": "text/plain"},
            allow_redirects=False,
            stream=True,
            timeout=8,
        ) as result:
            _check_status(result)
    return ref


def _credits(result) -> int:
    from openquantum_sdk.enums import ExecutionPlanType, QueuePriorityType

    # Exactly one private/standard pair. An absent price never implies a free job.
    (plan,) = (p for p in result["quote"] if p["execution_plan_id"] == ExecutionPlanType.PRIVATE.value)
    (priority,) = (
        q for q in plan["queue_priorities"] if q["queue_priority_id"] == QueuePriorityType.STANDARD.value
    )
    amounts = (plan["price"], priority["price_increase"])
    if any(type(a) is not int or a < 0 for a in amounts) or sum(amounts) > _MAX_CREDITS:
        raise ValueError("Invalid price")
    return sum(amounts)


def _prepared(client, preparation: str, *, wait: bool) -> dict:
    path = "/v1/jobs/prepare/" + _id(preparation)
    deadline = time.monotonic() + 20
    for attempt in range(10 if wait else 1):
        if attempt:
            time.sleep(1)
        if time.monotonic() >= deadline:
            break
        try:
            result = client._request("GET", path)
        except _NotFound:
            continue
        if result["status"] == "Completed":
            return result
        if result["status"] == "Failed":
            break
    raise ValueError("Preparation unavailable")


def _review(client, backend: str, shots: int, qasm: str, preparation: str | None = None) -> dict[str, Any]:
    from openquantum_sdk.models import JobPreparationCreate

    organization = _organization()
    content = qasm.encode()
    if type(shots) is not int or not 1 <= shots <= 4096 or not 1 <= len(content) <= 65536:
        raise ValueError("Invalid circuit or shots")
    device = next(item for item in _catalog(client) if item["id"] == backend)
    digest = hashlib.sha256(content).hexdigest()
    name = "HORUS-" + digest[:24]
    wait = preparation is None
    if preparation is None:
        preparation = client.prepare_job(
            JobPreparationCreate(
                organization_id=organization,
                backend_class_id=backend,
                shots=shots,
                name=name,
                upload_endpoint_id=_upload(client, content),
                job_subcategory_id="oth:oth",
                input_format="qasm",
                submitted_with="sdk",
            )
        ).id
    result = _prepared(client, preparation, wait=wait)
    config_shots = result.get("configuration_data", {}).get("shots", result.get("shots"))
    direct_shots = result.get("shots", config_shots)
    if (
        result["organization_id"] != organization
        or result.get("id", preparation) != preparation
        or result["backend_class_id"] != backend
        or result["name"] != name
        or result.get("input_format", "qasm") != "qasm"
        or any(type(n) is not int or n != shots for n in (config_shots, direct_shots))
    ):
        raise ValueError("Unexpected preparation")
    return {
        "backend": backend,
        "name": device["name"],
        "type": device["type"],
        "shots": shots,
        "organization": organization,
        "plan": "private",
        "priority": "standard",
        "preparation": preparation,
        "credits": _credits(result),
        "qasmSha256": digest,
    }


def quote(backend: str, shots: int, qasm: str) -> dict[str, Any]:
    try:
        with _scheduler() as client:
            return _review(client, backend, shots, qasm)
    except Exception:  # noqa: BLE001 - SDK diagnostics may include credentials or signed URLs
        raise ValueError("Open Quantum quote unavailable") from None


def _selection(quote):
    from openquantum_sdk.enums import ExecutionPlanType, QueuePriorityType
    from openquantum_sdk.models import JobCreate

    return JobCreate(
        _id(quote["preparation"]),
        ExecutionPlanType.PRIVATE.value,
        QueuePriorityType.STANDARD.value,
        organization_id=quote["organization"],
    )


def _checked_job(response, job, quote):
    if (
        response.job_preparation_id != job.job_preparation_id
        or response.execution_plan_id != job.execution_plan_id
        or response.queue_priority_id != job.queue_priority_id
        or not isinstance(response.status, str)
        or not response.status.strip()
        or response.extra.get("organization_id", quote["organization"]) != quote["organization"]
        or response.extra.get("backend_class_id", quote["backend"]) != quote["backend"]
    ):
        raise ValueError("Invalid job")
    return _id(response.id)


def confirm_existing(quote: dict, job_id: str) -> None:
    """Positive lookup only. A missing job cannot establish that submission failed."""
    try:
        with _scheduler() as client:
            if quote["organization"] != _organization():
                raise ValueError
            response = client.get_job(_id(job_id))
            if _checked_job(response, _selection(quote), quote) != job_id:
                raise ValueError
    except Exception:  # noqa: BLE001 - never disclose provider response fields
        raise ValueError("Open Quantum job could not be matched") from None


def submit(quote: dict[str, Any], shots: int, qasm: str, *, before_dispatch: Callable[[], None]) -> str:
    """Recheck the approved preparation, commit the application's gate, attempt creation once."""
    with _scheduler() as client:
        try:
            preparation = _id(quote["preparation"])
            current = _review(client, quote["backend"], shots, qasm, preparation)
            if current != quote or type(quote["credits"]) is not int or type(quote["shots"]) is not int:
                raise ValueError("Quote changed")
            job = _selection(current)
        except Exception:  # noqa: BLE001 - SDK diagnostics may include credentials or signed URLs
            raise QuoteChanged("Open Quantum quote changed or unavailable") from None
        before_dispatch()
        try:
            return _checked_job(client.create_job(job), job, current)
        except Exception:  # noqa: BLE001 - SDK diagnostics may include credentials or signed URLs
            raise RuntimeError("Open Quantum submission outcome unknown") from None
