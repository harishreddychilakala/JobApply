"""Authenticated Notification Center and preferences API routes (Milestone 10)."""

from datetime import datetime
from math import ceil
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import get_current_user
from app.core.config import Settings, get_settings
from app.database.session import get_db
from app.models.notification import Notification
from app.models.user import User
from app.services.notifications.notification_service import (
    create_notification,
    deliver_pending_telegram_notifications,
    get_or_create_notification_preferences,
    get_unread_count,
    mark_all_notifications_read,
    mark_notification_read,
)

router = APIRouter(prefix="/notifications", tags=["Notifications"])


class NotificationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    event_type: str
    title: str
    message: str
    severity: str
    related_job_id: UUID | None
    related_application_id: UUID | None
    is_read: bool
    read_at: datetime | None
    metadata_json: dict[str, Any]
    created_at: datetime


class PaginatedNotificationsResponse(BaseModel):
    items: list[NotificationResponse]
    total: int
    unread_count: int
    page: int
    page_size: int
    total_pages: int


class NotificationPreferencesUpdate(BaseModel):
    in_app_enabled: bool = True
    telegram_enabled: bool = True
    new_job_alerts: bool = True
    application_alerts: bool = True
    failure_security_alerts: bool = True
    min_match_score_alert: float = Field(default=75.0, ge=0.0, le=100.0)


class NotificationPreferencesResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    in_app_enabled: bool
    telegram_enabled: bool
    new_job_alerts: bool
    application_alerts: bool
    failure_security_alerts: bool
    min_match_score_alert: float
    updated_at: datetime


@router.get("", response_model=PaginatedNotificationsResponse)
def list_notifications(
    event_type: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    unread_only: bool = Query(default=False),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedNotificationsResponse:
    query = select(Notification).where(Notification.user_id == current_user.id)
    count_query = select(func.count(Notification.id)).where(Notification.user_id == current_user.id)
    if event_type:
        query = query.where(Notification.event_type == event_type)
        count_query = count_query.where(Notification.event_type == event_type)
    if severity:
        query = query.where(Notification.severity == severity)
        count_query = count_query.where(Notification.severity == severity)
    if unread_only:
        query = query.where(Notification.is_read.is_(False))
        count_query = count_query.where(Notification.is_read.is_(False))

    total = int(db.scalar(count_query) or 0)
    offset = (page - 1) * page_size
    items = list(
        db.scalars(
            query.order_by(Notification.created_at.desc()).offset(offset).limit(page_size)
        ).all()
    )
    return PaginatedNotificationsResponse(
        items=[NotificationResponse.model_validate(i) for i in items],
        total=total,
        unread_count=get_unread_count(db, current_user.id),
        page=page,
        page_size=page_size,
        total_pages=max(1, ceil(total / page_size)) if total else 1,
    )


@router.get("/unread-count")
def read_unread_count(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    return {"unread_count": get_unread_count(db, current_user.id)}


@router.post("/{notification_id}/read", response_model=NotificationResponse)
def mark_read(
    notification_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationResponse:
    notif = mark_notification_read(db, current_user.id, notification_id)
    if notif is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notification not found.",
        )
    return NotificationResponse.model_validate(notif)


@router.post("/read-all")
def mark_all_read(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, int]:
    updated = mark_all_notifications_read(db, current_user.id)
    return {"marked_read": updated, "unread_count": 0}


@router.get("/preferences", response_model=NotificationPreferencesResponse)
def read_preferences(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationPreferencesResponse:
    prefs = get_or_create_notification_preferences(db, current_user.id)
    return NotificationPreferencesResponse.model_validate(prefs)


@router.put("/preferences", response_model=NotificationPreferencesResponse)
def save_preferences(
    payload: NotificationPreferencesUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> NotificationPreferencesResponse:
    prefs = get_or_create_notification_preferences(db, current_user.id)
    for field, value in payload.model_dump().items():
        setattr(prefs, field, value)
    db.commit()
    db.refresh(prefs)
    return NotificationPreferencesResponse.model_validate(prefs)


@router.post("/test")
async def send_test_notification(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> dict[str, Any]:
    notif = create_notification(
        db,
        current_user.id,
        settings,
        event_type="security_auth_event",
        title="Test Notification",
        message="This is a test alert verifying your in-app and Telegram notification channels.",
        severity="info",
    )
    tg_stats = await deliver_pending_telegram_notifications(db, settings, batch_size=5)
    return {
        "created": notif is not None,
        "notification_id": str(notif.id) if notif else None,
        "telegram_delivery": tg_stats,
    }
