# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Operator-exclusive asymmetric (Ed25519) mission signing for Node Beta.

The private key is generated and held only in a chmod-600 operator key file;
HORUS verifies with the public key. HMAC-SHA256 remains available as an
explicitly labeled *symmetric* mode (shared key) and is never treated as
equivalent to operator-exclusive asymmetric signing.

Requires the `cryptography` package (present in the qualified osiris venv).
An optional Node Alpha Android-Keystore biometric client is an integration
concern and is intentionally not a core dependency.
"""

from __future__ import annotations

import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

ALG_ED25519 = "Ed25519"
ALG_HMAC = "HMAC-SHA256"  # symmetric shared-key mode; NOT operator-exclusive


class KeyMaterialError(ValueError):
    pass


def generate_keypair(key_file: str | Path) -> tuple[str, str]:
    """Generate an Ed25519 operator keypair; private key written chmod 600.

    Returns (private_key_pem_hex_path, public_key_hex). The private key never
    leaves the operator-controlled file.
    """
    path = Path(key_file)
    if path.exists():
        raise KeyMaterialError(f"key file {path} already exists; refusing to overwrite")
    path.parent.mkdir(parents=True, exist_ok=True)
    priv = Ed25519PrivateKey.generate()
    pem = priv.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    # write private atomically with 0600
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    pub_hex = priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    ).hex()
    return str(path), pub_hex


def load_private_key(key_file: str | Path) -> Ed25519PrivateKey:
    path = Path(key_file)
    if (path.stat().st_mode & 0o077) != 0:
        raise KeyMaterialError(f"operator private key {path} must be chmod 600")
    return serialization.load_pem_private_key(path.read_bytes(), password=None)


def load_public_key_hex(pub_hex: str) -> Ed25519PublicKey:
    return Ed25519PublicKey.from_public_bytes(bytes.fromhex(pub_hex))


def sign_digest(priv: Ed25519PrivateKey, digest_hex: str) -> str:
    return priv.sign(bytes.fromhex(digest_hex)).hex()


def verify_digest(pub: Ed25519PublicKey, digest_hex: str, sig_hex: str) -> bool:
    from cryptography.exceptions import InvalidSignature

    try:
        pub.verify(bytes.fromhex(sig_hex), bytes.fromhex(digest_hex))
        return True
    except InvalidSignature:
        return False
