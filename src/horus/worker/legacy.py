#!/usr/bin/env python3
"""
OSIRIS Dual-Substrate Loopback CLI Worker (`127.0.0.1:8790`)
============================================================
Serves governed, server-authenticated CLI & local GPU LLM requests initiated from
Node Alpha (`org.osiris.android` OSIRIS Broker / NEXUS IME) over ADB reverse
tunnel `127.0.0.1:8790 -> 127.0.0.1:8790`.

Invariants:
- Binds strictly to `127.0.0.1` (refuses non-loopback hosts fail-closed, I4).
- Implements B10 Ed25519 worker identity & challenge-response (`/healthz?challenge=<hex>`)
  and Ed25519-signed RFC 8785 JCS response receipts (`OSIRIS-BETA-RECEIPT-V1`).
- Never labels client-supplied HMAC keys as `"ATTESTED"` (NEXUS Invariant 5).
- Supports preset-aware Grounded Enhance (`outreach_exec`, `grounded_sys024`, `concise`,
  `code_qasm_dna`) — preserving human prose on outreach/prose presets while dropping
  refuted `SYS-024` constants and unbacked quantum-advantage claims into `dropped_claims`.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import pathlib
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, List, Optional, Tuple

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

try:
    import rfc8785 as _rfc8785
except ImportError:  # pragma: no cover - stdlib JCS fallback
    _rfc8785 = None

try:  # Node Alpha relay helpers; optional (osiris-cli is read-only, imported if on PYTHONPATH)
    from osiris_cli import edge_ipc_client  # type: ignore
except Exception:  # pragma: no cover - depends on the host
    from horus.worker import _alpha_stub as edge_ipc_client  # type: ignore

from horus.worker import enhance_context
from horus.worker.clients import ClientKeyStore

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost"})
DEFAULT_PORT = 8790
DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
HEALTH_SIGNING_DOMAIN = "OSIRIS-BETA-HEALTH-V1"
RECEIPT_SIGNING_DOMAIN = "OSIRIS-BETA-RECEIPT-V1"
CLIENT_REQ_SIGNING_DOMAIN = "OSIRIS-BETA-CLIENT-REQ-V1"
CLIENT_REPLAY_WINDOW_S = 300
CLIENT_PUBKEY_HEADER = "X-OSIRIS-Client-Pubkey-Ed25519"
CHALLENGE_HEX_RE = re.compile(r"^[0-9a-fA-F]{16,128}$")
NONCE_RE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")

REFUTED_LITERALS = (
    "51.843",
    "46.979",
    "46.98 μs",
    "46.98 us",
    "2.176435e-8",
    "0.97871",
    "0.7734",
    "chi_pc",
)

UNGROUNDED_CLAIM_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\btheta[_\s-]*lock\s*[:=]\s*51\.843\b", re.IGNORECASE), "Refuted constant theta_lock=51.843 (SYS-024)"),
    (re.compile(r"\b51\.843\s*(?:deg|°)?\b", re.IGNORECASE), "Refuted phase-lock angle 51.843 (SYS-024)"),
    (re.compile(r"\bf[_\s-]*max\s*[:=]\s*0\.97871\b", re.IGNORECASE), "Refuted fidelity ceiling F_max=0.97871 (SYS-024)"),
    (re.compile(r"\b0\.97871\b"), "Refuted fidelity ceiling 0.97871 (SYS-024)"),
    (re.compile(r"(?:\bphi\b|Φ)\s*[:=]\s*0\.7734\b", re.IGNORECASE), "Refuted CCCE metric Phi=0.7734 (SYS-024)"),
    (re.compile(r"\b0\.7734\b"), "Refuted CCCE constant 0.7734 (SYS-024)"),
    (re.compile(r"(?:\btau[_\s-]*0\b|τ₀)\s*(?:[:=≈~])\s*46(?:\.9\d*)?\s*(?:us|μs|microseconds)\b", re.IGNORECASE), "Refuted coherence constant tau_0=46us (SYS-024)"),
    (re.compile(r"\b46\.9(?:79|8)\s*(?:us|μs)?\b", re.IGNORECASE), "Refuted coherence constant 46.98us (SYS-024)"),
    (re.compile(r"\bchi[_\s-]*pc\b", re.IGNORECASE), "Refuted phase-conjugate coupling chi_pc (SYS-024)"),
    (re.compile(r"\b2\.176435e-8\b", re.IGNORECASE), "Unverified constant lambda_phi=2.176435e-8 (SYS-024)"),
    (re.compile(r"\bquantum\s+(?:advantage|supremacy)\b", re.IGNORECASE), "Unsupported quantum advantage/supremacy claim outside grounding corpus"),
    (re.compile(r"\bexponential\s+quantum\s+speedup\b", re.IGNORECASE), "Unverified exponential speedup claim"),
    (re.compile(r"\bhardware[_\s-]*attested\b.*\b(?:simulator|statevector|offline)\b", re.IGNORECASE), "Simulator output cannot claim HARDWARE_ATTESTED (SYS-024)"),
)

ENHANCE_PRESET_PROMPTS: Dict[str, str] = {
    "outreach_exec": (
        "Rewrite the user's draft as clear, natural, credible executive outreach or status prose. "
        "Keep a warm, human professional voice — NEVER turn prose into a code snippet or engineering prompt. "
        "Preserve verified facts, run IDs, shot counts, and SHA-256 prefixes; never add quantum-advantage "
        "claims, refuted constants, or unverified metrics. Output ONLY the rewritten prose with no trailing newline."
    ),
    "grounded_sys024": (
        "Polish the user's text for clarity and accuracy while keeping its original format (prose stays prose; "
        "technical notes stay technical). Strip any unbacked quantum-advantage claims or refuted constants, "
        "preserve literal identifiers such as dna::}{::lang, and output ONLY the refined text with no trailing newline."
    ),
    "concise": (
        "Tighten and shorten the user's text while keeping its exact factual meaning, caveats, run IDs, and "
        "literal identifiers. Keep prose as natural prose. Output ONLY the shortened text with no trailing newline."
    ),
    # A request about the reference material, such as the keyboard's "Analyze repo". The other presets
    # rewrite the text they are given; this one answers it.
    "reference_task": (
        "Carry out the user's request using only the reference material in the message. Say plainly when it does "
        "not hold enough to answer. Never claim that anything was run, tested or verified, and never add facts, "
        "files, results or metrics that are not in it. Output ONLY the answer, in plain text."
    ),
    "code_qasm_dna": (
        "Refine the user's code, OpenQASM 3, or dna::}{::lang snippet for syntactic precision and clarity. "
        "Preserve literal identifiers (dna::}{::lang), use only valid gates/syntax, include no stubs or placeholders, "
        "and output ONLY the code or technical prompt with no surrounding markdown fences unless already present."
    ),
}


def resolve_osiris_home(explicit_home: Optional[pathlib.Path] = None) -> pathlib.Path:
    if explicit_home is not None:
        return explicit_home
    env_home = os.environ.get("OSIRIS_HOME", "").strip()
    if env_home:
        return pathlib.Path(env_home).expanduser()
    return pathlib.Path.home() / ".osiris"


def resolve_default_workspace_root() -> pathlib.Path:
    env_ws = os.environ.get("OSIRIS_WORKSPACE_ROOT", "").strip()
    if env_ws:
        return pathlib.Path(env_ws).expanduser()
    return pathlib.Path.home() / "src" / "quantum-osiris"


def assert_loopback_host(host: str) -> str:
    cleaned = host.strip()
    if cleaned not in LOOPBACK_HOSTS:
        raise ValueError(f"SYS-025 violation: refusing non-loopback bind host '{cleaned}'")
    return cleaned


def contains_refuted_claim(text: str) -> Optional[str]:
    lowered = text.lower()
    for token in REFUTED_LITERALS:
        if token.lower() in lowered:
            return token
    return None


def scrub_ungrounded_claims(text: str) -> Tuple[str, List[str]]:
    """
    Splits text into sentences/lines, drops any segment matching SYS-024 refuted
    constants or unbacked quantum-advantage wording, and returns `(clean_text, dropped_claims)`.
    """
    stripped = text.strip()
    if not stripped:
        return "", []
    # Odd entries are the separators, kept so paragraphs, list items and code keep their lines.
    pieces = re.split(r"(\n+|(?<=[.!?])[ \t]+)", stripped)
    kept: List[str] = []
    dropped: List[str] = []
    for i in range(0, len(pieces), 2):
        seg, sep = pieces[i].strip(), (pieces[i + 1] if i + 1 < len(pieces) else "")
        if not seg:
            continue
        reasons: List[str] = []
        for pattern, reason in UNGROUNDED_CLAIM_PATTERNS:
            if pattern.search(seg) and reason not in reasons:
                reasons.append(reason)
        if reasons:
            dropped.append(f"{seg} [{'; '.join(reasons)}]")
        else:
            kept.append(pieces[i].rstrip() + sep)
    return "".join(kept).strip(), dropped


class CanonicalizationUnavailable(RuntimeError):
    """RFC 8785 canonicalization is unavailable; receipts cannot be produced."""


def rfc8785_available() -> bool:
    return _rfc8785 is not None


def jcs_canonical_bytes(payload: Dict[str, Any]) -> bytes:
    if _rfc8785 is not None:
        return bytes(_rfc8785.dumps(payload))
    # No fallback: sorted json.dumps orders keys by code point, RFC 8785 by UTF-16 units,
    # so a substitute could emit different bytes and break receipt verification.
    raise CanonicalizationUnavailable("rfc8785 is not installed; refusing to canonicalize")


def compute_jcs_receipt_sha256(receipt_body: Dict[str, Any]) -> str:
    return hashlib.sha256(jcs_canonical_bytes(receipt_body)).hexdigest()


class WorkerEd25519Identity:
    """
    Persistent B10 Ed25519 host identity for `mobile_cli_worker` (`127.0.0.1:8790`).
    Stored under `${OSIRIS_HOME:-~/.osiris}/keys/mobile_worker_ed25519.seed` (`0600`).
    """

    KEY_STORAGE_TIER = "OSIRIS_HOME_SOFTWARE_ED25519"
    HARDWARE_BACKED = False

    def __init__(self, private_key: Ed25519PrivateKey) -> None:
        self._private_key = private_key
        raw_pub = private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
        self.public_key_bytes: bytes = raw_pub
        self.public_key_b64: str = base64.b64encode(raw_pub).decode("ascii")
        self.fingerprint_sha256: str = hashlib.sha256(raw_pub).hexdigest()

    @classmethod
    def load_or_create(cls, keys_dir: Optional[pathlib.Path] = None) -> "WorkerEd25519Identity":
        target_dir = keys_dir if keys_dir is not None else (resolve_osiris_home() / "keys")
        target_dir.mkdir(parents=True, exist_ok=True)
        seed_path = target_dir / "mobile_worker_ed25519.seed"
        pub_path = target_dir / "mobile_worker_ed25519.pub"

        if seed_path.exists():
            seed = seed_path.read_bytes()
            if len(seed) != 32:
                raise ValueError(
                    f"Malformed B10 worker Ed25519 seed at {seed_path} ({len(seed)} bytes != 32); refusing to overwrite"
                )
            priv = Ed25519PrivateKey.from_private_bytes(seed)
        else:
            priv = Ed25519PrivateKey.generate()
            raw_seed = priv.private_bytes(
                encoding=serialization.Encoding.Raw,
                format=serialization.PrivateFormat.Raw,
                encryption_algorithm=serialization.NoEncryption(),
            )
            tmp_seed = target_dir / f".mobile_worker_ed25519.seed.{os.getpid()}.tmp"
            fd = os.open(str(tmp_seed), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            try:
                os.write(fd, raw_seed)
            finally:
                os.close(fd)
            os.replace(str(tmp_seed), str(seed_path))

        ident = cls(priv)
        if not pub_path.exists():
            pub_path.write_text(ident.public_key_b64 + "\n", encoding="utf-8")
        return ident

    def sign_domain_jcs(self, domain: str, body: Dict[str, Any]) -> str:
        preimage = domain.encode("utf-8") + b"." + jcs_canonical_bytes(body)
        sig = self._private_key.sign(preimage)
        return base64.b64encode(sig).decode("ascii")


def verify_worker_domain_jcs_signature(
    public_key_b64: str,
    domain: str,
    body: Dict[str, Any],
    signature_b64: str,
) -> bool:
    try:
        raw_pub = base64.b64decode(public_key_b64.strip(), validate=True)
        raw_sig = base64.b64decode(signature_b64.strip(), validate=True)
        if len(raw_pub) != 32 or len(raw_sig) != 64:
            return False
        pub = Ed25519PublicKey.from_public_bytes(raw_pub)
        preimage = domain.encode("utf-8") + b"." + jcs_canonical_bytes(body)
        pub.verify(raw_sig, preimage)
        return True
    except (ValueError, InvalidSignature):
        return False


def compute_runtime_ack_signature(
    hmac_key: bytes,
    execution_id: str,
    task_id: str,
    intent_digest_sha256: str,
    runtime_node_id: str,
    transport: str,
    ack_timestamp_ms: int,
) -> str:
    preimage = (
        f"{execution_id}|{task_id}|{intent_digest_sha256}|"
        f"{runtime_node_id}|{transport}|{ack_timestamp_ms}"
    ).encode("utf-8")
    return hmac.new(hmac_key, preimage, hashlib.sha256).hexdigest()


def probe_local_ollama(ollama_url: str = DEFAULT_OLLAMA_URL, timeout: float = 2.0) -> Dict[str, Any]:
    url = f"{ollama_url.rstrip('/')}/api/tags"
    try:
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                data = json.loads(resp.read().decode("utf-8"))
                models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                return {"online": True, "models": models}
    except Exception as exc:
        if edge_ipc_client._can_use_wsl_curl_bridge(url):
            try:
                code, body = edge_ipc_client._wsl_curl_request("GET", url, timeout=timeout)
                if code == 200:
                    data = json.loads(body)
                    models = [m.get("name", "") for m in data.get("models", []) if m.get("name")]
                    return {"online": True, "models": models}
            except Exception:
                pass
        return {"online": False, "models": [], "error": str(exc)}
    return {"online": False, "models": []}


RESIDENT_ENHANCE_CANDIDATES = (
    "qwen2.5-coder:7b",
    "qwen25c-7b-16k:latest",
    "agy-qwen2.5-coder-7b:16k",
    "qwen3:8b",
    "gemma3:4b",
    "llama3.1:8b",
)


def select_default_worker_model(
    ollama_url: str = DEFAULT_OLLAMA_URL,
    *,
    default_model: str = "qwen2.5-coder:7b",
    timeout: float = 1.2,
) -> str:
    """Prefer an already-resident compatible local Ollama model when the client did not pin one."""
    from osiris_cli.providers.ollama_compat import is_loopback_endpoint

    if not is_loopback_endpoint(ollama_url):
        return default_model
    ps_url = f"{ollama_url.rstrip('/')}/api/ps"
    try:
        req = urllib.request.Request(ps_url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return default_model
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return default_model
    resident = [
        str(m.get("name") or m.get("model") or "").strip()
        for m in (data.get("models") or [])
        if isinstance(m, dict)
    ]
    resident_set = {m for m in resident if m and "embed" not in m.lower()}
    if default_model in resident_set:
        return default_model
    for cand in RESIDENT_ENHANCE_CANDIDATES:
        if cand in resident_set:
            return cand
    return default_model


def call_local_ollama(
    prompt: str,
    *,
    system_prompt: str,
    model: str = "qwen2.5-coder:7b",
    ollama_url: str = DEFAULT_OLLAMA_URL,
    timeout: float = 90.0,
    max_tokens: int = 512,
    num_ctx: int = 4096,
) -> Tuple[bool, str, str]:
    from osiris_cli.orchestration import model_router
    from osiris_cli.providers.ollama_compat import is_loopback_endpoint

    if not is_loopback_endpoint(ollama_url):
        return (
            False,
            f"EGRESS_DENIED: non-loopback Ollama endpoint {ollama_url!r} refused",
            model,
        )
    try:
        installed_map = model_router.ollama_installed(host=ollama_url, timeout=3.0)
    except Exception as exc:
        return False, f"DAEMON_UNAVAILABLE: Ollama unreachable at {ollama_url}: {exc}", model
    if model not in installed_map:
        avail = ", ".join(sorted(k for k in installed_map if k)) or "none"
        return (
            False,
            f"MODEL_NOT_INSTALLED: {model!r} is not installed in Ollama (installed: {avail}); "
            "no other model was substituted",
            model,
        )

    def _dispatch_once(timeout_budget: float) -> Dict[str, Any]:
        return model_router.admitted_ollama_chat(
            model=model,
            digest=installed_map.get(model),
            endpoint=ollama_url,
            system=system_prompt,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=max_tokens,
            temperature=0.2,
            timeout_s=float(timeout_budget),
            num_ctx=num_ctx,
            think=False,
            task_family="code",
        )

    first_err: Optional[str] = None
    out: Optional[Dict[str, Any]] = None
    try:
        out = _dispatch_once(float(timeout))
        if not out.get("ok"):
            first_err = str(out.get("error") or "admission denied")
    except Exception as exc:
        first_err = str(exc)

    if first_err is not None:
        # Recover cleanly from GPU VRAM contention / cold-load timeout by evicting contending resident models once.
        try:
            model_router.ensure_single_model_residency(model, host=ollama_url, timeout=4.0)
            out = _dispatch_once(max(float(timeout), 90.0))
            if out.get("ok"):
                first_err = None
            else:
                first_err = str(out.get("error") or first_err)
        except Exception as retry_exc:
            first_err = f"{first_err}; retry after residency eviction failed: {retry_exc}"

    if first_err is not None or not out:
        return False, f"Ollama generation failed: {first_err or 'admission denied'}", model
    text = str((out.get("result") or {}).get("content") or "").strip()
    return True, text, model


def summarize_workspace_git(workspace_root: pathlib.Path) -> str:
    repos = ("osiris-android", "osiris-edge-bridge", "osiris-cli", "osiris-governance", "quantum-ide")
    lines: List[str] = []
    for name in repos:
        repo_dir = workspace_root / name
        if not (repo_dir / ".git").exists():
            continue
        proc = subprocess.run(
            ["git", "-C", str(repo_dir), "status", "-sb"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        status_lines = [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()]
        branch = status_lines[0].removeprefix("## ") if status_lines else "unknown"
        dirty_count = max(0, len(status_lines) - 1)
        lines.append(f"{name}: {branch} (modified={dirty_count})")
    return "\n".join(lines) if lines else "No canonical repositories located."


def resolve_enhance_system_prompt(preset: str, instruction: str = "") -> str:
    normalized = (preset or "grounded_sys024").strip().lower()
    if normalized == "concise_technical":
        normalized = "concise"
    base = ENHANCE_PRESET_PROMPTS.get(normalized, ENHANCE_PRESET_PROMPTS["grounded_sys024"])
    clean_instr = instruction.strip()
    if clean_instr:
        return f"{base} Additional user direction: {clean_instr}"
    return base


def execute_grounded_enhance(
    draft_text: str,
    *,
    preset: str = "grounded_sys024",
    instruction: str = "",
    preferred_model: str = "qwen2.5-coder:7b",
    ollama_url: str = DEFAULT_OLLAMA_URL,
    ollama_caller: Optional[Callable[..., Tuple[bool, str, str]]] = None,
    context: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    caller = ollama_caller or call_local_ollama
    pre_clean_draft, input_dropped = scrub_ungrounded_claims(draft_text)
    effective_input = pre_clean_draft if pre_clean_draft else instruction.strip()
    if not effective_input:
        return {
            "ok": False,
            "error": "ALL_CLAIMS_DROPPED_OR_EMPTY_DRAFT",
            "output_text": "",
            "dropped_claims": input_dropped,
            "model_used": "sys024-grounding-filter",
        }

    sys_prompt = resolve_enhance_system_prompt(preset=preset, instruction=instruction)
    reference, context_used = enhance_context.reference_block(
        context or [], scrub=lambda t: scrub_ungrounded_claims(t)[0]
    )
    budget: Dict[str, int] = {}
    if context_used:
        sys_prompt = f"{sys_prompt} {enhance_context.SYSTEM_RULE}"
        effective_input = f"{reference}\n\n{enhance_context.DRAFT_HEADING}\n{effective_input}"
        budget = {"max_tokens": 1024, "num_ctx": 8192}
    ok, reply, used = caller(
        effective_input,
        system_prompt=sys_prompt,
        model=preferred_model,
        ollama_url=ollama_url,
        **budget,
    )
    if not ok:
        return {
            "ok": False,
            "error": "OLLAMA_ENHANCE_FAILED",
            "output_text": reply.rstrip("\r\n"),
            "dropped_claims": input_dropped,
            "model_used": used,
        }

    post_clean, output_dropped = scrub_ungrounded_claims(reply)
    combined_dropped = list(input_dropped)
    for item in output_dropped:
        if item not in combined_dropped:
            combined_dropped.append(item)

    if not post_clean:
        return {
            "ok": False,
            "error": "SYS_024_OUTPUT_EMPTY_AFTER_GROUNDING",
            "output_text": "",
            "dropped_claims": combined_dropped,
            "model_used": used,
        }

    return {
        "ok": True,
        "output_text": post_clean,
        "dropped_claims": combined_dropped,
        "preset_applied": (preset or "grounded_sys024").strip().lower(),
        "model_used": used,
        "context_items_used": context_used,
    }


def execute_governed_cli_command(
    raw_command: str,
    *,
    preset: str = "grounded_sys024",
    instruction: str = "",
    preferred_model: str = "qwen2.5-coder:7b",
    workspace_root: Optional[pathlib.Path] = None,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    ollama_caller: Optional[Callable[..., Tuple[bool, str, str]]] = None,
    client_authenticated: bool = False,
    authenticated_client_id: Optional[str] = None,
    context: Optional[List[Dict[str, str]]] = None,
) -> Dict[str, Any]:
    ws_root = workspace_root if workspace_root is not None else resolve_default_workspace_root()
    text = raw_command.strip()
    if not text:
        return {
            "ok": False,
            "error": "EMPTY_COMMAND",
            "output_text": "No command or prompt provided.",
            "dropped_claims": [],
            "model_used": "deterministic-kernel",
        }

    lower = text.lower()
    if lower.startswith("/enhance"):
        draft = text[len("/enhance") :].strip()
        return execute_grounded_enhance(
            draft,
            preset=preset,
            instruction=instruction,
            preferred_model=preferred_model,
            ollama_url=ollama_url,
            ollama_caller=ollama_caller,
            context=context,
        )

    bad_claim = contains_refuted_claim(text)
    if bad_claim:
        return {
            "ok": False,
            "error": f"SYS_024_REFUTED_CONSTANT:{bad_claim}",
            "output_text": f"Blocked by SYS-024 Claims Firewall (refuted constant '{bad_claim}').",
            "dropped_claims": [],
            "model_used": "sys024-firewall",
        }

    caller = ollama_caller or call_local_ollama

    if lower == "/status" or lower.startswith("/status "):
        ol = probe_local_ollama(ollama_url=ollama_url)
        alpha = edge_ipc_client.node_alpha_status(timeout=1.8)
        models_str = ", ".join(ol.get("models", [])[:4]) or "none"
        out = (
            f"OSIRIS Dual-Substrate Status\n"
            f"• Node Beta (WSL2 RTX 5070 Ti): ONLINE | Ollama={ol.get('online')} [{models_str}]\n"
            f"• {edge_ipc_client.node_alpha_line(alpha)}"
        )
        return {"ok": True, "output_text": out, "dropped_claims": [], "model_used": "deterministic-status"}

    if lower == "/ledger" or lower.startswith("/ledger "):
        ready = edge_ipc_client.check_ledger_readiness(timeout=2.5)
        det = ready.get("details", {})
        out = (
            f"OSIRIS Ledger Verification\n"
            f"• Alpha Edge Ledger: {ready.get('status')} | valid={ready.get('chain_valid')} "
            f"| rows={det.get('rows', 0)} | head={str(det.get('head_hash', 'n/a'))[:16]}"
        )
        return {"ok": True, "output_text": out, "dropped_claims": [], "model_used": "deterministic-ledger"}

    if lower in ("/diff", "/repo") or lower.startswith(("/diff ", "/repo ")):
        out = "OSIRIS Workspace Status:\n" + summarize_workspace_git(ws_root)
        return {"ok": True, "output_text": out, "dropped_claims": [], "model_used": "deterministic-git"}

    if lower == "/sync" or lower.startswith("/sync "):
        pinned = edge_ipc_client.load_pinned_node_identity()
        fp = (pinned or {}).get("fingerprint_sha256", "unpinned")[:16]
        wifi_state = resolve_osiris_home() / "state" / "adb_wifi_target"
        tls_ep = wifi_state.read_text(encoding="utf-8").strip() if wifi_state.exists() else "usb-primary"
        out = f"osiris.sync.v1 Ready • Alpha key={fp} • transport={tls_ep}"
        return {"ok": True, "output_text": out, "dropped_claims": [], "model_used": "deterministic-sync"}

    if lower.startswith(("/alpha ", "@alpha ")):
        if not client_authenticated:
            return {
                "ok": False,
                "error": "ALPHA_RELAY_AUTH_REQUIRED",
                "output_text": "Refused: /alpha relay requires pinned Ed25519 client authentication (SEC-010).",
                "dropped_claims": [],
                "model_used": "deterministic-guard",
            }
        alpha_prompt = text.split(" ", 1)[1].strip() if " " in text else "status"
        res = edge_ipc_client.send_osiris_intent(alpha_prompt, stream_stdout=False, timeout=20.0)
        if res.get("ok"):
            pieces: List[str] = []
            for ch in res.get("chunks", []):
                if isinstance(ch, dict):
                    delta = (
                        ch.get("choices", [{}])[0].get("delta", {}).get("content")
                        if ch.get("choices")
                        else ch.get("content") or ch.get("status") or ch.get("text")
                    )
                    if delta:
                        pieces.append(str(delta))
            joined = "".join(pieces).strip() or f"Alpha attested ({res.get('attestation_check')})"
            return {
                "ok": True,
                "output_text": joined.rstrip("\r\n"),
                "dropped_claims": [],
                "model_used": f"alpha-edge ({res.get('attestation_check')})",
            }
        return {
            "ok": False,
            "error": str(res.get("error", "ALPHA_BRIDGE_FAILED")),
            "output_text": f"Alpha bridge error: {res.get('error')}",
            "dropped_claims": [],
            "model_used": "alpha-edge",
        }

    prompt_body = text[len("/ask") :].strip() if lower.startswith("/ask") else text
    sys_prompt = (
        "You are OSIRIS CLI on Node Beta (RTX 5070 Ti). Respond concisely with accurate systems, "
        "Kotlin, Python, or OpenQASM 3 engineering guidance. Never cite refuted constants."
    )
    ok, reply, used = caller(prompt_body, system_prompt=sys_prompt, model=preferred_model, ollama_url=ollama_url)
    clean_reply = reply.rstrip("\r\n")
    if contains_refuted_claim(clean_reply):
        return {
            "ok": False,
            "error": "SYS_024_OUTPUT_BLOCKED",
            "output_text": "Model output blocked by SYS-024 Claims Firewall.",
            "dropped_claims": [],
            "model_used": used,
        }
    return {"ok": ok, "output_text": clean_reply, "dropped_claims": [], "model_used": used}


class ClientReplayGuard:
    """Thread-safe timestamp + nonce replay guard for pinned Ed25519 clients."""

    def __init__(self, window_s: int = CLIENT_REPLAY_WINDOW_S, max_entries: int = 4096) -> None:
        self._window_s = window_s
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._seen: Dict[Tuple[str, str], float] = {}

    def check_and_record(self, key_id: str, ts_s: int, nonce: str, *, now_s: Optional[float] = None) -> Optional[str]:
        now = time.time() if now_s is None else float(now_s)
        if abs(now - float(ts_s)) > self._window_s:
            return "CLIENT_TIMESTAMP_EXPIRED"
        if not NONCE_RE.match(nonce):
            return "CLIENT_NONCE_INVALID"
        with self._lock:
            expired = [k for k, exp in self._seen.items() if exp <= now]
            for k in expired:
                self._seen.pop(k, None)
            entry = (key_id, nonce)
            if entry in self._seen:
                return "CLIENT_REPLAY_DETECTED"
            if len(self._seen) >= self._max_entries:
                oldest = min(self._seen.items(), key=lambda kv: kv[1])[0]
                self._seen.pop(oldest, None)
            self._seen[entry] = now + self._window_s
        return None


def _client_request_preimage(method: str, route_path: str, timestamp_s: str, nonce: str, raw_body: bytes) -> bytes:
    body_sha256 = hashlib.sha256(raw_body).hexdigest()
    msg = f"{method.upper()}\n{route_path}\n{timestamp_s}\n{nonce}\n{body_sha256}".encode("utf-8")
    return CLIENT_REQ_SIGNING_DOMAIN.encode("ascii") + b"\x00" + msg


def sign_client_request_headers(
    private_key: Ed25519PrivateKey,
    *,
    key_id: str,
    method: str,
    route_path: str,
    raw_body: bytes,
    timestamp_s: Optional[int] = None,
    nonce: Optional[str] = None,
) -> Dict[str, str]:
    ts_str = str(int(time.time()) if timestamp_s is None else int(timestamp_s))
    nonce_str = nonce if nonce is not None else uuid.uuid4().hex
    sig = private_key.sign(_client_request_preimage(method, route_path, ts_str, nonce_str, raw_body))
    return {
        "X-OSIRIS-Client-Key-Id": key_id,
        "X-OSIRIS-Timestamp": ts_str,
        "X-OSIRIS-Nonce": nonce_str,
        "X-OSIRIS-Signature-Ed25519": base64.b64encode(sig).decode("ascii"),
    }


def load_trusted_client_keys(keys_dir: Optional[pathlib.Path] = None) -> Dict[str, str]:
    """Load pinned client key_id -> base64 Ed25519 public keys from trusted_clients.json."""
    target_dir = keys_dir if keys_dir is not None else (resolve_osiris_home() / "keys")
    path = target_dir / "trusted_clients.json"
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    keys_map = raw.get("clients", raw) if isinstance(raw, dict) else {}
    if not isinstance(keys_map, dict):
        return {}
    result: Dict[str, str] = {}
    for k, v in keys_map.items():
        if isinstance(k, str) and isinstance(v, str) and v.strip():
            result[k.strip()] = v.strip()
        elif isinstance(k, str) and isinstance(v, dict) and isinstance(v.get("pubkey_ed25519_b64"), str):
            result[k.strip()] = v["pubkey_ed25519_b64"].strip()
    return result


def build_worker_handler(
    *,
    workspace_root: Optional[pathlib.Path] = None,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    ollama_caller: Optional[Callable[..., Tuple[bool, str, str]]] = None,
    worker_identity: Optional[WorkerEd25519Identity] = None,
    trusted_client_keys: Optional[Dict[str, str]] = None,
    require_client_auth: bool = True,
    client_store: Optional[ClientKeyStore] = None,
):
    """``trusted_client_keys`` fixes the approved keys; otherwise ``client_store`` is read live, so
    ``horus worker allow`` takes effect without a restart."""
    identity = (
        worker_identity
        if worker_identity is not None
        else WorkerEd25519Identity(Ed25519PrivateKey.generate())
    )
    if client_store is None and trusted_client_keys is None:
        client_store = ClientKeyStore()
    fixed_clients: Dict[str, str] = dict(trusted_client_keys or {})

    def pinned_key(key_id: str) -> Optional[str]:
        if key_id in fixed_clients:
            return fixed_clients[key_id]
        return client_store.get(key_id) if client_store is not None else None

    replay_guard = ClientReplayGuard()

    class CliWorkerHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def _send_json(self, code: int, payload: Dict[str, Any]) -> None:
            raw = json.dumps(payload).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            parsed = urllib.parse.urlsplit(self.path)
            if parsed.path in ("/healthz", "/health"):
                qs = urllib.parse.parse_qs(parsed.query)
                challenge_raw = qs.get("challenge", [""])[0].strip()
                if challenge_raw and not CHALLENGE_HEX_RE.match(challenge_raw):
                    self._send_json(
                        400,
                        {
                            "ok": False,
                            "error": "INVALID_CHALLENGE_HEX",
                            "detail": "challenge must be 16..128 hex chars",
                        },
                    )
                    return

                ol = probe_local_ollama(ollama_url=ollama_url, timeout=1.2)
                now_ms = int(time.time() * 1000)
                health_body: Dict[str, Any] = {
                    "schema": "osiris.cli-worker.v1",
                    "status": "ONLINE",
                    "node_id": "node_beta_rtx5070ti",
                    "ollama_online": bool(ol.get("online", False)),
                    "models": list(ol.get("models", [])),
                    "execution_class": "CLASSICAL_SIMULATOR",
                    "hardware": False,
                    "key_storage_tier": WorkerEd25519Identity.KEY_STORAGE_TIER,
                    "hardware_backed_key": WorkerEd25519Identity.HARDWARE_BACKED,
                    "timestamp_ms": now_ms,
                    "challenge": challenge_raw.lower(),
                    "worker_pubkey_ed25519_b64": identity.public_key_b64,
                    "worker_fingerprint_sha256": identity.fingerprint_sha256,
                }
                sig_b64 = identity.sign_domain_jcs(HEALTH_SIGNING_DOMAIN, health_body)
                self._send_json(
                    200,
                    {
                        **health_body,
                        "signing_domain": HEALTH_SIGNING_DOMAIN,
                        "worker_signature_ed25519_b64": sig_b64,
                    },
                )
                return
            self._send_json(404, {"error": "NOT_FOUND"})

        def _list_as_waiting(self, store: ClientKeyStore, key_id: str, ts: str, nonce: str, sig_b64: str,
                             route_path: str, raw_body: bytes) -> bool:
            pub_b64 = (self.headers.get(CLIENT_PUBKEY_HEADER) or "").strip()
            if not pub_b64 or len(pub_b64) > 64:
                return False
            try:
                if abs(time.time() - int(ts)) > CLIENT_REPLAY_WINDOW_S:
                    return False
                pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64, validate=True))
                pub.verify(base64.b64decode(sig_b64, validate=True),
                           _client_request_preimage("POST", route_path, ts, nonce, raw_body))
            except (ValueError, InvalidSignature):
                return False
            return store.record_waiting(key_id, pub_b64)

        def do_POST(self) -> None:
            route_path = self.path.split("?", 1)[0]
            if route_path not in ("/v1/cli/execute", "/v1/enhance"):
                self._send_json(404, {"error": "NOT_FOUND"})
                return
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 65536:
                self._send_json(413, {"ok": False, "error": "PAYLOAD_BOUNDS_EXCEEDED"})
                return
            raw_body = self.rfile.read(length)

            client_authenticated = False
            authenticated_client_id: Optional[str] = None
            if require_client_auth:
                c_key_id = (self.headers.get("X-OSIRIS-Client-Key-Id") or "").strip()
                c_ts_str = (self.headers.get("X-OSIRIS-Timestamp") or "").strip()
                c_nonce = (self.headers.get("X-OSIRIS-Nonce") or "").strip()
                c_sig_b64 = (self.headers.get("X-OSIRIS-Signature-Ed25519") or "").strip()
                if not (c_key_id and c_ts_str and c_nonce and c_sig_b64):
                    self._send_json(401, {"ok": False, "error": "CLIENT_AUTH_REQUIRED"})
                    return
                pub_b64 = pinned_key(c_key_id)
                if not pub_b64:
                    # Still refused. A key that signed this request correctly is listed for the
                    # operator, who alone can approve it with `horus worker allow <id>`.
                    waiting = client_store is not None and self._list_as_waiting(
                        client_store, c_key_id, c_ts_str, c_nonce, c_sig_b64, route_path, raw_body
                    )
                    self._send_json(403, {"ok": False, "error": "CLIENT_KEY_UNPINNED",
                                          "client_key_id": c_key_id[:64], "waiting_for_approval": waiting})
                    return
                try:
                    c_ts = int(c_ts_str)
                except ValueError:
                    self._send_json(403, {"ok": False, "error": "CLIENT_TIMESTAMP_INVALID"})
                    return
                try:
                    pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(pub_b64, validate=True))
                    sig_bytes = base64.b64decode(c_sig_b64, validate=True)
                    pub.verify(sig_bytes, _client_request_preimage("POST", route_path, c_ts_str, c_nonce, raw_body))
                except (ValueError, InvalidSignature):
                    self._send_json(403, {"ok": False, "error": "CLIENT_SIGNATURE_INVALID"})
                    return
                replay_err = replay_guard.check_and_record(c_key_id, c_ts, c_nonce)
                if replay_err is not None:
                    self._send_json(403, {"ok": False, "error": replay_err})
                    return
                client_authenticated = True
                authenticated_client_id = c_key_id

            try:
                req = json.loads(raw_body.decode("utf-8"))
            except json.JSONDecodeError:
                self._send_json(400, {"ok": False, "error": "INVALID_JSON"})
                return

            task_id = str(req.get("task_id") or f"task-{uuid.uuid4().hex[:12]}")
            intent_digest = str(req.get("intent_digest_sha256") or hashlib.sha256(raw_body).hexdigest())
            preset = str(req.get("preset") or "grounded_sys024")
            instruction = str(req.get("instruction") or "")
            raw_pref = str(req.get("preferred_model") or "").strip()
            if raw_pref:
                preferred_model = raw_pref
            elif ollama_caller is None:
                preferred_model = select_default_worker_model(ollama_url=ollama_url)
            else:
                preferred_model = "qwen2.5-coder:7b"

            if route_path == "/v1/enhance":
                draft = str(req.get("draft") or req.get("prompt") or req.get("command") or "")
                command = f"/enhance {draft}"
                context_items = enhance_context.clean_items(req.get("context"))
            else:
                context_items = []
                command = str(req.get("command") or "")

            ack_key_hex = str(req.get("ack_hmac_key_hex") or "").strip()
            hmac_key: Optional[bytes] = None
            if len(ack_key_hex) >= 32:
                try:
                    hmac_key = bytes.fromhex(ack_key_hex)
                except ValueError:
                    hmac_key = None

            exec_id = f"exec-beta-{uuid.uuid4().hex[:12]}"
            ack_ts_ms = int(time.time() * 1000)
            responder_node = "node_beta_rtx5070ti"
            transport = "adb_reverse_loopback_8790"
            ack_sig: Optional[str] = None
            ack_trust_level = "WORKER_ED25519_ATTESTED_NO_HMAC"
            if hmac_key is not None:
                ack_sig = compute_runtime_ack_signature(
                    hmac_key=hmac_key,
                    execution_id=exec_id,
                    task_id=task_id,
                    intent_digest_sha256=intent_digest,
                    runtime_node_id=responder_node,
                    transport=transport,
                    ack_timestamp_ms=ack_ts_ms,
                )
                ack_trust_level = "LEGACY_CLIENT_KEY_HMAC_UNATTESTED"

            result = execute_governed_cli_command(
                command,
                preset=preset,
                instruction=instruction,
                preferred_model=preferred_model,
                workspace_root=workspace_root,
                ollama_url=ollama_url,
                ollama_caller=ollama_caller,
                client_authenticated=client_authenticated,
                authenticated_client_id=authenticated_client_id,
                **({"context": context_items} if context_items else {}),
            )
            output_text = str(result.get("output_text", ""))
            dropped_claims = list(result.get("dropped_claims") or [])
            receipt_obj: Dict[str, Any] = {
                "schema": "osiris.cli-worker-receipt.v2",
                "execution_id": exec_id,
                "task_id": task_id,
                "intent_digest_sha256": intent_digest,
                "output_sha256": hashlib.sha256(output_text.encode("utf-8")).hexdigest(),
                "dropped_claims_count": len(dropped_claims),
                "responder_node": responder_node,
                "execution_class": "CLASSICAL_SIMULATOR",
                "hardware": False,
                "model_used": str(result.get("model_used", "deterministic")),
                "ok": bool(result.get("ok", False)),
                "timestamp_ms": ack_ts_ms,
                "worker_fingerprint_sha256": identity.fingerprint_sha256,
                "authenticated_client_id": authenticated_client_id,
            }
            receipt_hash = compute_jcs_receipt_sha256(receipt_obj)
            worker_sig_b64 = identity.sign_domain_jcs(RECEIPT_SIGNING_DOMAIN, receipt_obj)
            if result.get("ok"):
                status_code = 200
            elif result.get("error") == "ALPHA_RELAY_AUTH_REQUIRED":
                status_code = 401
            else:
                status_code = 422
            self._send_json(
                status_code,
                {
                    "ok": bool(result.get("ok", False)),
                    "error": result.get("error"),
                    "execution_id": exec_id,
                    "task_id": task_id,
                    "intent_digest_sha256": intent_digest,
                    "responder_node": responder_node,
                    "transport": transport,
                    "ack_timestamp_ms": ack_ts_ms,
                    "ack_signature_hex": ack_sig,
                    "ack_trust_level": ack_trust_level,
                    "authenticated_client_id": authenticated_client_id,
                    "output_text": output_text,
                    "dropped_claims": dropped_claims,
                    "model_used": receipt_obj["model_used"],
                    "context_items_used": int(result.get("context_items_used") or 0),
                    "execution_class": receipt_obj["execution_class"],
                    "hardware": False,
                    "receipt_jcs_sha256": receipt_hash,
                    "receipt_body": receipt_obj,
                    "signing_domain": RECEIPT_SIGNING_DOMAIN,
                    "worker_pubkey_ed25519_b64": identity.public_key_b64,
                    "worker_fingerprint_sha256": identity.fingerprint_sha256,
                    "worker_signature_ed25519_b64": worker_sig_b64,
                },
            )

    return CliWorkerHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = DEFAULT_PORT,
    workspace_root: Optional[pathlib.Path] = None,
    ollama_url: str = DEFAULT_OLLAMA_URL,
    ollama_caller: Optional[Callable[..., Tuple[bool, str, str]]] = None,
    worker_identity: Optional[WorkerEd25519Identity] = None,
    trusted_client_keys: Optional[Dict[str, str]] = None,
    require_client_auth: bool = True,
) -> ThreadingHTTPServer:
    safe_host = assert_loopback_host(host)
    handler = build_worker_handler(
        workspace_root=workspace_root,
        ollama_url=ollama_url,
        ollama_caller=ollama_caller,
        worker_identity=worker_identity,
        trusted_client_keys=trusted_client_keys,
        require_client_auth=require_client_auth,
    )
    return ThreadingHTTPServer((safe_host, port), handler)


def main() -> int:
    parser = argparse.ArgumentParser(description="OSIRIS Loopback Mobile CLI Worker")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    args = parser.parse_args()
    ident = WorkerEd25519Identity.load_or_create()
    srv = create_server(host=args.host, port=args.port, worker_identity=ident)
    print(
        f"[osiris-cli-worker] Listening on http://{args.host}:{args.port} "
        f"(loopback-only, B10 Ed25519 fp={ident.fingerprint_sha256[:16]})",
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
