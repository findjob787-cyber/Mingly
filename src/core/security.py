"""
Security primitives: OTP generation/hashing and JWT issuing/verification.

OTP design notes (read before changing anything here):
- OTPs are never stored in plaintext anywhere (not in the database, not in logs).
  We store salted-hash(otp) + salt, and compare using a constant-time
  comparison so timing attacks can't leak the correct digits one at a time.
- Phone numbers are normalized before they're used as cache keys so
  "+91 98765 43210" and "919876543210" hit the same OTP record.
"""
import hashlib
import hmac
import re
import secrets
import string
from datetime import datetime, timedelta, timezone
from typing import Any

from jose import JWTError, jwt

from src.config import get_settings

settings = get_settings()


# --------------------------------------------------------------------------
# Phone number normalization
# --------------------------------------------------------------------------
def normalize_phone(raw_phone: str) -> str:
    """
    Strip everything but digits and a leading '+', so cache keys are stable
    AND so what we hand to Twilio is valid E.164 (which Twilio requires —
    sending a bare 10-digit number with no country code is what produces
    Twilio's "Invalid or disallowed parameters" error on the /Messages API).

    If the user didn't type a '+', we assume a bare 10-digit number is
    Indian and prefix +91. Adjust DEFAULT_COUNTRY_CODE if you're targeting
    a different country.
    """
    raw_phone = raw_phone.strip()
    has_plus = raw_phone.startswith("+")
    digits = re.sub(r"\D", "", raw_phone)

    if has_plus:
        return f"+{digits}"

    DEFAULT_COUNTRY_CODE = "91"
    if len(digits) == 10:
        return f"+{DEFAULT_COUNTRY_CODE}{digits}"
    # Already has a country code typed without '+' (e.g. "919876543210")
    return f"+{digits}"


# --------------------------------------------------------------------------
# Email normalization
# --------------------------------------------------------------------------
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def normalize_email(raw_email: str) -> str:
    """Trim + lowercase, so cache keys and uniqueness checks are stable."""
    return raw_email.strip().lower()


def is_valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match(email))


# --------------------------------------------------------------------------
# Passwords (scrypt: memory-hard, in the standard library - no extra deps)
# --------------------------------------------------------------------------
_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2 ** 14, 8, 1
PASSWORD_MIN = 8


def password_problem(password: str) -> str | None:
    """A human-readable reason the password is too weak, or None if it's fine."""
    if len(password) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters."
    if len(password) > 128:
        return "Use at most 128 characters."
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        return "Use at least one letter and one number."
    return None


def hash_password(password: str) -> str:
    import base64

    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    b64 = lambda b: base64.b64encode(b).decode()  # noqa: E731
    return f"scrypt${_SCRYPT_N}${_SCRYPT_R}${_SCRYPT_P}${b64(salt)}${b64(digest)}"


def verify_password(password: str, stored: str | None) -> bool:
    import base64

    if not stored or not stored.startswith("scrypt$"):
        # Same work as a real check, so timing doesn't reveal "no password set".
        hashlib.scrypt(password.encode(), salt=b"0" * 16, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
        return False
    try:
        _, n, r, p, salt, digest = stored.split("$")
        got = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p), dklen=32)
        return hmac.compare_digest(got, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


# --------------------------------------------------------------------------
# OTP generation + hashing
# --------------------------------------------------------------------------
def generate_otp(length: int | None = None) -> str:
    """Cryptographically secure numeric OTP. Avoids e.g. random.randint."""
    length = length or settings.otp_length
    return "".join(secrets.choice(string.digits) for _ in range(length))


def hash_otp(otp: str, salt: str) -> str:
    """Salted SHA-256 hash of the OTP. Stored instead of the raw OTP."""
    return hashlib.sha256(f"{salt}:{otp}".encode("utf-8")).hexdigest()


def generate_salt() -> str:
    return secrets.token_hex(16)


def verify_otp_hash(otp_candidate: str, salt: str, expected_hash: str) -> bool:
    """Constant-time comparison to prevent timing side-channels."""
    candidate_hash = hash_otp(otp_candidate, salt)
    return hmac.compare_digest(candidate_hash, expected_hash)


# --------------------------------------------------------------------------
# JWT access / refresh tokens
# --------------------------------------------------------------------------
def _create_token(subject: str, expires_delta: timedelta, token_type: str, extra: dict[str, Any] | None = None) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {
        "sub": subject,
        "type": token_type,
        "iat": now,
        "exp": now + expires_delta,
        "jti": secrets.token_hex(8),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_access_token(user_id: str, extra: dict[str, Any] | None = None) -> str:
    return _create_token(
        subject=user_id,
        expires_delta=timedelta(minutes=settings.access_token_expire_minutes),
        token_type="access",
        extra=extra,
    )


def create_refresh_token(user_id: str) -> str:
    return _create_token(
        subject=user_id,
        expires_delta=timedelta(days=settings.refresh_token_expire_days),
        token_type="refresh",
    )


def decode_token(token: str) -> dict[str, Any]:
    """Raises jose.JWTError on invalid/expired token — callers should catch it."""
    return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])


def decode_token_safe(token: str) -> dict[str, Any] | None:
    try:
        return decode_token(token)
    except JWTError:
        return None
