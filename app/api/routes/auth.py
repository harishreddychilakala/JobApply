"""Authentication routes for single-owner initialization, login, logout, and session check."""

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user, get_token_data
from app.core.config import Settings, get_settings
from app.core.security import AccessTokenData, generate_csrf_token
from app.database.session import get_db
from app.models.user import User
from app.schemas.auth import (
    AuthSessionResponse,
    AuthStatusResponse,
    InitializeAccountRequest,
    LoginRequest,
    MessageResponse,
    UserResponse,
)
from app.services.auth_service import (
    authenticate_user,
    initialize_owner_account,
    is_owner_initialized,
    revoke_token,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _set_auth_cookies(
    response: Response,
    access_token: str,
    csrf_token: str,
    settings: Settings,
) -> None:
    max_age = settings.access_token_expire_minutes * 60
    response.set_cookie(
        key=settings.access_cookie_name,
        value=access_token,
        max_age=max_age,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )
    response.set_cookie(
        key=settings.csrf_cookie_name,
        value=csrf_token,
        max_age=max_age,
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=settings.access_cookie_name,
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
    )
    response.delete_cookie(
        key=settings.csrf_cookie_name,
        path="/",
        httponly=False,
        secure=settings.cookie_secure,
        samesite="lax",
    )


def _build_session_response(
    response: Response,
    user: User,
    access_token: str,
    token_data: AccessTokenData,
    settings: Settings,
) -> AuthSessionResponse:
    csrf_token = generate_csrf_token()
    _set_auth_cookies(response, access_token, csrf_token, settings)
    now = datetime.now(timezone.utc)
    expires_in = max(0, int((token_data.expires_at - now).total_seconds()))
    return AuthSessionResponse(
        user=UserResponse.model_validate(user),
        csrf_token=csrf_token,
        expires_at=token_data.expires_at,
        expires_in_seconds=expires_in,
    )


@router.get(
    "/status",
    response_model=AuthStatusResponse,
    summary="Check whether owner account is initialized",
)
def read_auth_status(
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthStatusResponse:
    return AuthStatusResponse(
        initialized=is_owner_initialized(db),
        setup_token_required=settings.is_setup_token_required,
    )


@router.post(
    "/initialize",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Initialize the single owner account (one-time only)",
)
def initialize_account(
    payload: InitializeAccountRequest,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    user, access_token, token_data = initialize_owner_account(db, payload, settings)
    return _build_session_response(response, user, access_token, token_data, settings)


@router.post(
    "/login",
    response_model=AuthSessionResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate with email and password",
)
def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> AuthSessionResponse:
    user, access_token, token_data = authenticate_user(db, payload, settings)
    return _build_session_response(response, user, access_token, token_data, settings)


@router.post(
    "/logout",
    response_model=MessageResponse,
    status_code=status.HTTP_200_OK,
    summary="Revoke active session token and clear auth cookies",
)
def logout(
    response: Response,
    token_data: AccessTokenData = Depends(get_token_data),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> MessageResponse:
    revoke_token(db, token_data)
    _clear_auth_cookies(response, settings)
    return MessageResponse(message="Logged out successfully.")


@router.get(
    "/me",
    response_model=UserResponse,
    status_code=status.HTTP_200_OK,
    summary="Get the currently authenticated owner account",
)
def read_me(current_user: User = Depends(get_current_user)) -> UserResponse:
    return UserResponse.model_validate(current_user)
