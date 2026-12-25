"""ORM models for Milestone 11 Multi-Model AI Job Search, SSE Events, Usage & Classification Cache."""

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
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database.base import Base

JSONB_COMPAT = JSON().with_variant(JSONB(), "postgresql")

SEARCH_SESSION_STATUSES = (
    "pending",
    "running",
    "completed",
    "partial_failure",
    "failed",
    "cancelled",
)
_SESSION_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in SEARCH_SESSION_STATUSES) + ")"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AISearchSession(Base):
    """Persisted multi-model online job research & ranking session (supports refresh recovery)."""

    __tablename__ = "ai_search_sessions"
    __table_args__ = (
        CheckConstraint(_SESSION_STATUS_SQL, name="ck_ai_search_sessions_status_allowed"),
        Index("ix_ai_search_sessions_user_created", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(String(30), default="pending", index=True, nullable=False)
    search_provider: Mapped[str] = mapped_column(String(40), default="none", nullable=False)
    current_stage: Mapped[str] = mapped_column(String(60), default="understanding_preferences", nullable=False)

    search_criteria: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    stages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    result_job_ids: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    result_summaries: Mapped[list[dict[str, Any]]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)

    discovered_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    new_jobs_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    matched_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    events: Mapped[list["AISearchEvent"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="AISearchEvent.sequence.asc()",
    )


class AISearchEvent(Base):
    """Real persisted progress event streamed via SSE to the frontend activity UI."""

    __tablename__ = "ai_search_events"
    __table_args__ = (
        Index("ix_ai_search_events_session_seq", "session_id", "sequence"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("ai_search_sessions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    stage: Mapped[str] = mapped_column(String(60), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="info", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )

    session: Mapped["AISearchSession"] = relationship(back_populates="events")


class AIProviderUsage(Base):
    """Tracks model calls, latency, token usage, and failures for cost/performance monitoring."""

    __tablename__ = "ai_provider_usage"
    __table_args__ = (
        Index("ix_ai_provider_usage_user_created", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    session_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("ai_search_sessions.id", ondelete="SET NULL"),
        nullable=True,
    )
    provider: Mapped[str] = mapped_column(String(40), index=True, nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    operation: Mapped[str] = mapped_column(String(80), nullable=False)
    success: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    latency_ms: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    error_type: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )


class ResumeClassificationCache(Base):
    """Content-hash cache for structured Gemini skill/resume classifications."""

    __tablename__ = "resume_classification_cache"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "resume_id",
            "content_hash",
            "model",
            name="uq_resume_class_cache_key",
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    resume_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("resumes.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    content_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    model: Mapped[str] = mapped_column(String(120), nullable=False)
    classification_data: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
