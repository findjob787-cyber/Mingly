"""
AES-256-GCM field-level encryption for data at rest.

  encrypt_text / decrypt_text  — random 96-bit nonce per value, 128-bit auth
                                 tag; output is "v1:" + base64(nonce|ct|tag).
  EncryptedString              — (database/orm.py) column type that encrypts on write
                                 and decrypts on read, transparently. Anyone
                                 reading the database (a database
                                 dashboard, a leaked backup, a query) sees only ciphertext.
  blind_index                  — HMAC-SHA256 of a normalized value, so exact-
                                 match lookups (login by phone, unique email)
                                 still work without decrypting every row.

Keys come from .env: DATA_ENCRYPTION_KEY and BLIND_INDEX_KEY, both 32 random
bytes base64-encoded (= AES-256 / HMAC-256 key size).
"""
import base64
import hashlib
import hmac
import os
from functools import lru_cache

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from src.config import get_settings

_PREFIX = "v1:"


def _decode_key(raw: str, name: str) -> bytes:
    if not raw:
        settings = get_settings()
        if settings.app_env != "development":
            raise RuntimeError(f"{name} is not set in .env (32 random bytes, base64).")
        print(f"[DEV] {name} not set — using a throwaway key; encrypted data is lost on restart.")
        return os.urandom(32)
    key = base64.b64decode(raw.strip())
    if len(key) != 32:
        raise RuntimeError(f"{name} must decode to exactly 32 bytes (AES-256). Got {len(key)}.")
    return key


@lru_cache
def _aes() -> AESGCM:
    return AESGCM(_decode_key(get_settings().data_encryption_key, "DATA_ENCRYPTION_KEY"))


@lru_cache
def _blind_key() -> bytes:
    return _decode_key(get_settings().blind_index_key, "BLIND_INDEX_KEY")


def encrypt_text(plaintext: str, aad: bytes | None = None) -> str:
    nonce = os.urandom(12)
    ct = _aes().encrypt(nonce, plaintext.encode("utf-8"), aad)
    return _PREFIX + base64.b64encode(nonce + ct).decode("ascii")


def decrypt_text(ciphertext: str, aad: bytes | None = None) -> str:
    if not ciphertext.startswith(_PREFIX):
        return "[unavailable]"
    try:
        raw = base64.b64decode(ciphertext[len(_PREFIX):])
        return _aes().decrypt(raw[:12], raw[12:], aad).decode("utf-8")
    except (InvalidTag, ValueError):
        return "[unavailable — encryption key changed]"


def blind_index(value: str) -> str:
    """Deterministic keyed hash for equality lookups on encrypted columns."""
    return hmac.new(_blind_key(), value.strip().lower().encode("utf-8"), hashlib.sha256).hexdigest()


def encrypt_bytes(data: bytes, aad: bytes | None = None) -> bytes:
    """Binary variant for files: nonce(12) | ciphertext+tag."""
    nonce = os.urandom(12)
    return nonce + _aes().encrypt(nonce, data, aad)


def decrypt_bytes(blob: bytes, aad: bytes | None = None) -> bytes:
    return _aes().decrypt(blob[:12], blob[12:], aad)
