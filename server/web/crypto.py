"""Encryption at rest for bank and broker tokens (docs/adr/0012 "Secrets").

AES-256-GCM with a random 96-bit nonce per value. The token's name is bound in as associated data, so a
ciphertext moved to another name (say the Plaid token stored as the Alpaca one) fails to decrypt.
"""
from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from django.conf import settings

VERSION = b"\x01"


class TokenKeyError(Exception):
    pass


def _key() -> bytes:
    try:
        key = base64.urlsafe_b64decode(settings.TOKEN_KEY)
    except (ValueError, TypeError) as e:
        raise TokenKeyError("SPARE_TOKEN_KEY is not urlsafe base64") from e
    if len(key) != 32:
        raise TokenKeyError("SPARE_TOKEN_KEY must decode to 32 bytes")
    return key


def encrypt(name: str, plaintext: str) -> bytes:
    nonce = os.urandom(12)
    return VERSION + nonce + AESGCM(_key()).encrypt(nonce, plaintext.encode("utf-8"), name.encode("utf-8"))


def decrypt(name: str, blob: bytes) -> str:
    blob = bytes(blob)
    if len(blob) < 1 + 12 + 16 or blob[:1] != VERSION:
        raise TokenKeyError("not a stored token")
    return AESGCM(_key()).decrypt(blob[1:13], blob[13:], name.encode("utf-8")).decode("utf-8")


def new_key() -> str:
    """A fresh SPARE_TOKEN_KEY value."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
