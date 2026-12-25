"""ORM models for Milestone 10 Notifications, Preferences, Deliveries, and Worker Heartbeats."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")

NOTIFICATION_SEVERITIES = ("info", "success", "warning", "error", "critical")
_SEVERITY_SQL = "severity IN ('info', 'success', 'warning', 'error', 'critical')"

DELIVERY_STATUSES = ("pending", "sent", "failed", "skipped")
_DELIVERY_STATUS_SQL = "status IN ('pending', 'sent', 'failed', 'skipped')"

DELIVERY_CHANNELS = ("in_app", "telegram")
_CHANNEL_SQL = "channel IN ('in_app', 'telegram')"

NOTIFICATION_EVENT_TYPES = (
    "new_matching_job",
    "high_quality_match",
    "resume_tailoring_completed",
    "application_ready_for_review",
    "application_manual_action_required",
    "application_submitted",
    "application_submission_failed",
    "application_status_verification_required",
    "daily_limit_reached",
    "job_discovery_failed",
    "telegram_ingestion_failed",
    "worker_execution_failed",
    "security_auth_event",
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class Notification(Base):
    """Centralized in-app/multi-channel notification record owned by the user."""

    __tablename__ = "notifications"
    __table_args__ = (
        CheckConstraint(_SEVERITY_SQL, name="ck_notifications_severity_allowed"),
        Index("ix_notifications_user_read_created", "user_id", "is_read", "created_at"),
        Index("ix_notifications_user_event", "user_id", "event_type"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    event_type: Mapped[str] = mapped_column(String(60), index=True, nullable=False)
    title: Mapped[str] = mapped_column(String(250), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    severity: Mapped[str] = mapped_column(String(20), default="info", nullable=False)

    related_job_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("jobs.id", ondelete="SET NULL"),
        nullable=True,
    )
    related_application_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("job_applications.id", ondelete="SET NULL"),
        nullable=True,
    )

    dedup_key: Mapped[str | None] = mapped_column(String(128), index=True, nullable=True)
    is_read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, index=True, nullable=False
    )

    deliveries: Mapped[list["NotificationDelivery"]] = relationship(
        back_populates="notification",
        cascade="all, delete-orphan",
    )


Index(
    "uq_notifications_user_dedup_key",
    Notification.user_id,
    Notification.dedup_key,
    unique=True,
    postgresql_where=Notification.dedup_key.is_not(None),
    sqlite_where=Notification.dedup_key.is_not(None),
)


class NotificationPreference(Base):
    """Owner-configurable channel and event alert preferences."""

    __tablename__ = "notification_preferences"
    __table_args__ = (
        CheckConstraint(
            "min_match_score_alert >= 0 AND min_match_score_alert <= 100",
            name="ck_notification_prefs_score_range",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    in_app_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    telegram_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    new_job_alerts: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    application_alerts: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    failure_security_alerts: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    min_match_score_alert: Mapped[float] = mapped_column(Float, default=75.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )


class NotificationDelivery(Base):
    """DB-backed per-channel delivery queue with bounded retry tracking."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        CheckConstraint(_CHANNEL_SQL, name="ck_notification_deliveries_channel_allowed"),
        CheckConstraint(_DELIVERY_STATUS_SQL, name="ck_notification_deliveries_status_allowed"),
        Index("ix_notification_deliveries_status_retry", "channel", "status", "next_retry_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    notification_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("notifications.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    channel: Mapped[str] = mapped_column(String(20), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True, nullable=False)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, nullable=False)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    notification: Mapped["Notification"] = relationship(back_populates="deliveries")


class WorkerHeartbeat(Base):
    """Persisted heartbeat and last execution summary for each background worker."""

    __tablename__ = "worker_heartbeats"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    worker_name: Mapped[str] = mapped_column(String(60), unique=True, index=True, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="stopped", nullable=False)
    current_task: Mapped[str | None] = mapped_column(String(200), nullable=True)
    last_heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )
