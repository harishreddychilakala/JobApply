"""FastAPI dependencies for authentication and CSRF protection."""

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.security import (
    AccessTokenData,
    SecurityConfigError,
    TokenValidationError,
    constant_time_equals,
    decode_access_token,
)
from app.database.session import get_db
from app.models.user import RevokedToken, User

SAFE_HTTP_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})


def extract_request_token(
    request: Request,
    settings: Settings,
) -> tuple[str | None, bool]:
    """Return (token, from_cookie) preferring Authorization Bearer header if present."""
    auth_header = request.headers.get("Authorization")
    if auth_header:
        parts = auth_header.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
            return parts[1].strip(), False
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Authorization header format.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    cookie_token = request.cookies.get(settings.access_cookie_name)
    if cookie_token:
        return cookie_token, True

    return None, False


def enforce_csrf_if_cookie_auth(
    request: Request,
    from_cookie: bool,
    settings: Settings,
) -> None:
    """Enforce double-submit CSRF header on mutating cookie-authenticated requests."""
    if not from_cookie or request.method.upper() in SAFE_HTTP_METHODS:
        return

    csrf_cookie = request.cookies.get(settings.csrf_cookie_name, "")
    csrf_header = request.headers.get(settings.csrf_header_name, "")
    if not constant_time_equals(csrf_cookie, csrf_header):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid or missing CSRF token.",
        )


def get_token_data(
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AccessTokenData:
    """Validate the request's JWT and ensure it has not been revoked."""
    token, from_cookie = extract_request_token(request, settings)
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    enforce_csrf_if_cookie_auth(request, from_cookie, settings)

    try:
        token_data = decode_access_token(token, settings)
    except SecurityConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except TokenValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    revoked = db.scalar(
        select(RevokedToken.id).where(RevokedToken.jti == token_data.jti).limit(1)
    )
    if revoked is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has been revoked.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return token_data


def get_current_user(
    token_data: AccessTokenData = Depends(get_token_data),
    db: Session = Depends(get_db),
) -> User:
    """Return the active authenticated owner user record."""
    user = db.get(User, token_data.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authenticated account is inactive or no longer exists.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user
