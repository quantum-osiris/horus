# SPDX-License-Identifier: Apache-2.0
"""Explicit, single-message Neon chat. No tool loop, local history or automatic fallback."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
from hashlib import sha256
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from horus.inference.base import ProviderUnavailableError

# Only the approved development origin. Never derive a bearer destination from project settings.
ORIGIN = "https://br-frosty-brook-aveevjh4-api.ai.c-11.us-east-1.aws.neon.tech"
PRICING = "https://neon.com/models.json"
FAST = ("deepseek-v4-1-flash-1214-fast", "kimi-k3-1-pro-fast")
RESPONSES = {"gpt-5-3-codex", "gpt-5-5-pro"}
MILLION = 1_000_000
LOGIN = "In Termux, run horus gateway login with the development gateway credential."


class GatewayError(ProviderUnavailableError):
    """Only operator-safe messages cross the CLI or Android boundary."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise GatewayError("Gateway redirect refused.")


def _request(path: str, token: str = "", payload: dict | None = None) -> dict:
    if path == PRICING and not token and payload is None:
        url = PRICING
    elif token and path in ("/v1/models", "/v1/chat/completions", "/openai/v1/responses"):
        url = ORIGIN + path
    else:
        raise GatewayError("Unexpected gateway destination.")
    headers = {"Accept": "application/json", "Cache-Control": "no-cache", "User-Agent": "HORUS-Gateway/1"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload).encode()
    try:
        req = Request(url, data=body, headers=headers)
        with build_opener(_NoRedirect()).open(req, timeout=90 if body else 12) as response:
            raw = response.read(2_000_001)
        if len(raw) <= 2_000_000:
            data = json.loads(raw, parse_float=Decimal)
            if isinstance(data, dict):
                return data
    except HTTPError as exc:
        exc.close()
        if exc.code in (401, 403):
            raise GatewayError("Access denied. Check the development credential and model access.") from None
        if exc.code == 429:
            raise GatewayError("Neon rate or account limit reached. No retry was sent.") from None
        raise GatewayError(f"Gateway HTTP {exc.code}. No fallback was attempted.") from None
    except (OSError, HTTPException, ValueError, RecursionError):
        raise GatewayError("Gateway or price catalog unavailable. No automatic retry.") from None
    raise GatewayError("Invalid gateway response.")


def _enabled(token: str) -> set[str]:
    rows = _request("/v1/models", token).get("data")
    if not isinstance(rows, list):
        raise GatewayError("Invalid development model list.")
    return {row["id"] for row in rows if isinstance(row, dict) and row.get("enabled") is True
            and isinstance(row.get("id"), str) and re.fullmatch(r"[A-Za-z0-9._-]{1,100}", row["id"])}


def _rate(value) -> Decimal:
    if type(value) not in (Decimal, int, float):
        raise ValueError
    rate = Decimal(str(value))
    if not rate.is_finite() or not 0 <= rate <= 100_000 or rate.as_tuple().exponent < -9:
        raise ValueError
    return rate


def _model(model_id: str, row: dict) -> dict | None:
    """Rates in USD per million tokens. Use the highest tier as the reservation price."""
    from horus.tui.rendering.ansi import sanitize_terminal_output

    try:
        if row["released"] is not True or row["id"] != model_id:
            return None
        if any("text" not in row["modalities"][key] for key in ("input", "output")):
            return None
        cost = row["cost"]
        tiers = [cost, *cost.get("tiers", [])]
        if "context_over_200k" in cost:
            tiers.append(cost["context_over_200k"])
        incoming = max(_rate(t["input"]) for t in tiers)
        outgoing = max(_rate(t["output"]) for t in tiers)
        incoming = max(incoming, *[_rate(t.get(k, 0)) for t in tiers for k in ("cache_read", "cache_write")])
        name = sanitize_terminal_output(row["name"]).strip()[:80].replace("\n", " ")
        if not name:
            return None
    except (KeyError, ValueError, TypeError, AttributeError):
        return None
    free = incoming == outgoing == 0
    # Free aliases must never silently turn into paid choices, even with a positive cap.
    if (model_id in FAST) != free:
        return None
    quote = sha256(f"{model_id}:{incoming}:{outgoing}".encode()).hexdigest()[:24]
    return {"id": model_id, "name": name, "input": str(incoming), "output": str(outgoing),
            "free": free, "quote": quote}


def discover(token: str) -> list[dict]:
    ids = _enabled(token)
    catalog = _request(PRICING).get("neon")
    if not isinstance(catalog, dict) or not isinstance(catalog.get("models"), dict):
        raise GatewayError("No verified pricing available.")
    rows = [_model(key, catalog["models"].get(key)) for key in ids]
    return sorted((r for r in rows if r), key=lambda r: (
        FAST.index(r["id"]) if r["free"] else len(FAST), Decimal(r["input"]), r["id"]))


def _home() -> Path:
    # Separate from repos and HORUS_HOME, which workspace and test configuration can override.
    path = Path.home() / ".local/share/horus-gateway"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise GatewayError("Gateway directory must be private to your Termux user (mode 700).")
    return path


def _token() -> str:
    try:
        with os.fdopen(os.open(_home() / "development.key", os.O_RDONLY | os.O_NOFOLLOW), "r") as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise GatewayError("Insecure gateway credential file. Restrict it to mode 600.")
            token = f.read(4097).strip()
    except FileNotFoundError:
        raise GatewayError(LOGIN) from None
    if not re.fullmatch(r"nt_live_[A-Za-z0-9._~-]{12,4000}", token):
        raise GatewayError(LOGIN)
    return token


def login(token: str) -> None:
    if not re.fullmatch(r"nt_live_[A-Za-z0-9._~-]{12,4000}", token):
        raise GatewayError("Expected a development Neon gateway credential.")
    if not _enabled(token):
        raise GatewayError("No models enabled on the development branch.")
    root = _home()
    with tempfile.NamedTemporaryFile(mode="w", dir=root, suffix=".key", delete=False) as handle:
        handle.write(token)
    try:
        set_budget("0")
        os.replace(handle.name, root / "development.key")
    finally:
        Path(handle.name).unlink(missing_ok=True)


def logout() -> None:
    (_home() / "development.key").unlink(missing_ok=True)
    set_budget("0")


def _day() -> str:
    return datetime.now(timezone.utc).date().isoformat()


@contextmanager
def _ledger():
    # No prompts, responses or credentials. BEGIN IMMEDIATE serializes Android + CLI reservations.
    db = sqlite3.connect(_home() / "usage.sqlite3", timeout=8)
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS policy (id INTEGER PRIMARY KEY, cap INTEGER NOT NULL)")
            db.execute("INSERT OR IGNORE INTO policy VALUES (1,0)")
            db.execute("""CREATE TABLE IF NOT EXISTS calls (
                id INTEGER PRIMARY KEY, day TEXT, model TEXT, micros INTEGER, pending INTEGER,
                input_tokens INTEGER, output_tokens INTEGER)""")
            yield db
    finally:
        db.close()


def set_budget(amount: str) -> None:
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,2})?", amount):
        raise GatewayError("Enter a nonnegative daily USD limit with at most two decimal places.")
    with _ledger() as db:
        db.execute("UPDATE policy SET cap=? WHERE id=1", (int(Decimal(amount) * MILLION),))


def _totals(db, day):
    cap = db.execute("SELECT cap FROM policy WHERE id=1").fetchone()[0]
    used, pending, count, incoming, outgoing = db.execute(
        """SELECT coalesce(sum(micros),0), coalesce(sum(pending),0), count(*),
           coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0) FROM calls WHERE day=?""",
        (day,)).fetchone()
    return {"cap": cap, "used": used, "pending": pending, "calls": count,
            "inputTokens": incoming, "outputTokens": outgoing, "day": day}


def status(*, models=False) -> dict:
    with _ledger() as db:
        result = _totals(db, _day())
    result["connected"] = (_home() / "development.key").is_file()
    if models:
        result["models"] = discover(_token())
    return result


def _cost(model, incoming, outgoing):
    return int((Decimal(model["input"]) * incoming + Decimal(model["output"]) * outgoing)
               .to_integral_value(rounding=ROUND_CEILING))


def _reserve(model, text, limit, token):
    # Conservative UTF-8 byte bound plus message framing. Round up each request to microdollars.
    reserve = _cost(model, len(text.encode()) + 512, limit)
    with _ledger() as db:
        if token != _token():
            raise GatewayError("Gateway login changed. Select the model again.")
        day = _day()
        totals = _totals(db, day)
        if not model["free"] and (totals["cap"] <= 0 or totals["used"] + reserve > totals["cap"]):
            raise GatewayError("Paid chat disabled or insufficient daily limit. Choose a verified free model.")
        return db.execute("INSERT INTO calls(day,model,micros,pending) VALUES (?,?,?,1)",
                          (day, model["id"], reserve)).lastrowid


def _finish(call, model, data, responses):
    usage = data.get("usage")
    keys = ("input_tokens", "output_tokens") if responses else ("prompt_tokens", "completion_tokens")
    if not isinstance(usage, dict) or not all(type(usage.get(k)) is int and 0 <= usage[k] <= 10_000_000 for k in keys):
        raise GatewayError("Missing token counts. Reservation retained until UTC rollover.")
    incoming, outgoing = (usage[k] for k in keys)
    cost = _cost(model, incoming, outgoing)
    with _ledger() as db:
        db.execute("UPDATE calls SET micros=?,pending=0,input_tokens=?,output_tokens=? WHERE id=?",
                   (cost, incoming, outgoing, call))
    return cost


def ask(text: str, model_id: str = "free", *, quote: str | None = None, limit: int = 1200) -> dict:
    from horus.tui.rendering.ansi import sanitize_terminal_output

    if not isinstance(text, str) or not text.strip() or len(text.encode()) > 24_000:
        raise GatewayError("Send one nonempty message up to 24 KB.")
    if sanitize_terminal_output(text, tab_width=0) != text or "nt_live_" in text:
        raise GatewayError("Remove credentials or control characters before sending.")
    if type(limit) is not int or not 1 <= limit <= 4096:
        raise GatewayError("Output token limit must be between 1 and 4096.")
    token = _token()
    models = discover(token)
    model = next((m for m in models if (m["free"] if model_id == "free" else m["id"] == model_id)), None)
    if not model:
        raise GatewayError("No matching enabled model at verified prices. Refresh the model list.")
    if not model["free"] and quote != model["quote"]:
        raise GatewayError("Review current paid rates and reselect the model.")
    call = _reserve(model, text, limit, token)
    responses = model["id"] in RESPONSES
    if responses:
        data = _request("/openai/v1/responses", token,
                        {"model": model["id"], "input": text, "max_output_tokens": limit, "store": False})
    else:
        data = _request("/v1/chat/completions", token, {
            "model": model["id"], "messages": [{"role": "user", "content": text}],
            "max_tokens": limit, "stream": False,
        })
    if data.get("model") != model["id"]:
        raise GatewayError("Unexpected gateway model. Reservation retained.")
    cost = _finish(call, model, data, responses)
    try:
        if responses:
            answer = "\n".join(part["text"] for item in data["output"] if item["type"] == "message"
                               for part in item["content"] if part["type"] == "output_text")
        else:
            answer = data["choices"][0]["message"]["content"]
        if not isinstance(answer, str):
            raise TypeError
        answer = sanitize_terminal_output(answer).strip()
        if not answer or len(answer.encode()) > 48_000:
            raise ValueError
    except (KeyError, IndexError, TypeError, ValueError):
        raise GatewayError("Missing or oversized gateway text answer.") from None
    return {"text": answer, "provider": "neon", "model": model["id"], "micros": cost,
            "capability_class": "unverified", "is_fixture": False, "hosted": True, **status()}
