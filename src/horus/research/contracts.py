# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Phase D shared contracts: manifests, budget ledger, Ed25519 receipts, and provenance."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shlex
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from horus import __version__ as HORUS_VERSION
from horus.engine.bridge_receipts import jcs_dumps

RECEIPT_SCHEMA = "horus.experiment-receipt.v1"
RECEIPT_DOMAIN = b"horus.experiment-receipt.v1\x00"
R7_INTEGRITY_NOTICE = (
    "Valid signature proves artifact integrity only; it does not prove a scientific claim (R7)."
)


class ContractViolationError(ValueError):
    """Raised on invalid execution tier, manifest, or receipt verification failure."""


class BudgetViolationError(ContractViolationError):
    """Raised when a paid action violates budget caps, approvals, or redundancy rules."""


class ExecutionTier(StrEnum):
    """Non-negotiable execution-tier labels (R6)."""

    THEORETICAL = "THEORETICAL"
    IDEAL_SIM = "IDEAL SIM"
    NOISY_SIM = "NOISY SIM"
    CLOUD_SIM = "CLOUD SIM"
    HARDWARE = "HARDWARE"
    REPLICATED = "REPLICATED"


def parse_tier(raw: str | ExecutionTier) -> ExecutionTier:
    if isinstance(raw, ExecutionTier):
        return raw
    for tier in ExecutionTier:
        if raw == tier.value or raw == tier.name:
            return tier
    raise ContractViolationError(f"invalid execution tier: {raw!r}")


def validate_tier_for_backend(
    tier: str | ExecutionTier,
    *,
    hardware: bool,
    cloud: bool = False,
    noisy: bool = False,
    replicated: bool = False,
) -> ExecutionTier:
    """Enforce R6: never allow simulator runs to claim HARDWARE or inconsistent tiers."""
    parsed = parse_tier(tier)
    if hardware and parsed in (ExecutionTier.THEORETICAL, ExecutionTier.IDEAL_SIM, ExecutionTier.NOISY_SIM, ExecutionTier.CLOUD_SIM):
        raise ContractViolationError("hardware=True cannot be labeled as theoretical/simulator tier")
    if not hardware and parsed == ExecutionTier.HARDWARE:
        raise ContractViolationError("cannot label non-hardware execution as HARDWARE (R6)")
    if parsed == ExecutionTier.REPLICATED and not replicated:
        raise ContractViolationError("REPLICATED tier requires replicated=True verification context")
    if cloud and not hardware and parsed == ExecutionTier.IDEAL_SIM:
        raise ContractViolationError("remote cloud simulator execution should use CLOUD SIM, not IDEAL SIM")
    if noisy and parsed == ExecutionTier.IDEAL_SIM:
        raise ContractViolationError("noisy simulator run cannot be labeled IDEAL SIM")
    return parsed


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True)
class ExperimentManifest:
    """Decoupled scientific & operational experiment manifest."""

    manifest_id: str
    source_hash: str
    compiler_revision: str
    circuit_hash: str
    backend: str
    shots: int
    seed: int | None
    tier: ExecutionTier
    cost_estimate_cents: int
    approval_ref: str
    analysis_plan_hash: str
    created_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        parsed_tier = parse_tier(self.tier)
        object.__setattr__(self, "tier", parsed_tier)
        if not self.manifest_id.strip():
            raise ContractViolationError("manifest_id must be non-empty")
        for label, hval in (
            ("source_hash", self.source_hash),
            ("circuit_hash", self.circuit_hash),
            ("analysis_plan_hash", self.analysis_plan_hash),
        ):
            if not isinstance(hval, str) or len(hval) < 16:
                raise ContractViolationError(f"{label} must be a valid digest string")
        if type(self.shots) is not int or self.shots < 0:
            raise ContractViolationError("shots must be a non-negative integer")
        if type(self.cost_estimate_cents) is not int or self.cost_estimate_cents < 0:
            raise ContractViolationError("cost_estimate_cents must be a non-negative integer")

    def to_dict(self) -> dict[str, Any]:
        return {
            "manifest_id": self.manifest_id,
            "source_hash": self.source_hash,
            "compiler_revision": self.compiler_revision,
            "circuit_hash": self.circuit_hash,
            "backend": self.backend,
            "shots": self.shots,
            "seed": self.seed,
            "tier": self.tier.value,
            "cost_estimate_cents": self.cost_estimate_cents,
            "approval_ref": self.approval_ref,
            "analysis_plan_hash": self.analysis_plan_hash,
            "created_at": self.created_at,
            "extra": dict(self.extra),
        }

    def canonical_bytes(self) -> bytes:
        return jcs_dumps(self.to_dict())

    def manifest_sha256(self) -> str:
        return _sha256_hex(self.canonical_bytes())


class BudgetLedger:
    """Append-only RFC 8785 hash-chained spend ledger enforcing Phase D/E caps (cents)."""

    def __init__(self, ledger_path: Path) -> None:
        self.path = Path(ledger_path).resolve()

    def _entries(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        out: list[dict[str, Any]] = []
        prev = "0" * 64
        for idx, raw_line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not raw_line.strip():
                continue
            obj = json.loads(raw_line)
            if obj.get("prev_sha256") != prev:
                raise BudgetViolationError(f"broken ledger chain at line {idx}")
            rec = obj.pop("entry_sha256", None)
            expected = _sha256_hex(jcs_dumps(obj))
            if rec != expected:
                raise BudgetViolationError(f"ledger entry digest mismatch at line {idx}")
            obj["entry_sha256"] = rec
            prev = expected
            out.append(obj)
        return out

    def verify_chain(self) -> int:
        return len(self._entries())

    def _append(self, event: dict[str, Any]) -> dict[str, Any]:
        entries = self._entries()
        prev = entries[-1]["entry_sha256"] if entries else "0" * 64
        body = dict(event)
        body["timestamp"] = body.get("timestamp") or datetime.now(UTC).isoformat()
        body["prev_sha256"] = prev
        entry_sha = _sha256_hex(jcs_dumps(body))
        body["entry_sha256"] = entry_sha
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(body, sort_keys=True) + "\n")
        return body

    def summary(self, provider: str) -> dict[str, Any]:
        entries = [e for e in self._entries() if e.get("provider") == provider]
        last_balance: int | None = None
        initial_pool: int | None = None
        spent_total = 0
        pending_auths: set[str] = set()
        for e in entries:
            kind = e.get("kind")
            if kind == "balance_read":
                last_balance = int(e["balance_cents"])
                if e.get("initial_pool_cents") is not None:
                    initial_pool = int(e["initial_pool_cents"])
                elif initial_pool is None:
                    initial_pool = last_balance
            elif kind == "authorize":
                if int(e.get("estimate_cents", 0)) > 0:
                    pending_auths.add(str(e["entry_sha256"]))
            elif kind == "actual":
                auth_ref = str(e.get("authorization_ref") or "")
                pending_auths.discard(auth_ref)
                actual = int(e["actual_cents"])
                spent_total += actual
                if e.get("remaining_cents") is not None:
                    last_balance = int(e["remaining_cents"])
        pool = initial_pool if initial_pool is not None else (last_balance or 0)
        total_cap = (pool * 70) // 100
        min_reserve = pool - total_cap
        remaining = last_balance if last_balance is not None else None
        per_run_cap = (remaining // 4) if remaining is not None else 0
        return {
            "provider": provider,
            "balance_read_cents": last_balance,
            "initial_pool_cents": initial_pool,
            "spent_cents": spent_total,
            "per_run_cap_cents": per_run_cap,
            "total_spend_cap_cents": total_cap,
            "min_reserve_cents": min_reserve,
            "pending_reconciliations": sorted(pending_auths),
        }

    def record_balance_read(
        self,
        *,
        provider: str,
        account_label: str,
        balance_cents: int,
        initial_pool_cents: int | None = None,
    ) -> dict[str, Any]:
        if type(balance_cents) is not int or balance_cents < 0:
            raise BudgetViolationError("balance_cents must be a non-negative integer")
        if initial_pool_cents is not None and (type(initial_pool_cents) is not int or initial_pool_cents < balance_cents):
            raise BudgetViolationError("initial_pool_cents must be >= balance_cents")
        return self._append({
            "kind": "balance_read",
            "provider": provider,
            "account": account_label,
            "balance_cents": balance_cents,
            "initial_pool_cents": initial_pool_cents,
        })

    def authorize_spend(
        self,
        *,
        provider: str,
        experiment_id: str,
        estimate_cents: int,
        question: str,
        free_baseline_sufficient: bool,
        redundant_of: str | None,
        approval_token: str,
    ) -> dict[str, Any]:
        """Enforce all pre-spend gates before permitting any paid call."""
        if type(estimate_cents) is not int or estimate_cents < 0:
            raise BudgetViolationError("estimate_cents must be a non-negative integer")
        if not question.strip():
            raise BudgetViolationError("a concrete research/engineering question is required")
        if redundant_of is not None:
            raise BudgetViolationError(f"redundant run blocked (already answered by {redundant_of})")

        state = self.summary(provider)
        if estimate_cents == 0:
            return self._append({
                "kind": "authorize",
                "provider": provider,
                "experiment_id": experiment_id,
                "estimate_cents": 0,
                "question": question,
                "free_baseline_sufficient": free_baseline_sufficient,
                "approval_token_sha256": _sha256_hex(approval_token.encode()) if approval_token else None,
                "cap_cents": 0,
                "remaining_before_cents": state["balance_read_cents"],
            })

        if free_baseline_sufficient:
            raise BudgetViolationError("free baseline is sufficient; paid execution refused")
        if state["balance_read_cents"] is None:
            raise BudgetViolationError(f"balance has not been read for provider {provider!r}")
        if state["pending_reconciliations"]:
            raise BudgetViolationError(
                "previous paid authorization has not recorded actual spend and evaluation yet"
            )
        if not approval_token.strip():
            raise BudgetViolationError("explicit operator approval_token is required for paid execution")

        rem = int(state["balance_read_cents"])
        per_run_cap = rem // 4
        total_cap = int(state["total_spend_cap_cents"])
        min_reserve = int(state["min_reserve_cents"])
        spent = int(state["spent_cents"])

        if estimate_cents > per_run_cap:
            raise BudgetViolationError(
                f"estimate {estimate_cents}c exceeds 25% per-experiment cap ({per_run_cap}c)"
            )
        if spent + estimate_cents > total_cap:
            raise BudgetViolationError(
                f"cumulative spend {spent + estimate_cents}c exceeds 70% cap ({total_cap}c)"
            )
        if rem - estimate_cents < min_reserve:
            raise BudgetViolationError(
                f"remaining balance {rem - estimate_cents}c violates 30% reserve floor ({min_reserve}c)"
            )

        return self._append({
            "kind": "authorize",
            "provider": provider,
            "experiment_id": experiment_id,
            "estimate_cents": estimate_cents,
            "question": question,
            "free_baseline_sufficient": False,
            "approval_token_sha256": _sha256_hex(approval_token.encode("utf-8")),
            "cap_cents": per_run_cap,
            "remaining_before_cents": rem,
        })

    def record_actual_spend(
        self,
        *,
        provider: str,
        experiment_id: str,
        authorization_ref: str,
        actual_cents: int,
        evaluation_note: str,
    ) -> dict[str, Any]:
        if type(actual_cents) is not int or actual_cents < 0:
            raise BudgetViolationError("actual_cents must be a non-negative integer")
        if not evaluation_note.strip():
            raise BudgetViolationError("evaluation_note is required when closing a spend record")
        state = self.summary(provider)
        bal = state["balance_read_cents"]
        new_rem = (int(bal) - actual_cents) if bal is not None else None
        if new_rem is not None and new_rem < 0:
            new_rem = 0
        return self._append({
            "kind": "actual",
            "provider": provider,
            "experiment_id": experiment_id,
            "authorization_ref": authorization_ref,
            "actual_cents": actual_cents,
            "remaining_cents": new_rem,
            "evaluation_note": evaluation_note,
        })


@dataclass(frozen=True)
class SignedReceipt:
    """RFC 8785 + Ed25519 signed execution receipt carrying explicit R6 tier & R7 notice."""

    schema: str
    tier: ExecutionTier
    integrity_notice: str
    payload: dict[str, Any]
    payload_sha256: str
    algorithm: str
    key_id: str
    public_key_hex: str
    signature_hex: str
    verification_command: str

    @classmethod
    def create(
        cls,
        *,
        payload: dict[str, Any],
        tier: str | ExecutionTier,
        hardware: bool,
        cloud: bool = False,
        noisy: bool = False,
        replicated: bool = False,
        private_key: Ed25519PrivateKey | None = None,
        receipt_filename: str = "receipt.json",
    ) -> SignedReceipt:
        valid_tier = validate_tier_for_backend(
            tier, hardware=hardware, cloud=cloud, noisy=noisy, replicated=replicated
        )
        key = private_key or Ed25519PrivateKey.generate()
        pub_raw = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
        pub_hex = pub_raw.hex()
        key_id = _sha256_hex(pub_raw)

        signed_body = {
            "schema": RECEIPT_SCHEMA,
            "tier": valid_tier.value,
            "integrity_notice": R7_INTEGRITY_NOTICE,
            "payload": payload,
        }
        canonical = jcs_dumps(signed_body)
        payload_sha256 = _sha256_hex(canonical)
        sig_hex = key.sign(RECEIPT_DOMAIN + canonical).hex()
        cmd = (
            f"python -m horus.research.contracts verify-receipt "
            f"{shlex.quote(receipt_filename)} --pubkey-hex {pub_hex}"
        )
        return cls(
            schema=RECEIPT_SCHEMA,
            tier=valid_tier,
            integrity_notice=R7_INTEGRITY_NOTICE,
            payload=payload,
            payload_sha256=payload_sha256,
            algorithm="ed25519",
            key_id=key_id,
            public_key_hex=pub_hex,
            signature_hex=sig_hex,
            verification_command=cmd,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "tier": self.tier.value,
            "integrity_notice": self.integrity_notice,
            "payload": self.payload,
            "payload_sha256": self.payload_sha256,
            "algorithm": self.algorithm,
            "key_id": self.key_id,
            "public_key_hex": self.public_key_hex,
            "signature_hex": self.signature_hex,
            "verification_command": self.verification_command,
        }

    def write(self, path: Path) -> Path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(self.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
        return target

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SignedReceipt:
        return cls(
            schema=str(data["schema"]),
            tier=parse_tier(str(data["tier"])),
            integrity_notice=str(data["integrity_notice"]),
            payload=dict(data["payload"]),
            payload_sha256=str(data["payload_sha256"]),
            algorithm=str(data["algorithm"]),
            key_id=str(data["key_id"]),
            public_key_hex=str(data["public_key_hex"]),
            signature_hex=str(data["signature_hex"]),
            verification_command=str(data["verification_command"]),
        )

    def verify(self, expected_pubkey_hex: str | None = None) -> bool:
        if self.schema != RECEIPT_SCHEMA or self.algorithm != "ed25519":
            raise ContractViolationError("unsupported receipt schema or signature algorithm")
        parse_tier(self.tier)
        if R7_INTEGRITY_NOTICE not in self.integrity_notice:
            raise ContractViolationError("missing R7 integrity notice")

        pub_hex = expected_pubkey_hex or self.public_key_hex
        if expected_pubkey_hex and expected_pubkey_hex.lower() != self.public_key_hex.lower():
            raise ContractViolationError("public key mismatch against trusted key")
        pub_raw = bytes.fromhex(pub_hex)
        if _sha256_hex(pub_raw) != self.key_id:
            raise ContractViolationError("key_id does not match public key")

        signed_body = {
            "schema": self.schema,
            "tier": self.tier.value,
            "integrity_notice": self.integrity_notice,
            "payload": self.payload,
        }
        canonical = jcs_dumps(signed_body)
        if _sha256_hex(canonical) != self.payload_sha256:
            raise ContractViolationError("payload SHA-256 digest mismatch")
        try:
            Ed25519PublicKey.from_public_bytes(pub_raw).verify(
                bytes.fromhex(self.signature_hex),
                RECEIPT_DOMAIN + canonical,
            )
        except (InvalidSignature, ValueError) as exc:
            raise ContractViolationError(f"invalid Ed25519 signature: {exc}") from exc
        return True


class ProvenanceArchive:
    """Writes and verifies atomic content-addressed provenance directories."""

    @staticmethod
    def capture_environment_lock() -> dict[str, Any]:
        return {
            "horus_version": HORUS_VERSION,
            "python_version": platform.python_version(),
            "platform": platform.platform(),
            "captured_at": datetime.now(UTC).isoformat(),
        }

    @classmethod
    def write_bundle(
        cls,
        bundle_dir: Path,
        *,
        manifest: ExperimentManifest,
        raw_counts: dict[str, Any],
        analysis_code_sha256: str,
        receipt: SignedReceipt,
        extra_files: dict[str, bytes] | None = None,
    ) -> dict[str, Any]:
        out = Path(bundle_dir).resolve()
        out.mkdir(parents=True, exist_ok=True)
        files_to_write: dict[str, bytes] = {
            "manifest.json": (json.dumps(manifest.to_dict(), indent=2, sort_keys=True) + "\n").encode("utf-8"),
            "raw_counts.json": (json.dumps(raw_counts, indent=2, sort_keys=True) + "\n").encode("utf-8"),
            "environment_lock.json": (
                json.dumps(cls.capture_environment_lock(), indent=2, sort_keys=True) + "\n"
            ).encode("utf-8"),
            "analysis_hash.txt": (analysis_code_sha256.strip() + "\n").encode("utf-8"),
            "receipt.json": (json.dumps(receipt.to_dict(), indent=2, sort_keys=True) + "\n").encode("utf-8"),
        }
        for name, data in (extra_files or {}).items():
            files_to_write[name] = data

        digests: dict[str, str] = {}
        for rel_name, content in files_to_write.items():
            target = out / rel_name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            digests[rel_name] = _sha256_hex(content)

        index = {
            "manifest_sha256": manifest.manifest_sha256(),
            "tier": receipt.tier.value,
            "files": digests,
        }
        (out / "archive_index.json").write_bytes(
            (json.dumps(index, indent=2, sort_keys=True) + "\n").encode("utf-8")
        )
        return index

    @staticmethod
    def verify_bundle(bundle_dir: Path, *, expected_pubkey_hex: str | None = None) -> dict[str, Any]:
        root = Path(bundle_dir).resolve()
        index = json.loads((root / "archive_index.json").read_text(encoding="utf-8"))
        for rel_name, expected_sha in index["files"].items():
            fpath = root / rel_name
            if not fpath.is_file() or _sha256_hex(fpath.read_bytes()) != expected_sha:
                raise ContractViolationError(f"provenance archive file tampered or missing: {rel_name}")
        receipt = SignedReceipt.from_dict(json.loads((root / "receipt.json").read_text(encoding="utf-8")))
        receipt.verify(expected_pubkey_hex=expected_pubkey_hex)
        return index


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m horus.research.contracts")
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("verify-receipt", help="Verify a HORUS RFC 8785 / Ed25519 receipt")
    v.add_argument("receipt_path")
    v.add_argument("--pubkey-hex", default=None)
    args = parser.parse_args(argv)
    if args.cmd == "verify-receipt":
        try:
            data = json.loads(Path(args.receipt_path).read_text(encoding="utf-8"))
            rcpt = SignedReceipt.from_dict(data)
            rcpt.verify(expected_pubkey_hex=args.pubkey_hex)
            print(
                f"OK: receipt valid | tier={rcpt.tier.value} | key_id={rcpt.key_id[:16]}... | "
                f"payload_sha256={rcpt.payload_sha256}"
            )
            print(rcpt.integrity_notice)
            return 0
        except (OSError, KeyError, ValueError, ContractViolationError) as exc:
            print(f"ERROR: receipt verification failed: {exc}", file=sys.stderr)
            return 1
    return 1


if __name__ == "__main__":
    raise SystemExit(_cli())
