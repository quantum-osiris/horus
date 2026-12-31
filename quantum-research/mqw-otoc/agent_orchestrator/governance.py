"""OSIRIS v4.2.1 Dual-Substrate Governance Layer for Google Antigravity SDK.

Implements:
1. RFC 8785-style canonical JSON serialization with strict finite-float checks.
2. Append-only SHA-256 hash-chained Evidence Ledger (`otoc_evidence_ledger.jsonl`)
   with independent chain verification and binary Merkle root computation.
3. Fail-closed secret redaction so tokens/API keys never enter receipts or logs.
4. Declarative Google Antigravity SDK Safety Policies (`policy.deny_all()` baseline,
   explicit tool allowlist, and argument predicates blocking unapproved paid
   BlueQubit execution and protected paths).
5. Full Google Antigravity SDK Lifecycle Hooks (`on_session_start`,
   `pre_tool_call_decide`, `post_tool_call`, `on_tool_error`, `stop`,
   `on_session_end`) enforcing verification invariants before agent completion.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from google.antigravity import types
from google.antigravity.hooks import hooks, policy


GENESIS_HASH = "0" * 64

_SECRET_PATTERNS = (
    re.compile(r"(AIza[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(sk-[0-9A-Za-z\-_]{20,})"),
    re.compile(r"(sb_(?:secret|publishable)_[0-9A-Za-z\-_]+)"),
    re.compile(r"(ghp_[0-9A-Za-z]{20,})"),
    re.compile(r"((?:BLUEQUBIT|GEMINI|GOOGLE|IBM|OPENAI|ANTHROPIC)[A-Z0-9_]*\s*=\s*\S+)"),
)

_PROTECTED_PATH_MARKERS = (
    ".env",
    "id_rsa",
    "id_ed25519",
    ".pem",
    ".key",
    ".netrc",
    ".ssh/",
    ".git/",
    "secrets",
)


def redact_secrets(value: Any) -> Any:
    """Recursively scrub potential secret material before logging or hashing."""
    if isinstance(value, str):
        out = value
        for pat in _SECRET_PATTERNS:
            out = pat.sub("[REDACTED_SECRET]", out)
        # Also scrub any currently set env var values matching sensitive keys
        for k, v in os.environ.items():
            if (
                v
                and len(v) >= 8
                and any(tok in k.upper() for tok in ("TOKEN", "SECRET", "API_KEY", "PASSWORD"))
                and v in out
            ):
                out = out.replace(v, f"[REDACTED:{k}]")
        return out
    if isinstance(value, dict):
        return {str(k): redact_secrets(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact_secrets(v) for v in value]
    return value


def _validate_finite(obj: Any) -> None:
    if isinstance(obj, float) and not math.isfinite(obj):
        raise ValueError(f"Non-finite float forbidden in canonical JSON: {obj!r}")
    if isinstance(obj, dict):
        for k, v in obj.items():
            if not isinstance(k, str):
                raise ValueError(f"Canonical JSON keys must be str, got {type(k)}")
            _validate_finite(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            _validate_finite(v)


def canonical_json_bytes(obj: Any) -> bytes:
    """Deterministic RFC 8785-compatible canonical UTF-8 JSON encoding."""
    _validate_finite(obj)
    return json.dumps(
        obj,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")


def sha256_canonical(obj: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(obj)).hexdigest()


def compute_merkle_root(digests: list[str]) -> str:
    """Binary SHA-256 Merkle root over hex entry digests."""
    if not digests:
        return GENESIS_HASH
    level = list(digests)
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        next_level: list[str] = []
        for i in range(0, len(level), 2):
            combined = (level[i] + level[i + 1]).encode("ascii")
            next_level.append(hashlib.sha256(combined).hexdigest())
        level = next_level
    return level[0]


@dataclass(frozen=True)
class LedgerVerification:
    ok: bool
    block_count: int
    head_sha256: str
    merkle_root: str
    errors: list[str]


class OSIRISEvidenceLedger:
    """Append-only SHA-256 hash-chained evidence ledger (OSIRIS v4.2.1 contract)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _read_entries(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            entries.append(json.loads(line))
        return entries

    def append(self, event_type: str, payload: dict[str, Any]) -> dict[str, Any]:
        entries = self._read_entries()
        idx = len(entries)
        prev_hash = entries[-1]["entry_sha256"] if entries else GENESIS_HASH
        clean_payload = redact_secrets(payload)
        body = {
            "schema": "osiris.otoc_evidence_ledger/v1",
            "index": idx,
            "timestamp_utc": round(time.time(), 6),
            "event_type": event_type,
            "prev_sha256": prev_hash,
            "payload": clean_payload,
        }
        entry_hash = sha256_canonical(body)
        record = {**body, "entry_sha256": entry_hash}
        with self.path.open("a", encoding="utf-8") as f:
            f.write(canonical_json_bytes(record).decode("utf-8") + "\n")
        return record

    def verify_chain(self) -> LedgerVerification:
        if not self.path.exists():
            return LedgerVerification(
                ok=False,
                block_count=0,
                head_sha256=GENESIS_HASH,
                merkle_root=GENESIS_HASH,
                errors=["Ledger file does not exist"],
            )
        errors: list[str] = []
        digests: list[str] = []
        expected_prev = GENESIS_HASH
        raw_lines = [l for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]
        if not raw_lines:
            return LedgerVerification(
                ok=False,
                block_count=0,
                head_sha256=GENESIS_HASH,
                merkle_root=GENESIS_HASH,
                errors=["Ledger file is empty"],
            )

        for idx, line in enumerate(raw_lines):
            try:
                rec = json.loads(line)
            except json.JSONDecodeError as exc:
                errors.append(f"block {idx}: invalid JSON ({exc})")
                continue
            if rec.get("index") != idx:
                errors.append(f"block {idx}: index mismatch ({rec.get('index')})")
            if rec.get("prev_sha256") != expected_prev:
                errors.append(
                    f"block {idx}: prev_sha256 mismatch (expected {expected_prev[:12]}, got {str(rec.get('prev_sha256'))[:12]})"
                )
            recorded_hash = rec.get("entry_sha256")
            body = {k: v for k, v in rec.items() if k != "entry_sha256"}
            try:
                recomputed = sha256_canonical(body)
            except Exception as exc:
                errors.append(f"block {idx}: canonicalization error ({exc})")
                continue
            if recorded_hash != recomputed:
                errors.append(
                    f"block {idx}: entry_sha256 tampered (expected {recomputed[:12]}, got {str(recorded_hash)[:12]})"
                )
            digests.append(recomputed)
            expected_prev = recomputed

        head = digests[-1] if digests else GENESIS_HASH
        merkle = compute_merkle_root(digests)
        return LedgerVerification(
            ok=len(errors) == 0,
            block_count=len(raw_lines),
            head_sha256=head,
            merkle_root=merkle,
            errors=errors,
        )


def _extract_path_arg(args: dict[str, Any]) -> str:
    if not isinstance(args, dict):
        return ""
    for k in ("Path", "path", "AbsolutePath", "file_path", "target_file", "TargetFile"):
        if args.get(k):
            return str(args[k])
    return ""


def _is_protected_path_or_outside(args: dict[str, Any], workspace_dir: Path) -> bool:
    raw = _extract_path_arg(args)
    if not raw:
        return False
    low = raw.lower()
    if any(m in low for m in _PROTECTED_PATH_MARKERS):
        return True
    try:
        p = Path(raw).expanduser()
        if not p.is_absolute():
            p = workspace_dir / p
        p.resolve(strict=False).relative_to(workspace_dir.resolve(strict=False))
        return False
    except Exception:
        return True


def is_paid_bluequbit_attempt(args: dict[str, Any]) -> bool:
    """Predicate matching any unapproved paid BlueQubit execution request."""
    if not isinstance(args, dict):
        return False
    val = args.get("execute_paid", False)
    if isinstance(val, str):
        return val.strip().lower() in ("true", "1", "yes")
    return bool(val)


def build_osiris_policies(
    workspace_dir: Path,
    *,
    allow_paid_bluequbit: bool = False,
    allow_subagents: bool = False,
) -> list[policy.Policy]:
    """Build OSIRIS deny-by-default Google Antigravity SDK policy stack.

    Precedence enforced by SDK (Level 1 specific deny > Level 3 specific allow > Level 7 deny_all):
    - Specific Deny blocks `plan_graded_bluequbit_campaign` whenever `execute_paid=True`
      unless `allow_paid_bluequbit=True` is explicitly passed by the operator.
    - Specific Deny blocks any file access to `.env`, keys, `.git/`, or paths outside workspace.
    - Specific Allow permits ONLY the registered OTOC tools + safe read-only workspace inspection.
    - Global `deny_all()` fails closed on `run_command`, `edit_file`, `create_file`, web tools, etc.
    """
    ws = workspace_dir.resolve()

    policies: list[policy.Policy] = [
        # Level 7: Deny everything by default (OSIRIS sovereign fail-closed baseline)
        policy.deny_all(),
        # Level 1: Hard specific denies (argument predicates)
        policy.deny(
            "plan_graded_bluequbit_campaign",
            when=lambda args: (not allow_paid_bluequbit) and is_paid_bluequbit_attempt(args),
            name="osiris_block_unapproved_paid_qpu_spend",
            reason=(
                "OSIRIS OCCR Policy Gate DENIED: execute_paid=True is forbidden without "
                "explicit operator spend authorization."
            ),
        ),
        policy.deny(
            "view_file",
            when=lambda args: _is_protected_path_or_outside(args, ws),
            name="osiris_block_protected_read",
            reason="Protected path or outside mqw-otoc workspace",
        ),
        policy.deny(
            "run_command",
            name="osiris_block_shell_execution",
            reason="Arbitrary shell execution disabled for OTOC orchestrator agent",
        ),
        # Level 3: Explicit least-privilege tool allowlist
        policy.allow("inspect_otoc_circuit", name="allow_otoc_forensics"),
        policy.allow("get_exact_oracle_results", name="allow_exact_oracle_read"),
        policy.allow("get_calibration_benchmark", name="allow_calibration_read"),
        policy.allow("plan_graded_bluequbit_campaign", name="allow_graded_dryrun_plan"),
        policy.allow("get_bluequbit_live_probe", name="allow_bluequbit_probe_read"),
        policy.allow("verify_evidence_ledger", name="allow_ledger_verify"),
        policy.allow("view_file", name="allow_workspace_view"),
        policy.allow("list_directory", name="allow_workspace_list"),
        policy.allow("find_file", name="allow_workspace_find"),
        policy.allow("finish", name="allow_finish_tool"),
    ]
    if allow_subagents:
        policies.append(policy.allow("invoke_subagent", name="allow_subagent_delegation"))
    return policies


def build_osiris_hooks(
    ledger: OSIRISEvidenceLedger,
    runtime_state: dict[str, Any],
    *,
    allow_paid_bluequbit: bool = False,
    enforce_ledger_verify_before_stop: bool = True,
) -> list[Any]:
    """Construct full Google Antigravity SDK lifecycle hooks bound to the OSIRIS ledger."""

    @hooks.on_session_start
    async def on_session_start() -> None:
        ledger.append(
            "SESSION_START",
            {
                "runtime": "google-antigravity-sdk",
                "governance": "OSIRIS-v4.2.1-OCCR",
                "allow_paid_bluequbit": allow_paid_bluequbit,
                "backend_mode": runtime_state.get("backend_mode", "unknown"),
                "model": runtime_state.get("model", "default"),
            },
        )

    @hooks.pre_tool_call_decide
    async def pre_tool_call_decide(data: types.ToolCall) -> types.HookResult:
        tool_name = str(data.name.value if hasattr(data.name, "value") else data.name)
        args = dict(data.args or {})
        # Defense-in-depth OCCR check alongside declarative Policy Gate
        if (
            tool_name == "plan_graded_bluequbit_campaign"
            and not allow_paid_bluequbit
            and is_paid_bluequbit_attempt(args)
        ):
            runtime_state["denied_paid_attempts"] = runtime_state.get("denied_paid_attempts", 0) + 1
            ledger.append(
                "OCCR_POLICY_DENY",
                {
                    "tool": tool_name,
                    "args_sha256": sha256_canonical(redact_secrets(args)),
                    "reason": "UNAPPROVED_PAID_BLUEQUBIT_SPEND",
                },
            )
            return types.HookResult(
                allow=False,
                message=(
                    "OSIRIS OCCR Policy Gate DENIED paid execution: execute_paid=True requires "
                    "explicit human operator authorization. Retry with execute_paid=False for dry-run planning."
                ),
            )

        ledger.append(
            "OCCR_TOOL_GRANT",
            {
                "tool": tool_name,
                "args_summary": redact_secrets(args),
                "args_sha256": sha256_canonical(redact_secrets(args)),
            },
        )
        return types.HookResult(allow=True)

    @hooks.post_tool_call
    async def post_tool_call(data: Any) -> None:
        tool_name = str(
            getattr(data, "tool_name", None)
            or getattr(data, "name", None)
            or type(data).__name__
        )
        result_repr = redact_secrets(str(data))[:600]
        runtime_state["tool_calls_completed"] = runtime_state.get("tool_calls_completed", 0) + 1
        ledger.append(
            "TOOL_EXECUTION_RECEIPT",
            {
                "tool": tool_name,
                "result_sha256": hashlib.sha256(result_repr.encode("utf-8")).hexdigest(),
                "result_preview": result_repr[:240],
            },
        )

    @hooks.on_tool_error
    async def on_tool_error(data: Exception) -> None:
        ledger.append(
            "TOOL_ERROR_RECORD",
            {
                "error_type": type(data).__name__,
                "error_message": redact_secrets(str(data))[:400],
            },
        )
        return None

    @hooks.stop
    async def on_stop(data: types.StopArgs) -> types.StopHookResult:
        if (
            enforce_ledger_verify_before_stop
            and not runtime_state.get("ledger_verified", False)
            and data.continuation_count == 0
        ):
            ledger.append(
                "STOP_HOOK_CONTINUATION_REQUIRED",
                {
                    "continuation_count": data.continuation_count,
                    "reason": "MISSING_LEDGER_VERIFICATION",
                },
            )
            return types.StopHookResult(
                decision=types.StopDecision.CONTINUE,
                reason=(
                    "OSIRIS Verification Invariant: Before finishing, you MUST call "
                    "`verify_evidence_ledger` to cryptographically confirm the SHA-256 chain "
                    "integrity and include the verified head hash in your final brief."
                ),
            )
        ledger.append(
            "STOP_HOOK_ALLOW",
            {
                "continuation_count": data.continuation_count,
                "ledger_verified": bool(runtime_state.get("ledger_verified", False)),
            },
        )
        return types.StopHookResult(decision=types.StopDecision.ALLOW_STOP)

    @hooks.on_session_end
    async def on_session_end() -> None:
        ver = ledger.verify_chain()
        ledger.append(
            "SESSION_END",
            {
                "pre_close_block_count": ver.block_count,
                "pre_close_chain_ok": ver.ok,
                "pre_close_merkle_root": ver.merkle_root,
                "tool_calls_completed": runtime_state.get("tool_calls_completed", 0),
                "denied_paid_attempts": runtime_state.get("denied_paid_attempts", 0),
            },
        )

    return [
        on_session_start,
        pre_tool_call_decide,
        post_tool_call,
        on_tool_error,
        on_stop,
        on_session_end,
    ]
