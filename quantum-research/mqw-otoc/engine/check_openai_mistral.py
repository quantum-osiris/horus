"""Silent preflight check for OpenAI and Mistral API keys + Antigravity LocalOpenAIAgentConfig auth."""

from __future__ import annotations

import inspect
import json
import os
import urllib.error
import urllib.request
from pathlib import Path


ENV_CANDIDATES = (
    Path("/home/osiris/src/quantum-osiris/horus/.env.local"),
    Path("/home/osiris/src/quantum-osiris/.env.local"),
    Path("/home/osiris/.env"),
)


def collect_keys(prefixes: tuple[str, ...]) -> list[tuple[str, str, str]]:
    seen: set[str] = set()
    out: list[tuple[str, str, str]] = []
    for k, v in os.environ.items():
        if any(p in k.upper() for p in prefixes) and v and v not in seen:
            seen.add(v)
            out.append(("env", k, v))
    for path in ENV_CANDIDATES:
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            val = v.strip().strip('"').strip("'")
            if any(p in k.upper() for p in prefixes) and val and val not in seen:
                seen.add(val)
                out.append((f"{path.parent.name}/{path.name}", k, val))
    return out


def probe_chat_endpoint(url: str, api_key: str, model: str) -> dict:
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": "Reply OK"}],
            "max_tokens": 12,
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "horus-otoc-preflight/1.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            txt = data["choices"][0]["message"]["content"]
            return {"status": "ACTIVE", "http": resp.status, "model": model, "reply": str(txt).strip()[:24]}
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")[:180]
        return {"status": "FAILED", "http": exc.code, "model": model, "error": err_body}
    except Exception as exc:
        return {"status": "FAILED", "model": model, "error": f"{type(exc).__name__}: {exc}"}


def main() -> int:
    # 1. Inspect how LocalOpenAIAgentConfig handles API keys in google-antigravity 0.1.24
    from google.antigravity import LocalOpenAIAgentConfig

    lo = inspect.getmodule(LocalOpenAIAgentConfig)
    assert lo is not None

    print("=== LocalOpenAIAgentConfig auth inspection ===")
    for name in dir(lo):
        if "config" in name.lower() or "strategy" in name.lower() or "key" in name.lower() or "env" in name.lower():
            obj = getattr(lo, name)
            if inspect.isclass(obj):
                print(f"  class {name}: {inspect.signature(obj)}")
    src = inspect.getsource(lo)
    for line in src.splitlines():
        if any(tok in line.lower() for tok in ("api_key", "openai_api_key", "authorization", "base_url", "env")):
            print("  |", line)

    # 2. Check OpenAI keys
    print("\n=== OpenAI key probe ===")
    openai_keys = collect_keys(("OPENAI",))
    print(f"Found {len(openai_keys)} distinct OPENAI* keys")
    for src_name, kname, val in openai_keys:
        res = probe_chat_endpoint("https://api.openai.com/v1/chat/completions", val, "gpt-4o-mini")
        print(f"  {src_name}:{kname} -> {res}")

    # 3. Check Mistral keys
    print("\n=== Mistral key probe ===")
    mistral_keys = collect_keys(("MISTRAL",))
    print(f"Found {len(mistral_keys)} distinct MISTRAL* keys")
    for src_name, kname, val in mistral_keys:
        res = probe_chat_endpoint("https://api.mistral.ai/v1/chat/completions", val, "mistral-small-latest")
        print(f"  {src_name}:{kname} -> {res}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
