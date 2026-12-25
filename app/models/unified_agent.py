"""ORM models for Milestone 13 Unified Autonomous Career Agent & Orchestration."""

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

WORKFLOW_TYPES = (
    "discover_jobs",
    "evaluate_opportunities",
    "prepare_application",
    "research_company",
    "prepare_interview",
    "improve_roadmap",
    "daily_summary",
    "end_to_end",
)
WORKFLOW_STATUSES = (
    "pending",
    "running",
    "waiting_for_input",
    "completed",
    "partially_completed",
    "failed",
    "cancelled",
)
FEEDBACK_ACTIONS = (
    "shortlisted",
    "rejected",
    "saved",
    "application_prepared",
    "application_submitted",
    "application_withdrawn",
    "interview_received",
    "offer_received",
)
REJECTION_REASONS = (
    "wrong_role",
    "insufficient_experience",
    "missing_skills",
    "wrong_location",
    "salary_mismatch",
    "company_preference",
    "expired_vacancy",
    "duplicate_listing",
    "other",
)

_STATUS_SQL = "status IN (" + ", ".join(f"'{s}'" for s in WORKFLOW_STATUSES) + ")"
_TYPE_SQL = "workflow_type IN (" + ", ".join(f"'{t}'" for t in WORKFLOW_TYPES) + ")"
_ACTION_SQL = "action IN (" + ", ".join(f"'{a}'" for a in FEEDBACK_ACTIONS) + ")"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AgentWorkflow(Base):
    """Persistent orchestrated workflow coordinating existing M1–M12 modules."""

    __tablename__ = "agent_workflows"
    __table_args__ = (
        CheckConstraint(_STATUS_SQL, name="ck_agent_workflows_status"),
        CheckConstraint(_TYPE_SQL, name="ck_agent_workflows_type"),
        Index("ix_agent_workflows_user_created", "user_id", "created_at"),
        Index("ix_agent_workflows_user_status", "user_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    workflow_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="pending", nullable=False)
    current_stage: Mapped[str] = mapped_column(String(80), default="initialized", nullable=False)
    stages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB_COMPAT, default=list, nullable=False)
    input_params: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    result_summary: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), unique=True, nullable=True)

    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )

    events: Mapped[list["AgentWorkflowEvent"]] = relationship(
        back_populates="workflow",
        cascade="all, delete-orphan",
        order_by="AgentWorkflowEvent.sequence.asc()",
    )
    checkpoints: Mapped[list["AgentWorkflowCheckpoint"]] = relationship(
        back_populates="workflow",
        cascade="all, delete-orphan",
        order_by="AgentWorkflowCheckpoint.created_at.asc()",
    )


class AgentWorkflowEvent(Base):
    """Central secret-free activity timeline event emitted by the unified agent."""

    __tablename__ = "agent_workflow_events"
    __table_args__ = (
        Index("ix_agent_wf_events_wf_seq", "workflow_id", "sequence"),
        Index("ix_agent_wf_events_user_created", "user_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workflow_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("agent_workflows.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(60), nullable=False)
    stage: Mapped[str] = mapped_column(String(80), default="general", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="info", nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    related_entity_id: Mapped[str | None] = mapped_column(String(120), nullable=True)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    workflow: Mapped["AgentWorkflow"] = relationship(back_populates="events")


class AgentWorkflowCheckpoint(Base):
    """Persisted checkpoint enabling safe restart recovery (never auto-retries uncertain submissions)."""

    __tablename__ = "agent_workflow_checkpoints"

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    workflow_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("agent_workflows.id", ondelete="CASCADE"), index=True, nullable=False
    )
    stage_key: Mapped[str] = mapped_column(String(80), nullable=False)
    checkpoint_data: Mapped[dict[str, Any]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    is_safe_to_resume: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)

    workflow: Mapped["AgentWorkflow"] = relationship(back_populates="checkpoints")


class UserJobFeedback(Base):
    """Owner feedback powering inspectable, resettable ranking adjustments (never alters confirmed prefs)."""

    __tablename__ = "user_job_feedback"
    __table_args__ = (
        CheckConstraint(_ACTION_SQL, name="ck_user_job_feedback_action"),
        Index("ix_user_job_feedback_user_job", "user_id", "job_id"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(), primary_key=True, default=uuid4)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    job_id: Mapped[UUID] = mapped_column(
        Uuid(), ForeignKey("jobs.id", ondelete="CASCADE"), index=True, nullable=False
    )
    action: Mapped[str] = mapped_column(String(40), nullable=False)
    rejection_reason: Mapped[str | None] = mapped_column(String(40), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utc_now, nullable=False)


class AgentPreferenceSnapshot(Base):
    """Stores inspectable/resettable learned adjustments and daily summary schedule settings."""

    __tablename__ = "agent_preference_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), unique=True, index=True, nullable=False
    )
    daily_summary_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    summary_frequency_hours: Mapped[int] = mapped_column(Integer, default=24, nullable=False)
    feedback_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    learned_company_adjustments: Mapped[dict[str, float]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    learned_role_adjustments: Mapped[dict[str, float]] = mapped_column(JSONB_COMPAT, default=dict, nullable=False)
    last_summary_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utc_now, onupdate=_utc_now, nullable=False
    )
