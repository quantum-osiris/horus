# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Offline reviews and an opt-in, metadata-only Open Quantum check. Never submit a job."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from pathlib import Path
from typing import Any

from horus.engine.bridge_receipts import jcs_dumps

LIMIT = 4096
_TARGETS = {
    "ibm_quantum": ("IBM Quantum", ["ibm_fez", "ibm_marrakesh", "ibm_torino"]),
    "bluequbit": ("BlueQubit", ["cpu"]),
    "open_quantum": ("Open Quantum", []),
}
_FIELDS = {"provider", "target", "sourceSha256", "qasmSha256", "shots"}
_UUID = re.compile(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}")


def _sdk_credentials() -> tuple[str, str] | None:
    client_id = os.getenv("OPENQUANTUM_CLIENT_ID")
    secret = os.getenv("OPENQUANTUM_CLIENT_SECRET")
    if client_id is None and secret is None:
        raw = os.getenv("OPENQUANTUM_SDK_KEY_JSON", "")
        try:
            if not raw or len(raw.encode()) > 8192:
                return None
            key = json.loads(raw, object_pairs_hook=_unique)
            if (not isinstance(key, dict)
                    or not {"client_id", "client_secret"} <= set(key) <= {
                        "client_id", "client_secret", "created_at", "warning"}
                    or not all(isinstance(v, str) for v in key.values())):
                return None
            client_id, secret = key["client_id"], key["client_secret"]
        except (ValueError, RecursionError):
            return None
    if (isinstance(client_id, str) and client_id.startswith("s_")
            and (_UUID.fullmatch(client_id[2:]) or re.fullmatch("s_[a-f0-9]{32}", client_id))
            and isinstance(secret, str) and re.fullmatch("[!-~]{8,4096}", secret)):
        return client_id, secret
    return None


def inventory() -> dict[str, Any]:
    """Report only process-local configuration. Catalog names do not imply entitlement."""
    status = {
        "ibm_quantum": "present" if (os.getenv("IBM_QUANTUM_TOKEN", "").strip()
                                     and os.getenv("IBM_QUANTUM_CRN", "").strip()) else "missing",
        "bluequbit": "present" if os.getenv("BLUEQUBIT_API_TOKEN", "").strip() else "missing",
        "open_quantum": "present" if _sdk_credentials() else "missing",
    }
    return {
        "schema": "horus.backends/1", "scope": {"kind": "local"}, "role": "operator",
        "executionEnabled": False, "hardware": False, "connectionChecked": False,
        "providers": [
            {"id": key, "name": name, "targets": list(targets), "status": status[key],
             "credentialScope": "operator"}
            for key, (name, targets) in _TARGETS.items()
        ],
    }


def _open_quantum() -> dict[str, Any]:
    """Use the explicit SDK credentials, bypassing saved accounts and endpoint overrides."""
    keys = _sdk_credentials()
    if not keys or os.getenv("HORUS_BACKEND_CHECKS") != "1":
        raise ValueError("Check disabled")
    import requests
    from openquantum_sdk.auth import ClientCredentials, ClientCredentialsAuth
    from openquantum_sdk.clients import ManagementClient

    class CatalogSession(requests.Session):
        def request(self, method: str, url: str, **kwargs: Any) -> requests.Response:
            auth = (method, url) == ("POST", "https://id.openquantum.com/realms/platform/protocol/openid-connect/token")
            if not auth and (method, url) != ("GET", "https://management.openquantum.com/v1/backends/classes"):
                raise ValueError("Unsupported SDK operation")
            kwargs.update(allow_redirects=False, timeout=8, stream=True)
            limit = (32 if auth else 512) * 1024
            with super().request(method, url, **kwargs) as response:
                if response.status_code != 200:
                    raise ValueError("Provider unavailable")
                payload = bytearray()
                for chunk in response.iter_content(8192):
                    if len(payload) + len(chunk) > limit:
                        raise ValueError("Response too large")
                    payload.extend(chunk)
                # Keep the bounded body available for the SDK's Response.json() call.
                response._content = bytes(payload)
            body = json.loads(response.content, object_pairs_hook=_unique)
            if not isinstance(body, dict):
                raise ValueError("Invalid SDK response")
            if auth:
                token = body.get("access_token")
                expires = body.get("expires_in", 300)
                if (not isinstance(token, str) or not re.fullmatch("[!-~]{8,16384}", token)
                        or str(body.get("token_type", "bearer")).lower() != "bearer"
                        or type(expires) is not int or expires <= 0):
                    raise ValueError("Authentication failed")
            elif not isinstance(body.get("backend_classes"), list) or len(body["backend_classes"]) > 20:
                raise ValueError("Invalid catalog")
            return response

    with CatalogSession() as session:
        session.trust_env = False
        session.headers["Accept-Encoding"] = "identity"
        auth = ClientCredentialsAuth(creds=ClientCredentials(client_id=keys[0], client_secret=keys[1]), session=session)
        client = ManagementClient(auth=auth)
        client.session.close()
        client.session = session
        page = client.list_backend_classes(limit=20)
    counts = {"qpu": 0, "simulator": 0, "other": 0, "onlineAndAccepting": 0}
    for device in page.backend_classes:
        if not isinstance(device.type, str) or not device.type.strip():
            raise ValueError("Invalid class")
        kind = device.type.lower()
        counts[kind if kind in ("qpu", "simulator") else "other"] += 1
        if str(device.status).lower() == "online" and device.accepting_jobs is True:
            counts["onlineAndAccepting"] += 1
    return {"provider": "open_quantum", "connectionChecked": True, "hardware": False,
            "executionEnabled": False, "pageLimit": 20, "counts": counts}


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate key")
    return obj


def decode(raw: bytes) -> dict[str, Any]:
    if len(raw) > LIMIT:
        raise ValueError("Review exceeds 4096 bytes")
    value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    if not isinstance(value, dict):
        raise ValueError("Expected a review object")
    return value


def _review(draft: dict[str, Any], scope: dict[str, str]) -> dict[str, Any]:
    if set(draft) != _FIELDS:
        raise ValueError("Unexpected review fields")
    provider = draft["provider"]
    if (not isinstance(provider, str) or provider not in _TARGETS
            or draft["target"] not in _TARGETS[provider][1]):
        raise ValueError("Unsupported review target")
    if type(draft["shots"]) is not int or not 1 <= draft["shots"] <= 4096:
        raise ValueError("Invalid shot count")
    for key in ("sourceSha256", "qasmSha256"):
        if not isinstance(draft[key], str) or not re.fullmatch("[a-f0-9]{64}", draft[key]):
            raise ValueError("Invalid digest")
    review = {**draft, "schema": "horus.backend-review/1", "scope": scope, "stage": "REVIEW_ONLY",
              "executionEnabled": False, "submitted": False, "hardware": False}
    return {**review, "reviewSha256": hashlib.sha256(jcs_dumps(review)).hexdigest()}


def local_review(draft: dict[str, Any]) -> dict[str, Any]:
    return _review(draft, {"kind": "local"})


def inspect_review(raw: bytes) -> dict[str, Any]:
    """Check record integrity only. The file cannot grant permissions or attest identity."""
    obj = decode(raw)
    scope = obj.get("scope")
    if scope != {"kind": "local"}:
        ids = {"owner", "orgId", "workspaceId"}
        if (not isinstance(scope, dict) or set(scope) != ids | {"kind"} or scope["kind"] != "workspace"
                or any(not isinstance(scope[k], str) or not _UUID.fullmatch(scope[k]) for k in ids)):
            raise ValueError("Invalid review scope")
    expected = _review({k: obj.get(k) for k in _FIELDS}, scope)
    if jcs_dumps(expected) != jcs_dumps(obj):
        raise ValueError("Review digest or fields do not match")
    return expected


def _run(args: argparse.Namespace) -> int:
    if args.check:
        try:
            result = _open_quantum()
        except ImportError:
            print("horus backends: install the openquantum extra", file=sys.stderr)
            return 1
        except Exception:
            # SDK errors can include account details. Never expose the response or a traceback.
            print("horus backends: check unavailable. Verify SDK credentials and HORUS_BACKEND_CHECKS.", file=sys.stderr)
            return 1
        print(json.dumps(result, sort_keys=True))
        return 0
    try:
        if args.inspect:
            with args.inspect.open("rb") as stream:
                result = inspect_review(stream.read(LIMIT + 1))
        else:
            result = inventory()
        print(json.dumps(result, sort_keys=True))
        return 0
    except (ValueError, OSError, RecursionError):
        print("horus backends: could not verify the review file", file=sys.stderr)
        return 1


def register_cli(subparsers: Any) -> None:
    parser = subparsers.add_parser("backends", help="List local provider settings or explicitly check metadata")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--inspect", type=Path, help="Check a HORUS review file's structure and digest offline")
    group.add_argument("--check", choices=["open_quantum"], help="Authenticate and read the SDK catalog only")
    parser.set_defaults(func=_run)
