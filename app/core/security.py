"""Security utilities: Argon2id password hashing, JWT tokens, and CSRF tokens."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hmac
import secrets
from typing import Any
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
import jwt
from jwt import InvalidTokenError

from app.core.config import Settings

_password_hasher = PasswordHasher()


class TokenValidationError(Exception):
    """Raised when a JWT access token cannot be verified."""


class SecurityConfigError(Exception):
    """Raised when required authentication secrets are missing."""


@dataclass(frozen=True)
class AccessTokenData:
    """Decoded claims extracted from a verified JWT access token."""

    subject: str
    user_id: int
    jti: str
    expires_at: datetime


def hash_password(plain_password: str) -> str:
    """Hash a plain-text password using Argon2id."""
    return _password_hasher.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plain-text password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, plain_password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def password_needs_rehash(password_hash: str) -> bool:
    """Return True if an Argon2 hash should be upgraded to current parameters."""
    try:
        return _password_hasher.check_needs_rehash(password_hash)
    except (InvalidHashError, VerificationError):
        return False


def generate_csrf_token() -> str:
    """Generate a cryptographically secure random CSRF token."""
    return secrets.token_urlsafe(32)


def constant_time_equals(expected: str, provided: str) -> bool:
    """Compare two secrets in constant time."""
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8"))


def create_access_token(user_id: int, settings: Settings) -> tuple[str, AccessTokenData]:
    """Create a signed JWT access token containing user id, jti, and expiry."""
    if not settings.is_secret_key_configured:
        raise SecurityConfigError(
            "SECRET_KEY is not configured. Set SECRET_KEY in backend/.env."
        )

    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.access_token_expire_minutes)
    jti = uuid4().hex

    payload: dict[str, Any] = {
        "sub": str(user_id),
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "type": "access",
    }

    encoded = jwt.encode(
        payload,
        settings.secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return encoded, AccessTokenData(
        subject=str(user_id),
        user_id=user_id,
        jti=jti,
        expires_at=expires_at,
    )


def decode_access_token(token: str, settings: Settings) -> AccessTokenData:
    """Decode and strictly verify a JWT access token."""
    if not settings.is_secret_key_configured:
        raise SecurityConfigError(
            "SECRET_KEY is not configured. Set SECRET_KEY in backend/.env."
        )

    try:
        payload = jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "jti", "exp", "iat", "type"]},
        )
    except InvalidTokenError as exc:
        raise TokenValidationError("Invalid or expired authentication token.") from exc

    if payload.get("type") != "access":
        raise TokenValidationError("Invalid token type.")

    raw_sub = payload.get("sub")
    raw_jti = payload.get("jti")
    raw_exp = payload.get("exp")

    if not isinstance(raw_sub, str) or not raw_sub.isdigit():
        raise TokenValidationError("Invalid token subject.")
    if not isinstance(raw_jti, str) or not raw_jti:
        raise TokenValidationError("Invalid token identifier.")
    if not isinstance(raw_exp, (int, float)):
        raise TokenValidationError("Invalid token expiration.")

    return AccessTokenData(
        subject=raw_sub,
        user_id=int(raw_sub),
        jti=raw_jti,
        expires_at=datetime.fromtimestamp(raw_exp, tz=timezone.utc),
    )
