"""ORM models for Milestone 9 Autonomous AI Job Application Engine."""

from datetime import datetime, timezone
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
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

ATTEMPT_STATES = (
    "queued",
    "eligibility_check",
    "resume_preparation",
    "question_extraction",
    "awaiting_user_input",
    "ready_to_submit",
    "submitting",
    "submitted",
    "failed",
    "manual_action_required",
    "cancelled",
)

_ATTEMPT_STATE_SQL = (
    "state IN (" + ", ".join(f"'{s}'" for s in ATTEMPT_STATES) + ")"
)

RUN_STATUSES = ("running", "completed", "paused", "stopped", "failed")
_RUN_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in RUN_STATUSES) + ")"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ApplicationAgentRun(Base):
    """Audit record for a single autonomous application batch execution."""

    __tablename__ = "application_agent_runs"
    __table_args__ = (
        CheckConstraint(_RUN_STATUS_SQL, name="ck_app_agent_runs_status_allowed"),
        Index("ix_app_agent_runs_user_started", "user_id", "started_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    trigger_type: Mapped[str] = mapped_column(String(20), default="manual", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="running", nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    evaluated_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    queued_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    submitted_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    manual_action_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    awaiting_input_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    summary: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    attempts: Mapped[list["ApplicationAttempt"]] = relationship(back_populates="agent_run")


class ApplicationAttempt(Base):
    """Tracks one controlled autonomous application attempt through its state machine."""

    __tablename__ = "application_attempts"
    __table_args__ = (
        CheckConstraint(_ATTEMPT_STATE_SQL, name="ck_app_attempts_state_allowed"),
        CheckConstraint("retry_count >= 0", name="ck_app_attempts_retry_non_negative"),
        Index("ix_app_attempts_user_state", "user_id", "state"),
        Index("ix_app_attempts_user_submitted", "user_id", "submitted_at"),
        Index("ix_app_attempts_user_job", "user_id", "job_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    agent_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("application_agent_runs.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("jobs.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    job_match_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("job_matches.id", ondelete="SET NULL"),
        nullable=True,
    )
    tailored_resume_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("tailored_resumes.id", ondelete="SET NULL"),
        nullable=True,
    )
    job_application_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("job_applications.id", ondelete="SET NULL"),
        nullable=True,
    )

    provider: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    state: Mapped[str] = mapped_column(String(40), default="queued", index=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), unique=True, index=True, nullable=False)

    adapter_authorized: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    eligibility_passed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    eligibility_reasons: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)

    external_confirmation_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    submission_result: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    requires_status_verification: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    agent_run: Mapped["ApplicationAgentRun | None"] = relationship(back_populates="attempts")
    questions: Mapped[list["ApplicationQuestion"]] = relationship(
        back_populates="attempt",
        cascade="all, delete-orphan",
        order_by="ApplicationQuestion.created_at.asc()",
    )
    execution_logs: Mapped[list["ApplicationExecutionLog"]] = relationship(
        back_populates="attempt",
        cascade="all, delete-orphan",
        order_by="ApplicationExecutionLog.created_at.asc()",
    )


class ApplicationQuestion(Base):
    """Structured question extracted for an application attempt."""

    __tablename__ = "application_questions"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    attempt_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("application_attempts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    question_key: Mapped[str] = mapped_column(String(120), nullable=False)
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(String(50), default="other", nullable=False)
    is_required: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    options: Mapped[list[str]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )

    attempt: Mapped["ApplicationAttempt"] = relationship(back_populates="questions")
    answer: Mapped["ApplicationAnswer | None"] = relationship(
        back_populates="question",
        uselist=False,
        cascade="all, delete-orphan",
    )


class ApplicationAnswer(Base):
    """Verified or unresolved answer paired with an ApplicationQuestion."""

    __tablename__ = "application_answers"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    question_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("application_questions.id", ondelete="CASCADE"),
        unique=True,
        index=True,
        nullable=False,
    )
    attempt_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("application_attempts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    answer_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    answer_source: Mapped[str] = mapped_column(String(40), default="unresolved", nullable=False)
    confidence: Mapped[str] = mapped_column(String(30), default="missing", nullable=False)
    needs_user_review: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    user_confirmed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    question: Mapped["ApplicationQuestion"] = relationship(back_populates="answer")


class ApplicationExecutionLog(Base):
    """Immutable audit log of every state transition and execution event."""

    __tablename__ = "application_execution_logs"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    attempt_id: Mapped[UUID] = mapped_column(
        Uuid(),
        ForeignKey("application_attempts.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    agent_run_id: Mapped[UUID | None] = mapped_column(
        Uuid(),
        ForeignKey("application_agent_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    from_state: Mapped[str | None] = mapped_column(String(40), nullable=True)
    to_state: Mapped[str] = mapped_column(String(40), nullable=False)
    event_type: Mapped[str] = mapped_column(String(60), default="state_transition", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, index=True, nullable=False
    )

    attempt: Mapped["ApplicationAttempt"] = relationship(back_populates="execution_logs")
