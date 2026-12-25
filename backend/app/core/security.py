from __future__ import annotations

import base64
import hashlib
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

SENSITIVE_KEYS: frozenset[str] = frozenset(
    {
        "authorization",
        "cookie",
        "set-cookie",
        "password",
        "password_hash",
        "token",
        "token_hash",
        "access_token",
        "bearer",
        "confirmation_id",
        "confirmation_hash",
        "api_key",
        "google_api_key",
        "groq_api_key",
        "openrouter_api_key",
        "app_secret_key",
        "email",
        "allergens",
        "address_text",
        "lat",
        "lng",
    }
)

DISABLED_PASSWORD_SENTINEL = "!"  # noqa: S105
_REDACTED = "[REDACTED]"

_password_hasher = PasswordHasher()


@lru_cache(maxsize=1)
def _dummy_password_hash() -> str:
    """Lazy-compute dummy Argon2id hash so non-auth cold starts skip KDF work."""
    return _password_hasher.hash("twiggy-timing-mitigation-dummy-secret")


def hash_password(plain_password: str) -> str:
    return _password_hasher.hash(plain_password)


def verify_password(password_hash: str, plain_password: str) -> bool:
    if not password_hash or password_hash == DISABLED_PASSWORD_SENTINEL:
        verify_dummy_password(plain_password)
        return False
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def verify_dummy_password(plain_password: str) -> None:
    try:
        _password_hasher.verify(_dummy_password_hash(), plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return


def generate_bearer_token() -> str:
    return f"twg_{secrets.token_urlsafe(32)}"


def generate_confirmation_id() -> str:
    return f"cfm_{secrets.token_urlsafe(24)}"


def generate_order_id() -> str:
    stamp = datetime.now(tz=UTC).strftime("%Y%m%d%H%M%S")
    suffix = secrets.token_hex(4).upper()
    return f"ORD-{stamp}-{suffix}"


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _fernet_for_secret(secret: str) -> Fernet:
    key = base64.urlsafe_b64encode(hashlib.sha256(secret.encode("utf-8")).digest())
    return Fernet(key)


def encrypt_ephemeral_token(value: str, secret: str) -> str:
    """Encrypt an ephemeral confirmation_id at rest inside the conversation state slot."""
    return _fernet_for_secret(secret).encrypt(value.encode("utf-8")).decode("ascii")


def decrypt_ephemeral_token(ciphertext: str, secret: str) -> str | None:
    try:
        return _fernet_for_secret(secret).decrypt(ciphertext.encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError):
        return None


def compute_address_hash(address_text: str, lat: float, lng: float) -> str:
    normalized = f"{address_text.strip().lower()}|{lat:.5f}|{lng:.5f}"
    return sha256_hex(normalized)


def escape_like(term: str) -> str:
    """Escape SQL LIKE wildcards so user input is matched literally with ESCAPE '\\'."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def redact_dict(data: Mapping[str, Any] | None) -> dict[str, Any]:
    """Recursively redact sensitive keys before writing audit log metadata."""
    if not data:
        return {}
    cleaned: dict[str, Any] = {}
    for key, value in data.items():
        if key.lower() in SENSITIVE_KEYS:
            cleaned[key] = _REDACTED
        elif isinstance(value, Mapping):
            cleaned[key] = redact_dict(value)
        elif isinstance(value, (list, tuple)):
            cleaned[key] = [
                redact_dict(item) if isinstance(item, Mapping) else item for item in value
            ]
        else:
            cleaned[key] = value
    return cleaned
