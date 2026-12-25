"""Authentication business logic for the single-owner JobPilot AI account."""

from datetime import datetime, timezone
import logging

from fastapi import HTTPException, status
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.security import (
    AccessTokenData,
    SecurityConfigError,
    constant_time_equals,
    create_access_token,
    hash_password,
    password_needs_rehash,
    verify_password,
)
from app.models.agent_settings import AgentSettings
from app.models.preferences import JobPreferences
from app.models.profile import UserProfile
from app.models.user import RevokedToken, User
from app.schemas.auth import InitializeAccountRequest, LoginRequest

logger = logging.getLogger(__name__)

_INIT_ADVISORY_LOCK_ID = 7_421_903


def is_owner_initialized(db: Session) -> bool:
    """Return True when the single owner account already exists."""
    return db.scalar(select(User.id).limit(1)) is not None


def _acquire_init_lock_if_postgres(db: Session) -> None:
    bind = db.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": _INIT_ADVISORY_LOCK_ID})


def initialize_owner_account(
    db: Session,
    payload: InitializeAccountRequest,
    settings: Settings,
) -> tuple[User, str, AccessTokenData]:
    """Create the sole owner account once and initialize default personal records."""
    if not settings.is_secret_key_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SECRET_KEY is not configured. Set SECRET_KEY in backend/.env.",
        )

    if settings.is_setup_token_required:
        if not constant_time_equals(settings.owner_setup_token, payload.setup_token or ""):
            logger.warning(
                "Owner initialization rejected due to invalid setup token.",
                extra={"event": "auth.init_denied"},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Valid setup token is required to initialize the owner account.",
            )

    _acquire_init_lock_if_postgres(db)

    if is_owner_initialized(db):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Owner account has already been initialized. Registration is disabled.",
        )

    user = User(
        email=payload.email.lower(),
        password_hash=hash_password(payload.password),
        is_active=True,
    )
    db.add(user)

    try:
        db.flush()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from exc

    # Initialize linked 1:1 records with safe defaults (agent stays disabled).
    db.add(
        UserProfile(
            user_id=user.id,
            full_name=payload.full_name,
            certifications=[],
            languages=[],
        )
    )
    db.add(
        JobPreferences(
            user_id=user.id,
            desired_roles=[],
            preferred_job_types=[],
            preferred_locations=[],
            preferred_work_modes=[],
            preferred_technologies=[],
            salary_currency="USD",
            minimum_match_score=70,
        )
    )
    db.add(
        AgentSettings(
            user_id=user.id,
            search_frequency_hours=6,
            daily_application_limit=10,
            application_mode="autonomous",
            auto_tailor_resume=True,
            maintain_master_resume=True,
            save_resume_versions=True,
            is_agent_enabled=False,
        )
    )

    db.commit()
    db.refresh(user)

    try:
        token, token_data = create_access_token(user.id, settings)
    except SecurityConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    logger.info("Owner account initialized.", extra={"event": "auth.initialized", "user_id": user.id})
    return user, token, token_data


def authenticate_user(
    db: Session,
    payload: LoginRequest,
    settings: Settings,
) -> tuple[User, str, AccessTokenData]:
    """Authenticate email/password against the owner account using Argon2id."""
    if not settings.is_secret_key_configured:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SECRET_KEY is not configured. Set SECRET_KEY in backend/.env.",
        )

    user = db.scalar(select(User).where(User.email == payload.email.lower()).limit(1))
    if user is None or not verify_password(payload.password, user.password_hash):
        logger.warning("Failed login attempt.", extra={"event": "auth.login_failed"})
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is inactive.",
        )

    if password_needs_rehash(user.password_hash):
        user.password_hash = hash_password(payload.password)
        db.commit()
        db.refresh(user)

    try:
        token, token_data = create_access_token(user.id, settings)
    except SecurityConfigError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    logger.info("Owner authenticated.", extra={"event": "auth.login_succeeded", "user_id": user.id})
    return user, token, token_data


def revoke_token(db: Session, token_data: AccessTokenData) -> None:
    """Persist token JTI in revoked_tokens and prune expired revocation entries."""
    now = datetime.now(timezone.utc)
    db.execute(delete(RevokedToken).where(RevokedToken.expires_at < now))

    existing = db.scalar(
        select(RevokedToken.id).where(RevokedToken.jti == token_data.jti).limit(1)
    )
    if existing is None:
        db.add(RevokedToken(jti=token_data.jti, expires_at=token_data.expires_at))
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
    else:
        db.commit()

    logger.info("Authentication token revoked.", extra={"event": "auth.logout", "user_id": token_data.user_id})
