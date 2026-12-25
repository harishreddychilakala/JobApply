"""Authenticated status route for the optional Telegram Bot integration."""

from datetime import datetime

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.core.logging import redact_sensitive_text
from app.database.session import get_db
from app.models.job import Job
from app.models.user import User

router = APIRouter(prefix="/telegram", tags=["Telegram Bot"])


class TelegramStatusResponse(BaseModel):
    """Secret-free operational state of Telegram bot integration."""

    configured: bool
    token_configured: bool
    owner_configured: bool
    polling_enabled: bool
    polling_running: bool
    mode: str = "long_polling"
    gemini_configured: bool
    telegram_jobs_count: int
    bot_username: str | None = None
    started_at: datetime | None = None
    last_poll_at: datetime | None = None
    last_error: str | None = None
    processed_updates: int = 0


@router.get(
    "/status",
    response_model=TelegramStatusResponse,
    summary="Get Telegram bot configuration and long-polling status",
)
def read_telegram_status(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> TelegramStatusResponse:
    worker = getattr(request.app.state, "telegram_worker", None)
    snapshot = worker.snapshot() if worker is not None else None

    telegram_jobs_count = int(
        db.scalar(
            select(func.count(Job.id)).where(
                Job.user_id == current_user.id,
                Job.source == "telegram",
            )
        )
        or 0
    )

    return TelegramStatusResponse(
        configured=settings.is_telegram_configured,
        token_configured=bool(settings.telegram_bot_token),
        owner_configured=settings.parsed_telegram_owner_user_id is not None,
        polling_enabled=settings.telegram_polling_enabled,
        polling_running=snapshot.running if snapshot is not None else False,
        mode="long_polling",
        gemini_configured=settings.is_gemini_configured,
        telegram_jobs_count=telegram_jobs_count,
        bot_username=snapshot.bot_username if snapshot is not None else None,
        started_at=snapshot.started_at if snapshot is not None else None,
        last_poll_at=snapshot.last_poll_at if snapshot is not None else None,
        last_error=redact_sensitive_text(snapshot.last_error) if snapshot and snapshot.last_error else None,
        processed_updates=snapshot.processed_updates if snapshot is not None else 0,
    )
